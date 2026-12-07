import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  FileArchive,
  FolderUp,
  Loader2,
  Play,
  RotateCcw,
  Sparkles,
  UploadCloud,
  X,
} from "lucide-react";
import type { OnToast, ScanResult, ScannedPaper } from "../types";
import type { TFunc } from "../i18n";
import { formatBytes } from "../lib/format";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Progress } from "@/components/ui/progress";
import { Switch } from "@/components/ui/switch";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion";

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

function PhaseSteps({ t, hasScan, busy, canAudit }: { t: TFunc; hasScan: boolean; busy: boolean; canAudit: boolean }) {
  const steps = [
    { label: t("phase_upload"), done: hasScan, active: !hasScan },
    { label: t("phase_preview"), done: hasScan, active: hasScan && !busy },
    { label: t("phase_audit"), done: false, active: canAudit },
  ];
  return (
    <ol className="flex flex-wrap items-center gap-2 text-xs" aria-label={t("upload_phase_uploading")}>
      {steps.map((step, i) => (
        <li key={step.label} className="flex items-center gap-2">
          <span
            className={`flex size-6 items-center justify-center rounded-full border text-[11px] font-semibold ${
              step.done
                ? "border-primary bg-primary text-primary-foreground"
                : step.active
                  ? "border-primary text-primary"
                  : "border-border text-muted-foreground"
            }`}
          >
            {step.done ? <Check className="size-3.5" aria-hidden="true" /> : i + 1}
          </span>
          <span className={step.active || step.done ? "font-medium text-foreground" : "text-muted-foreground"}>{step.label}</span>
          {i < steps.length - 1 && <span className="mx-1 h-px w-6 bg-border" aria-hidden="true" />}
        </li>
      ))}
    </ol>
  );
}

function PaperCard({ p, t, onRemove }: { p: ScannedPaper; t: TFunc; onRemove: () => void }) {
  const warningText = p.warning_codes?.length ? p.warning_codes.map((w) => t(w.code, w.params)).join(" ") : p.warnings.join(" ");
  return (
    <div className="rounded-lg border p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <strong className="truncate text-sm">{p.id}</strong>
            <Badge variant={p.valid ? "default" : "destructive"} className="rounded-full text-[10px]">
              {p.valid ? t("badge_ready") : t("badge_not_reviewable")}
            </Badge>
          </div>
          <div className="truncate text-xs text-muted-foreground">{p.short_title}</div>
        </div>
        <Button variant="ghost" size="sm" onClick={onRemove}>
          <X className="size-4" /> {t("remove")}
        </Button>
      </div>
      <div className="mt-2.5 flex flex-wrap gap-1.5 text-xs">
        <Badge variant="secondary" className="font-normal">📄 {p.counts.paper} {t("type_paper")}</Badge>
        <Badge variant="secondary" className="font-normal">📎 {p.counts.supplement} {t("type_supplement")}</Badge>
        <Badge variant="secondary" className="font-normal">📊 {p.counts.data} {t("type_data")}</Badge>
        <Badge variant="secondary" className="font-normal">💻 {p.counts.code} {t("type_code")}</Badge>
        <Badge variant="secondary" className="font-normal">📝 {p.counts.documentation} {t("type_docs")}</Badge>
        <Badge variant="outline" className="font-normal">{formatBytes(p.total_bytes)}</Badge>
      </div>
      {warningText && (
        <Alert variant="warning" className="mt-2.5 py-2">
          <AlertTriangle />
          <AlertDescription className="text-xs">{warningText}</AlertDescription>
        </Alert>
      )}
      {p.files.length > 0 && (
        <Collapsible>
          <CollapsibleTrigger asChild>
            <Button variant="ghost" size="sm" className="mt-1 h-7 px-1 text-xs text-muted-foreground">
              <ChevronDown className="size-3.5" /> {p.files.length} archivos
            </Button>
          </CollapsibleTrigger>
          <CollapsibleContent>
            <ul className="mt-1 max-h-36 space-y-0.5 overflow-y-auto rounded-md bg-muted/40 p-2 font-mono text-[11px]">
              {p.files.map((f) => (
                <li key={f.path} className="flex items-center justify-between gap-3">
                  <span className="truncate" title={f.path}>{f.path}</span>
                  <span className="shrink-0 text-muted-foreground">{formatBytes(f.bytes)}</span>
                </li>
              ))}
            </ul>
          </CollapsibleContent>
        </Collapsible>
      )}
    </div>
  );
}

