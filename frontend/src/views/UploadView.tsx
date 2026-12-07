import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  BadgeCheck,
  BookOpen,
  Check,
  ChevronDown,
  Code2,
  FileArchive,
  FileSearch,
  FileText,
  FolderUp,
  Loader2,
  Paperclip,
  Play,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Table2,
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
    <ol className="flex flex-wrap items-center gap-3 rounded-xl border border-border/60 bg-card/50 px-4 py-3 text-xs shadow-sm" aria-label={t("upload_phase_uploading")}>
      {steps.map((step, i) => (
        <li key={step.label} className="flex items-center gap-2">
          <span
            className={`flex size-7 items-center justify-center rounded-full border text-[11px] font-semibold transition-colors ${
              step.done
                ? "border-transparent bg-gradient-to-br from-blue-500 to-cyan-400 text-white shadow-md shadow-blue-500/20"
                : step.active
                  ? "border-primary/50 bg-primary/10 text-primary"
                  : "border-border/70 text-muted-foreground"
            }`}
          >
            {step.done ? <Check className="size-3.5" aria-hidden="true" /> : i + 1}
          </span>
          <span className={step.active || step.done ? "font-medium text-foreground" : "text-muted-foreground"}>{step.label}</span>
          {i < steps.length - 1 && <span className="mx-1 h-px w-8 bg-gradient-to-r from-border to-transparent" aria-hidden="true" />}
        </li>
      ))}
    </ol>
  );
}

