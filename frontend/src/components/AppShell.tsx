import { useEffect, useState, type ReactNode } from "react";
import {
  Activity,
  BadgeCheck,
  ChevronRight,
  FileCheck2,
  FolderPlus,
  Gauge,
  Home,
  Languages,
  Layers,
  LayoutDashboard,
  Menu,
  Moon,
  ShieldCheck,
  Sun,
  Trash2,
  UploadCloud,
} from "lucide-react";
import type { Lang, TFunc } from "@/i18n";
import type { HistoryRun } from "@/types";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

interface Props {
  t: TFunc;
  lang: Lang;
  theme: "light" | "dark";
  activeRoute: string;
  activePaperId?: string | null;
  historyRuns: HistoryRun[];
  activeRunId: string;
  providerBadge?: string;
  onSelectRun: (runId: string) => void;
  onDeleteRun: (runId: string) => void;
  onNewAudit: () => void;
  onToggleLang: () => void;
  onToggleTheme: () => void;
  children: ReactNode;
}

export function AppShell({
  t,
  lang,
  theme,
  activeRoute,
  activePaperId,
  historyRuns,
  activeRunId,
  providerBadge,
  onSelectRun,
  onDeleteRun,
  onNewAudit,
  onToggleLang,
  onToggleTheme,
  children,
}: Props) {
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      document.querySelectorAll<HTMLElement>('[data-active-run="true"]').forEach((el) => {
        el.scrollIntoView({ block: "nearest" });
      });
    });
    return () => cancelAnimationFrame(frame);
  }, [activeRunId, historyRuns.length]);

  const effectiveRunId = activeRunId !== "current" ? activeRunId : (historyRuns[0]?.run_id || "current");
  const withRun = (path: string) =>
    effectiveRunId && effectiveRunId !== "current" ? `${path}?run=${encodeURIComponent(effectiveRunId)}` : path;

  const activeRun = historyRuns.find((run) => run.run_id === effectiveRunId) || historyRuns[0];
  const runTitle = (run: HistoryRun) =>
    lang === "en" ? (run.title || run.source).replace(/^Colección\b/, "Collection") : (run.title || run.source);

  const subTabs = [
    { href: "#/collection", key: "collection", label: t("nav_collection"), icon: LayoutDashboard },
    { href: "#/summary", key: "summary", label: t("nav_summary"), icon: Layers },
    { href: "#/metrics", key: "metrics", label: t("nav_metrics"), icon: Gauge },
    { href: "#/run", key: "run", label: t("nav_run"), icon: Activity },
  ];

  const sectionLabel = activePaperId
    ? activePaperId
    : activeRoute === "eval"
      ? t("nav_eval")
      : activeRoute === "collection"
        ? t("nav_collection")
        : t(`nav_${activeRoute}`) || t("nav_upload");

  const sidebarBody = (onClose?: () => void) => (
    <div className="space-y-5">
      <a
        href="#/upload"
        onClick={() => { onNewAudit(); onClose?.(); }}
        className={cn(
          "group flex items-center gap-3 rounded-xl border px-3 py-2.5 text-sm font-medium transition-all",
          activeRoute === "upload"
            ? "border-primary/30 bg-primary/10 text-foreground shadow-[inset_0_1px_0_rgba(255,255,255,.06)]"
            : "border-transparent text-sidebar-foreground hover:border-border/60 hover:bg-muted/60",
        )}
      >
        <span className={cn(
          "flex size-8 items-center justify-center rounded-lg border transition-colors",
          activeRoute === "upload"
            ? "border-primary/25 bg-primary/15 text-primary"
            : "border-border/60 bg-muted/50 text-muted-foreground group-hover:text-foreground",
        )}>
          <Home className="size-4" aria-hidden="true" />
        </span>
        <span className="flex-1">{lang === "es" ? "Inicio" : "Home"}</span>
        {activeRoute === "upload" && <ChevronRight className="size-3.5 text-primary" aria-hidden="true" />}
      </a>

      <a
        href="#/eval"
        onClick={onClose}
        className={cn(
          "group flex items-center gap-3 rounded-xl border px-3 py-2 text-xs font-medium transition-all",
          activeRoute === "eval"
            ? "border-primary/30 bg-primary/10 text-foreground"
            : "border-transparent text-sidebar-foreground hover:border-border/60 hover:bg-muted/60",
        )}
      >
        <span className={cn(
          "flex size-7 items-center justify-center rounded-lg border transition-colors",
          activeRoute === "eval"
            ? "border-primary/25 bg-primary/15 text-primary"
            : "border-border/60 bg-muted/50 text-muted-foreground group-hover:text-foreground",
        )}>
          <BadgeCheck className="size-3.5" aria-hidden="true" />
        </span>
        <span className="flex-1">{t("nav_eval")}</span>
        {activeRoute === "eval" && <ChevronRight className="size-3.5 text-primary" aria-hidden="true" />}
      </a>

      <div>
        <div className="flex items-center justify-between px-1 pb-2">
          <div className="text-[10px] font-semibold tracking-[0.18em] text-muted-foreground uppercase">
            {lang === "es" ? "Historial de auditorías" : "Audit history"}
          </div>
          {historyRuns.length > 0 && (
            <span className="rounded-full border border-border/70 bg-muted/60 px-1.5 py-0.5 font-mono text-[9px] text-muted-foreground">
              {historyRuns.length}
            </span>
          )}
        </div>
        {historyRuns.length === 0 ? (
          <div className="rounded-xl border border-dashed border-border/70 bg-muted/20 px-3 py-4 text-xs text-muted-foreground">
            {lang === "es" ? "Aún no hay auditorías guardadas." : "No saved audits yet."}
          </div>
        ) : (
          <div className="space-y-1.5">
            {historyRuns.map((run, idx) => {
              const isActive = activeRunId === run.run_id || (activeRunId === "current" && idx === 0);
              const done = run.papers_completed ?? Math.max(run.papers_count - (run.papers_failed || 0), 0);
              const pct = run.progress_pct ?? (run.papers_count ? Math.round((done / run.papers_count) * 100) : 0);
              const isRunning = run.status === "running";
              const isFailed = run.status === "failed" || Boolean(run.papers_failed);
              return (
                <div
                  key={run.run_id}
                  role="button"
                  tabIndex={0}
                  data-active-run={isActive ? "true" : undefined}
                  onClick={() => { onSelectRun(run.run_id); onClose?.(); }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onSelectRun(run.run_id);
                      onClose?.();
                    }
                  }}
                  className={cn(
                    "group relative flex cursor-pointer items-start justify-between gap-2 overflow-hidden rounded-xl border px-3 py-2.5 text-left transition-all",
                    isActive
                      ? "border-primary/35 bg-primary/[0.08] text-foreground shadow-[inset_0_1px_0_rgba(255,255,255,.05)]"
                      : "border-transparent hover:border-border/60 hover:bg-muted/55",
                  )}
                >
                  {isActive && (
                    <span className="absolute inset-y-2 left-0 w-0.5 rounded-full bg-gradient-to-b from-primary via-cyan-400 to-transparent" aria-hidden="true" />
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className={cn(
                        "size-1.5 shrink-0 rounded-full",
                        isRunning ? "animate-pulse bg-sky-500" : isFailed ? "bg-amber-500" : "bg-emerald-500",
                      )} aria-hidden="true" />
                      <div className="line-clamp-2 text-xs font-semibold leading-snug">
                        {lang === "en" ? (run.title || run.source).replace(/^Colección\b/, "Collection") : (run.title || run.source)}
                      </div>
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10px] text-muted-foreground">
                      <span className={isRunning ? "font-medium text-sky-700 dark:text-sky-300" : isFailed ? "font-medium text-amber-700 dark:text-amber-300" : undefined}>
                        {isRunning
                          ? `${done}/${run.papers_count} · ${lang === "es" ? "En curso" : "Running"}`
                          : isFailed
                            ? `${done}/${run.papers_count} · ${lang === "es" ? "Interrumpida" : "Interrupted"}`
                            : `${run.papers_count} ${run.papers_count === 1 ? "paper" : "papers"}`}
                      </span>
                      <span className="opacity-50">·</span>
                      <span className="font-mono">${Number(run.cost_usd || 0).toFixed(4)}</span>
                      {run.elapsed_seconds != null && (
                        <>
                          <span className="opacity-50">·</span>
                          <span className="font-mono">{Math.round(Number(run.elapsed_seconds))}s</span>
                        </>
                      )}
                      {run.created_at && (
                        <>
                          <span className="opacity-50">·</span>
                          <span className="font-mono">{new Date(run.created_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
                        </>
                      )}
                    </div>
                    <div className="mt-1 truncate font-mono text-[9px] text-muted-foreground/70" title={run.run_id}>
                      ID {run.run_id}
                    </div>
                    <div className="mt-2 h-1 overflow-hidden rounded-full bg-muted">
                      <div
                        className={cn(
                          "h-full rounded-full bg-gradient-to-r",
                          isRunning ? "from-sky-500 to-cyan-400" : isFailed ? "from-amber-500 to-orange-400" : "from-primary to-cyan-400",
                        )}
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                  </div>
                  <button
                    type="button"
                    aria-label={lang === "es" ? "Eliminar" : "Delete"}
                    onClick={(e) => { e.stopPropagation(); onDeleteRun(run.run_id); }}
                    className="rounded-md p-1 text-muted-foreground opacity-0 transition-all hover:bg-destructive/10 hover:text-destructive group-hover:opacity-100 focus-visible:opacity-100"
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );

  const brand = (
    <a href="#/upload" className="group flex min-w-0 items-center gap-3">
      <span className="relative flex size-10 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-blue-500 via-cyan-400 to-violet-500 text-white shadow-lg shadow-blue-500/25 transition-transform group-hover:scale-[1.03]">
        <FileCheck2 className="size-5" aria-hidden="true" />
        <span className="absolute -right-0.5 -bottom-0.5 flex size-3 items-center justify-center rounded-full border-2 border-sidebar bg-emerald-500" aria-hidden="true" />
      </span>
      <span className="min-w-0">
        <span className="flex items-center gap-1.5">
          <span className="block text-sm leading-tight font-bold tracking-tight">PaperAudit</span>
          <span className="rounded border border-primary/25 bg-primary/10 px-1 py-px text-[8px] font-bold tracking-widest text-primary uppercase">Beta</span>
        </span>
        <span className="block truncate text-[11px] leading-tight text-muted-foreground">{t("brand_tagline")}</span>
      </span>
    </a>
  );

  return (
    <div className="relative isolate min-h-dvh">
      <a href="#main-content" className="skip-link">{t("skip_to_content")}</a>
      <div className="app-grid pointer-events-none fixed inset-0 -z-10" aria-hidden="true" />

      {/* Desktop sidebar */}
      <aside className="fixed inset-y-0 left-0 z-40 hidden w-72 flex-col overflow-hidden border-r border-sidebar-border bg-sidebar/80 text-sidebar-foreground backdrop-blur-2xl lg:flex">
        <div className="flex h-16 shrink-0 items-center border-b border-sidebar-border/80 px-4">{brand}</div>

        <div className="shrink-0 px-3 pt-4 pb-2">
          <Button
            asChild
            className="group w-full justify-start gap-2 rounded-xl bg-gradient-to-r from-blue-600 via-blue-500 to-cyan-500 text-white shadow-lg shadow-blue-600/20 transition-all hover:shadow-blue-500/30 dark:from-blue-500 dark:via-blue-400 dark:to-cyan-400 dark:text-slate-950"
          >
            <a href="#/upload" onClick={onNewAudit}>
              <FolderPlus className="size-4" aria-hidden="true" />
              {lang === "es" ? "Nueva auditoría" : "New audit"}
              <Sparkline />
            </a>
          </Button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-3 py-2">{sidebarBody()}</div>

        <div className="shrink-0 space-y-3 border-t border-sidebar-border/80 p-4">
          <div className="relative overflow-hidden rounded-xl border border-primary/20 bg-gradient-to-br from-primary/[0.09] via-transparent to-cyan-500/[0.06] p-3">
            <div className="flex items-center gap-2 text-[10px] font-semibold tracking-[0.14em] text-primary uppercase">
              <span className="size-1.5 rounded-full bg-emerald-500 animate-pulse-soft" aria-hidden="true" />
              {lang === "es" ? "Motor listo" : "Engine ready"}
            </div>
            <div className="mt-1.5 truncate font-mono text-[10px] text-muted-foreground" title={providerBadge || "offline"}>
              {providerBadge || "offline"}
            </div>
            <div className="mt-2 flex items-center gap-1.5 text-[10px] text-muted-foreground">
              <BadgeCheck className="size-3 text-emerald-500" aria-hidden="true" />
              {lang === "es" ? "Citas verificadas literalmente" : "Literal citation verification"}
            </div>
          </div>
          <div className="flex items-start gap-2 px-1 text-[10px] leading-relaxed text-muted-foreground">
            <ShieldCheck className="mt-0.5 size-3.5 shrink-0 text-primary" aria-hidden="true" />
            <span>{t("footer_disclaimer")}</span>
          </div>
          <div className="flex items-center justify-between text-[9px] font-medium tracking-wider text-muted-foreground uppercase">
            <span>AI Robotix Hackathon</span>
            <span className="font-mono text-[9px] normal-case">v1.0</span>
          </div>
        </div>
      </aside>

      <div className="lg:pl-72">
        <header className="sticky top-0 z-30 flex h-16 items-center gap-2 border-b border-border/60 bg-background/72 px-3 backdrop-blur-xl sm:px-6">
          <Sheet open={menuOpen} onOpenChange={setMenuOpen}>
            <SheetTrigger asChild>
              <Button variant="ghost" size="icon" className="lg:hidden" aria-label={t("menu_open")}>
                <Menu className="size-4" />
              </Button>
            </SheetTrigger>
            <SheetContent side="left" closeLabel={t("close")} className="w-72 p-0">
              <SheetHeader className="border-b px-4 py-4">
                <SheetTitle className="sr-only">PaperAudit</SheetTitle>
                {brand}
              </SheetHeader>
              <ScrollArea className="flex-1 px-3 py-4">{sidebarBody(() => setMenuOpen(false))}</ScrollArea>
              <div className="border-t p-4 text-[11px] text-muted-foreground">{t("footer_disclaimer")}</div>
            </SheetContent>
          </Sheet>

          <div className="flex min-w-0 flex-col justify-center">
            <div className="flex min-w-0 items-center gap-1.5 text-sm">
              <a href="#/upload" className="hidden items-center gap-1 text-muted-foreground transition-colors hover:text-foreground sm:flex">
                <Home className="size-3.5" aria-hidden="true" />
                {lang === "es" ? "Inicio" : "Home"}
              </a>
              <ChevronRight className="hidden size-3.5 text-muted-foreground/60 sm:inline" aria-hidden="true" />
              <span className="truncate font-semibold">{sectionLabel}</span>
            </div>
            {activeRoute !== "upload" && (
              <div className="hidden min-w-0 items-center gap-1.5 text-[10px] text-muted-foreground xl:flex">
                <span className="font-semibold tracking-[0.12em] uppercase">{lang === "es" ? "Auditoría" : "Audit"}</span>
                <span className="max-w-[300px] truncate font-medium text-foreground/80" title={activeRunId}>
                  {activeRun ? runTitle(activeRun) : lang === "es" ? "Actual" : "Current"}
                </span>
              </div>
            )}
          </div>

          <div className="ml-auto flex items-center gap-1.5">
            {activeRoute !== "upload" && activeRoute !== "eval" && (
              <div className="flex items-center gap-0.5 overflow-x-auto rounded-xl border border-border/70 bg-muted/40 p-1 shadow-inner">
                {subTabs.map(({ href, key, label, icon: Icon }) => {
                  const active = activeRoute === key;
                  return (
                    <a
                      key={key}
                      href={withRun(href)}
                      aria-current={active ? "page" : undefined}
                      title={activeRun ? `${label} · ${runTitle(activeRun)}` : label}
                      className={cn(
                        "inline-flex shrink-0 items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-medium transition-all sm:px-2.5",
                        active
                          ? "bg-background text-foreground shadow-sm ring-1 ring-border/60"
                          : "text-muted-foreground hover:bg-background/60 hover:text-foreground",
                      )}
                    >
                      <Icon className={cn("size-3.5", active && "text-primary")} aria-hidden="true" />
                      <span className="hidden sm:inline">{label}</span>
                    </a>
                  );
                })}
              </div>
            )}
            <Separator orientation="vertical" className="mx-1 hidden h-5 md:block" />
            <Tooltip>
              <TooltipTrigger asChild>
                <Button variant="ghost" size="sm" onClick={onToggleLang} aria-label={t("toggle_lang")} className="gap-1.5 font-mono text-xs">
                  <Languages className="size-4" aria-hidden="true" />
                  {lang === "es" ? "ES" : "EN"}
                </Button>
              </TooltipTrigger>
              <TooltipContent>{t("toggle_lang")}</TooltipContent>
            </Tooltip>
            <Tooltip>
              <TooltipTrigger asChild>
                <Button variant="ghost" size="icon" onClick={onToggleTheme} aria-label={t("toggle_theme")} className="rounded-lg">
                  {theme === "dark" ? <Sun className="size-4" aria-hidden="true" /> : <Moon className="size-4" aria-hidden="true" />}
                </Button>
              </TooltipTrigger>
              <TooltipContent>{t("toggle_theme")}</TooltipContent>
            </Tooltip>
            <Button asChild size="sm" className="ml-1 hidden gap-1.5 rounded-lg sm:inline-flex">
              <a href="#/upload">
                <UploadCloud className="size-3.5" aria-hidden="true" />
                {lang === "es" ? "Subir" : "Upload"}
              </a>
            </Button>
          </div>
        </header>

        <main id="main-content" tabIndex={-1} className="mx-auto w-full max-w-6xl px-4 py-6 sm:px-6 sm:py-8">
          {children}
          <footer className="mt-10 flex flex-wrap items-center justify-between gap-3 border-t border-border/60 pt-4 pb-2 text-xs text-muted-foreground">
            <span className="flex items-center gap-1.5">
              <ShieldCheck className="size-3.5 text-primary" aria-hidden="true" />
              {t("footer_disclaimer")}
            </span>
            <span className="hidden items-center gap-2 sm:flex">
              <span className="rounded-full border border-border/70 bg-muted/50 px-2 py-0.5 font-mono text-[10px]">j/k</span>
              {t("footer_shortcuts")}
            </span>
          </footer>
        </main>
      </div>
    </div>
  );
}

/** Tiny decorative sparkline for the primary sidebar action. */
function Sparkline() {
  return (
    <svg viewBox="0 0 40 14" className="ml-auto h-3 w-9 opacity-70" aria-hidden="true">
      <path d="M1 11 L8 8 L14 9 L21 4 L28 6 L34 2 L39 3" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
