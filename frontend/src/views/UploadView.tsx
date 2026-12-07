import { useRef, useState } from "react";
import { AlertTriangle, ChevronDown, FileArchive, FolderUp, Play, RotateCcw, Sparkles, X } from "lucide-react";
import type { ScanResult, ScannedPaper, OnToast } from "../types";
import type { TFunc } from "../i18n";
import { formatBytes } from "../lib/format";

interface Props {
  hasApiKey: boolean;
  t: TFunc;
  onStartRun: (sessionId: string, excluded: string[], dryRun: boolean, useCache: boolean) => void;
  onToast: OnToast;
}

type FileStatus = { status: "pending" | "uploading" | "done" | "failed"; pct?: number; error?: string };

async function readAllDirectoryEntries(dirReader: FileSystemDirectoryReader): Promise<FileSystemEntry[]> {
  const entries: FileSystemEntry[] = [];
  while (true) {
    const batch = await new Promise<FileSystemEntry[]>((resolve, reject) => dirReader.readEntries(resolve, reject));
    if (!batch || batch.length === 0) break;
    entries.push(...batch);
  }
  return entries;
}

async function collectDroppedFiles(dt: DataTransfer): Promise<{ file: File; relativePath: string }[]> {
  const collected: { file: File; relativePath: string }[] = [];
  const entries = Array.from(dt.items || [])
    .map((it) => (it.webkitGetAsEntry ? it.webkitGetAsEntry() : null))
    .filter(Boolean) as FileSystemEntry[];

  if (!entries.length) {
    return Array.from(dt.files || []).map((f) => ({ file: f, relativePath: f.webkitRelativePath || f.name }));
  }

  async function walk(entry: FileSystemEntry, prefix: string) {
    if (entry.name === "__MACOSX" || entry.name === ".DS_Store" || entry.name.startsWith(".")) return;
    if (entry.isFile) {
      const file = await new Promise<File>((resolve, reject) => (entry as FileSystemFileEntry).file(resolve, reject));
      collected.push({ file, relativePath: prefix ? `${prefix}/${file.name}` : file.name });
    } else if (entry.isDirectory) {
      const next = prefix ? `${prefix}/${entry.name}` : entry.name;
      const children = await readAllDirectoryEntries((entry as FileSystemDirectoryEntry).createReader());
      for (const ch of children) await walk(ch, next);
    }
  }

  for (const e of entries) await walk(e, "");
  return collected;
}

function xhrUpload(url: string, fd: FormData, onProgress: (pct: number) => void): Promise<unknown> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100)); };
    xhr.onload = () => {
      let parsed: { error?: string } = {};
      try { parsed = JSON.parse(xhr.responseText || "{}"); } catch { /* non-JSON error */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(parsed);
      else reject(new Error(parsed.error || `HTTP ${xhr.status}`));
    };
    xhr.onerror = () => reject(new Error("Network error during upload"));
    xhr.send(fd);
  });
}

async function uploadWithRetry(url: string, makeFd: () => FormData, onProgress: (pct: number) => void, retries = 2) {
  let lastErr: Error | undefined;
  for (let i = 0; i <= retries; i++) {
    try { return await xhrUpload(url, makeFd(), onProgress); }
    catch (err) {
      lastErr = err as Error;
      if (lastErr.message.includes("MB") || lastErr.message.includes("inválida")) break;
    }
  }
  throw lastErr;
}

function PaperWarning({ text }: { text: string }) {
  return (
    <div className="mt-2 flex items-start gap-2 rounded-lg border-l-4 border-amber-500 bg-amber-500/10 px-3 py-2 text-xs text-amber-900 dark:text-amber-200">
      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      <span>{text}</span>
    </div>
  );
}

