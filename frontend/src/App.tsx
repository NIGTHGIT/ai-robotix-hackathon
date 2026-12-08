import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { makeT, type Lang } from "@/i18n";
import type { Citation, DashboardData, EvidenceChunk, HistoryRun, ToastKind } from "@/types";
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
import { EvaluationCenterView } from "@/views/EvaluationCenterView";

type DashState = "loading" | "error" | "ready";

interface ParsedHash {
  route: string;
  paperId: string | null;
  runParam: string | null;
}

/** Parses `#/route/param?run=...` without relying on the browser URL object. */
function parseHash(rawHash: string): ParsedHash {
  const raw = (rawHash || "#/upload").replace(/^#\/?/, "");
  const [pathPart, queryPart = ""] = raw.split("?");
  const segments = pathPart.split("/").filter(Boolean);
  const route = segments[0] || "upload";
  const paperId = route === "paper" && segments[1] ? decodeURIComponent(segments.slice(1).join("/")) : null;
  const params = new URLSearchParams(queryPart);
  return {
    route: route === "inicio" ? "upload" : route,
    paperId,
    runParam: params.get("run"),
  };
}

export function App() {
  const initialHash = location.hash || "#/upload";
  const [hash, setHash] = useState(initialHash);
  const [lang, setLang] = useState<Lang>(() => (localStorage.getItem("pa_lang") as Lang) || "es");
  const [theme, setTheme] = useState<"light" | "dark">(
    () => (localStorage.getItem("pa_theme") as "light" | "dark") || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"),
  );
  const [activeRunId, setActiveRunId] = useState<string>(() => parseHash(initialHash).runParam || "current");

  const [dashboardCache, setDashboardCache] = useState<Record<string, DashboardData>>({});
  const terminalDashboardLoaded = useRef<Set<string>>(new Set());
  const [historyRuns, setHistoryRuns] = useState<HistoryRun[]>([]);
  const [dashState, setDashState] = useState<DashState>("loading");
  const [chunksCache, setChunksCache] = useState<Record<string, Record<string, EvidenceChunk>>>({});
  const [inspector, setInspector] = useState<{ open: boolean; paperId: string; citations: Citation[]; idx: number }>({
    open: false, paperId: "", citations: [], idx: 0,
  });

  const data = dashboardCache[activeRunId] || null;

  const t = useMemo(() => makeT(lang), [lang]);

  const showToast = useCallback((msg: string, kind: ToastKind = "info") => {
    if (kind === "error") toast.error(msg);
    else if (kind === "success") toast.success(msg);
    else toast(msg);
  }, []);

  const runQuery = useCallback((rid: string = activeRunId) => (rid && rid !== "current" ? `?run=${encodeURIComponent(rid)}` : ""), [activeRunId]);

  /** Keeps every result route tied to the audit the user is looking at. */
  const withRun = useCallback(
    (path: string, rid: string = activeRunId) => (rid && rid !== "current" ? `${path}?run=${encodeURIComponent(rid)}` : path),
    [activeRunId],
  );

  const fetchDashboardPayload = useCallback(async (rid: string): Promise<DashboardData> => {
    const q = rid && rid !== "current" ? `?run=${encodeURIComponent(rid)}` : "";
    const res = await fetch(`/api/dashboard${q}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return (await res.json()) as DashboardData;
  }, []);

  const fetchHistory = useCallback(async (prefetch = true) => {
    try {
      const res = await fetch("/api/history");
      if (res.ok) {
        const j = await res.json();
        const runs: HistoryRun[] = j.runs || [];
        setHistoryRuns(runs);
        if (prefetch) runs.slice(0, 3).forEach((r, idx) => {
          window.setTimeout(async () => {
            try {
              const p = await fetchDashboardPayload(r.run_id);
              setDashboardCache((prev) => (prev[r.run_id] ? prev : { ...prev, [r.run_id]: p }));
            } catch {
              // ignore background prefetch
            }
          }, 80 + idx * 60);
        });
      }
    } catch {
      // ignore
    }
  }, [fetchDashboardPayload]);

  const hasRunningAudits = historyRuns.some((run) => run.status === "running");
  useEffect(() => {
    if (!hasRunningAudits) return;
    const timer = window.setInterval(() => { void fetchHistory(false); }, 1200);
    return () => window.clearInterval(timer);
  }, [hasRunningAudits, fetchHistory]);

  const activeHistoryStatus = historyRuns.find((run) => run.run_id === activeRunId)?.status;
  const refreshDashboard = useCallback(async (force = false, rid: string = activeRunId) => {
    if (!force && dashboardCache[rid]) {
      setDashState("ready");
      return dashboardCache[rid];
    }
    setDashState((prev) => (prev === "ready" ? prev : "loading"));
    try {
      const payload = await fetchDashboardPayload(rid);
      setDashboardCache((prev) => ({ ...prev, [rid]: payload }));
      setDashState("ready");
      return payload;
    } catch (err) {
      console.error("dashboard fetch failed", err);
      setDashState("error");
      return null;
    }
  }, [activeRunId, dashboardCache, fetchDashboardPayload]);

  useEffect(() => {
    if (
      activeRunId !== "current"
      && activeHistoryStatus
      && activeHistoryStatus !== "running"
      && !terminalDashboardLoaded.current.has(activeRunId)
    ) {
      terminalDashboardLoaded.current.add(activeRunId);
      void refreshDashboard(true, activeRunId);
    }
  }, [activeRunId, activeHistoryStatus, refreshDashboard]);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    localStorage.setItem("pa_theme", theme);
  }, [theme]);

  useEffect(() => {
    document.documentElement.lang = lang;
    localStorage.setItem("pa_lang", lang);
  }, [lang]);

  useEffect(() => {
    refreshDashboard(false, activeRunId);
    fetchHistory();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!dashboardCache[activeRunId]) {
      void refreshDashboard(true, activeRunId);
    }
  }, [activeRunId, dashboardCache, refreshDashboard]);

  useEffect(() => {
    const onHash = () => {
      const next = location.hash || "#/upload";
      const parsed = parseHash(next);
      setHash(next);
      setActiveRunId(parsed.runParam || "current");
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

  const ensureChunks = async (paperId: string) => {
    const key = `${activeRunId}:${paperId}`;
    if (chunksCache[key]) return;
    try {
      const res = await fetch(`/api/chunks/${encodeURIComponent(paperId)}${runQuery()}`);
      if (res.ok) {
        const j = await res.json();
        setChunksCache((prev) => ({ ...prev, [key]: j.chunks || {} }));
      }
    } catch (err) {
      console.error("chunks fetch failed", err);
    }
  };

  const openPaper = (paperId: string) => {
    void ensureChunks(paperId);
    if (!dashboardCache[activeRunId]) {
      void refreshDashboard(true, activeRunId);
    }
    location.hash = withRun(`#/paper/${encodeURIComponent(paperId)}`);
  };

  const selectHistoryRun = async (rid: string) => {
    let targetDash: DashboardData | null = dashboardCache[rid] || null;
    if (!targetDash) {
      targetDash = await refreshDashboard(true, rid);
    }
    setActiveRunId(rid);
    const selectedRun = historyRuns.find((r) => r.run_id === rid);
    const parsed = parseHash(hash);
    if (selectedRun?.status === "running") {
      location.hash = `#/run?run=${encodeURIComponent(rid)}`;
    } else if (["collection", "summary", "metrics", "run"].includes(parsed.route)) {
      location.hash = withRun(`#/${parsed.route}`, rid);
    } else if (targetDash && targetDash.papers.length === 1) {
      location.hash = withRun(`#/paper/${encodeURIComponent(targetDash.papers[0].paper_id)}`, rid);
    } else {
      location.hash = withRun("#/collection", rid);
    }
  };

  const deleteHistoryRun = async (rid: string) => {
    await fetch("/api/history/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ run_id: rid }),
    });
    setDashboardCache((prev) => {
      const next = { ...prev };
      delete next[rid];
      return next;
    });
    if (activeRunId === rid) {
      setActiveRunId("current");
      const parsed = parseHash(location.hash);
      if (parsed.runParam === rid) {
        location.hash = parsed.route === "paper" ? "#/collection" : `#/${parsed.route}`;
      }
    }
    await fetchHistory();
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
      const runId = String(json.run_id || "current");
      if (json.run) {
        setHistoryRuns((prev) => [json.run as HistoryRun, ...prev.filter((r) => r.run_id !== runId)]);
      }
      setActiveRunId(runId);
      setDashboardCache((prev) => {
        const next = { ...prev };
        delete next.current;
        delete next[runId];
        return next;
      });
      setChunksCache({});
      location.hash = runId === "current" ? "#/run" : `#/run?run=${encodeURIComponent(runId)}`;
      void fetchHistory(false);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Error", "error");
    }
  };

  const parsedHash = parseHash(hash);
  const activeRoute = parsedHash.paperId ? "collection" : parsedHash.route;
  const paperId = parsedHash.paperId;
  const activePaper = paperId ? (data?.papers || []).find((p) => p.paper_id === paperId) : null;
  const activePaperStat = paperId ? data?.metrics?.per_paper?.[paperId] : undefined;

  useEffect(() => {
    const routeTitle = hash.startsWith("#/paper/")
      ? (activePaper?.paper_id || t("nav_collection"))
      : t(`nav_${activeRoute}`) || t("nav_collection");
    document.title = `${routeTitle} · PaperAudit`;
  }, [hash, activeRoute, activePaper, t]);

  const renderView = () => {
    if (activeRoute === "eval") {
      return <EvaluationCenterView lang={lang} onToast={showToast} />;
    }
    if (activeRoute === "run") {
      return (
        <RunView
          t={t}
          onOpenPaper={openPaper}
          onFinished={async () => {
            const completedRunId = activeRunId;
            await refreshDashboard(true, completedRunId);
            await fetchHistory();
          }}
          runId={activeRunId}
          runStatus={historyRuns.find((run) => run.run_id === activeRunId)?.status}
          dashboard={data}
        />
      );
    }
    if (activeRoute === "upload") {
      return <UploadView hasApiKey={data ? data.has_api_key : true} t={t} onStartRun={startRun} onToast={showToast} />;
    }
    if (dashState === "error" && !data) {
      return (
        <Alert variant="destructive">
          <AlertTriangle />
          <AlertTitle>{t("error_dashboard_title")}</AlertTitle>
          <AlertDescription>
            <p>{t("error_dashboard_body")}</p>
            <Button size="sm" variant="outline" onClick={() => refreshDashboard(true)} className="mt-2">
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
          onBack={() => { location.hash = withRun("#/collection"); }}
          onInspect={async (citations, idx) => {
            await ensureChunks(paperId);
            setInspector({ open: true, paperId, citations, idx });
          }}
          onToast={showToast}
          contingency={activePaperStat?.status === "contingency" || activePaper.audit_status === "contingency"}
          errorCause={activePaperStat?.error_cause ?? null}
          paperStat={activePaperStat ?? null}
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
      activePaperId={paperId}
      historyRuns={historyRuns}
      activeRunId={activeRunId}
      providerBadge={data?.active_provider ? `${data.active_provider}:${data.active_model || ""}` : undefined}
      onSelectRun={selectHistoryRun}
      onDeleteRun={deleteHistoryRun}
      onNewAudit={() => { location.hash = "#/upload"; }}
      onToggleLang={() => setLang((l) => (l === "es" ? "en" : "es"))}
      onToggleTheme={() => setTheme((th) => (th === "dark" ? "light" : "dark"))}
    >
      <ErrorBoundary
        title={t("error_view_title")}
        body={t("error_view_body")}
        retryLabel={t("retry")}
        onRetry={() => { location.hash = "#/collection"; refreshDashboard(true); }}
      >
        {renderView()}
      </ErrorBoundary>

      <EvidenceInspector
        open={inspector.open}
        paperId={inspector.paperId}
        citations={inspector.citations}
        initialIndex={inspector.idx}
        chunks={chunksCache[`${activeRunId}:${inspector.paperId}`] || {}}
        t={t}
        onClose={() => setInspector((s) => ({ ...s, open: false }))}
        onToast={showToast}
      />

      <Toaster theme={theme} richColors closeButton position="bottom-right" />
    </AppShell>
  );
}
export default App;
