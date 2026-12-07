import { useRef, useState } from "react";
import { AlertTriangle, FolderUp, FileArchive, Play, Sparkles, X } from "lucide-react";
import type { ScanResult } from "../types";
import { StatusBadge } from "../components/Badge";

interface Props {
  hasApiKey: boolean;
  t: (k: string) => string;
  onStartRun: (sessionId: string, excluded: string[], dryRun: boolean, useCache: boolean) => void;
  onToast: (msg: string) => void;
}

function formatBytes(b: number): string {
  if (b >= 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(1)} MB`;
  if (b >= 1024) return `${Math.round(b / 1024)} KB`;
  return `${b} B`;
}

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
      try { parsed = JSON.parse(xhr.responseText || "{}"); } catch {}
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

export function UploadView({ hasApiKey, t, onStartRun, onToast }: Props) {
  const [dragOver, setDragOver] = useState(false);
  const [scan, setScan] = useState<ScanResult | null>(null);
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [dryRun, setDryRun] = useState(!hasApiKey);
  const [useCache, setUseCache] = useState(false);
  const [prog, setProg] = useState<{ active: boolean; done: number; total: number; items: Record<string, string> }>({
    active: false, done: 0, total: 0, items: {},
  });

  const folderRef = useRef<HTMLInputElement>(null);
  const zipRef = useRef<HTMLInputElement>(null);

  const scanSession = async (sessId: string) => {
    const res = await fetch(`/api/scan?session=${encodeURIComponent(sessId)}`);
    const json = await res.json();
    if (!res.ok) { onToast(json.error || "Scan error"); return; }
    setScan(json);
    setExcluded(new Set());
  };

  const handleEntries = async (items: { file: File; relativePath: string }[]) => {
    if (!items.length) return;
    const sessId = `sess_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;

    if (items.length === 1 && items[0].file.name.toLowerCase().endsWith(".zip")) {
      const zf = items[0].file;
      setProg({ active: true, done: 0, total: 1, items: { [zf.name]: "0%" } });
      try {
        await uploadWithRetry(
          "/api/upload-zip",
          () => { const fd = new FormData(); fd.append("session_id", sessId); fd.append("zip_file", zf); return fd; },
          (pct) => setProg((p) => ({ ...p, items: { ...p.items, [zf.name]: `${pct}%` } })),
          1,
        );
        setProg({ active: false, done: 1, total: 1, items: {} });
        await scanSession(sessId);
      } catch (err) {
        setProg((p) => ({ ...p, active: false }));
        onToast((err as Error).message);
      }
      return;
    }

    const filtered = items.filter(({ relativePath }) => !relativePath.split("/").some((p) => p === "__MACOSX" || p === ".DS_Store" || p.startsWith(".")));
    setProg({ active: true, done: 0, total: filtered.length, items: {} });

    let cursor = 0;
    const worker = async () => {
      while (cursor < filtered.length) {
        const idx = cursor++;
        const { file, relativePath } = filtered[idx];
        try {
          await uploadWithRetry(
            "/api/upload",
            () => { const fd = new FormData(); fd.append("session_id", sessId); fd.append("relative_path", relativePath); fd.append("file", file); return fd; },
            (pct) => setProg((p) => ({ ...p, items: { ...p.items, [relativePath]: `${pct}%` } })),
          );
          setProg((p) => ({ ...p, done: p.done + 1, items: { ...p.items, [relativePath]: "✓" } }));
        } catch (err) {
          onToast(`${relativePath}: ${(err as Error).message}`);
          setProg((p) => ({ ...p, done: p.done + 1, items: { ...p.items, [relativePath]: "✕" } }));
        }
      }
    };
    await Promise.all([worker(), worker(), worker()]);
    setProg((p) => ({ ...p, active: false }));
    await scanSession(sessId);
  };

  const visiblePapers = (scan?.papers || []).filter((p) => !excluded.has(p.id));
  const validCount = visiblePapers.filter((p) => p.valid).length;

  return (
    <div className="space-y-6">
      <section className="py-4 text-center">
        <h1 className="text-3xl font-bold tracking-tight">{t("hero_title")}</h1>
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
          onDrop={async (e) => { e.preventDefault(); setDragOver(false); handleEntries(await collectDroppedFiles(e.dataTransfer)); }}
          className={`rounded-xl border-2 border-dashed p-8 text-center transition ${
            dragOver ? "border-blue-500 bg-blue-500/10" : "border-slate-300 bg-slate-50 dark:border-slate-700 dark:bg-slate-800/40"
          }`}
        >
          <p className="font-semibold">{t("drop_hint")}</p>
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            ZIP, carpeta completa (recursiva), o colección de ejemplo
          </p>
          <div className="mt-4 flex flex-wrap justify-center gap-2.5">
            <button type="button" onClick={() => folderRef.current?.click()} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:hover:bg-slate-700">
              <FolderUp className="h-4 w-4" /> {t("pick_folder")}
            </button>
            <button type="button" onClick={() => zipRef.current?.click()} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:hover:bg-slate-700">
              <FileArchive className="h-4 w-4" /> {t("pick_zip")}
            </button>
            <button type="button" onClick={() => scanSession("sample")} className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-blue-700 dark:bg-blue-500 dark:text-slate-950">
              <Sparkles className="h-4 w-4" /> {t("sample_btn")}
            </button>
          </div>
          <input
            ref={folderRef}
            type="file"
            multiple
            webkitdirectory=""
            className="hidden"
            onChange={(e) => handleEntries(Array.from(e.target.files || []).map((f) => ({ file: f, relativePath: f.webkitRelativePath || f.name })))}
          />
          <input
            ref={zipRef}
            type="file"
            accept=".zip"
            className="hidden"
            onChange={(e) => handleEntries(Array.from(e.target.files || []).map((f) => ({ file: f, relativePath: f.name })))}
          />
        </div>

        {prog.active && (
          <div className="mt-4 rounded-xl border border-slate-200 p-4 dark:border-slate-800">
            <div className="flex justify-between text-xs font-semibold">
              <span>Subiendo {prog.done} / {prog.total} archivos</span>
              <span>{prog.total ? Math.round((prog.done / prog.total) * 100) : 0}%</span>
            </div>
            <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
              <div className="h-full bg-blue-600 transition-all" style={{ width: `${prog.total ? (prog.done / prog.total) * 100 : 0}%` }} />
            </div>
          </div>
        )}
      </div>

      {scan && (
        <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs dark:border-slate-800 dark:bg-slate-900">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-bold">
              Vista previa ({visiblePapers.length} papers · {formatBytes(scan.total_bytes)})
            </h2>
            <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs text-slate-600 dark:bg-slate-800 dark:text-slate-300">
              Sesión: {scan.session}
            </span>
          </div>

          {scan.collection_metadata.files.length > 0 && (
            <div className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-600 dark:border-slate-800 dark:bg-slate-800/50 dark:text-slate-300">
              Metadatos de colección (no evaluados como resultados): <strong>{scan.collection_metadata.files.join(", ")}</strong>
              {scan.collection_metadata.dois.length > 0 && ` · DOIs: ${scan.collection_metadata.dois.slice(0, 3).join(", ")}`}
            </div>
          )}

          {visiblePapers.length === 0 ? (
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs dark:border-slate-800 dark:bg-slate-800/50">
              <strong>No se detectó ningún paper válido con <code>paper.pdf</code>.</strong>
              <pre className="mt-2 overflow-x-auto text-slate-600 dark:text-slate-300">{`Mi_Coleccion/
├── README.md / sources.csv   (opcional)
└── 01_Paper_Ejemplo/
    ├── paper.pdf             (obligatorio)
    ├── data/*.csv|xlsx
    ├── supplements/*.pdf
    └── code/*.py|R`}</pre>
            </div>
          ) : (
            <div className="space-y-3">
              {visiblePapers.map((p) => (
                <div key={p.id} className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <strong className="text-sm">{p.id}</strong>
                      <div className="text-xs text-slate-500 dark:text-slate-400">{p.short_title}</div>
                    </div>
                    <div className="flex items-center gap-2">
                      <StatusBadge label={p.valid ? "Listo" : "Not supported"} />
                      <button
                        type="button"
                        onClick={() => setExcluded((prev) => new Set([...prev, p.id]))}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                      >
                        <X className="h-3.5 w-3.5" /> Quitar
                      </button>
                    </div>
                  </div>
                  <div className="mt-2.5 flex flex-wrap gap-1.5 text-xs">
                    <span className="rounded-full bg-slate-100 px-2.5 py-0.5 dark:bg-slate-800">📄 {p.counts.paper} paper</span>
                    <span className="rounded-full bg-slate-100 px-2.5 py-0.5 dark:bg-slate-800">📎 {p.counts.supplement} supl.</span>
                    <span className="rounded-full bg-slate-100 px-2.5 py-0.5 dark:bg-slate-800">📊 {p.counts.data} datos</span>
                    <span className="rounded-full bg-slate-100 px-2.5 py-0.5 dark:bg-slate-800">💻 {p.counts.code} código</span>
                    <span className="rounded-full bg-slate-100 px-2.5 py-0.5 dark:bg-slate-800">📝 {p.counts.documentation} docs</span>
                    <span className="rounded-full bg-slate-100 px-2.5 py-0.5 dark:bg-slate-800">{formatBytes(p.total_bytes)}</span>
                  </div>
                  {p.warnings.map((w, i) => (
                    <div key={i} className="mt-2 flex items-start gap-2 rounded-lg border-l-4 border-amber-500 bg-amber-500/10 px-3 py-2 text-xs text-amber-900 dark:text-amber-200">
                      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      <span>{w}</span>
                    </div>
                  ))}
                </div>
              ))}
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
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
              disabled={validCount === 0}
              onClick={() => onStartRun(scan.session, Array.from(excluded), dryRun, useCache)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-700 disabled:opacity-40 dark:bg-blue-500 dark:text-slate-950"
            >
              <Play className="h-3.5 w-3.5" /> Auditar {validCount} paper{validCount === 1 ? "" : "s"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
