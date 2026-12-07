import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { FileCheck2, Moon, Sun } from "lucide-react";
import { makeT, type Lang } from "./i18n";
import type { Citation, DashboardData, EvidenceChunk } from "./types";
import { EvidenceInspector } from "./components/EvidenceInspector";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { ToastHost, type ToastItem, type ToastKind } from "./components/Toast";
import { UploadView } from "./views/UploadView";
import { RunView } from "./views/RunView";
import { CollectionView } from "./views/CollectionView";
import { DossierView } from "./views/DossierView";
import { SummaryView } from "./views/SummaryView";
import { MetricsView } from "./views/MetricsView";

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
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const toastId = useRef(0);
  const [inspector, setInspector] = useState<{ open: boolean; paperId: string; citations: Citation[]; idx: number }>({
    open: false, paperId: "", citations: [], idx: 0,
  });

  const t = useMemo(() => makeT(lang), [lang]);

  const showToast = useCallback((msg: string, kind: ToastKind = "info") => {
    const id = ++toastId.current;
    setToasts((prev) => [...prev.slice(-3), { id, message: msg, kind }]);
    window.setTimeout(() => setToasts((prev) => prev.filter((item) => item.id !== id)), 3400);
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

  const openPaper = async (paperId: string) => {
    if (!chunksCache[paperId]) {
      try {
        const res = await fetch(`/api/chunks/${encodeURIComponent(paperId)}`);
        if (res.ok) {
          const j = await res.json();
          setChunksCache((prev) => ({ ...prev, [paperId]: j.chunks || {} }));
        }
      } catch (err) {
        console.error("chunks fetch failed", err);
      }
    }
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

  const navItems: [string, string, string][] = [
    ["#/upload", "upload", t("nav_upload")],
    ["#/run", "run", t("nav_run")],
    ["#/collection", "collection", t("nav_collection")],
    ["#/summary", "summary", t("nav_summary")],
    ["#/metrics", "metrics", t("nav_metrics")],
  ];

  const activeRoute = hash.startsWith("#/paper/") ? "collection" : hash.replace("#/", "").split("/")[0] || "collection";
  const paperId = hash.startsWith("#/paper/") ? decodeURIComponent(hash.slice("#/paper/".length)) : null;
  const activePaper = paperId ? (data?.papers || []).find((p) => p.paper_id === paperId) : null;

  useEffect(() => {
    const routeTitle = hash.startsWith("#/paper/")
      ? (activePaper?.paper_id || t("nav_collection"))
      : t(`nav_${activeRoute}` as string) || t("nav_collection");
    document.title = `${routeTitle} · PaperAudit`;
  }, [hash, activeRoute, activePaper, t]);

  const renderView = () => {
    if (dashState === "error" && !data) {
      return (
        <div role="alert" className="rounded-xl border border-rose-500/30 bg-rose-500/5 p-6">
          <h2 className="text-base font-bold text-rose-700 dark:text-rose-300">{t("error_dashboard_title")}</h2>
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">{t("error_dashboard_body")}</p>
          <button
            type="button"
            onClick={refreshDashboard}
            className="mt-3 rounded-lg bg-blue-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-blue-700 dark:bg-blue-500 dark:text-slate-950"
          >
            {t("retry")}
          </button>
        </div>
      );
    }
    if (!data) {
      return (
        <div className="space-y-3" aria-busy="true" aria-label={t("loading")}>
          <div className="grid grid-cols-2 gap-3.5 sm:grid-cols-3 lg:grid-cols-5">
            {Array.from({ length: 5 }).map((_, i) => (
              <div key={i} className="h-20 animate-pulse rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900" />
            ))}
          </div>
          <div className="h-64 animate-pulse rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900" />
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
          <div className="rounded-xl border border-slate-200 bg-white p-6 dark:border-slate-800 dark:bg-slate-900">
            <h2 className="text-base font-bold">{t("dossier_not_found_title")}</h2>
            <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">{t("dossier_not_found_body")}</p>
            <a href="#/collection" className="mt-3 inline-block rounded-lg bg-blue-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-blue-700 dark:bg-blue-500 dark:text-slate-950">
              {t("go_collection")}
            </a>
          </div>
        );
      }
      return (
        <DossierView
          paper={activePaper}
          t={t}
          onBack={() => { location.hash = "#/collection"; }}
          onInspect={async (citations, idx) => {
            if (!chunksCache[paperId]) {
              try {
                const res = await fetch(`/api/chunks/${encodeURIComponent(paperId)}`);
                if (res.ok) {
                  const j = await res.json();
                  setChunksCache((prev) => ({ ...prev, [paperId]: j.chunks || {} }));
                }
              } catch (err) {
                console.error("chunks fetch failed", err);
              }
            }
            setInspector({ open: true, paperId, citations, idx });
          }}
          onToast={showToast}
        />
      );
    }
    return <CollectionView data={data} t={t} onOpenPaper={openPaper} />;
  };

  return (
    <div className="min-h-screen pb-14">
      <a href="#main-content" className="skip-link">{t("skip_to_content")}</a>

      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 px-4 py-2.5 backdrop-blur sm:px-6 dark:border-slate-800 dark:bg-slate-900/95">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-2">
          <a href="#/collection" className="flex items-center gap-2 font-bold text-slate-900 dark:text-slate-100">
            <FileCheck2 className="h-5 w-5 text-blue-600 dark:text-blue-400" aria-hidden="true" />
            <span>PaperAudit</span>
          </a>

          <nav className="order-3 -mx-1 flex w-full items-center gap-1 overflow-x-auto px-1 sm:order-none sm:w-auto" aria-label={t("primary_nav")}>
            {navItems.map(([href, key, label]) => (
              <a
                key={key}
                href={href}
                aria-current={activeRoute === key ? "page" : undefined}
                className={`shrink-0 rounded-lg px-3 py-1.5 text-sm font-medium transition ${
                  activeRoute === key
                    ? "bg-blue-50 font-semibold text-blue-700 dark:bg-blue-500/15 dark:text-blue-300"
                    : "text-slate-600 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
                }`}
              >
                {label}
              </a>
            ))}
          </nav>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setLang((l) => (l === "es" ? "en" : "es"))}
              aria-label={t("toggle_lang")}
              className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            >
              {lang === "es" ? "ES / EN" : "EN / ES"}
            </button>
            <button
              type="button"
              onClick={() => setTheme((th) => (th === "dark" ? "light" : "dark"))}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
              aria-label={t("toggle_theme")}
            >
              {theme === "dark" ? <Sun className="h-3.5 w-3.5" aria-hidden="true" /> : <Moon className="h-3.5 w-3.5" aria-hidden="true" />}
            </button>
          </div>
        </div>
      </header>

      <main id="main-content" tabIndex={-1} className="mx-auto max-w-7xl px-4 py-5 sm:px-6 sm:py-6">
        <ErrorBoundary
          title={t("error_view_title")}
          body={t("error_view_body")}
          retryLabel={t("retry")}
          onRetry={() => { location.hash = "#/collection"; refreshDashboard(); }}
        >
          {renderView()}
        </ErrorBoundary>
      </main>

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

      <ToastHost toasts={toasts} />

      <footer className="fixed inset-x-0 bottom-0 z-20 flex flex-wrap justify-between gap-2 border-t border-slate-200 bg-white/95 px-4 py-2 text-xs text-slate-500 backdrop-blur sm:px-6 dark:border-slate-800 dark:bg-slate-900/95 dark:text-slate-400">
        <span>{t("footer_disclaimer")}</span>
        <span className="hidden sm:inline">{t("footer_shortcuts")}</span>
      </footer>
    </div>
  );
}
export default App;
