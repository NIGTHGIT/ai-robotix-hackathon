/* PaperAudit — Vanilla JS Editorial SPA (100% offline, ES/EN, Light/Dark, Hash Routing) */
(() => {
  "use strict";

  const I18N = {
    es: {
      nav_home: "Inicio",
      nav_run: "Ejecución",
      nav_collection: "Colección",
      nav_summary: "Resumen",
      nav_metrics: "Métricas",
      inspector_title: "Inspector de evidencia",
      disclaimer: "Los veredictos apoyan la revisión humana; no la reemplazan.",
      shortcuts: "Atajos: j/k afirmaciones · Esc cerrar inspector",
      tagline: "Cada hallazgo, rastreable a su fuente",
      hero_sub: "Sube una colección científica, contrasta cada cifra contra sus datos y código, y lee un informe editorial con citas literales verificadas.",
      step1_t: "1. Sube",
      step1_d: "Arrastra una carpeta o .ZIP con paper.pdf, datos y suplementos.",
      step2_t: "2. Audita",
      step2_d: "Verificamos tablas, código en sandbox y cada afirmación sin inventar citas.",
      step3_t: "3. Lee y verifica",
      step3_d: "Haz clic en cualquier cita para ver el fragmento exacto y el PDF.",
      drop_hint: "Arrastra aquí una carpeta o un archivo .ZIP",
      pick_folder: "Elegir carpeta",
      pick_zip: "Elegir .ZIP",
      sample_btn: "Usar colección de ejemplo",
      demo_mode: "Modo demo (sin API key)",
      use_cache: "Reutilizar caché por hash",
      no_key_notice: "No se detectó GEMINI_API_KEY en el servidor. Se activó el modo demo offline (--dry-run) automáticamente.",
      kpi_papers: "Papers revisados",
      kpi_claims: "Afirmaciones evaluadas",
      kpi_verified: "Citas verificadas",
      kpi_time_cost: "Tiempo y costo",
      search_ph: "Buscar artículo...",
      all_recs: "Todas las recomendaciones",
      all_verdicts: "Todos los resultados",
      col_paper: "Artículo",
      col_rec: "Recomendación",
      col_conf: "Confianza",
      col_verdicts: "Resultados",
      back_collection: "← Volver a Colección",
      essentials_title: "Lo esencial",
      download_md: "Descargar Markdown",
      download_json: "Descargar JSON",
      copy_link: "Copiar enlace",
      print_btn: "Imprimir",
      copy_all: "Copiar todas",
      open_pdf: "Abrir PDF en la página",
      copy_ref: "Copiar referencia",
      verified_seal: "Verificada: la cita aparece literal en la fuente",
      unverified_seal: "No verificada: la cita no aparece literal en la fuente",
      s1: "Resumen",
      s2: "Afirmaciones principales",
      s3: "Verificación de evidencias",
      s4: "Verificación de datos y código",
      s5: "Problemas de documentación",
      s6: "Preguntas para los autores",
      s7: "Recomendación",
      problems_found: "Problemas encontrados",
      missing_info: "Información que falta",
      ver_ok: "Verificado",
      ver_fail: "Falló",
      ver_no: "No se pudo ejecutar",
      conflicts_title: "Resultados contradictorios entre artículos",
      shared_title: "Datos compartidos entre estudios",
      further_title: "Evidencias adicionales necesarias",
      no_data: "No disponible",
      cannot_explain: "No se puede evaluar porque falta evidencia verificable en los archivos provistos.",
      contingency_badge: "Informe de contingencia generado",
      expand_details: "Ver razonamiento y citas",
      collapse_details: "Ocultar detalles",
      toc_btn: "Índice del informe (7 secciones)",
      new_audit: "+ Nueva auditoría",
      history_title: "Historial",
      auto_audit: "Auditar al instante tras subir",
      empty_history: "Aún no hay auditorías guardadas.",
    },
    en: {
      nav_home: "Home",
      nav_run: "Progress",
      nav_collection: "Collection",
      nav_summary: "Summary",
      nav_metrics: "Metrics",
      inspector_title: "Evidence Inspector",
      disclaimer: "Verdicts support human peer review; they do not replace expert judgment.",
      shortcuts: "Shortcuts: j/k claims · Esc close inspector",
      tagline: "Every finding, traceable to its source",
      hero_sub: "Upload a scientific collection, cross-check figures against data and code, and read an editorial report with verified literal citations.",
      step1_t: "1. Upload",
      step1_d: "Drop a folder or .ZIP with paper.pdf, data tables, and supplements.",
      step2_t: "2. Audit",
      step2_d: "We verify tables, sandboxed code, and every claim with zero fabricated citations.",
      step3_t: "3. Read & verify",
      step3_d: "Click any citation to inspect the exact evidence fragment and PDF page.",
      drop_hint: "Drop a folder or .ZIP archive here",
      pick_folder: "Choose folder",
      pick_zip: "Choose .ZIP",
      sample_btn: "Use sample collection",
      demo_mode: "Demo mode (no API key)",
      use_cache: "Reuse disk hash cache",
      no_key_notice: "No GEMINI_API_KEY detected on server. Offline demo mode (--dry-run) enabled automatically.",
      kpi_papers: "Papers reviewed",
      kpi_claims: "Claims evaluated",
      kpi_verified: "Verified citations",
      kpi_time_cost: "Time & cost",
      search_ph: "Search paper...",
      all_recs: "All recommendations",
      all_verdicts: "All outcomes",
      col_paper: "Paper",
      col_rec: "Recommendation",
      col_conf: "Confidence",
      col_verdicts: "Outcomes",
      back_collection: "← Back to Collection",
      essentials_title: "At a glance",
      download_md: "Download Markdown",
      download_json: "Download JSON",
      copy_link: "Copy link",
      print_btn: "Print",
      copy_all: "Copy all",
      open_pdf: "Open PDF at page",
      copy_ref: "Copy reference",
      verified_seal: "Verified: quote appears literally in source",
      unverified_seal: "Unverified: literal quote not found in source",
      s1: "Summary",
      s2: "Main claims",
      s3: "Evidence check",
      s4: "Data & code check",
      s5: "Reporting gaps",
      s6: "Questions for authors",
      s7: "Recommendation",
      problems_found: "Problems found",
      missing_info: "Missing information",
      ver_ok: "Verified",
      ver_fail: "Failed",
      ver_no: "Could not run",
      conflicts_title: "Conflicting findings across papers",
      shared_title: "Shared data across studies",
      further_title: "Further evidence needed",
      no_data: "Not available",
      cannot_explain: "Cannot be assessed because verifiable evidence is missing from the supplied files.",
      contingency_badge: "Contingency report generated",
      expand_details: "Show rationale & citations",
      collapse_details: "Hide details",
      toc_btn: "Report index (7 sections)",
      new_audit: "+ New audit",
      history_title: "History",
      auto_audit: "Audit immediately after upload",
      empty_history: "No saved audits yet.",
    },
  };

  const STATE = {
    lang: localStorage.getItem("pa_lang") || "es",
    theme: localStorage.getItem("pa_theme") || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"),
    activeRunId: "current",
    dashboard: null,
    dashboardCache: {},
    history: [],
    autoStart: true,
    chunksCache: {},
    statusTimer: null,
    scanResult: null,
    excludedPapers: new Set(),
    uploadProgress: { active: false, done: 0, total: 0 },
    filters: { q: "", rec: "", verdict: "" },
    claimFilter: "",
    expandedClaims: new Set(),
    focusedClaim: 0,
    inspectorList: [],
    inspectorIdx: 0,
    inspectorPaperId: "",
    showPdfFrame: false,
  };

  const t = (k) => (I18N[STATE.lang] && I18N[STATE.lang][k]) || I18N.es[k] || k;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));

  function translateOutcome(raw) {
    if (STATE.lang === "en") return raw || t("no_data");
    const map = {
      "Supported": "Respaldada",
      "Partially supported": "Parcialmente respaldada",
      "Not supported": "No respaldada",
      "Cannot be assessed": "No se puede evaluar",
      "Accept": "Aceptar",
      "Minor revision": "Revisión menor",
      "Major revision": "Revisión mayor",
      "Reject": "Rechazar",
      "High": "Alta",
      "Medium": "Media",
      "Low": "Baja",
    };
    return map[raw] || raw || t("no_data");
  }

  function statusKind(raw) {
    const s = String(raw || "").toLowerCase();
    if (s.includes("partially") || s.includes("minor")) return "partial";
    if (s.includes("not supported") || s.includes("reject")) return "not";
    if (s.includes("cannot") || s.includes("major")) return "cannot";
    return "supported";
  }

  function iconSvg(kind) {
    if (kind === "supported") return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polyline points="20 6 9 17 4 12"/></svg>';
    if (kind === "partial") return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 0 0 18z" fill="currentColor"/></svg>';
    if (kind === "not") return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>';
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 0 1 5 1c0 1.5-2.5 2-2.5 3.5"/><circle cx="12" cy="17.5" r="0.8" fill="currentColor"/></svg>';
  }

  function badgeHtml(raw, customText = null) {
    const k = statusKind(raw);
    return `<span class="badge badge-${k}">${iconSvg(k)}<span>${esc(customText || translateOutcome(raw))}</span></span>`;
  }

  function showToast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove("show"), 2600);
  }

  function formatBytes(b) {
    if (b >= 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(1)} MB`;
    if (b >= 1024) return `${Math.round(b / 1024)} KB`;
    return `${b} B`;
  }

  function firstSentence(text) {
    const s = String(text || "").trim();
    if (!s) return t("no_data");
    const idx = s.search(/\.\s+/);
    return idx > 20 ? s.slice(0, idx + 1) : s;
  }

  function runQuery(runId = STATE.activeRunId) {
    return runId && runId !== "current" ? `?run=${encodeURIComponent(runId)}` : "";
  }

  async function fetchDashboard(force = false, runId = STATE.activeRunId) {
    if (!STATE.dashboardCache[runId] || force) {
      const res = await fetch(`/api/dashboard${runQuery(runId)}`);
      const payload = await res.json();
      STATE.dashboardCache[runId] = payload;
    }
    if (runId === STATE.activeRunId) {
      STATE.dashboard = STATE.dashboardCache[runId];
    }
    return STATE.dashboardCache[runId];
  }

  async function fetchFragments(paperId) {
    const cacheKey = `${STATE.activeRunId}:${paperId}`;
    if (!STATE.chunksCache[cacheKey]) {
      const res = await fetch(`/api/chunks/${encodeURIComponent(paperId)}${runQuery()}`);
      STATE.chunksCache[cacheKey] = res.ok ? (await res.json()).chunks || {} : {};
    }
    return STATE.chunksCache[cacheKey];
  }

  function formatRelativeTime(ts) {
    if (!ts) return "";
    const diff = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    if (diff < 60) return STATE.lang === "es" ? "ahora" : "now";
    if (diff < 3600) return `${Math.floor(diff / 60)}m`;
    if (diff < 86400) return `${Math.floor(diff / 3600)}h`;
    return new Date(ts * 1000).toLocaleDateString();
  }

  function renderHistorySidebar() {
    const box = document.getElementById("history-list");
    if (!box) return;
    if (!STATE.history.length) {
      box.innerHTML = `<div style="font-size:0.78rem;color:var(--muted);padding:6px;">${esc(t("empty_history"))}</div>`;
      return;
    }
    box.innerHTML = STATE.history.map((r, idx) => {
      const isActive = STATE.activeRunId === r.run_id || (STATE.activeRunId === "current" && idx === 0);
      const countLabel = `${r.papers_count || 0} ${r.papers_count === 1 ? "paper" : "papers"}`;
      return `
        <div class="history-item ${isActive ? "active" : ""}" data-run="${esc(r.run_id)}" role="button" tabindex="0">
          <div style="min-width:0;flex:1;">
            <div class="history-item-title">${esc(r.title || r.source || r.run_id)}</div>
            <div class="history-item-meta">${esc(countLabel)} · ${esc(formatRelativeTime(r.created_at))} · $${r.cost_usd ?? 0}</div>
          </div>
          <button class="history-del" data-del-run="${esc(r.run_id)}" type="button" title="Eliminar" aria-label="Eliminar">&times;</button>
        </div>
      `;
    }).join("");

    box.querySelectorAll(".history-item").forEach((el) => {
      const pick = () => selectRun(el.dataset.run);
      el.onclick = (e) => { if (!e.target.closest(".history-del")) pick(); };
      el.onkeydown = (e) => { if ((e.key === "Enter" || e.key === " ") && !e.target.closest(".history-del")) { e.preventDefault(); pick(); } };
    });
    box.querySelectorAll(".history-del").forEach((btn) => {
      btn.onclick = async (e) => {
        e.stopPropagation();
        const rid = btn.dataset.delRun;
        await fetch("/api/history/delete", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ run_id: rid }),
        });
        delete STATE.dashboardCache[rid];
        if (STATE.activeRunId === rid) STATE.activeRunId = "current";
        await fetchHistory(true);
        route();
      };
    });
  }

  async function fetchHistory(force = false) {
    if (!STATE.history.length || force) {
      try {
        const res = await fetch("/api/history");
        if (res.ok) {
          const j = await res.json();
          STATE.history = j.runs || [];
        }
      } catch (_) {}
    }
    renderHistorySidebar();
    // Prefetch top 3 runs in background for 0ms switching
    STATE.history.slice(0, 3).forEach((r, i) => {
      if (!STATE.dashboardCache[r.run_id]) {
        setTimeout(() => { void fetchDashboard(false, r.run_id); }, 100 + i * 80);
      }
    });
  }

  async function selectRun(runId) {
    STATE.activeRunId = runId;
    STATE.claimFilter = "";
    STATE.expandedClaims.clear();
    renderHistorySidebar();
    const dash = await fetchDashboard(false, runId);
    const papers = dash.papers || [];
    if (papers.length === 1) {
      location.hash = `#/paper/${encodeURIComponent(papers[0].paper_id)}`;
    } else if (location.hash === "#/inicio" || location.hash === "#/ejecucion") {
      location.hash = "#/coleccion";
    } else {
      route();
    }
  }

  function runSubnav(active) {
    return `
      <div class="no-print" style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:14px;">
        <a class="pill ${active === "coleccion" ? "active" : ""}" href="#/coleccion" style="text-decoration:none;">${esc(t("nav_collection"))}</a>
        <a class="pill ${active === "resumen" ? "active" : ""}" href="#/resumen" style="text-decoration:none;">${esc(t("nav_summary"))}</a>
        <a class="pill ${active === "metricas" ? "active" : ""}" href="#/metricas" style="text-decoration:none;">${esc(t("nav_metrics"))}</a>
      </div>
    `;
  }

  function setActiveNav(key) {
    document.querySelectorAll(".nav-link").forEach((a) => {
      a.classList.toggle("active", a.getAttribute("data-route") === key);
    });
  }

  // ---------------- 1 & 2. INICIO + VISTA PREVIA ----------------
  async function readAllDirectoryEntries(reader) {
    const all = [];
    while (true) {
      const batch = await new Promise((res, rej) => reader.readEntries(res, rej));
      if (!batch || batch.length === 0) break;
      all.push(...batch);
    }
    return all;
  }

  async function collectDroppedFiles(dt) {
    const collected = [];
    const entries = Array.from(dt.items || []).map((i) => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
    if (!entries.length) {
      return Array.from(dt.files || []).map((f) => ({ file: f, relativePath: f.webkitRelativePath || f.name }));
    }
    async function walk(entry, prefix) {
      if (entry.name === "__MACOSX" || entry.name === ".DS_Store" || entry.name.startsWith(".")) return;
      if (entry.isFile) {
        const file = await new Promise((res, rej) => entry.file(res, rej));
        collected.push({ file, relativePath: prefix ? `${prefix}/${file.name}` : file.name });
      } else if (entry.isDirectory) {
        const next = prefix ? `${prefix}/${entry.name}` : entry.name;
        for (const ch of await readAllDirectoryEntries(entry.createReader())) await walk(ch, next);
      }
    }
    for (const e of entries) await walk(e, "");
    return collected;
  }

  function xhrUpload(url, fd, onProg) {
    return new Promise((res, rej) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", url);
      xhr.upload.onprogress = (e) => { if (e.lengthComputable && onProg) onProg(Math.round((e.loaded / e.total) * 100)); };
      xhr.onload = () => {
        let p = {};
        try { p = JSON.parse(xhr.responseText || "{}"); } catch {}
        if (xhr.status >= 200 && xhr.status < 300) res(p);
        else rej(new Error(p.error || `HTTP ${xhr.status}`));
      };
      xhr.onerror = () => rej(new Error("Error de red"));
      xhr.send(fd);
    });
  }

  async function uploadWithRetry(url, makeFd, onProg, retries = 2) {
    let err;
    for (let i = 0; i <= retries; i++) {
      try { return await xhrUpload(url, makeFd(), onProg); }
      catch (e) { err = e; if (String(e.message).includes("MB")) break; }
    }
    throw err;
  }

  function updateUploadBar() {
    const box = document.getElementById("upload-prog");
    if (!box) return;
    const p = STATE.uploadProgress;
    if (!p.active) { box.innerHTML = ""; return; }
    const pct = p.total ? Math.round((p.done / p.total) * 100) : 0;
    box.innerHTML = `
      <div class="claim-card" style="margin-top:12px;">
        <div style="display:flex;justify-content:space-between;font-size:0.8rem;">
          <strong>Subiendo ${p.done} / ${p.total} archivos</strong><span>${pct}%</span>
        </div>
        <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
      </div>
    `;
  }

  async function handleUpload(items) {
    if (!items.length) return;
    const sessId = `sess_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
    if (items.length === 1 && items[0].file.name.toLowerCase().endsWith(".zip")) {
      const zf = items[0].file;
      STATE.uploadProgress = { active: true, done: 0, total: 1 };
      updateUploadBar();
      try {
        await uploadWithRetry("/api/upload-zip", () => {
          const fd = new FormData();
          fd.append("session_id", sessId);
          fd.append("zip_file", zf);
          return fd;
        }, null, 1);
        STATE.uploadProgress.active = false;
        await scanSession(sessId, STATE.autoStart);
      } catch (e) {
        STATE.uploadProgress.active = false;
        updateUploadBar();
        showToast(e.message);
      }
      return;
    }

    const filtered = items.filter(({ relativePath }) => !relativePath.split("/").some((p) => p === "__MACOSX" || p === ".DS_Store" || p.startsWith(".")));
    STATE.uploadProgress = { active: true, done: 0, total: filtered.length };
    updateUploadBar();
    let cursor = 0;
    async function worker() {
      while (cursor < filtered.length) {
        const { file, relativePath } = filtered[cursor++];
        try {
          await uploadWithRetry("/api/upload", () => {
            const fd = new FormData();
            fd.append("session_id", sessId);
            fd.append("relative_path", relativePath);
            fd.append("file", file);
            return fd;
          });
        } catch (e) {
          showToast(`${relativePath}: ${e.message}`);
        }
        STATE.uploadProgress.done++;
        updateUploadBar();
      }
    }
    await Promise.all([worker(), worker(), worker()]);
    STATE.uploadProgress.active = false;
    await scanSession(sessId, STATE.autoStart);
  }

  async function startAuditRun(sessionId, excludeList = [], dryRun = null, useCache = false) {
    const dash = await fetchDashboard();
    const effectiveDry = dryRun === null ? !Boolean(dash.has_api_key) : Boolean(dryRun);
    const res = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: sessionId,
        exclude_papers: excludeList,
        dry_run: effectiveDry,
        use_cache: Boolean(useCache),
        async: true,
      }),
    });
    const j = await res.json();
    if (!res.ok) { showToast(j.error || "Error"); return false; }
    STATE.activeRunId = "current";
    delete STATE.dashboardCache.current;
    STATE.chunksCache = {};
    location.hash = "#/ejecucion";
    return true;
  }

  async function scanSession(sessId, autoLaunch = false) {
    const res = await fetch(`/api/scan?session=${encodeURIComponent(sessId)}`);
    const json = await res.json();
    if (!res.ok) { showToast(json.error || "Error"); return; }
    STATE.scanResult = json;
    STATE.excludedPapers = new Set();
    if (autoLaunch && (json.valid_papers || 0) > 0) {
      await startAuditRun(sessId, []);
      return;
    }
    renderInicio();
  }

  async function renderInicio() {
    setActiveNav("inicio");
    const data = await fetchDashboard();
    const hasKey = Boolean(data.has_api_key);
    const scan = STATE.scanResult;

    let previewHtml = "";
    if (scan) {
      const visible = (scan.papers || []).filter((p) => !STATE.excludedPapers.has(p.id));
      const validCount = visible.filter((p) => p.valid).length;
      const meta = scan.collection_metadata || {};

      previewHtml = `
        <section class="card" style="margin-top:16px;">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
            <h2 class="editorial" style="margin:0;font-size:1.15rem;">Vista previa (${visible.length} artículos · ${formatBytes(scan.total_bytes || 0)})</h2>
            <span class="pill">Sesión: ${esc(scan.session)}</span>
          </div>
          ${(meta.files || []).length ? `<div class="notice" style="margin-bottom:12px;">Metadatos de colección: <strong>${esc(meta.files.join(", "))}</strong></div>` : ""}
          ${visible.length === 0 ? `
            <div class="notice">
              <strong>No se detectó ningún artículo con <code>paper.pdf</code>.</strong>
              <pre style="margin:8px 0 0;font-size:0.75rem;overflow-x:auto;">Mi_Coleccion/
├── README.md / sources.csv   (metadatos)
└── 01_Paper_Ejemplo/
    ├── paper.pdf             (obligatorio)
    ├── data/*.csv|xlsx|rda
    ├── supplements/*.pdf
    └── code/*.py|R</pre>
            </div>
          ` : visible.map((p) => `
            <div class="claim-card">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                <div>
                  <strong>${esc(p.id)}</strong>
                  <div style="font-size:0.8rem;color:var(--muted);">${esc(p.short_title)}</div>
                </div>
                <div style="display:flex;gap:8px;align-items:center;">
                  ${p.valid ? badgeHtml("Supported", "Listo") : badgeHtml("Not supported", "Sin paper.pdf")}
                  <button class="btn btn-sm btn-rm" data-pid="${esc(p.id)}" type="button">Quitar</button>
                </div>
              </div>
              <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:8px;">
                <span class="pill">📄 ${p.counts.paper} artículo</span>
                <span class="pill">📊 ${p.counts.data} datos</span>
                <span class="pill">📎 ${p.counts.supplement} supl.</span>
                <span class="pill">💻 ${p.counts.code} código</span>
                <span class="pill">${formatBytes(p.total_bytes || 0)}</span>
              </div>
              ${(p.warnings || []).map((w) => `<div class="notice" style="margin-top:8px;border-left:3px solid var(--amber);">⚠ ${esc(w)}</div>`).join("")}
            </div>
          `).join("")}
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin-top:14px;">
            <div style="display:flex;gap:14px;flex-wrap:wrap;font-size:0.8rem;">
              <label style="display:flex;align-items:center;gap:6px;cursor:pointer;"><input type="checkbox" id="in-dry" ${!hasKey ? "checked" : ""} /> ${esc(t("demo_mode"))}</label>
              <label style="display:flex;align-items:center;gap:6px;cursor:pointer;"><input type="checkbox" id="in-cache" /> ${esc(t("use_cache"))}</label>
            </div>
            <button class="btn btn-primary" id="btn-run-audit" type="button" ${validCount === 0 ? "disabled" : ""}>Auditar ${validCount} papers</button>
          </div>
        </section>
      `;
    }

    document.getElementById("app").innerHTML = `
      <section class="hero">
        <h1>${esc(t("tagline"))}</h1>
        <p>${esc(t("hero_sub"))}</p>
      </section>

      ${!hasKey ? `<div class="notice" style="margin-bottom:14px;border-left:3px solid var(--amber);">ⓘ ${esc(t("no_key_notice"))}</div>` : ""}

      <section class="card">
        <div class="dropzone" id="dz" tabindex="0">
          <div style="font-weight:600;">${esc(t("drop_hint"))}</div>
          <div style="font-size:0.8rem;color:var(--muted);margin-top:4px;">paper.pdf · data/*.csv|xlsx|rda · supplements/*.pdf · code/*.py</div>
          <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;margin-top:14px;">
            <button class="btn btn-primary" id="btn-folder" type="button">${esc(t("pick_folder"))}</button>
            <button class="btn" id="btn-zip" type="button">${esc(t("pick_zip"))}</button>
            <button class="btn" id="btn-sample" type="button">${esc(t("sample_btn"))}</button>
          </div>
          <label style="display:inline-flex;align-items:center;gap:6px;margin-top:12px;font-size:0.8rem;color:var(--muted);cursor:pointer;">
            <input type="checkbox" id="in-autostart" ${STATE.autoStart ? "checked" : ""} /> ${esc(t("auto_audit"))}
          </label>
          <input type="file" id="in-folder" webkitdirectory directory multiple hidden />
          <input type="file" id="in-zip" accept=".zip" hidden />
        </div>
        <div id="upload-prog"></div>

        <div class="steps-3">
          <div class="step-box"><strong>${esc(t("step1_t"))}</strong>${esc(t("step1_d"))}</div>
          <div class="step-box"><strong>${esc(t("step2_t"))}</strong>${esc(t("step2_d"))}</div>
          <div class="step-box"><strong>${esc(t("step3_t"))}</strong>${esc(t("step3_d"))}</div>
        </div>
      </section>

      ${previewHtml}
    `;

    const dz = document.getElementById("dz");
    const inF = document.getElementById("in-folder");
    const inZ = document.getElementById("in-zip");
    document.getElementById("btn-sample").onclick = () => scanSession("sample", false);
    document.getElementById("in-autostart").onchange = (e) => { STATE.autoStart = e.target.checked; };
    document.getElementById("btn-folder").onclick = () => inF.click();
    document.getElementById("btn-zip").onclick = () => inZ.click();
    inF.onchange = () => handleUpload(Array.from(inF.files || []).map((f) => ({ file: f, relativePath: f.webkitRelativePath || f.name })));
    inZ.onchange = () => handleUpload(Array.from(inZ.files || []).map((f) => ({ file: f, relativePath: f.name })));
    dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
    dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
    dz.addEventListener("drop", async (e) => {
      e.preventDefault(); dz.classList.remove("dragover");
      handleUpload(await collectDroppedFiles(e.dataTransfer));
    });
    document.querySelectorAll(".btn-rm").forEach((b) => {
      b.onclick = () => { STATE.excludedPapers.add(b.dataset.pid); renderInicio(); };
    });
    const runBtn = document.getElementById("btn-run-audit");
    if (runBtn) {
      runBtn.onclick = () => startAuditRun(
        scan.session,
        Array.from(STATE.excludedPapers),
        Boolean(document.getElementById("in-dry")?.checked),
        Boolean(document.getElementById("in-cache")?.checked),
      );
    }
  }

  // ---------------- 3. EJECUCIÓN ----------------
  async function renderEjecucion() {
    setActiveNav("ejecucion");
    clearInterval(STATE.statusTimer);
    const stages = ["Leer", "Analizar datos", "Revisar código", "Verificar afirmaciones", "Redactar informe", "Verificar citas"];

    const draw = async () => {
      const [sRes, dash] = await Promise.all([fetch("/api/status"), fetchDashboard(true)]);
      const st = await sRes.json();
      const m = dash.metrics || {};
      const rows = Object.entries(st.paper_statuses || {});

      document.getElementById("app").innerHTML = `
        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
            <h2 class="editorial" style="margin:0;">${esc(t("nav_run"))} · ${esc(st.mode || "idle")}</h2>
            <span style="font-size:0.84rem;color:var(--muted);">${st.completed_papers || 0}/${st.total_papers || 0} · ${st.elapsed_seconds || 0}s · ${m.input_tokens ?? 0} tok · $${m.cost_usd ?? 0}</span>
          </div>
          <div class="progress-track"><div class="progress-fill" style="width:${st.progress_pct || 0}%"></div></div>
          ${st.last_error ? `<div class="notice" style="color:var(--red);margin-bottom:10px;">${esc(st.last_error)}</div>` : ""}
          ${rows.length === 0 ? `<div class="notice">No hay ninguna ejecución activa. <a href="#/coleccion">${esc(t("nav_collection"))}</a></div>` : rows.map(([pid, pSt]) => {
            const done = pSt === "done";
            const ready = (dash.papers || []).find((p) => p.paper_id === pid);
            const isCont = ready && (ready.recommendation_rationale || "").includes("fallback");
            return `
              <div class="claim-card">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                  <strong>${esc(pid)}</strong>
                  <div style="display:flex;gap:8px;align-items:center;">
                    ${isCont ? `<span class="badge badge-partial">${esc(t("contingency_badge"))}</span>` : ""}
                    ${done ? `<a class="btn btn-sm btn-primary" href="#/paper/${encodeURIComponent(pid)}">Abrir informe</a>` : `<span class="pill active">${esc(pSt)}</span>`}
                  </div>
                </div>
                <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;">
                  ${stages.map((s, idx) => `<span class="pill ${done ? "done" : (idx <= 2 ? "active" : "")}">${esc(s)}</span>`).join("")}
                </div>
              </div>
            `;
          }).join("")}
        </div>
      `;
      if (!st.running) {
        clearInterval(STATE.statusTimer);
        if (st.last_run_id) {
          STATE.activeRunId = st.last_run_id;
          STATE.dashboardCache[st.last_run_id] = dash;
        }
        void fetchHistory(true);
      }
    };
    await draw();
    STATE.statusTimer = setInterval(draw, 1000);
  }

  // ---------------- 4. COLECCIÓN ----------------
  async function renderColeccion() {
    setActiveNav("coleccion");
    const data = await fetchDashboard(false);
    const papers = data.papers || [];
    const m = data.metrics || {};
    const stats = m.grounding_stats || {};
    let claimsTotal = 0, citTot = 0, citVer = 0;
    papers.forEach((p) => { claimsTotal += (p.evidence_check || []).length; });
    Object.values(stats).forEach((s) => { citTot += s.total_citations || 0; citVer += s.verified_citations || 0; });
    const verPct = citTot ? `${((citVer / citTot) * 100).toFixed(1)}%` : "100%";

    const q = STATE.filters.q.toLowerCase();
    const filtered = papers.filter((p) => {
      if (q && !p.paper_id.toLowerCase().includes(q)) return false;
      if (STATE.filters.rec && p.recommendation !== STATE.filters.rec) return false;
      if (STATE.filters.verdict && !(p.evidence_check || []).some((c) => c.verdict === STATE.filters.verdict)) return false;
      return true;
    });

    document.getElementById("app").innerHTML = `
      ${runSubnav("coleccion")}
      <p style="font-family:var(--font-serif);font-style:italic;color:var(--muted);margin:0 0 14px;">“${esc(t("tagline"))}”</p>
      <div class="kpi-grid">
        <div class="card"><div class="kpi-label">${esc(t("kpi_papers"))}</div><div class="kpi-value">${papers.length}</div></div>
        <div class="card"><div class="kpi-label">${esc(t("kpi_claims"))}</div><div class="kpi-value">${claimsTotal}</div></div>
        <div class="card"><div class="kpi-label">${esc(t("kpi_verified"))}</div><div class="kpi-value">${verPct}</div></div>
        <div class="card"><div class="kpi-label">${esc(t("kpi_time_cost"))}</div><div class="kpi-value">${m.elapsed_seconds ?? "-"}s · $${m.cost_usd ?? 0}</div></div>
      </div>

      <div class="card">
        <div class="filter-bar">
          <input class="input" id="flt-q" placeholder="${esc(t("search_ph"))}" value="${esc(STATE.filters.q)}" />
          <select class="select" id="flt-rec">
            <option value="">${esc(t("all_recs"))}</option>
            ${["Accept", "Minor revision", "Major revision", "Reject"].map((r) => `<option value="${r}" ${STATE.filters.rec === r ? "selected" : ""}>${esc(translateOutcome(r))}</option>`).join("")}
          </select>
          <select class="select" id="flt-ver">
            <option value="">${esc(t("all_verdicts"))}</option>
            ${["Supported", "Partially supported", "Not supported", "Cannot be assessed"].map((v) => `<option value="${v}" ${STATE.filters.verdict === v ? "selected" : ""}>${esc(translateOutcome(v))}</option>`).join("")}
          </select>
        </div>

        ${papers.length === 0 ? `<div class="notice">${esc(t("no_data"))} · <a href="#/inicio">${esc(t("nav_home"))}</a></div>` : `
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>${esc(t("col_paper"))}</th><th>${esc(t("col_rec"))}</th><th>${esc(t("col_conf"))}</th><th>${esc(t("col_verdicts"))}</th></tr></thead>
              <tbody>
                ${filtered.map((p) => {
                  const checks = p.evidence_check || [];
                  const cnt = { supported: 0, partial: 0, not: 0, cannot: 0 };
                  checks.forEach((c) => { cnt[statusKind(c.verdict)]++; });
                  const tot = Math.max(checks.length, 1);
                  return `
                    <tr tabindex="0" data-pid="${esc(p.paper_id)}">
                      <td><strong>${esc(p.paper_id)}</strong></td>
                      <td>${badgeHtml(p.recommendation)}</td>
                      <td>${esc(translateOutcome(p.confidence))}</td>
                      <td>
                        <div style="display:flex;align-items:center;gap:8px;">
                          <div class="stacked-bar">
                            <div class="sb-sup" style="width:${(cnt.supported / tot) * 100}%"></div>
                            <div class="sb-par" style="width:${(cnt.partial / tot) * 100}%"></div>
                            <div class="sb-not" style="width:${(cnt.not / tot) * 100}%"></div>
                            <div class="sb-can" style="width:${(cnt.cannot / tot) * 100}%"></div>
                          </div>
                          <span style="font-size:0.75rem;color:var(--muted);">${checks.length}</span>
                        </div>
                      </td>
                    </tr>
                  `;
                }).join("")}
              </tbody>
            </table>
          </div>
        `}
      </div>
    `;

    document.getElementById("flt-q").oninput = (e) => { STATE.filters.q = e.target.value; renderColeccion(); };
    document.getElementById("flt-rec").onchange = (e) => { STATE.filters.rec = e.target.value; renderColeccion(); };
    document.getElementById("flt-ver").onchange = (e) => { STATE.filters.verdict = e.target.value; renderColeccion(); };
    document.querySelectorAll("tr[data-pid]").forEach((tr) => {
      const go = () => { location.hash = `#/paper/${encodeURIComponent(tr.dataset.pid)}`; };
      tr.onclick = go;
      tr.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } };
    });
  }

  // ---------------- 5. INFORME DEL PAPER (VISTA ESTRELLA) ----------------
  async function renderPaper(paperId) {
    setActiveNav("coleccion");
    const data = await fetchDashboard();
    const paper = (data.papers || []).find((p) => p.paper_id === paperId);
    if (!paper) {
      document.getElementById("app").innerHTML = `<div class="card"><p>${esc(t("no_data"))}</p><a class="btn" href="#/coleccion">${esc(t("back_collection"))}</a></div>`;
      return;
    }

    void fetchFragments(paperId);
    const allChecks = paper.evidence_check || [];
    const cnt = { supported: 0, partial: 0, not: 0, cannot: 0 };
    allChecks.forEach((c) => { cnt[statusKind(c.verdict)]++; });
    const filteredChecks = STATE.claimFilter ? allChecks.filter((c) => c.verdict === STATE.claimFilter) : allChecks;

    const dc = paper.data_and_code_check || {};
    const rg = paper.reporting_gaps || {};

    document.getElementById("app").innerHTML = `
      <div class="card" style="margin-bottom:20px;">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;">
          <div>
            <a href="#/coleccion" class="no-print" style="font-size:0.8rem;color:var(--accent);text-decoration:none;font-weight:600;">${esc(t("back_collection"))}</a>
            <h1 class="editorial" style="margin:6px 0 6px;font-size:1.55rem;">${esc(paper.paper_id)}</h1>
            <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
              ${badgeHtml(paper.recommendation)}
              <span class="pill">${esc(t("col_conf"))}: ${esc(translateOutcome(paper.confidence))}</span>
            </div>
          </div>
          <div class="no-print" style="display:flex;gap:6px;flex-wrap:wrap;">
            <a class="btn btn-sm" href="/api/export/${encodeURIComponent(paperId)}.md${esc(runQuery())}">${esc(t("download_md"))}</a>
            <a class="btn btn-sm" href="/api/export/${encodeURIComponent(paperId)}.json${esc(runQuery())}">${esc(t("download_json"))}</a>
            <button class="btn btn-sm" id="btn-copy-link" type="button">${esc(t("copy_link"))}</button>
            <button class="btn btn-sm" id="btn-print" type="button">${esc(t("print_btn"))}</button>
          </div>
        </div>
      </div>

      <div class="dossier-layout">
        <aside class="card dossier-toc">
          <button class="btn btn-sm toc-toggle" id="toc-toggle" type="button">${esc(t("toc_btn"))} <span>▾</span></button>
          <nav class="toc-list" id="toc-list" aria-label="Secciones del informe">
            ${[1, 2, 3, 4, 5, 6, 7].map((n) => `<a class="toc-link ${n === 1 ? "active" : ""}" href="#sec-${n}">${n}. ${esc(t(`s${n}`))}</a>`).join("")}
          </nav>
        </aside>

        <article class="prose" style="display:flex;flex-direction:column;gap:18px;">
          <div class="essentials-box">
            <strong>${esc(t("essentials_title"))}:</strong> ${esc(translateOutcome(paper.recommendation))} (${esc(translateOutcome(paper.confidence))}).<br/>
            ${cnt.supported} respaldadas · ${cnt.partial} parciales · ${cnt.not} no respaldadas · ${cnt.cannot} no evaluables.<br/>
            <span style="color:var(--muted);">${esc(firstSentence(paper.recommendation_rationale))}</span>
          </div>

          <section class="card dossier-sec" id="sec-1">
            <h2 class="editorial">1. ${esc(t("s1"))}</h2>
            <p>${esc(paper.summary || t("no_data"))}</p>
          </section>

          <section class="card dossier-sec" id="sec-2">
            <h2 class="editorial">2. ${esc(t("s2"))}</h2>
            <ol>${(paper.main_claims || []).map((c) => `<li>${esc(c)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ol>
          </section>

          <section class="card dossier-sec" id="sec-3">
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
              <h2 class="editorial" style="margin:0;">3. ${esc(t("s3"))}</h2>
              <select class="select no-print" id="claim-flt" aria-label="Filtrar afirmaciones">
                <option value="">${esc(t("all_verdicts"))}</option>
                ${["Supported", "Partially supported", "Not supported", "Cannot be assessed"].map((v) => `<option value="${v}" ${STATE.claimFilter === v ? "selected" : ""}>${esc(translateOutcome(v))}</option>`).join("")}
              </select>
            </div>
            ${filteredChecks.map((c, idx) => {
              const isOpen = STATE.expandedClaims.has(c.claim_number);
              const cits = (c.citations || []).map((cit, cIdx) => `
                <button class="cit-chip" type="button" data-cnum="${c.claim_number}" data-cidx="${cIdx}">
                  <span>${cit.verified ? "✓" : "?"}</span>
                  <span>${esc(cit.source_file)} · ${esc(cit.location)}</span>
                </button>
              `).join("");
              const summaryText = firstSentence(c.rationale);
              const fullText = String(c.rationale || t("no_data")).trim();
              return `
                <div class="claim-card ${STATE.focusedClaim === idx ? "focused" : ""}" id="claim-${idx}" data-idx="${idx}">
                  <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                    <strong>#${c.claim_number}</strong>
                    ${badgeHtml(c.verdict)}
                  </div>
                  <p style="margin:6px 0;">${esc(c.claim_text)}</p>
                  <p style="margin:4px 0;font-size:0.86rem;color:var(--muted);">${esc(isOpen ? fullText : summaryText)}</p>
                  ${c.verdict === "Cannot be assessed" ? `<div class="notice" style="margin-top:8px;">ⓘ ${esc(t("cannot_explain"))}</div>` : ""}
                  <div class="no-print" style="margin-top:8px;">
                    <button class="btn btn-sm btn-exp" data-cnum="${c.claim_number}" type="button">
                      ${isOpen ? esc(t("collapse_details")) : `${esc(t("expand_details"))} (${(c.citations || []).length})`}
                    </button>
                  </div>
                  <div style="display:${isOpen ? "block" : "none"};margin-top:10px;padding-top:10px;border-top:1px solid var(--border);font-size:0.86rem;">
                    <div>${cits || `<span style="color:var(--muted);">${esc(t("no_data"))}</span>`}</div>
                  </div>
                </div>
              `;
            }).join("")}
          </section>

          <section class="card dossier-sec" id="sec-4">
            <h2 class="editorial">4. ${esc(t("s4"))}</h2>
            <div><strong>${esc(t("ver_ok"))}:</strong><ul>${(dc.verified || []).map((x) => `<li>${esc(x)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ul></div>
            <div><strong>${esc(t("ver_fail"))}:</strong><ul>${(dc.failed || []).map((x) => `<li>${esc(x)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ul></div>
            <div><strong>${esc(t("ver_no"))}:</strong><ul>${(dc.could_not_run || []).map((x) => `<li>${esc(x)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ul></div>
          </section>

          <section class="card dossier-sec" id="sec-5">
            <h2 class="editorial">5. ${esc(t("s5"))}</h2>
            <div class="two-col">
              <div class="col-problem">
                <strong>${esc(t("problems_found"))}</strong>
                <ul>${(rg.documented_problems || []).map((x) => {
                  const s = String(x || "");
                  const isCrit = /^\[critic\]\s*/i.test(s);
                  const clean = isCrit ? s.replace(/^\[critic\]\s*/i, "") : s;
                  const tag = isCrit ? `<span class="pill" style="margin-right:6px;">${STATE.lang === "es" ? "Revisión crítica" : "Critical check"}</span>` : "";
                  return `<li>${tag}${esc(clean)}</li>`;
                }).join("") || `<li>${esc(t("no_data"))}</li>`}</ul>
              </div>
              <div class="col-missing">
                <strong>${esc(t("missing_info"))}</strong>
                <ul>${(rg.missing_information || []).map((x) => `<li>${esc(x)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ul>
              </div>
            </div>
          </section>

          <section class="card dossier-sec" id="sec-6">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
              <h2 class="editorial" style="margin:0;">6. ${esc(t("s6"))}</h2>
              <button class="btn btn-sm no-print" id="btn-copy-q" type="button">${esc(t("copy_all"))}</button>
            </div>
            <ol>${(paper.questions_for_authors || []).map((q) => `<li>${esc(q)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ol>
          </section>

          <section class="card dossier-sec" id="sec-7">
            <h2 class="editorial">7. ${esc(t("s7"))}</h2>
            <div style="margin-bottom:8px;">${badgeHtml(paper.recommendation)} <span class="pill">${esc(translateOutcome(paper.confidence))}</span></div>
            <p>${esc(paper.recommendation_rationale || t("no_data"))}</p>
          </section>
        </article>
      </div>
    `;

    document.getElementById("toc-toggle").onclick = () => document.getElementById("toc-list").classList.toggle("collapsed");
    document.getElementById("btn-copy-link").onclick = () => { navigator.clipboard?.writeText(location.href); showToast("Enlace copiado"); };
    document.getElementById("btn-print").onclick = () => window.print();
    document.getElementById("btn-copy-q").onclick = () => { navigator.clipboard?.writeText((paper.questions_for_authors || []).join("\n")); showToast("Preguntas copiadas"); };
    document.getElementById("claim-flt").onchange = (e) => { STATE.claimFilter = e.target.value; renderPaper(paperId); };

    document.querySelectorAll(".btn-exp").forEach((b) => {
      b.onclick = () => {
        const num = Number(b.dataset.cnum);
        if (STATE.expandedClaims.has(num)) STATE.expandedClaims.delete(num);
        else STATE.expandedClaims.add(num);
        renderPaper(paperId);
      };
    });

    document.querySelectorAll(".cit-chip").forEach((b) => {
      b.onclick = () => {
        const claim = allChecks.find((c) => c.claim_number === Number(b.dataset.cnum));
        openInspector(paperId, claim?.citations || [], Number(b.dataset.cidx));
      };
    });

    const obs = new IntersectionObserver((entries) => {
      entries.forEach((en) => {
        if (en.isIntersecting) {
          document.querySelectorAll(".toc-link").forEach((l) => l.classList.toggle("active", l.getAttribute("href") === `#${en.target.id}`));
        }
      });
    }, { rootMargin: "-20% 0px -65% 0px" });
    document.querySelectorAll(".dossier-sec").forEach((s) => obs.observe(s));
  }

  // ---------------- 6. INSPECTOR DE EVIDENCIA ----------------
  async function openInspector(paperId, cits, idx) {
    STATE.inspectorPaperId = paperId;
    STATE.inspectorList = cits || [];
    STATE.inspectorIdx = idx || 0;
    STATE.showPdfFrame = false;
    await renderInspector();
    document.getElementById("drawer-backdrop").classList.add("open");
    document.getElementById("evidence-drawer").classList.add("open");
  }

  function closeInspector() {
    document.getElementById("drawer-backdrop").classList.remove("open");
    document.getElementById("evidence-drawer").classList.remove("open");
  }

  async function renderInspector() {
    const cit = STATE.inspectorList[STATE.inspectorIdx];
    document.getElementById("cit-counter").textContent = `${STATE.inspectorIdx + 1} / ${Math.max(STATE.inspectorList.length, 1)}`;
    if (!cit) {
      document.getElementById("drawer-body").innerHTML = `<div class="notice">${esc(t("no_data"))}</div>`;
      return;
    }
    const frags = await fetchFragments(STATE.inspectorPaperId);
    const frag = frags[cit.chunk_id];
    let highlighted = esc(frag ? frag.text : "");
    const qEsc = esc(cit.evidence_quote);
    const pos = highlighted.toLowerCase().indexOf(qEsc.toLowerCase());
    if (pos !== -1 && qEsc) {
      highlighted = `${highlighted.slice(0, pos)}<mark>${highlighted.slice(pos, pos + qEsc.length)}</mark>${highlighted.slice(pos + qEsc.length)}`;
    }
    const pdfPage = cit.pdf_page || frag?.page || 1;
    const isPdf = (cit.source_file || "").toLowerCase().endsWith(".pdf");
    const fileUrl = `/api/file/${encodeURIComponent(STATE.inspectorPaperId)}/${cit.source_file.split("/").map(encodeURIComponent).join("/")}#page=${pdfPage}`;

    document.getElementById("drawer-body").innerHTML = `
      <div style="margin-bottom:12px;">${cit.verified ? badgeHtml("Supported", t("verified_seal")) : badgeHtml("Not supported", t("unverified_seal"))}</div>
      <div class="claim-card" style="font-size:0.8rem;">
        <div><strong>Artículo:</strong> ${esc(STATE.inspectorPaperId)}</div>
        <div><strong>Archivo:</strong> ${esc(cit.source_file)}</div>
        <div><strong>Sección:</strong> ${esc(frag?.section || t("no_data"))}</div>
        <div><strong>Página:</strong> PDF p. ${esc(pdfPage)}${cit.printed_page ? ` · imp. ${esc(cit.printed_page)}` : ""}</div>
        <div><strong>Figura/Tabla:</strong> ${esc(cit.figure_table || t("no_data"))}</div>
        <div><strong>Línea/Celda:</strong> ${cit.line_start ? `L${cit.line_start}–L${cit.line_end || cit.line_start}` : esc(cit.chunk_id)}</div>
      </div>
      <div class="evidence-box">${highlighted || esc(t("no_data"))}</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;">
        ${isPdf ? `<button class="btn btn-primary btn-sm" id="btn-pdf" type="button">${esc(t("open_pdf"))} ${pdfPage}</button>` : ""}
        <button class="btn btn-sm" id="btn-ref" type="button">${esc(t("copy_ref"))}</button>
      </div>
      ${STATE.showPdfFrame && isPdf ? `<iframe class="pdf-frame" src="${fileUrl}" title="PDF p.${pdfPage}"></iframe>` : ""}
    `;
    const pdfBtn = document.getElementById("btn-pdf");
    if (pdfBtn) pdfBtn.onclick = () => { STATE.showPdfFrame = true; renderInspector(); };
    document.getElementById("btn-ref").onclick = () => {
      navigator.clipboard?.writeText(`${STATE.inspectorPaperId} | ${cit.source_file} (${cit.location}): "${cit.evidence_quote}"`);
      showToast("Referencia copiada");
    };
  }

  // ---------------- 7. RESUMEN DE COLECCIÓN ----------------
  async function renderResumen() {
    setActiveNav("resumen");
    const data = await fetchDashboard();
    const cs = data.collection_summary || {};
    const papers = data.papers || [];

    document.getElementById("app").innerHTML = `
      ${runSubnav("resumen")}
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:16px;">
        <h1 class="editorial" style="margin:0;">${esc(t("nav_summary"))}</h1>
        <div style="display:flex;gap:8px;">
          <a class="btn btn-sm" href="/api/export/collection.md${esc(runQuery())}">${esc(t("download_md"))}</a>
          <a class="btn btn-sm" href="/api/export/collection.json${esc(runQuery())}">${esc(t("download_json"))}</a>
        </div>
      </div>

      <div style="display:grid;gap:16px;">
        <section class="card">
          <h2 class="editorial">${esc(t("conflicts_title"))}</h2>
          <div class="two-col">
            ${(cs.conflicting_findings || []).length ? cs.conflicting_findings.map((x) => `<div class="claim-card">${esc(x)}</div>`).join("") : `<div class="notice">${esc(t("no_data"))}</div>`}
          </div>
        </section>

        <section class="card">
          <h2 class="editorial">${esc(t("shared_title"))}</h2>
          <ul>${(cs.shared_data_studies || []).map((x) => `<li>${esc(x)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ul>
          <div class="table-wrap" style="margin-top:12px;">
            <table class="data-table">
              <thead><tr><th>${esc(t("col_paper"))}</th><th>${esc(t("col_rec"))}</th><th>${esc(t("problems_found"))}</th></tr></thead>
              <tbody>
                ${papers.map((p) => `
                  <tr data-pid="${esc(p.paper_id)}">
                    <td><strong>${esc(p.paper_id)}</strong></td>
                    <td>${badgeHtml(p.recommendation)}</td>
                    <td>${(p.reporting_gaps?.documented_problems || []).length}</td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
        </section>

        <section class="card">
          <h2 class="editorial">${esc(t("further_title"))}</h2>
          <ol>${(cs.further_evidence_needed || []).map((x) => `<li>${esc(x)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ol>
        </section>
      </div>
    `;
    document.querySelectorAll("tr[data-pid]").forEach((tr) => {
      tr.onclick = () => { location.hash = `#/paper/${encodeURIComponent(tr.dataset.pid)}`; };
    });
  }

  // ---------------- 8. MÉTRICAS ----------------
  async function renderMetricas() {
    setActiveNav("metricas");
    const data = await fetchDashboard(false);
    const m = data.metrics || {};
    const perPaper = m.per_paper_seconds || {};
    const stats = m.grounding_stats || {};

    document.getElementById("app").innerHTML = `
      ${runSubnav("metricas")}
      <div class="kpi-grid">
        <div class="card"><div class="kpi-label">Modelo</div><div class="kpi-value" style="font-size:1rem;">${esc(m.model || m.mode || "-")}</div></div>
        <div class="card"><div class="kpi-label">Proveedor</div><div class="kpi-value" style="font-size:1rem;">${esc(m.provider || "Offline")}</div></div>
        <div class="card"><div class="kpi-label">Tokens (Entrada / Salida)</div><div class="kpi-value" style="font-size:1rem;">${m.input_tokens ?? 0} / ${m.output_tokens ?? 0}</div></div>
        <div class="card"><div class="kpi-label">Costo / Caché</div><div class="kpi-value" style="font-size:1rem;">$${m.cost_usd ?? 0} · ${m.cache_hits ?? 0} hits</div></div>
      </div>
      <div class="card">
        <h2 class="editorial">Detalle por artículo</h2>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>${esc(t("col_paper"))}</th><th>Tiempo</th><th>Tasa de citas verificadas</th></tr></thead>
            <tbody>
              ${Object.keys(stats).map((pid) => {
                const s = stats[pid];
                const g = s.total_citations ? `${s.verified_citations}/${s.total_citations} (${Math.round(s.grounding_rate * 100)}%)` : "100%";
                return `<tr data-pid="${esc(pid)}"><td><strong>${esc(pid)}</strong></td><td>${perPaper[pid] ?? "-"}s</td><td>${g}</td></tr>`;
              }).join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;
    document.querySelectorAll("tr[data-pid]").forEach((tr) => {
      tr.onclick = () => { location.hash = `#/paper/${encodeURIComponent(tr.dataset.pid)}`; };
    });
  }

  // ---------------- ROUTER & CONTROLS ----------------
  function route() {
    clearInterval(STATE.statusTimer);
    closeInspector();
    const h = location.hash || "#/inicio";
    if (h === "#/inicio" || h === "#/upload") renderInicio();
    else if (h === "#/ejecucion" || h === "#/run") renderEjecucion();
    else if (h === "#/resumen" || h === "#/summary") renderResumen();
    else if (h === "#/metricas" || h === "#/metrics") renderMetricas();
    else if (h.startsWith("#/paper/")) renderPaper(decodeURIComponent(h.slice("#/paper/".length)));
    else renderColeccion();
  }

  function applyTheme() {
    document.documentElement.setAttribute("data-theme", STATE.theme);
    document.getElementById("theme-toggle").textContent = STATE.theme === "dark" ? "☀ Claro" : "🌙 Oscuro";
  }

  function applyI18n() {
    document.documentElement.lang = STATE.lang;
    document.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.getAttribute("data-i18n")); });
    document.getElementById("lang-toggle").textContent = STATE.lang === "es" ? "ES / EN" : "EN / ES";
  }

  document.getElementById("theme-toggle").onclick = () => {
    STATE.theme = STATE.theme === "dark" ? "light" : "dark";
    localStorage.setItem("pa_theme", STATE.theme);
    applyTheme();
  };
  document.getElementById("lang-toggle").onclick = () => {
    STATE.lang = STATE.lang === "es" ? "en" : "es";
    localStorage.setItem("pa_lang", STATE.lang);
    applyI18n();
    route();
  };
  document.getElementById("drawer-close").onclick = closeInspector;
  document.getElementById("drawer-backdrop").onclick = closeInspector;
  document.getElementById("cit-prev").onclick = () => {
    if (STATE.inspectorIdx > 0) { STATE.inspectorIdx--; STATE.showPdfFrame = false; renderInspector(); }
  };
  document.getElementById("cit-next").onclick = () => {
    if (STATE.inspectorIdx < STATE.inspectorList.length - 1) { STATE.inspectorIdx++; STATE.showPdfFrame = false; renderInspector(); }
  };

  window.addEventListener("scroll", () => {
    const bar = document.getElementById("reading-progress");
    if (!bar) return;
    const h = document.documentElement.scrollHeight - window.innerHeight;
    bar.style.width = h > 0 ? `${Math.min(100, Math.round((window.scrollY / h) * 100))}%` : "0%";
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { closeInspector(); return; }
    if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
    if (e.key === "j" || e.key === "k") {
      const cards = Array.from(document.querySelectorAll(".claim-card[data-idx]"));
      if (!cards.length) return;
      STATE.focusedClaim = Math.max(0, Math.min(cards.length - 1, STATE.focusedClaim + (e.key === "j" ? 1 : -1)));
      cards.forEach((c, i) => c.classList.toggle("focused", i === STATE.focusedClaim));
      cards[STATE.focusedClaim].scrollIntoView({ behavior: "smooth", block: "center" });
    }
  });

  document.getElementById("sidebar-toggle").onclick = () => {
    document.getElementById("history-sidebar")?.classList.toggle("collapsed");
  };
  document.getElementById("btn-new-audit").onclick = () => {
    STATE.scanResult = null;
    location.hash = "#/inicio";
  };

  window.addEventListener("hashchange", route);
  applyTheme();
  applyI18n();
  void fetchHistory();
  route();
})();