function PaperCard({ p, t, onRemove }: { p: ScannedPaper; t: TFunc; onRemove: () => void }) {
  const warningText = p.warning_codes?.length ? p.warning_codes.map((w) => t(w.code, w.params)).join(" ") : p.warnings.join(" ");
  const counts = [
    { icon: FileText, value: p.counts.paper, label: t("type_paper") },
    { icon: Paperclip, value: p.counts.supplement, label: t("type_supplement") },
    { icon: Table2, value: p.counts.data, label: t("type_data") },
    { icon: Code2, value: p.counts.code, label: t("type_code") },
    { icon: BookOpen, value: p.counts.documentation, label: t("type_docs") },
  ];
  return (
    <div className="rounded-xl border border-border/70 bg-card/50 p-4 transition-colors hover:border-primary/25">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-3">
          <span className="hidden size-9 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-muted/45 text-muted-foreground sm:flex">
            <FileText className="size-4" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <strong className="truncate text-sm">{p.id}</strong>
              <Badge variant={p.valid ? "default" : "destructive"} className="rounded-full text-[10px]">
                {p.valid ? t("badge_ready") : t("badge_not_reviewable")}
              </Badge>
            </div>
            <div className="truncate text-xs text-muted-foreground">{p.short_title}</div>
          </div>
        </div>
        <Button variant="ghost" size="sm" onClick={onRemove} className="gap-1.5 text-muted-foreground">
          <X className="size-3.5" /> {t("remove")}
        </Button>
      </div>
      <div className="mt-3 flex flex-wrap gap-1.5 text-xs">
        {counts.map(({ icon: Icon, value, label }) => (
          <Badge key={label} variant="secondary" className="gap-1.5 font-normal">
            <Icon className="size-3" aria-hidden="true" /> {value} {label}
          </Badge>
        ))}
        <Badge variant="outline" className="font-normal">{formatBytes(p.total_bytes)}</Badge>
      </div>
      {warningText && (
        <Alert variant="warning" className="mt-3 py-2">
          <AlertTriangle />
          <AlertDescription className="text-xs">{warningText}</AlertDescription>
        </Alert>
      )}
      {p.files.length > 0 && (
        <Collapsible>
          <CollapsibleTrigger asChild>
            <Button variant="ghost" size="sm" className="mt-1.5 h-7 gap-1.5 px-1 text-xs text-muted-foreground">
              <ChevronDown className="size-3.5" /> {t("files_count", { count: p.files.length })}
            </Button>
          </CollapsibleTrigger>
          <CollapsibleContent>
            <ul className="mt-1 max-h-36 space-y-0.5 overflow-y-auto rounded-lg border border-border/60 bg-muted/40 p-2 font-mono text-[11px]">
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
  const howCards = [
    {
      title: isEn ? "1. Provenance indexing" : "1. Lectura e indexado exacto",
      body: isEn
        ? "Reads paper.pdf (with OCR fallback), CSV/Excel/RDA tables, supplements, and code, preserving exact page, section, and line."
        : "Lee cada paper.pdf (con OCR si es escaneado), tablas CSV/Excel/RDA, suplementos y código, guardando página, sección y línea.",
      icon: FileSearch,
      tone: "border-blue-500/25 bg-blue-500/10 text-blue-600 dark:text-blue-300",
    },
    {
      title: isEn ? "2. Grounded verification" : "2. Verificación sin alucinaciones",
      body: isEn
        ? "Cross-checks data tables and sandboxed code, scores each main claim, and verifies every citation literally against the source."
        : "Contrasta tablas y código en sandbox, evalúa cada afirmación y comprueba que toda cita aparezca literalmente en la fuente.",
      icon: BadgeCheck,
      tone: "border-emerald-500/25 bg-emerald-500/10 text-emerald-600 dark:text-emerald-300",
    },
    {
      title: isEn ? "3. 7-section dossier" : "3. Dossier de 7 secciones",
      body: isEn
        ? "Produces a structured peer-review report, separates real issues from missing info, and summarizes contradictions across papers."
        : "Genera un informe editorial trazable, separa errores reales de datos faltantes y resume contradicciones entre artículos.",
      icon: ShieldCheck,
      tone: "border-violet-500/25 bg-violet-500/10 text-violet-600 dark:text-violet-300",
    },
  ];

  const heroSteps = [
    { title: t("hero_side_1_title"), body: t("hero_side_1_body") },
    { title: t("hero_side_2_title"), body: t("hero_side_2_body") },
    { title: t("hero_side_3_title"), body: t("hero_side_3_body") },
  ];

  return (
    <div className="space-y-5">
      <section className="hero-panel p-5 sm:p-7">
        <div className="relative z-10 grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px] lg:items-center">
          <div className="min-w-0">
            <div className="inline-flex items-center gap-2 rounded-full border border-primary/25 bg-primary/10 px-2.5 py-1 text-[10px] font-semibold tracking-[0.16em] text-primary uppercase">
              <Sparkles className="size-3" aria-hidden="true" />
              AI Robotix Hackathon
            </div>
            <h1 className="mt-3 text-3xl font-bold tracking-tight sm:text-4xl">
              <span className="text-gradient">{t("hero_title")}</span>
            </h1>
            <p className="mt-3 max-w-2xl text-sm leading-relaxed text-muted-foreground sm:text-base">{t("hero_sub")}</p>
            <div className="mt-4 flex flex-wrap gap-2 text-[11px] text-muted-foreground">
              {[
                { icon: ShieldCheck, label: t("trust_local") },
                { icon: BadgeCheck, label: t("trust_grounded") },
                { icon: FileSearch, label: t("trust_human") },
              ].map(({ icon: Icon, label }) => (
                <span key={label} className="inline-flex items-center gap-1.5 rounded-full border border-border/60 bg-background/40 px-2.5 py-1 backdrop-blur">
                  <Icon className="size-3.5 text-primary" aria-hidden="true" /> {label}
                </span>
              ))}
            </div>
          </div>

          <div className="relative rounded-2xl border border-border/60 bg-background/45 p-4 shadow-lg shadow-black/5 backdrop-blur-md">
            <div className="flex items-center justify-between gap-2">
              <div className="text-[10px] font-semibold tracking-[0.14em] text-muted-foreground uppercase">{t("pipeline_title")}</div>
              <Badge variant="outline" className="rounded-full font-mono text-[9px]">PDF → JSON</Badge>
            </div>
            <p className="mt-1 text-xs text-muted-foreground">{t("pipeline_sub")}</p>
            <ol className="mt-3 space-y-3">
              {heroSteps.map((step, idx) => (
                <li key={step.title} className="flex gap-2.5">
                  <span className="mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-md border border-primary/25 bg-primary/10 font-mono text-[10px] font-bold text-primary">
                    {idx + 1}
                  </span>
                  <div>
                    <div className="text-xs font-semibold">{step.title}</div>
                    <div className="text-[11px] text-muted-foreground">{step.body}</div>
                  </div>
                </li>
              ))}
            </ol>
          </div>
        </div>
        <div className="pointer-events-none absolute -top-28 -right-16 size-64 rounded-full bg-primary/20 blur-3xl animate-float-slow" aria-hidden="true" />
        <div className="pointer-events-none absolute -bottom-28 left-1/3 size-56 rounded-full bg-cyan-400/10 blur-3xl" aria-hidden="true" />
      </section>

      <section className="grid gap-3 md:grid-cols-3" aria-label={isEn ? "How it works" : "Cómo funciona"}>
        {howCards.map(({ title, body, icon: Icon, tone }) => (
          <div key={title} className="card-hover group rounded-2xl border border-border/70 bg-card/60 p-4">
            <span className={`flex size-9 items-center justify-center rounded-xl border ${tone}`}>
              <Icon className="size-4" aria-hidden="true" />
            </span>
            <h2 className="mt-3 text-sm font-bold text-foreground">{title}</h2>
            <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">{body}</p>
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
          <CardTitle className="flex items-center gap-2 text-base">
            <span className="section-index">1</span>
            {t("phase_upload")}
          </CardTitle>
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
            className={`relative overflow-hidden rounded-2xl border-2 border-dashed p-6 text-center transition-all sm:p-9 ${
              dragOver
                ? "border-primary bg-primary/10 shadow-[0_0_0_6px_rgba(59,130,246,0.08)]"
                : "border-primary/25 bg-gradient-to-b from-primary/[0.045] via-transparent to-transparent"
            } ${busy ? "opacity-60" : ""}`}
          >
            <div className="pointer-events-none absolute -top-20 left-1/2 size-56 -translate-x-1/2 rounded-full bg-primary/10 blur-3xl" aria-hidden="true" />
            <span className="relative mx-auto flex size-16 items-center justify-center rounded-2xl bg-gradient-to-br from-blue-500 via-blue-400 to-cyan-400 text-white shadow-xl shadow-blue-500/25">
              <UploadCloud className="size-7" aria-hidden="true" />
            </span>
            <p className="relative mt-4 text-base font-semibold">{busy ? t("upload_phase_uploading") : t("drop_hint")}</p>
            <p className="relative mt-1 text-xs text-muted-foreground">{t("drop_sub")}</p>
            <p className="relative mt-0.5 text-[11px] text-muted-foreground/80">{t("drop_keyboard_hint")}</p>
            <div className="relative mt-5 flex flex-wrap justify-center gap-2.5">
              <Button variant="outline" size="sm" disabled={busy} onClick={() => folderRef.current?.click()} className="gap-1.5 rounded-xl bg-background/60 backdrop-blur">
                <FolderUp className="size-4" /> {t("pick_folder")}
              </Button>
              <Button variant="outline" size="sm" disabled={busy} onClick={() => zipRef.current?.click()} className="gap-1.5 rounded-xl bg-background/60 backdrop-blur">
                <FileArchive className="size-4" /> {t("pick_zip")}
              </Button>
              <Button variant="secondary" size="sm" disabled={busy} onClick={() => scanSession("sample")} className="gap-1.5 rounded-xl">
                <Sparkles className="size-4" /> {t("sample_btn")}
              </Button>
            </div>
            <div className="relative mt-4 flex flex-wrap items-center justify-center gap-4 text-xs text-muted-foreground">
              <label className="flex cursor-pointer items-center gap-2">
                <Switch checked={autoStart} onCheckedChange={setAutoStart} />
                <span>{t("auto_start")}</span>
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
            <div className="rounded-xl border border-border/70 bg-card/50 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-semibold">
                <span>{t("upload_progress_title", { done: prog.done, total: prog.total })}</span>
                <span className="font-mono text-primary">{pct}%</span>
              </div>
              <Progress value={pct} className="mt-2 h-2 [&>[data-slot=progress-indicator]]:bg-gradient-to-r [&>[data-slot=progress-indicator]]:from-blue-500 [&>[data-slot=progress-indicator]]:to-cyan-400" aria-label={t("upload_progress_title", { done: prog.done, total: prog.total })} />
              <Collapsible defaultOpen>
                <CollapsibleTrigger asChild>
                  <Button variant="ghost" size="sm" className="mt-1 h-7 gap-1.5 px-1 text-xs text-muted-foreground">
                    <ChevronDown className="size-3.5" /> {t("files_count", { count: Object.keys(prog.items).length })}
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
                  className="mt-2 gap-1.5"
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
              <CardTitle className="flex items-center gap-2 text-base">
                <span className="section-index">2</span>
                {t("preview_title", { papers: visiblePapers.length, size: formatBytes(scan.total_bytes) })}
              </CardTitle>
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
              <AccordionItem value="tree" className="rounded-xl border border-border/70 px-3.5">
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
                        <span> · {t("files_count", { count: p.files.length })} · {formatBytes(p.total_bytes)}</span>
                        {excluded.has(p.id) && <span className="text-destructive"> · {t("remove")}</span>}
                      </div>
                    ))}
                  </div>
                </AccordionContent>
              </AccordionItem>
            </Accordion>

            {visiblePapers.length === 0 ? (
              <div className="rounded-xl border border-dashed border-border/70 bg-muted/20 p-4 text-xs">
                <strong>{t("no_papers_title")}</strong>
                <p className="mt-1 text-muted-foreground">{t("no_papers_body")}</p>
                <pre className="mt-2 overflow-x-auto rounded-lg bg-background/60 p-2 text-[11px] text-muted-foreground">{t("structure_example")}</pre>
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

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border/60 pt-4">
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
                className="gap-2 rounded-xl bg-gradient-to-r from-blue-600 to-cyan-500 text-white shadow-lg shadow-blue-600/20 dark:from-blue-500 dark:to-cyan-400 dark:text-slate-950"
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
        <Card className="overflow-hidden border-border/60 bg-muted/15 py-0">
          <div className="flex items-center gap-1.5 border-b border-border/60 bg-muted/40 px-4 py-2">
            <span className="size-2 rounded-full bg-rose-400/70" aria-hidden="true" />
            <span className="size-2 rounded-full bg-amber-400/70" aria-hidden="true" />
            <span className="size-2 rounded-full bg-emerald-400/70" aria-hidden="true" />
            <span className="ml-2 font-mono text-[10px] text-muted-foreground">expected-structure.txt</span>
          </div>
          <CardContent className="px-5 py-5 text-center">
            <p className="font-medium text-foreground">{t("expected_structure")}</p>
            <p className="mx-auto mt-1 max-w-lg text-xs text-muted-foreground">{t("drop_sub")}</p>
            <pre className="mx-auto mt-3 w-fit max-w-full overflow-x-auto rounded-xl border border-border/60 bg-[#0b1220] p-4 text-left font-mono text-[11px] text-slate-300 shadow-inner">{t("structure_example")}</pre>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
