import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { makeT, type Lang } from "@/i18n";
import type { Citation, DashboardData, EvidenceChunk, ToastKind } from "@/types";
import { AppShell } from "@/components/AppShell";
import { EvidenceInspector } from "@/components/EvidenceInspector";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { Toaster } from "@/components/ui/sonner";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { UploadView } from "@/views/UploadView";
import { RunView } from "@/views/RunView";
import { CollectionView } from "@/views/CollectionView";
import { DossierView } from "@/views/DossierView";
import { SummaryView } from "@/views/SummaryView";
import { MetricsView } from "@/views/MetricsView";

type DashState = "loading" | "error" | "ready";

export function App() {
  const [hash, setHash] = useState(() => location.hash || "#/collection");
  const [lang, setLang] = useState<Lang>(() => (localStorage.getItem("pa_lang") as Lang) || "es");
  const [theme, setTheme] = useState<"light" | "dark">(
    () => (localStorage.getItem("pa_theme") as "light" | "dark") || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"),
  );
  const [data, setData] = useState<DashboardData | null>(null);
  const [dashState, setDashState] = useState<DashState>("loading");
  const [chunksCache, setChunksCache] = useState<Record<string, Record<string, EvidenceChunk>>>({});
  const [inspector, setInspector] = useState<{ open: boolean; paperId: string; citations: Citation[]; idx: number }>({
    open: false, paperId: "", citations: [], idx: 0,
  });

  const t = useMemo(() => makeT(lang), [lang]);

  const showToast = useCallback((msg: string, kind: ToastKind = "info") => {
    if (kind === "error") toast.error(msg);
    else if (kind === "success") toast.success(msg);
    else toast(msg);
  }, []);

  const refreshDashboard = useCallback(async () => {
    setDashState((prev) => (prev === "ready" ? prev : "loading"));
    try {
      const res = await fetch("/api/dashboard");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setData(await res.json());
      setDashState("ready");
    } catch (err) {
      console.error("dashboard fetch failed", err);
      setDashState("error");
    }
  }, []);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    localStorage.setItem("pa_theme", theme);
  }, [theme]);

  useEffect(() => {
    document.documentElement.lang = lang;
    localStorage.setItem("pa_lang", lang);
  }, [lang]);

  useEffect(() => {
    refreshDashboard();
  }, [refreshDashboard]);

  useEffect(() => {
    const onHash = () => {
      setHash(location.hash || "#/collection");
      setInspector((s) => ({ ...s, open: false }));
      window.scrollTo({ top: 0 });
    };
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") setInspector((s) => ({ ...s, open: false }));
    };
    window.addEventListener("hashchange", onHash);
    window.addEventListener("keydown", onEsc);
    return () => { window.removeEventListener("hashchange", onHash); window.removeEventListener("keydown", onEsc); };
  }, []);

  // Refresh results when navigating to data views (a run may have finished elsewhere).
  useEffect(() => {
    if (!hash.match(/^#\/(collection|summary|metrics)/)) return;
    if (dashState === "ready") refreshDashboard();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hash]);

  const ensureChunks = async (paperId: string) => {
    if (chunksCache[paperId]) return;
    try {
      const res = await fetch(`/api/chunks/${encodeURIComponent(paperId)}`);
      if (res.ok) {
        const j = await res.json();
        setChunksCache((prev) => ({ ...prev, [paperId]: j.chunks || {} }));
      }
    } catch (err) {
      console.error("chunks fetch failed", err);
    }
  };

  const openPaper = async (paperId: string) => {
    await ensureChunks(paperId);
    location.hash = `#/paper/${encodeURIComponent(paperId)}`;
  };

  const startRun = async (sessionId: string, excluded: string[], dryRun: boolean, useCache: boolean) => {
    try {
      const res = await fetch("/api/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: sessionId, exclude_papers: excluded, dry_run: dryRun, use_cache: useCache, async: true }),
      });
      const json = await res.json();
      if (!res.ok) { showToast(json.error || "Error", "error"); return; }
      setChunksCache({});
      location.hash = "#/run";
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Error", "error");
    }
  };

  const activeRoute = hash.startsWith("#/paper/") ? "collection" : hash.replace("#/", "").split("/")[0] || "collection";
  const paperId = hash.startsWith("#/paper/") ? decodeURIComponent(hash.slice("#/paper/".length)) : null;
  const activePaper = paperId ? (data?.papers || []).find((p) => p.paper_id === paperId) : null;

  useEffect(() => {
    const routeTitle = hash.startsWith("#/paper/")
      ? (activePaper?.paper_id || t("nav_collection"))
      : t(`nav_${activeRoute}`) || t("nav_collection");
    document.title = `${routeTitle} · PaperAudit`;
  }, [hash, activeRoute, activePaper, t]);

  const renderView = () => {
    if (dashState === "error" && !data) {
      return (
        <Alert variant="destructive">
          <AlertTriangle />
          <AlertTitle>{t("error_dashboard_title")}</AlertTitle>
          <AlertDescription>
            <p>{t("error_dashboard_body")}</p>
            <Button size="sm" variant="outline" onClick={refreshDashboard} className="mt-2">
              <RefreshCw className="size-4" /> {t("retry")}
            </Button>
          </AlertDescription>
        </Alert>
      );
    }
    if (!data) {
      return (
        <div className="space-y-4" aria-busy="true" aria-label={t("loading")}>
          <Skeleton className="h-8 w-72" />
          <div className="grid grid-cols-2 gap-3.5 sm:grid-cols-3 lg:grid-cols-5">
            {Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-24 rounded-xl" />)}
          </div>
          <Skeleton className="h-72 rounded-xl" />
        </div>
      );
    }
    if (activeRoute === "upload") {
      return <UploadView hasApiKey={data.has_api_key} t={t} onStartRun={startRun} onToast={showToast} />;
    }
    if (activeRoute === "run") {
      return <RunView t={t} onOpenPaper={openPaper} onFinished={refreshDashboard} />;
    }
    if (activeRoute === "summary") {
      return <SummaryView data={data} t={t} onOpenPaper={openPaper} />;
    }
    if (activeRoute === "metrics") {
      return <MetricsView data={data} t={t} onOpenPaper={openPaper} />;
    }
    if (paperId) {
      if (!activePaper) {
        return (
          <div className="rounded-xl border bg-card p-6">
            <h2 className="text-base font-bold">{t("dossier_not_found_title")}</h2>
            <p className="mt-1 text-sm text-muted-foreground">{t("dossier_not_found_body")}</p>
            <Button asChild className="mt-3" size="sm">
              <a href="#/collection">{t("go_collection")}</a>
            </Button>
          </div>
        );
      }
      return (
        <DossierView
          paper={activePaper}
          t={t}
          onBack={() => { location.hash = "#/collection"; }}
          onInspect={async (citations, idx) => {
            await ensureChunks(paperId);
            setInspector({ open: true, paperId, citations, idx });
          }}
          onToast={showToast}
        />
      );
    }
    return <CollectionView data={data} t={t} onOpenPaper={openPaper} />;
  };

  return (
    <AppShell
      t={t}
      lang={lang}
      theme={theme}
      activeRoute={activeRoute}
      onToggleLang={() => setLang((l) => (l === "es" ? "en" : "es"))}
      onToggleTheme={() => setTheme((th) => (th === "dark" ? "light" : "dark"))}
    >
      <ErrorBoundary
        title={t("error_view_title")}
        body={t("error_view_body")}
        retryLabel={t("retry")}
        onRetry={() => { location.hash = "#/collection"; refreshDashboard(); }}
      >
        {renderView()}
      </ErrorBoundary>

      <EvidenceInspector
        open={inspector.open}
        paperId={inspector.paperId}
        citations={inspector.citations}
        initialIndex={inspector.idx}
        chunks={chunksCache[inspector.paperId] || {}}
        t={t}
        onClose={() => setInspector((s) => ({ ...s, open: false }))}
        onToast={showToast}
      />

      <Toaster theme={theme} richColors closeButton position="bottom-right" />
    </AppShell>
  );
}
export default App;