export function UploadView({ hasApiKey, t, onStartRun, onToast }: Props) {
  const [dragOver, setDragOver] = useState(false);
  const [scan, setScan] = useState<ScanResult | null>(null);
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [dryRun, setDryRun] = useState(!hasApiKey);
  const [useCache, setUseCache] = useState(false);
  const [prog, setProg] = useState<{ active: boolean; done: number; total: number; items: Record<string, FileStatus>; sessionId?: string }>({
    active: false, done: 0, total: 0, items: {},
  });
  const [scanning, setScanning] = useState(false);

  const folderRef = useRef<HTMLInputElement>(null);
  const zipRef = useRef<HTMLInputElement>(null);
  const lastBatch = useRef<{ items: { file: File; relativePath: string }[]; sessionId: string } | null>(null);

  const busy = prog.active || scanning;

  const scanSession = async (sessId: string) => {
    setScanning(true);
    try {
      const res = await fetch(`/api/scan?session=${encodeURIComponent(sessId)}`);
      const json = await res.json();
      if (!res.ok) { onToast(json.error || t("scan_error"), "error"); return; }
      setScan(json);
      setExcluded(new Set());
    } catch (err) {
      onToast(err instanceof Error ? err.message : t("scan_error"), "error");
    } finally {
      setScanning(false);
    }
  };

  const handleEntries = async (items: { file: File; relativePath: string }[], existingSession?: string) => {
    if (!items.length) return;
    const sessId = existingSession || `sess_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
    lastBatch.current = { items, sessionId: sessId };

    if (items.length === 1 && items[0].file.name.toLowerCase().endsWith(".zip")) {
      const zf = items[0].file;
      setProg({ active: true, done: 0, total: 1, items: { [zf.name]: { status: "uploading", pct: 0 } }, sessionId: sessId });
      try {
        await uploadWithRetry(
          "/api/upload-zip",
          () => { const fd = new FormData(); fd.append("session_id", sessId); fd.append("zip_file", zf); return fd; },
          (pct) => setProg((p) => ({ ...p, items: { ...p.items, [zf.name]: { status: "uploading", pct } } })),
          1,
        );
        setProg({ active: false, done: 1, total: 1, items: { [zf.name]: { status: "done" } }, sessionId: sessId });
        await scanSession(sessId);
      } catch (err) {
        setProg((p) => ({ ...p, active: false, items: { ...p.items, [zf.name]: { status: "failed", error: (err as Error).message } } }));
        onToast((err as Error).message, "error");
      }
      return;
    }

    const filtered = items.filter(({ relativePath }) =>
      !relativePath.split("/").some((p) => p === "__MACOSX" || p === ".DS_Store" || p.startsWith(".")),
    );
    if (!filtered.length) {
      await scanSession(sessId);
      return;
    }

    const pending: Record<string, FileStatus> = {};
    filtered.forEach(({ relativePath }) => { pending[relativePath] = { status: "pending" }; });
    setProg((p) => ({ active: true, done: 0, total: filtered.length, items: { ...p.items, ...pending }, sessionId: sessId }));

    let cursor = 0;
    const worker = async () => {
      while (cursor < filtered.length) {
        const idx = cursor++;
        const { file, relativePath } = filtered[idx];
        setProg((p) => ({ ...p, items: { ...p.items, [relativePath]: { status: "uploading", pct: 0 } } }));
        try {
          await uploadWithRetry(
            "/api/upload",
            () => { const fd = new FormData(); fd.append("session_id", sessId); fd.append("relative_path", relativePath); fd.append("file", file); return fd; },
            (pct) => setProg((p) => ({ ...p, items: { ...p.items, [relativePath]: { status: "uploading", pct } } })),
          );
          setProg((p) => ({ ...p, done: p.done + 1, items: { ...p.items, [relativePath]: { status: "done" } } }));
        } catch (err) {
          onToast(`${relativePath}: ${(err as Error).message}`, "error");
          setProg((p) => ({ ...p, done: p.done + 1, items: { ...p.items, [relativePath]: { status: "failed", error: (err as Error).message } } }));
        }
      }
    };
    await Promise.all([worker(), worker(), worker()]);
    setProg((p) => ({ ...p, active: false }));
    await scanSession(sessId);
  };

  const visiblePapers = (scan?.papers || []).filter((p) => !excluded.has(p.id));
  const validCount = visiblePapers.filter((p) => p.valid).length;
  const failedItems = Object.entries(prog.items).filter(([, v]) => v.status === "failed");
  const showProgress = prog.total > 0;

  const warningText = (p: ScannedPaper) =>
    p.warning_codes?.length ? p.warning_codes.map((w) => t(w.code, w.params)).join(" ") : p.warnings.join(" ");

  return (
    <div className="space-y-6">
      <section className="py-2 text-center sm:py-4">
        <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">{t("hero_title")}</h1>
        <p className="mx-auto mt-2 max-w-2xl text-sm text-slate-600 dark:text-slate-400">{t("hero_sub")}</p>
      </section>

      {!hasApiKey && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs text-amber-800 dark:text-amber-200">
          ⓘ {t("no_key_notice")}
        </div>
      )}

      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs dark:border-slate-800 dark:bg-slate-900">
        <div
          onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
          onDragLeave={() => setDragOver(false)}
          onDrop={async (e) => {
            e.preventDefault();
            setDragOver(false);
            if (busy) return;
            try {
              await handleEntries(await collectDroppedFiles(e.dataTransfer));
            } catch (err) {
              onToast(err instanceof Error ? err.message : "Drop error", "error");
            }
          }}
          aria-busy={busy}
          className={`rounded-xl border-2 border-dashed p-6 text-center transition sm:p-8 ${
            dragOver ? "border-blue-500 bg-blue-500/10" : "border-slate-300 bg-slate-50 dark:border-slate-700 dark:bg-slate-800/40"
          } ${busy ? "opacity-60" : ""}`}
        >
          <p className="font-semibold">{busy ? t("upload_phase_uploading") : t("drop_hint")}</p>
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{t("drop_sub")}</p>
          <p className="mt-0.5 text-[11px] text-slate-400 dark:text-slate-500">{t("drop_keyboard_hint")}</p>
          <div className="mt-4 flex flex-wrap justify-center gap-2.5">
            <button type="button" disabled={busy} onClick={() => folderRef.current?.click()} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold hover:bg-slate-100 disabled:opacity-40 dark:border-slate-700 dark:bg-slate-800 dark:hover:bg-slate-700">
              <FolderUp className="h-4 w-4" aria-hidden="true" /> {t("pick_folder")}
            </button>
            <button type="button" disabled={busy} onClick={() => zipRef.current?.click()} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold hover:bg-slate-100 disabled:opacity-40 dark:border-slate-700 dark:bg-slate-800 dark:hover:bg-slate-700">
              <FileArchive className="h-4 w-4" aria-hidden="true" /> {t("pick_zip")}
            </button>
            <button type="button" disabled={busy} onClick={() => scanSession("sample")} className="inline-flex items-center gap-1.5 rounded-lg border border-blue-600/30 bg-blue-600/10 px-3.5 py-2 text-xs font-semibold text-blue-700 hover:bg-blue-600/20 disabled:opacity-40 dark:text-blue-300">
              <Sparkles className="h-4 w-4" aria-hidden="true" /> {t("sample_btn")}
            </button>
          </div>
          <input
            ref={folderRef}
            type="file"
            multiple
            webkitdirectory=""
            className="hidden"
            onChange={(e) => {
              const files = Array.from(e.target.files || []).map((f) => ({ file: f, relativePath: f.webkitRelativePath || f.name }));
              e.target.value = "";
              handleEntries(files);
            }}
          />
          <input
            ref={zipRef}
            type="file"
            accept=".zip"
            className="hidden"
            onChange={(e) => {
              const files = Array.from(e.target.files || []).map((f) => ({ file: f, relativePath: f.name }));
              e.target.value = "";
              handleEntries(files);
            }}
          />
        </div>

        {showProgress && (
          <div className="mt-4 rounded-xl border border-slate-200 p-4 dark:border-slate-800">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-semibold">
              <span>{t("upload_progress_title", { done: prog.done, total: prog.total })}</span>
              <span>{prog.total ? Math.round((prog.done / prog.total) * 100) : 0}%</span>
            </div>
            <div
              role="progressbar"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={prog.total ? Math.round((prog.done / prog.total) * 100) : 0}
              aria-label={t("upload_progress_title", { done: prog.done, total: prog.total })}
              className="mt-2 h-2 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800"
            >
              <div className="h-full bg-blue-600 transition-all" style={{ width: `${prog.total ? (prog.done / prog.total) * 100 : 0}%` }} />
            </div>
            <ul className="mt-2 max-h-36 space-y-1 overflow-y-auto text-[11px]">
              {Object.entries(prog.items).map(([path, item]) => (
                <li key={path} className="flex items-center justify-between gap-3">
                  <span className="truncate font-mono" title={path}>{path}</span>
                  <span className={`shrink-0 font-semibold ${
                    item.status === "failed" ? "text-rose-600 dark:text-rose-400" :
                    item.status === "done" ? "text-emerald-600 dark:text-emerald-400" :
                    "text-slate-500 dark:text-slate-400"
                  }`}>
                    {item.status === "failed" ? t("file_status_failed") :
                     item.status === "done" ? "✓" :
                     item.status === "uploading" ? `${item.pct ?? 0}%` :
                     t("file_status_pending")}
                  </span>
                </li>
              ))}
            </ul>
            {failedItems.length > 0 && lastBatch.current && (
              <button
                type="button"
                disabled={prog.active}
                onClick={() => {
                  const batch = lastBatch.current;
                  if (batch) handleEntries(batch.items, batch.sessionId);
                }}
                className="mt-2 inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-semibold hover:bg-slate-100 disabled:opacity-40 dark:border-slate-700 dark:hover:bg-slate-800"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" /> {t("upload_retry")}
              </button>
            )}
          </div>
        )}
      </div>

      {scan && (
        <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-bold">
              {t("preview_title", { papers: visiblePapers.length, size: formatBytes(scan.total_bytes) })}
            </h2>
            <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs text-slate-600 dark:bg-slate-800 dark:text-slate-300">
              {t("session_label", { id: scan.session })}
            </span>
          </div>

          {scan.collection_metadata.files.length > 0 && (
            <div className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-600 dark:border-slate-800 dark:bg-slate-800/50 dark:text-slate-300">
              {t("metadata_notice")} <strong>{scan.collection_metadata.files.join(", ")}</strong>
              {scan.collection_metadata.dois.length > 0 && ` · ${t("metadata_dois")} ${scan.collection_metadata.dois.slice(0, 3).join(", ")}`}
            </div>
          )}

          <details className="rounded-xl border border-slate-200 px-3.5 py-2.5 text-xs dark:border-slate-800" open>
            <summary className="flex cursor-pointer list-none items-center gap-1.5 font-semibold">
              <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" /> {t("tree_title")}
              {scan.has_wrapper && (
                <span className="ml-1 rounded-full bg-slate-100 px-2 py-0.5 font-normal text-slate-500 dark:bg-slate-800 dark:text-slate-400">{t("scan_wrapper")}</span>
              )}
            </summary>
            <div className="mt-2 space-y-1 font-mono text-[11px] text-slate-600 dark:text-slate-300">
              <div>📁 {scan.session}</div>
              {scan.collection_metadata.files.length > 0 && (
                <div className="pl-4">├─ 📄 {scan.collection_metadata.files.join(", ")} <span className="text-slate-400">({t("tree_metadata")})</span></div>
              )}
              {(scan.papers || []).map((p) => (
                <div key={p.id} className="pl-4">
                  ├─ 📁 {p.id}
                  <span className="text-slate-400"> · {t("files_count", { count: p.files.length })} · {formatBytes(p.total_bytes)}</span>
                  {excluded.has(p.id) && <span className="text-rose-500"> · {t("remove")}</span>}
                </div>
              ))}
            </div>
          </details>

          {visiblePapers.length === 0 ? (
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs dark:border-slate-800 dark:bg-slate-800/50">
              <strong>{t("no_papers_title")}</strong>
              <p className="mt-1 text-slate-600 dark:text-slate-300">{t("no_papers_body")}</p>
              <pre className="mt-2 overflow-x-auto text-slate-600 dark:text-slate-300">{t("structure_example")}</pre>
            </div>
          ) : (
            <div className="space-y-3">
              {visiblePapers.map((p) => (
                <div key={p.id} className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="min-w-0">
                      <strong className="text-sm">{p.id}</strong>
                      <div className="truncate text-xs text-slate-500 dark:text-slate-400">{p.short_title}</div>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
                        p.valid
                          ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                          : "border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300"
                      }`}>
                        {p.valid ? t("badge_ready") : t("badge_not_reviewable")}
                      </span>
                      <button
                        type="button"
                        onClick={() => setExcluded((prev) => new Set([...prev, p.id]))}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                      >
                        <X className="h-3.5 w-3.5" aria-hidden="true" /> {t("remove")}
                      </button>
                    </div>
                  </div>
                  <div className="mt-2.5 flex flex-wrap gap-1.5 text-xs">
                    <span className="rounded-full bg-slate-100 px-2.5 py-0.5 dark:bg-slate-800">📄 {p.counts.paper} {t("type_paper")}</span>
                    <span className="rounded-full bg-slate-100 px-2.5 py-0.5 dark:bg-slate-800">📎 {p.counts.supplement} {t("type_supplement")}</span>
                    <span className="rounded-full bg-slate-100 px-2.5 py-0.5 dark:bg-slate-800">📊 {p.counts.data} {t("type_data")}</span>
                    <span className="rounded-full bg-slate-100 px-2.5 py-0.5 dark:bg-slate-800">💻 {p.counts.code} {t("type_code")}</span>
                    <span className="rounded-full bg-slate-100 px-2.5 py-0.5 dark:bg-slate-800">📝 {p.counts.documentation} {t("type_docs")}</span>
                    <span className="rounded-full bg-slate-100 px-2.5 py-0.5 dark:bg-slate-800">{formatBytes(p.total_bytes)}</span>
                  </div>
                  {warningText(p) && <PaperWarning text={warningText(p)} />}
                </div>
              ))}
            </div>
          )}

          {excluded.size > 0 && (
            <div className="flex items-center gap-2 text-xs text-slate-500 dark:text-slate-400">
              <span>{t("excluded_hint", { count: excluded.size })}</span>
              <button type="button" onClick={() => setExcluded(new Set())} className="font-semibold text-blue-600 hover:underline dark:text-blue-400">
                {t("restore")}
              </button>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3 dark:border-slate-800">
            <div className="flex flex-wrap gap-4 text-xs">
              <label className="flex cursor-pointer items-center gap-2">
                <input type="checkbox" checked={dryRun} onChange={(e) => setDryRun(e.target.checked)} />
                <span>{t("demo_mode")}</span>
              </label>
              <label className="flex cursor-pointer items-center gap-2">
                <input type="checkbox" checked={useCache} onChange={(e) => setUseCache(e.target.checked)} />
                <span>{t("use_cache")}</span>
              </label>
            </div>
            <button
              type="button"
              disabled={validCount === 0 || busy}
              title={busy ? t("upload_wait") : undefined}
              onClick={() => onStartRun(scan.session, Array.from(excluded), dryRun, useCache)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-700 disabled:opacity-40 dark:bg-blue-500 dark:text-slate-950"
            >
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              {validCount === 0
                ? t("audit_none")
                : validCount === 1
                  ? t("audit_count", { count: validCount })
                  : t("audit_count_plural", { count: validCount })}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
