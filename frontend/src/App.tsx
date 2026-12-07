import { useCallback, useEffect, useState } from "react";
import { FileCheck2, Moon, Sun } from "lucide-react";
import { I18N, type Lang } from "./i18n";
import type { Citation, DashboardData, EvidenceChunk } from "./types";
import { EvidenceInspector } from "./components/EvidenceInspector";
import { UploadView } from "./views/UploadView";
import { RunView } from "./views/RunView";
import { CollectionView } from "./views/CollectionView";
import { DossierView } from "./views/DossierView";
import { SummaryView } from "./views/SummaryView";
import { MetricsView } from "./views/MetricsView";

export function App() {
  const [hash, setHash] = useState(() => location.hash || "#/collection");
  const [lang, setLang] = useState<Lang>(() => (localStorage.getItem("pa_lang") as Lang) || "es");
  const [theme, setTheme] = useState<"light" | "dark">(
    () => (localStorage.getItem("pa_theme") as "light" | "dark") || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"),
  );
  const [data, setData] = useState<DashboardData | null>(null);
  const [chunksCache, setChunksCache] = useState<Record<string, Record<string, EvidenceChunk>>>({});
  const [toast, setToast] = useState<string | null>(null);
  const [inspector, setInspector] = useState<{ open: boolean; paperId: string; citations: Citation[]; idx: number }>({
    open: false, paperId: "", citations: [], idx: 0,
  });

  const t = useCallback((k: string) => I18N[lang][k] || I18N.es[k] || k, [lang]);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 2600);
  }, []);

  const refreshDashboard = useCallback(async () => {
    const res = await fetch("/api/dashboard");
    setData(await res.json());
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
    };
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") setInspector((s) => ({ ...s, open: false }));
    };
    window.addEventListener("hashchange", onHash);
    window.addEventListener("keydown", onEsc);
    return () => { window.removeEventListener("hashchange", onHash); window.removeEventListener("keydown", onEsc); };
  }, []);

  const openPaper = async (paperId: string) => {
    if (!chunksCache[paperId]) {
      const res = await fetch(`/api/chunks/${encodeURIComponent(paperId)}`);
      if (res.ok) {
        const j = await res.json();
        setChunksCache((prev) => ({ ...prev, [paperId]: j.chunks || {} }));
      }
    }
    location.hash = `#/paper/${encodeURIComponent(paperId)}`;
  };

  const startRun = async (sessionId: string, excluded: string[], dryRun: boolean, useCache: boolean) => {
    const res = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, exclude_papers: excluded, dry_run: dryRun, use_cache: useCache, async: true }),
    });
    const json = await res.json();
    if (!res.ok) { showToast(json.error || "Error"); return; }
    setChunksCache({});
    location.hash = "#/run";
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

  return (
    <div className="min-h-screen pb-14">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 px-6 py-3 backdrop-blur dark:border-slate-800 dark:bg-slate-900/95">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3">
          <a href="#/collection" className="flex items-center gap-2 font-bold text-slate-900 dark:text-slate-100">
            <FileCheck2 className="h-5 w-5 text-blue-600 dark:text-blue-400" />
            <span>PaperAudit</span>
          </a>

          <nav className="flex flex-wrap items-center gap-1" aria-label="Primary navigation">
            {navItems.map(([href, key, label]) => (
              <a
                key={key}
                href={href}
                className={`rounded-lg px-3 py-1.5 text-sm font-medium transition ${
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
              className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            >
              {lang === "es" ? "ES / EN" : "EN / ES"}
            </button>
            <button
              type="button"
              onClick={() => setTheme((th) => (th === "dark" ? "light" : "dark"))}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-semibold hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
              aria-label="Toggle theme"
            >
              {theme === "dark" ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-6 py-6">
        {!data ? (
          <div className="h-32 animate-pulse rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900" />
        ) : activeRoute === "upload" ? (
          <UploadView hasApiKey={data.has_api_key} t={t} onStartRun={startRun} onToast={showToast} />
        ) : activeRoute === "run" ? (
          <RunView t={t} onOpenPaper={openPaper} onFinished={refreshDashboard} />
        ) : activeRoute === "summary" ? (
          <SummaryView data={data} t={t} onOpenPaper={openPaper} />
        ) : activeRoute === "metrics" ? (
          <MetricsView data={data} t={t} onOpenPaper={openPaper} />
        ) : paperId && activePaper ? (
          <DossierView
            paper={activePaper}
            chunks={chunksCache[paperId] || {}}
            t={t}
            onBack={() => { location.hash = "#/collection"; }}
            onInspect={async (citations, idx) => {
              if (!chunksCache[paperId]) {
                const res = await fetch(`/api/chunks/${encodeURIComponent(paperId)}`);
                if (res.ok) {
                  const j = await res.json();
                  setChunksCache((prev) => ({ ...prev, [paperId]: j.chunks || {} }));
                }
              }
              setInspector({ open: true, paperId, citations, idx });
            }}
            onToast={showToast}
          />
        ) : (
          <CollectionView data={data} t={t} onOpenPaper={openPaper} />
        )}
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

      {toast && (
        <div role="status" className="fixed right-5 bottom-12 z-50 rounded-xl bg-slate-900 px-4 py-2.5 text-xs font-semibold text-white shadow-lg dark:bg-slate-100 dark:text-slate-950">
          {toast}
        </div>
      )}

      <footer className="fixed inset-x-0 bottom-0 z-20 flex flex-wrap justify-between gap-2 border-t border-slate-200 bg-white/95 px-6 py-2 text-xs text-slate-500 backdrop-blur dark:border-slate-800 dark:bg-slate-900/95 dark:text-slate-400">
        <span>{t("disclaimer")}</span>
        <span>{t("shortcuts")}</span>
      </footer>
    </div>
  );
}
export default App;

