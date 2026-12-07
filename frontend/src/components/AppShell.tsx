import { useState, type ReactNode } from "react";
import {
  Activity,
  ChevronRight,
  FileCheck2,
  Gauge,
  Home,
  Languages,
  LayoutDashboard,
  Menu,
  Moon,
  Plus,
  ShieldCheck,
  Sun,
  Trash2,
  UploadCloud,
  Layers,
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

  const subTabs = [
    { href: "#/collection", key: "collection", label: t("nav_collection"), icon: LayoutDashboard },
    { href: "#/summary", key: "summary", label: t("nav_summary"), icon: Layers },
    { href: "#/metrics", key: "metrics", label: t("nav_metrics"), icon: Gauge },
    { href: "#/run", key: "run", label: t("nav_run"), icon: Activity },
  ];

  const sectionLabel = activePaperId
    ? activePaperId
    : activeRoute === "collection"
      ? t("nav_collection")
      : t(`nav_${activeRoute}`) || t("nav_upload");

  const sidebarBody = (onClose?: () => void) => (
    <div className="space-y-4">
      <a
        href="#/upload"
        onClick={() => { onNewAudit(); onClose?.(); }}
        className={cn(
          "flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs font-medium transition-colors",
          activeRoute === "upload"
            ? "bg-sidebar-accent text-sidebar-accent-foreground font-semibold"
            : "text-sidebar-foreground hover:bg-muted",
        )}
      >
        <Home className={cn("size-4 shrink-0", activeRoute === "upload" ? "text-primary" : "text-muted-foreground")} aria-hidden="true" />
        <span>{lang === "es" ? "Inicio" : "Home"}</span>
      </a>

      <div>
        <div className="px-2 pb-1.5 text-[10px] font-semibold tracking-[0.16em] text-muted-foreground uppercase">
          {lang === "es" ? "Historial de auditorías" : "Audit history"}
        </div>
        {historyRuns.length === 0 ? (
          <p className="px-2 py-3 text-xs text-muted-foreground">
            {lang === "es" ? "Aún no hay auditorías guardadas." : "No saved audits yet."}
          </p>
        ) : (
          <div className="space-y-1">
            {historyRuns.map((run, idx) => {
              const isActive = activeRunId === run.run_id || (activeRunId === "current" && idx === 0);
              return (
                <div
                  key={run.run_id}
                  role="button"
                  tabIndex={0}
                  onClick={() => { onSelectRun(run.run_id); onClose?.(); }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onSelectRun(run.run_id);
                      onClose?.();
                    }
                  }}
                  className={cn(
                    "group flex cursor-pointer items-start justify-between gap-2 rounded-lg border px-2.5 py-2 text-left transition-colors",
                    isActive
                      ? "border-primary/40 bg-primary/10 text-foreground"
                      : "border-transparent hover:bg-muted",
                  )}
                >
                  <div className="min-w-0 flex-1">
                    <div className="line-clamp-2 text-xs font-semibold leading-snug">
                      {lang === "en" ? (run.title || run.source).replace(/^Colección\b/, "Collection") : (run.title || run.source)}
                    </div>
                    <div className="mt-1 flex items-center gap-1.5 text-[11px] text-muted-foreground">
                      <span className={run.papers_failed ? "font-medium text-amber-700 dark:text-amber-300" : undefined}>
                        {run.papers_failed
                          ? lang === "es"
                            ? `${run.papers_completed ?? Math.max(run.papers_count - run.papers_failed, 0)} / ${run.papers_count} evaluados`
                            : `${run.papers_completed ?? Math.max(run.papers_count - run.papers_failed, 0)} / ${run.papers_count} assessed`
                          : `${run.papers_count} ${run.papers_count === 1 ? "paper" : "papers"}`}
                      </span>
                      <span>·</span>
                      <span>${Number(run.cost_usd || 0).toFixed(4)}</span>
                    </div>
                  </div>
                  <button
                    type="button"
                    aria-label={lang === "es" ? "Eliminar" : "Delete"}
                    onClick={(e) => { e.stopPropagation(); onDeleteRun(run.run_id); }}
                    className="rounded p-1 text-muted-foreground opacity-0 transition-opacity hover:bg-destructive/10 hover:text-destructive group-hover:opacity-100 focus-visible:opacity-100"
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
    <a href="#/upload" className="flex min-w-0 items-center gap-2.5">
      <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow-sm">
        <FileCheck2 className="size-5" aria-hidden="true" />
      </span>
      <span className="min-w-0">
        <span className="block text-sm leading-tight font-bold tracking-tight">PaperAudit</span>
        <span className="block truncate text-[11px] leading-tight text-muted-foreground">{t("brand_tagline")}</span>
      </span>
    </a>
  );

  return (
    <div className="min-h-dvh">
      <a href="#main-content" className="skip-link">{t("skip_to_content")}</a>

      {/* Desktop sidebar */}
      <aside className="fixed inset-y-0 left-0 z-40 hidden w-72 flex-col border-r bg-sidebar text-sidebar-foreground lg:flex">
        <div className="flex h-16 items-center border-b px-4">{brand}</div>
        <ScrollArea className="flex-1 px-3 py-4">{sidebarBody()}</ScrollArea>
        <div className="space-y-3 border-t p-4">
          <div className="flex items-start gap-2 rounded-lg bg-muted/60 p-3 text-[11px] leading-relaxed text-muted-foreground">
            <ShieldCheck className="mt-0.5 size-3.5 shrink-0 text-primary" aria-hidden="true" />
            <span>{t("footer_disclaimer")}</span>
          </div>
          <div className="flex items-center justify-between text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
            <span>AI Robotix Hackathon</span>
            {providerBadge && <Badge variant="outline" className="font-mono text-[10px]">{providerBadge}</Badge>}
          </div>
        </div>
      </aside>

      <div className="lg:pl-72">
        <header className="sticky top-0 z-30 flex h-14 items-center gap-2 border-b bg-background/95 px-3 backdrop-blur sm:px-6">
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

          <div className="flex min-w-0 items-center gap-1.5 text-sm">
            <a href="#/upload" className="hidden text-muted-foreground hover:text-foreground sm:inline">
              {lang === "es" ? "Inicio" : "Home"}
            </a>
            <ChevronRight className="hidden size-3.5 text-muted-foreground sm:inline" aria-hidden="true" />
            <span className="truncate font-semibold">{sectionLabel}</span>
          </div>

          <div className="ml-auto flex items-center gap-1.5">
            <div className="hidden items-center gap-1 rounded-lg border bg-muted/40 p-0.5 md:flex">
              {subTabs.map(({ href, key, label, icon: Icon }) => {
                const active = activeRoute === key;
                return (
                  <a
                    key={key}
                    href={href}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
                      active ? "bg-background text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground",
                    )}
                  >
                    <Icon className="size-3.5" aria-hidden="true" />
                    <span>{label}</span>
                  </a>
                );
              })}
            </div>
            <Separator orientation="vertical" className="mx-1 hidden h-5 md:block" />
            <Tooltip>
              <TooltipTrigger asChild>
                <Button variant="ghost" size="sm" onClick={onToggleLang} aria-label={t("toggle_lang")} className="font-mono text-xs">
                  <Languages className="size-4" aria-hidden="true" />
                  {lang === "es" ? "ES" : "EN"}
                </Button>
              </TooltipTrigger>
              <TooltipContent>{t("toggle_lang")}</TooltipContent>
            </Tooltip>
            <Tooltip>
              <TooltipTrigger asChild>
                <Button variant="ghost" size="icon" onClick={onToggleTheme} aria-label={t("toggle_theme")}>
                  {theme === "dark" ? <Sun className="size-4" aria-hidden="true" /> : <Moon className="size-4" aria-hidden="true" />}
                </Button>
              </TooltipTrigger>
              <TooltipContent>{t("toggle_theme")}</TooltipContent>
            </Tooltip>
          </div>
        </header>

        <main id="main-content" tabIndex={-1} className="mx-auto w-full max-w-6xl px-4 py-6 sm:px-6 sm:py-8">
          {children}
          <footer className="mt-10 flex flex-wrap items-center justify-between gap-2 border-t pt-4 pb-2 text-xs text-muted-foreground">
            <span>{t("footer_disclaimer")}</span>
            <span className="hidden sm:inline">{t("footer_shortcuts")}</span>
          </footer>
        </main>
      </div>
    </div>
  );
}
