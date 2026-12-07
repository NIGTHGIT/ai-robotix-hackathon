import { useState, type ReactNode } from "react";
import {
  Activity,
  ChevronRight,
  FileCheck2,
  Gauge,
  Languages,
  LayoutDashboard,
  Menu,
  Moon,
  Plus,
  ShieldCheck,
  Sun,
  UploadCloud,
  Layers,
} from "lucide-react";
import type { Lang, TFunc } from "@/i18n";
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
  onToggleLang: () => void;
  onToggleTheme: () => void;
  children: ReactNode;
}

type NavItem = { href: string; key: string; label: string; icon: typeof Activity };

export function AppShell({ t, lang, theme, activeRoute, onToggleLang, onToggleTheme, children }: Props) {
  const [menuOpen, setMenuOpen] = useState(false);

  const groups: { label: string; items: NavItem[] }[] = [
    {
      label: t("nav_group_flow"),
      items: [
        { href: "#/upload", key: "upload", label: t("nav_upload"), icon: UploadCloud },
        { href: "#/run", key: "run", label: t("nav_run"), icon: Activity },
      ],
    },
    {
      label: t("nav_group_results"),
      items: [
        { href: "#/collection", key: "collection", label: t("nav_collection"), icon: LayoutDashboard },
        { href: "#/summary", key: "summary", label: t("nav_summary"), icon: Layers },
        { href: "#/metrics", key: "metrics", label: t("nav_metrics"), icon: Gauge },
      ],
    },
  ];

  const sectionLabel = activeRoute === "collection" ? t("nav_collection") : t(`nav_${activeRoute}`) || t("nav_collection");

  const nav = (onNavigate?: () => void) => (
    <nav aria-label={t("primary_nav")} className="space-y-6">
      {groups.map((group) => (
        <div key={group.label}>
          <div className="px-3 pb-1.5 text-[10px] font-semibold tracking-[0.16em] text-muted-foreground uppercase">{group.label}</div>
          <div className="space-y-0.5">
            {group.items.map(({ href, key, label, icon: Icon }) => {
              const active = activeRoute === key;
              return (
                <a
                  key={key}
                  href={href}
                  aria-current={active ? "page" : undefined}
                  onClick={onNavigate}
                  className={cn(
                    "group flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
                    active
                      ? "bg-sidebar-accent text-sidebar-accent-foreground"
                      : "text-sidebar-foreground hover:bg-muted hover:text-foreground",
                  )}
                >
                  <Icon className={cn("size-4 shrink-0", active ? "text-primary" : "text-muted-foreground group-hover:text-foreground")} aria-hidden="true" />
                  <span className="truncate">{label}</span>
                </a>
              );
            })}
          </div>
        </div>
      ))}
    </nav>
  );

  const brand = (
    <a href="#/collection" className="flex min-w-0 items-center gap-2.5">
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
      <aside className="fixed inset-y-0 left-0 z-40 hidden w-64 flex-col border-r bg-sidebar text-sidebar-foreground lg:flex">
        <div className="flex h-16 items-center border-b px-4">{brand}</div>
        <ScrollArea className="flex-1 px-3 py-4">{nav()}</ScrollArea>
        <div className="space-y-3 border-t p-4">
          <div className="flex items-start gap-2 rounded-lg bg-muted/60 p-3 text-[11px] leading-relaxed text-muted-foreground">
            <ShieldCheck className="mt-0.5 size-3.5 shrink-0 text-primary" aria-hidden="true" />
            <span>{t("footer_disclaimer")}</span>
          </div>
          <div className="flex items-center justify-between text-[10px] font-medium tracking-wider text-muted-foreground uppercase">
            <span>AI Robotix Hackathon</span>
            <Badge variant="outline" className="font-mono text-[10px]">v1</Badge>
          </div>
        </div>
      </aside>

      <div className="lg:pl-64">
        <header className="sticky top-0 z-30 flex h-14 items-center gap-2 border-b bg-background/90 px-3 backdrop-blur sm:px-6">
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
              <ScrollArea className="flex-1 px-3 py-4">{nav(() => setMenuOpen(false))}</ScrollArea>
              <div className="border-t p-4 text-[11px] text-muted-foreground">{t("footer_disclaimer")}</div>
            </SheetContent>
          </Sheet>

          <div className="flex min-w-0 items-center gap-1.5 text-sm">
            <span className="hidden text-muted-foreground sm:inline">PaperAudit</span>
            <ChevronRight className="hidden size-3.5 text-muted-foreground sm:inline" aria-hidden="true" />
            <span className="truncate font-medium">{sectionLabel}</span>
          </div>

          <div className="ml-auto flex items-center gap-1.5">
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
            <Separator orientation="vertical" className="mx-1 h-5" />
            <Button size="sm" asChild className="hidden sm:inline-flex">
              <a href="#/upload">
                <Plus className="size-4" aria-hidden="true" /> {t("nav_upload")}
              </a>
            </Button>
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