export function UploadView({ hasApiKey, t, onStartRun, onToast }: Props) {
  const [dragOver, setDragOver] = useState(false);
  const [scan, setScan] = useState<ScanResult | null>(null);
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [dryRun, setDryRun] = useState(!hasApiKey);
  const [dryRunTouched, setDryRunTouched] = useState(false);
  const [useCache, setUseCache] = useState(false);
  const [autoStart, setAutoStart] = useState(true);

  useEffect(() => {
    if (!dryRunTouched) setDryRun(!hasApiKey);
  }, [hasApiKey, dryRunTouched]);
  const [prog, setProg] = useState<{ active: boolean; done: number; total: number; items: Record<string, FileStatus> }>({
    active: false, done: 0, total: 0, items: {},
  });
  const [scanning, setScanning] = useState(false);

  const folderRef = useRef<HTMLInputElement>(null);
  const zipRef = useRef<HTMLInputElement>(null);
  const lastBatch = useRef<{ items: { file: File; relativePath: string }[]; sessionId: string } | null>(null);

  const busy = prog.active || scanning;

  const scanSession = async (sessId: string, autoLaunch = false) => {
    setScanning(true);
    try {
      const res = await fetch(`/api/scan?session=${encodeURIComponent(sessId)}`);
      const json: ScanResult = await res.json();
      if (!res.ok) { onToast((json as unknown as { error?: string }).error || t("scan_error"), "error"); return; }
      setScan(json);
      setExcluded(new Set());
      if (autoLaunch && (json.valid_papers || 0) > 0) {
        onStartRun(json.session, [], dryRun, useCache);
      }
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
      setProg({ active: true, done: 0, total: 1, items: { [zf.name]: { status: "uploading", pct: 0 } } });
      try {
        await uploadWithRetry(
          "/api/upload-zip",
          () => { const fd = new FormData(); fd.append("session_id", sessId); fd.append("zip_file", zf); return fd; },
          (pct) => setProg((p) => ({ ...p, items: { ...p.items, [zf.name]: { status: "uploading", pct } } })),
          1,
        );
        setProg({ active: false, done: 1, total: 1, items: { [zf.name]: { status: "done" } } });
        await scanSession(sessId, autoStart);
      } catch (err) {
        setProg((p) => ({ ...p, active: false, items: { ...p.items, [zf.name]: { status: "failed", error: (err as Error).message } } }));
        onToast((err as Error).message, "error");
      }
      return;
    }

    const filtered = items.filter(({ relativePath }) =>
      !relativePath.split("/").some((p) => p === "__MACOSX" || p === ".DS_Store" || p.startsWith(".")),
    );

    const pending: Record<string, FileStatus> = {};
    filtered.forEach(({ relativePath }) => { pending[relativePath] = { status: "pending" }; });
    setProg((p) => ({ active: true, done: 0, total: filtered.length, items: { ...p.items, ...pending } }));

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
    await scanSession(sessId, autoStart);
  };

  const visiblePapers = (scan?.papers || []).filter((p) => !excluded.has(p.id));
  const validCount = visiblePapers.filter((p) => p.valid).length;
  const failedItems = Object.entries(prog.items).filter(([, v]) => v.status === "failed");
  const showProgress = prog.total > 0;
  const pct = prog.total ? Math.round((prog.done / prog.total) * 100) : 0;

  const isEn = typeof document !== "undefined" && document.documentElement.lang === "en";
  const howCards = isEn
    ? [
        {
          title: "1. Provenance indexing",
          body: "Reads paper.pdf (with OCR fallback), CSV/Excel/RDA tables, supplements, and code, preserving exact page, section, and line.",
        },
        {
          title: "2. Grounded verification",
          body: "Cross-checks data tables and sandboxed code, scores each main claim, and verifies every citation literally against the source.",
        },
        {
          title: "3. 7-section dossier",
          body: "Produces a structured peer-review report, separates real issues from missing info, and summarizes contradictions across papers.",
        },
      ]
    : [
        {
          title: "1. Lectura e indexado exacto",
          body: "Lee cada paper.pdf (con OCR si es escaneado), tablas CSV/Excel/RDA, suplementos y código, guardando página, sección y línea.",
        },
        {
          title: "2. Verificación sin alucinaciones",
          body: "Contrasta tablas y código en sandbox, evalúa cada afirmación y comprueba que toda cita aparezca literalmente en la fuente.",
        },
        {
          title: "3. Dossier de 7 secciones",
          body: "Genera un informe editorial trazable, separa errores reales de datos faltantes y resume contradicciones entre artículos.",
        },
      ];

  return (
    <div className="space-y-5">
      <section className="max-w-3xl">
        <div className="flex items-center gap-2 text-[11px] font-semibold tracking-[0.18em] text-primary uppercase">
          <span className="inline-block size-1.5 rounded-full bg-primary" aria-hidden="true" /> AI Robotix Hackathon
        </div>
        <h1 className="mt-2 text-2xl font-bold tracking-tight sm:text-3xl">{t("hero_title")}</h1>
        <p className="mt-2 text-sm text-muted-foreground">{t("hero_sub")}</p>
      </section>

      <section className="grid gap-3 md:grid-cols-3" aria-label={isEn ? "How it works" : "Cómo funciona"}>
        {howCards.map((item) => (
          <div key={item.title} className="rounded-xl border bg-card p-4">
            <h2 className="text-sm font-bold text-foreground">{item.title}</h2>
            <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">{item.body}</p>
          </div>
        ))}
      </section>

      <PhaseSteps t={t} hasScan={Boolean(scan)} busy={busy} canAudit={validCount > 0 && !busy} />

      {!hasApiKey && (
        <Alert variant="warning">
          <AlertTriangle />
          <AlertTitle className="text-xs">{t("demo_mode")}</AlertTitle>
          <AlertDescription className="text-xs">{t("no_key_notice")}</AlertDescription>
        </Alert>
      )}

      <Card className="gap-4 py-5">
        <CardHeader className="px-5">
          <CardTitle className="text-base">1 · {t("phase_upload")}</CardTitle>
          <CardDescription>{t("drop_sub")}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4 px-5">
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
            className={`rounded-xl border-2 border-dashed p-6 text-center transition-colors sm:p-8 ${
              dragOver ? "border-primary bg-accent/60" : "border-border bg-muted/20"
            } ${busy ? "opacity-60" : ""}`}
          >
            <UploadCloud className="mx-auto size-8 text-primary" aria-hidden="true" />
            <p className="mt-2 font-semibold">{busy ? t("upload_phase_uploading") : t("drop_hint")}</p>
            <p className="mt-1 text-xs text-muted-foreground">{t("drop_sub")}</p>
            <p className="mt-0.5 text-[11px] text-muted-foreground/80">{t("drop_keyboard_hint")}</p>
            <div className="mt-4 flex flex-wrap justify-center gap-2.5">
              <Button variant="outline" size="sm" disabled={busy} onClick={() => folderRef.current?.click()}>
                <FolderUp className="size-4" /> {t("pick_folder")}
              </Button>
              <Button variant="outline" size="sm" disabled={busy} onClick={() => zipRef.current?.click()}>
                <FileArchive className="size-4" /> {t("pick_zip")}
              </Button>
              <Button variant="secondary" size="sm" disabled={busy} onClick={() => scanSession("sample")}>
                <Sparkles className="size-4" /> {t("sample_btn")}
              </Button>
            </div>
            <div className="mt-3 flex flex-wrap items-center justify-center gap-4 text-xs text-muted-foreground">
              <label className="flex cursor-pointer items-center gap-2">
                <Switch checked={autoStart} onCheckedChange={setAutoStart} />
                <span>Auditar al instante tras subir</span>
              </label>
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
            <div className="rounded-lg border p-4">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-semibold">
                <span>{t("upload_progress_title", { done: prog.done, total: prog.total })}</span>
                <span>{pct}%</span>
              </div>
              <Progress value={pct} className="mt-2" aria-label={t("upload_progress_title", { done: prog.done, total: prog.total })} />
              <Collapsible defaultOpen>
                <CollapsibleTrigger asChild>
                  <Button variant="ghost" size="sm" className="mt-1 h-7 px-1 text-xs text-muted-foreground">
                    <ChevronDown className="size-3.5" /> {Object.keys(prog.items).length} archivos
                  </Button>
                </CollapsibleTrigger>
                <CollapsibleContent>
                  <ul className="mt-1 max-h-36 space-y-1 overflow-y-auto text-[11px]">
                    {Object.entries(prog.items).map(([path, item]) => (
                      <li key={path} className="flex items-center justify-between gap-3">
                        <span className="truncate font-mono" title={path}>{path}</span>
                        <span className={`shrink-0 font-semibold ${
                          item.status === "failed" ? "text-destructive" :
                          item.status === "done" ? "text-emerald-600 dark:text-emerald-400" :
                          "text-muted-foreground"
                        }`}>
                          {item.status === "failed" ? t("file_status_failed") :
                           item.status === "done" ? "✓" :
                           item.status === "uploading" ? `${item.pct ?? 0}%` :
                           t("file_status_pending")}
                        </span>
                      </li>
                    ))}
                  </ul>
                </CollapsibleContent>
              </Collapsible>
              {failedItems.length > 0 && lastBatch.current && (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={prog.active}
                  onClick={() => {
                    const batch = lastBatch.current;
                    if (batch) handleEntries(batch.items, batch.sessionId);
                  }}
                  className="mt-2"
                >
                  <RotateCcw className="size-4" /> {t("upload_retry")}
                </Button>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      {scan ? (
        <Card className="gap-4 py-5">
          <CardHeader className="px-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle className="text-base">2 · {t("preview_title", { papers: visiblePapers.length, size: formatBytes(scan.total_bytes) })}</CardTitle>
              <Badge variant="secondary" className="font-mono text-[11px]">{t("session_label", { id: scan.session })}</Badge>
            </div>
          </CardHeader>
          <CardContent className="space-y-4 px-5">
            {scan.collection_metadata.files.length > 0 && (
              <Alert variant="info" className="py-2">
                <AlertDescription className="text-xs">
                  {t("metadata_notice")} <strong>{scan.collection_metadata.files.join(", ")}</strong>
                  {scan.collection_metadata.dois.length > 0 && ` · ${t("metadata_dois")} ${scan.collection_metadata.dois.slice(0, 3).join(", ")}`}
                </AlertDescription>
              </Alert>
            )}

            <Accordion type="single" collapsible defaultValue="tree">
              <AccordionItem value="tree" className="rounded-lg border px-3.5">
                <AccordionTrigger className="py-2.5 text-xs hover:no-underline">
                  <span className="flex items-center gap-2">
                    {t("tree_title")}
                    {scan.has_wrapper && <Badge variant="outline" className="font-normal">{t("scan_wrapper")}</Badge>}
                  </span>
                </AccordionTrigger>
                <AccordionContent>
                  <div className="space-y-1 font-mono text-[11px] text-muted-foreground">
                    <div>📁 {scan.session}</div>
                    {scan.collection_metadata.files.length > 0 && (
                      <div className="pl-4">├─ 📄 {scan.collection_metadata.files.join(", ")} <span>({t("tree_metadata")})</span></div>
                    )}
                    {(scan.papers || []).map((p) => (
                      <div key={p.id} className="pl-4">
                        ├─ 📁 {p.id}
                        <span> · {p.files.length} archivos · {formatBytes(p.total_bytes)}</span>
                        {excluded.has(p.id) && <span className="text-destructive"> · {t("remove")}</span>}
                      </div>
                    ))}
                  </div>
                </AccordionContent>
              </AccordionItem>
            </Accordion>

            {visiblePapers.length === 0 ? (
              <div className="rounded-lg border border-dashed bg-muted/30 p-4 text-xs">
                <strong>{t("no_papers_title")}</strong>
                <p className="mt-1 text-muted-foreground">{t("no_papers_body")}</p>
                <pre className="mt-2 overflow-x-auto rounded bg-background/60 p-2 text-[11px] text-muted-foreground">{t("structure_example")}</pre>
              </div>
            ) : (
              <div className="space-y-3">
                {visiblePapers.map((p) => <PaperCard key={p.id} p={p} t={t} onRemove={() => setExcluded((prev) => new Set([...prev, p.id]))} />)}
              </div>
            )}

            {excluded.size > 0 && (
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <span>{t("excluded_hint", { count: excluded.size })}</span>
                <Button variant="link" size="sm" className="h-auto p-0" onClick={() => setExcluded(new Set())}>{t("restore")}</Button>
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3 border-t pt-4">
              <div className="flex flex-wrap items-center gap-5 text-xs">
                <label className="flex cursor-pointer items-center gap-2">
                  <Switch checked={dryRun} onCheckedChange={(v) => { setDryRunTouched(true); setDryRun(v); }} />
                  <span>{t("demo_mode")}</span>
                </label>
                <label className="flex cursor-pointer items-center gap-2">
                  <Switch checked={useCache} onCheckedChange={setUseCache} />
                  <span>{t("use_cache")}</span>
                </label>
              </div>
              <Button
                disabled={validCount === 0 || busy}
                title={busy ? t("upload_wait") : undefined}
                onClick={() => onStartRun(scan.session, Array.from(excluded), dryRun, useCache)}
              >
                {busy ? <Loader2 className="size-4 animate-spin" /> : <Play className="size-4" />}
                {validCount === 0
                  ? t("audit_none")
                  : validCount === 1
                    ? t("audit_count", { count: validCount })
                    : t("audit_count_plural", { count: validCount })}
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : (
        <Card className="border-dashed bg-muted/20 py-6">
          <CardContent className="px-6 text-center text-sm text-muted-foreground">
            <p className="font-medium text-foreground">{t("expected_structure")}</p>
            <p className="mx-auto mt-1 max-w-lg text-xs">{t("drop_sub")}</p>
            <pre className="mx-auto mt-3 w-fit max-w-full overflow-x-auto rounded-lg bg-background/70 p-3 text-left text-[11px]">{t("structure_example")}</pre>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
