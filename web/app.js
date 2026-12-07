/* PaperAudit Vanilla JS SPA — Hash Routing, ES/EN i18n, Live Status, PDF Inspector */
(() => {
  "use strict";

  const I18N = {
    es: {
      nav_upload: "Subir",
      nav_run: "Ejecución",
      nav_collection: "Panorama",
      nav_summary: "Resumen",
      nav_metrics: "Métricas",
      inspector_title: "Inspector de evidencia",
      disclaimer: "Los veredictos son apoyo a la revisión humana.",
      hero_title: "Cada hallazgo, rastreable a su fuente",
      hero_sub: "Sube una colección científica (ZIP o archivos), verifica cifras contra datos y código, y audita cada afirmación con citas literales comprobadas.",
      drop_hint: "Arrastra un archivo ZIP o selecciona los archivos del paper",
      audit_btn: "Auditar colección",
      sample_btn: "Usar colección de ejemplo",
      demo_mode: "Modo demo (sin API key)",
      no_key_notice: "No se detectó GEMINI_API_KEY en el servidor. Se activó el modo demo offline (--dry-run) automáticamente.",
      missing_pdf_warn: "Falta paper.pdf: puedes subirlo o ejecutar igual (se marcarán las brechas).",
      kpi_papers: "Papers revisados",
      kpi_claims: "Afirmaciones evaluadas",
      kpi_grounding: "Citas verificadas",
      kpi_time: "Tiempo total",
      kpi_cost: "Costo total",
      search_ph: "Buscar paper...",
      all_recs: "Todas las recomendaciones",
      all_verdicts: "Todos los veredictos",
      col_paper: "Paper",
      col_rec: "Recomendación",
      col_conf: "Confianza",
      col_verdicts: "Veredictos",
      back_collection: "← Volver al Panorama",
      download_md: "Descargar .md",
      download_json: "Descargar .json",
      copy_link: "Copiar enlace",
      copy_questions: "Copiar preguntas",
      open_pdf: "Abrir PDF en la página",
      copy_ref: "Copiar referencia",
      verified_seal: "Verificada: cita literal encontrada en la fuente",
      unverified_seal: "No verificada: cita no encontrada literalmente",
      sec_summary: "Resumen",
      sec_claims: "Afirmaciones principales",
      sec_evidence: "Verificación de evidencias",
      sec_data: "Verificación de datos y código",
      sec_gaps: "Problemas de documentación",
      sec_questions: "Preguntas para los autores",
      sec_rec: "Recomendación",
      problems_found: "Problemas encontrados",
      missing_info: "Información faltante",
      verified_lbl: "Verificado",
      failed_lbl: "Falló",
      not_run_lbl: "No se pudo ejecutar",
      conflicts_title: "Resultados contradictorios",
      shared_title: "Datos compartidos (matriz entre papers)",
      further_title: "Evidencia adicional necesaria",
      no_data: "No disponible",
      empty_papers: "Aún no hay informes generados. Sube un paper o usa la colección de ejemplo.",
      cannot_explain: "No se pudo evaluar porque falta evidencia verificable en la colección provista.",
      contingency_badge: "Informe de contingencia generado",
    },
    en: {
      nav_upload: "Upload",
      nav_run: "Progress",
      nav_collection: "Collection",
      nav_summary: "Summary",
      nav_metrics: "Metrics",
      inspector_title: "Evidence Inspector",
      disclaimer: "Verdicts support human peer review; they do not replace expert judgment.",
      hero_title: "Every finding, traceable to its source",
      hero_sub: "Upload a scientific collection (ZIP or files), cross-check figures against data and code, and audit every claim with verified literal citations.",
      drop_hint: "Drop a ZIP archive or select paper files",
      audit_btn: "Audit collection",
      sample_btn: "Use sample collection",
      demo_mode: "Demo mode (no API key)",
      no_key_notice: "No GEMINI_API_KEY detected on server. Offline demo mode (--dry-run) enabled automatically.",
      missing_pdf_warn: "Missing paper.pdf: you can upload it or still run (gaps will be flagged).",
      kpi_papers: "Papers reviewed",
      kpi_claims: "Claims evaluated",
      kpi_grounding: "Verified citations",
      kpi_time: "Total time",
      kpi_cost: "Total cost",
      search_ph: "Search paper...",
      all_recs: "All recommendations",
      all_verdicts: "All verdicts",
      col_paper: "Paper",
      col_rec: "Recommendation",
      col_conf: "Confidence",
      col_verdicts: "Verdicts",
      back_collection: "← Back to Collection",
      download_md: "Download .md",
      download_json: "Download .json",
      copy_link: "Copy link",
      copy_questions: "Copy questions",
      open_pdf: "Open PDF at page",
      copy_ref: "Copy reference",
      verified_seal: "Verified: literal quote matched in source",
      unverified_seal: "Unverified: literal quote not found",
      sec_summary: "Summary",
      sec_claims: "Main claims",
      sec_evidence: "Evidence check",
      sec_data: "Data & code check",
      sec_gaps: "Reporting gaps",
      sec_questions: "Questions for authors",
      sec_rec: "Recommendation",
      problems_found: "Documented problems",
      missing_info: "Missing information",
      verified_lbl: "Verified",
      failed_lbl: "Failed",
      not_run_lbl: "Could not run",
      conflicts_title: "Conflicting findings",
      shared_title: "Shared data (cross-paper matrix)",
      further_title: "Further evidence needed",
      no_data: "Not available",
      empty_papers: "No dossiers generated yet. Upload a paper or run the sample collection.",
      cannot_explain: "Cannot be assessed because supporting evidence is missing from the supplied collection.",
      contingency_badge: "Contingency report generated",
    },
  };

  const STATE = {
    lang: localStorage.getItem("pa_lang") || "es",
    theme: localStorage.getItem("pa_theme") || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"),
    dashboard: null,
    chunksCache: {},
    statusTimer: null,
    activeClaimIdx: 0,
    inspectorList: [],
    inspectorIdx: 0,
    inspectorPaperId: null,
    showPdfFrame: false,
    filters: { q: "", rec: "", verdict: "" },
    uploadSessionId: localStorage.getItem("pa_session") || `sess_${Date.now()}`,
    scanResult: null,
    excludedPapers: new Set(),
    uploadProgress: { active: false, done: 0, total: 0, currentItems: {} },
  };

  const t = (k) => (I18N[STATE.lang] && I18N[STATE.lang][k]) || I18N.es[k] || k;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));

  function showToast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove("show"), 2600);
  }

  function applyTheme() {
    document.documentElement.setAttribute("data-theme", STATE.theme);
    const btn = document.getElementById("theme-toggle");
    if (btn) btn.textContent = STATE.theme === "dark" ? "☀ Claro" : "🌙 Oscuro";
  }

  function applyI18nChrome() {
    document.documentElement.lang = STATE.lang;
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      el.textContent = t(el.getAttribute("data-i18n"));
    });
    const langBtn = document.getElementById("lang-toggle");
    if (langBtn) langBtn.textContent = STATE.lang === "es" ? "ES / EN" : "EN / ES";
  }

  function iconSvg(kind) {
    if (kind === "supported") return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polyline points="20 6 9 17 4 12"/></svg>';
    if (kind === "partial") return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 0 0 18z" fill="currentColor"/></svg>';
    if (kind === "not") return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>';
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 0 1 5 1c0 1.5-2.5 2-2.5 3.5"/><circle cx="12" cy="17.5" r="0.8" fill="currentColor"/></svg>';
  }

  function statusKind(label) {
    const s = String(label || "").toLowerCase();
    if (s.includes("partially") || s.includes("minor")) return "partial";
    if (s.includes("not supported") || s.includes("reject")) return "not";
    if (s.includes("cannot") || s.includes("major")) return "cannot";
    return "supported";
  }

  function badgeHtml(label) {
    const k = statusKind(label);
    return `<span class="badge badge-${k}">${iconSvg(k)}<span>${esc(label || t("no_data"))}</span></span>`;
  }

  function fileIcon(name) {
    const l = name.toLowerCase();
    if (l.endsWith(".pdf")) return "📄 PDF";
    if (l.endsWith(".csv") || l.endsWith(".xlsx") || l.endsWith(".xls")) return "📊 DATA";
    if (l.endsWith(".py") || l.endsWith(".r") || l.endsWith(".sh")) return "💻 CODE";
    return "📝 DOC";
  }

  async function fetchDashboard(force = false) {
    if (!STATE.dashboard || force) {
      const res = await fetch("/api/dashboard");
      STATE.dashboard = await res.json();
    }
    return STATE.dashboard;
  }

  async function fetchChunks(paperId) {
    if (!STATE.chunksCache[paperId]) {
      const res = await fetch(`/api/chunks/${encodeURIComponent(paperId)}`);
      if (res.ok) {
        const json = await res.json();
        STATE.chunksCache[paperId] = json.chunks || {};
      } else {
        STATE.chunksCache[paperId] = {};
      }
    }
    return STATE.chunksCache[paperId];
  }

  function setActiveNav(routeName) {
    document.querySelectorAll(".nav-link").forEach((a) => {
      a.classList.toggle("active", a.getAttribute("data-route") === routeName);
    });
  }

  // ---------------- VIEW 1: UPLOAD + PREVIEW ----------------
  function formatBytes(b) {
    if (b >= 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(1)} MB`;
    if (b >= 1024) return `${Math.round(b / 1024)} KB`;
    return `${b} B`;
  }

  function newSessionId() {
    STATE.uploadSessionId = `sess_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
    localStorage.setItem("pa_session", STATE.uploadSessionId);
    STATE.excludedPapers = new Set();
    return STATE.uploadSessionId;
  }

  async function readAllDirectoryEntries(dirReader) {
    const entries = [];
    while (true) {
      const batch = await new Promise((resolve, reject) => dirReader.readEntries(resolve, reject));
      if (!batch || batch.length === 0) break;
      entries.push(...batch);
    }
    return entries;
  }

  async function collectDroppedFiles(dataTransfer) {
    const collected = [];
    const items = Array.from(dataTransfer.items || []);
    const entries = items.map((it) => (it.webkitGetAsEntry ? it.webkitGetAsEntry() : null)).filter(Boolean);

    if (entries.length === 0) {
      for (const f of Array.from(dataTransfer.files || [])) {
        collected.push({ file: f, relativePath: f.webkitRelativePath || f.name });
      }
      return collected;
    }

    async function walkEntry(entry, prefix) {
      if (entry.name === "__MACOSX" || entry.name === ".DS_Store" || entry.name.startsWith(".")) return;
      if (entry.isFile) {
        const file = await new Promise((resolve, reject) => entry.file(resolve, reject));
        collected.push({ file, relativePath: prefix ? `${prefix}/${file.name}` : file.name });
      } else if (entry.isDirectory) {
        const nextPrefix = prefix ? `${prefix}/${entry.name}` : entry.name;
        const children = await readAllDirectoryEntries(entry.createReader());
        for (const child of children) {
          await walkEntry(child, nextPrefix);
        }
      }
    }

    for (const entry of entries) {
      await walkEntry(entry, "");
    }
    return collected;
  }

  function xhrUpload(url, formData, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", url);
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable && onProgress) onProgress(Math.round((e.loaded / e.total) * 100));
      };
      xhr.onload = () => {
        let parsed = {};
        try { parsed = JSON.parse(xhr.responseText || "{}"); } catch (_) {}
        if (xhr.status >= 200 && xhr.status < 300) resolve(parsed);
        else reject(new Error(parsed.error || `HTTP ${xhr.status}`));
      };
      xhr.onerror = () => reject(new Error("Error de red al subir archivo"));
      xhr.send(formData);
    });
  }

  async function uploadWithRetry(url, makeForm, onProgress, retries = 2) {
    let lastErr;
    for (let attempt = 0; attempt <= retries; attempt++) {
      try {
        return await xhrUpload(url, makeForm(), onProgress);
      } catch (err) {
        lastErr = err;
        if (err.message && (err.message.includes("35 MB") || err.message.includes("inválida"))) break;
      }
    }
    throw lastErr;
  }

  function updateUploadProgressUI() {
    const box = document.getElementById("upload-progress-box");
    if (!box) return;
    const p = STATE.uploadProgress;
    if (!p.active) { box.innerHTML = ""; return; }
    const pct = p.total ? Math.round((p.done / p.total) * 100) : 0;
    const activeLines = Object.entries(p.currentItems).slice(0, 4).map(([name, val]) =>
      `<div style="display:flex;justify-content:space-between;font-size:0.8rem;margin-top:4px;"><span>${esc(name)}</span><span>${esc(val)}</span></div>`
    ).join("");
    box.innerHTML = `
      <div class="claim-card" style="margin-top:12px;">
        <div style="display:flex;justify-content:space-between;font-size:0.85rem;">
          <strong>Subiendo ${p.done} / ${p.total} archivos (${pct}%)</strong>
        </div>
        <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
        ${activeLines}
      </div>
    `;
  }

  async function handleFileEntries(items) {
    if (!items || !items.length) return;
    const sessionId = newSessionId();

    // Check if single ZIP file
    if (items.length === 1 && items[0].file.name.toLowerCase().endsWith(".zip")) {
      const zf = items[0].file;
      STATE.uploadProgress = { active: true, done: 0, total: 1, currentItems: { [zf.name]: "0%" } };
      updateUploadProgressUI();
      try {
        await uploadWithRetry(
          "/api/upload-zip",
          () => {
            const fd = new FormData();
            fd.append("session_id", sessionId);
            fd.append("zip_file", zf);
            return fd;
          },
          (pct) => {
            STATE.uploadProgress.currentItems[zf.name] = `${pct}%`;
            updateUploadProgressUI();
          },
          1
        );
        STATE.uploadProgress = { active: false, done: 1, total: 1, currentItems: {} };
        await scanAndRenderPreview(sessionId);
      } catch (err) {
        STATE.uploadProgress.active = false;
        updateUploadProgressUI();
        showToast(err.message);
      }
      return;
    }

    // Filter ignored/hidden files client-side too
    const filtered = items.filter(({ relativePath }) => {
      const parts = relativePath.split("/");
      return !parts.some((p) => p === "__MACOSX" || p === ".DS_Store" || p.startsWith("."));
    });

    STATE.uploadProgress = { active: true, done: 0, total: filtered.length, currentItems: {} };
    updateUploadProgressUI();

    let cursor = 0;
    const errors = [];
    async function worker() {
      while (cursor < filtered.length) {
        const idx = cursor++;
        const { file, relativePath } = filtered[idx];
        STATE.uploadProgress.currentItems[relativePath] = "0%";
        updateUploadProgressUI();
        try {
          await uploadWithRetry(
            "/api/upload",
            () => {
              const fd = new FormData();
              fd.append("session_id", sessionId);
              fd.append("relative_path", relativePath);
              fd.append("file", file);
              return fd;
            },
            (pct) => {
              STATE.uploadProgress.currentItems[relativePath] = `${pct}%`;
              updateUploadProgressUI();
            }
          );
          STATE.uploadProgress.currentItems[relativePath] = "✓";
        } catch (err) {
          errors.push(`${relativePath}: ${err.message}`);
          STATE.uploadProgress.currentItems[relativePath] = "✕";
        }
        STATE.uploadProgress.done++;
        updateUploadProgressUI();
      }
    }

    await Promise.all([worker(), worker(), worker()]); // 3 parallel uploads
    STATE.uploadProgress.active = false;
    updateUploadProgressUI();
    if (errors.length) showToast(`Algunos archivos fallaron: ${errors[0]}`);
    await scanAndRenderPreview(sessionId);
  }

  async function scanAndRenderPreview(sessionId) {
    const res = await fetch(`/api/scan?session=${encodeURIComponent(sessionId)}`);
    const json = await res.json();
    if (!res.ok) { showToast(json.error || "Error al escanear"); return; }
    STATE.scanResult = json;
    STATE.excludedPapers = new Set();
    renderUpload();
  }

  async function renderUpload() {
    setActiveNav("upload");
    const data = await fetchDashboard();
    const hasKey = Boolean(data.has_api_key);
    const scan = STATE.scanResult;

    let previewHtml = "";
    if (scan) {
      const visiblePapers = (scan.papers || []).filter((p) => !STATE.excludedPapers.has(p.id));
      const validCount = visiblePapers.filter((p) => p.valid).length;
      const meta = scan.collection_metadata || {};

      const cardsHtml = visiblePapers.length
        ? visiblePapers.map((p) => {
            const c = p.counts || {};
            const warns = (p.warnings || []).map((w) => `<div class="notice" style="margin-top:6px;border-left:3px solid var(--amber);">⚠ ${esc(w)}</div>`).join("");
            return `
              <div class="claim-card">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                  <div>
                    <strong>${esc(p.id)}</strong>
                    <div style="font-size:0.82rem;color:var(--muted);">${esc(p.short_title)}</div>
                  </div>
                  <div style="display:flex;align-items:center;gap:8px;">
                    ${p.valid ? badgeHtml("Listo") : badgeHtml("Not supported")}
                    <button class="btn btn-sm btn-remove-paper" data-pid="${esc(p.id)}" type="button">✕ Quitar</button>
                  </div>
                </div>
                <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:8px;">
                  <span class="step-pill">📄 ${c.paper || 0} paper</span>
                  <span class="step-pill">📎 ${c.supplement || 0} supl.</span>
                  <span class="step-pill">📊 ${c.data || 0} datos</span>
                  <span class="step-pill">💻 ${c.code || 0} código</span>
                  <span class="step-pill">📝 ${c.documentation || 0} docs</span>
                  <span class="step-pill">${formatBytes(p.total_bytes || 0)}</span>
                </div>
                ${warns}
              </div>
            `;
          }).join("")
        : `
          <div class="notice">
            <strong>No se detectó ningún paper válido con <code>paper.pdf</code>.</strong>
            <pre style="margin:8px 0 0;font-size:0.8rem;overflow-x:auto;">Mi_Coleccion/
├── README.md / sources.csv   (opcional, metadatos)
└── 01_Paper_Ejemplo/
    ├── paper.pdf             (obligatorio)
    ├── data/*.csv|xlsx
    ├── supplements/*.pdf
    └── code/*.py|R</pre>
          </div>
        `;

      previewHtml = `
        <div class="card" style="margin-top:16px;">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:10px;">
            <h2 style="margin:0;font-size:1.05rem;">Vista previa (${visiblePapers.length} papers · ${formatBytes(scan.total_bytes || 0)})</h2>
            <span class="step-pill">Sesión: ${esc(scan.session)}</span>
          </div>
          ${(meta.files || []).length ? `<div class="notice" style="margin-bottom:12px;">Metadatos de colección detectados (no evaluados como resultados): <strong>${esc(meta.files.join(", "))}</strong>${(meta.dois || []).length ? ` · DOIs: ${esc(meta.dois.slice(0, 3).join(", "))}` : ""}</div>` : ""}
          ${cardsHtml}
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin-top:14px;">
            <div style="display:flex;gap:14px;flex-wrap:wrap;">
              <label style="display:flex;align-items:center;gap:6px;font-size:0.85rem;cursor:pointer;">
                <input type="checkbox" id="up-dry-run" ${!hasKey ? "checked" : ""} />
                <span>${esc(t("demo_mode"))}</span>
              </label>
              <label style="display:flex;align-items:center;gap:6px;font-size:0.85rem;cursor:pointer;">
                <input type="checkbox" id="up-use-cache" checked />
                <span>Reutilizar caché por hash</span>
              </label>
            </div>
            <button class="btn btn-primary" id="btn-audit-session" type="button" ${validCount === 0 ? "disabled" : ""}>Auditar ${validCount} paper${validCount === 1 ? "" : "s"}</button>
          </div>
        </div>
      `;
    }

    document.getElementById("app").innerHTML = `
      <section class="hero">
        <h1>${esc(t("hero_title"))}</h1>
        <p>${esc(t("hero_sub"))}</p>
      </section>

      ${!hasKey ? `<div class="notice" style="margin-bottom:16px;">ⓘ ${esc(t("no_key_notice"))}</div>` : ""}

      <div class="card">
        <div class="dropzone" id="dropzone" tabindex="0" role="button" aria-label="${esc(t("drop_hint"))}">
          <div style="font-weight:600;margin-bottom:6px;">${esc(t("drop_hint"))}</div>
          <div style="font-size:0.84rem;color:var(--muted);">Carpeta completa (recursiva), archivo .ZIP, o colección de ejemplo</div>
          <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;margin-top:14px;">
            <button class="btn" id="btn-pick-folder" type="button">Elegir carpeta</button>
            <button class="btn" id="btn-pick-zip" type="button">Elegir .ZIP</button>
            <button class="btn btn-primary" id="btn-use-sample" type="button">${esc(t("sample_btn"))}</button>
          </div>
          <input type="file" id="in-folder" webkitdirectory directory multiple hidden />
          <input type="file" id="in-zip" accept=".zip" hidden />
        </div>
        <div id="upload-progress-box"></div>
      </div>

      ${previewHtml}
    `;

    const dz = document.getElementById("dropzone");
    const inFolder = document.getElementById("in-folder");
    const inZip = document.getElementById("in-zip");

    document.getElementById("btn-pick-folder").onclick = (e) => { e.stopPropagation(); inFolder.click(); };
    document.getElementById("btn-pick-zip").onclick = (e) => { e.stopPropagation(); inZip.click(); };
    document.getElementById("btn-use-sample").onclick = (e) => { e.stopPropagation(); scanAndRenderPreview("sample"); };

    inFolder.onchange = () => {
      const items = Array.from(inFolder.files || []).map((f) => ({ file: f, relativePath: f.webkitRelativePath || f.name }));
      handleFileEntries(items);
    };
    inZip.onchange = () => {
      const items = Array.from(inZip.files || []).map((f) => ({ file: f, relativePath: f.name }));
      handleFileEntries(items);
    };

    dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
    dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
    dz.addEventListener("drop", async (e) => {
      e.preventDefault();
      dz.classList.remove("dragover");
      const items = await collectDroppedFiles(e.dataTransfer);
      handleFileEntries(items);
    });

    document.querySelectorAll(".btn-remove-paper").forEach((btn) => {
      btn.onclick = () => {
        STATE.excludedPapers.add(btn.dataset.pid);
        renderUpload();
      };
    });

    const auditBtn = document.getElementById("btn-audit-session");
    if (auditBtn) {
      auditBtn.onclick = () => startRun(scan.session);
    }
  }

  async function startRun(sessionId) {
    const dryRun = Boolean(document.getElementById("up-dry-run")?.checked);
    const useCache = document.getElementById("up-use-cache") ? Boolean(document.getElementById("up-use-cache").checked) : true;
    const res = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: sessionId,
        exclude_papers: Array.from(STATE.excludedPapers || []),
        dry_run: dryRun,
        use_cache: useCache,
        async: true,
      }),
    });
    const json = await res.json();
    if (!res.ok) {
      showToast(json.error || "No se pudo iniciar");
      return;
    }
    STATE.chunksCache = {};
    location.hash = "#/run";
  }

  // ---------------- VIEW 2: RUN PROGRESS ----------------
  async function renderRun() {
    setActiveNav("run");
    clearInterval(STATE.statusTimer);

    const draw = async () => {
      const [stRes, dash] = await Promise.all([fetch("/api/status"), fetchDashboard(true)]);
      const st = await stRes.json();
      const papers = Object.entries(st.paper_statuses || {});
      const stages = ["Indexar", "Verificar datos", "Redactar dossier", "Crítico", "Verificar citas", "Listo"];

      const rowsHtml = papers.length
        ? papers.map(([pid, pStatus]) => {
            const isDone = pStatus === "done";
            const readyPaper = (dash.papers || []).find((p) => p.paper_id === pid);
            const isContingency = readyPaper && (readyPaper.recommendation_rationale || "").includes("fallback");
            return `
              <div class="claim-card">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                  <strong>${esc(pid)}</strong>
                  <div style="display:flex;gap:8px;align-items:center;">
                    ${isContingency ? `<span class="badge badge-partial">${esc(t("contingency_badge"))}</span>` : ""}
                    ${isDone ? `<a class="btn btn-sm btn-primary" href="#/paper/${encodeURIComponent(pid)}">Abrir dossier</a>` : `<span class="badge badge-cannot">${esc(pStatus)}</span>`}
                  </div>
                </div>
                <div class="stepper">
                  ${stages.map((s, idx) => `<span class="step-pill ${isDone ? "done" : (idx <= 2 ? "active" : "")}">${esc(s)}</span>`).join("")}
                </div>
              </div>
            `;
          }).join("")
        : `<div class="notice">${st.running ? "Preparando..." : "No hay ninguna ejecución activa. Puedes iniciar una desde Subir o ver el Panorama actual."}</div>`;

      document.getElementById("app").innerHTML = `
        <div class="card">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
            <h2 style="margin:0;">${esc(t("nav_run"))} — ${esc(st.mode || "idle")}</h2>
            <span>${st.completed_papers || 0} / ${st.total_papers || 0} papers · ${st.elapsed_seconds || 0}s</span>
          </div>
          <div class="progress-track"><div class="progress-fill" style="width:${st.progress_pct || 0}%"></div></div>
          ${st.last_error ? `<div class="notice" style="color:var(--red);margin-bottom:12px;">${esc(st.last_error)}</div>` : ""}
          ${rowsHtml}
          <div style="margin-top:16px;display:flex;gap:10px;">
            <a class="btn btn-primary" href="#/collection">${esc(t("nav_collection"))}</a>
            <a class="btn" href="#/upload">${esc(t("nav_upload"))}</a>
          </div>
        </div>
      `;

      if (!st.running) {
        clearInterval(STATE.statusTimer);
      }
    };

    await draw();
    STATE.statusTimer = setInterval(draw, 1000);
  }

  // ---------------- VIEW 3: COLLECTION PANORAMA ----------------
  async function renderCollection() {
    setActiveNav("collection");
    const data = await fetchDashboard(true);
    const papers = data.papers || [];
    const m = data.metrics || {};
    const stats = m.grounding_stats || {};

    let totalClaims = 0, totalCit = 0, verCit = 0;
    papers.forEach((p) => { totalClaims += (p.evidence_check || []).length; });
    Object.values(stats).forEach((s) => {
      totalCit += s.total_citations || 0;
      verCit += s.verified_citations || 0;
    });
    const groundPct = totalCit ? ((verCit / totalCit) * 100).toFixed(1) + "%" : "100%";

    const q = STATE.filters.q.toLowerCase();
    const filtered = papers.filter((p) => {
      if (q && !p.paper_id.toLowerCase().includes(q)) return false;
      if (STATE.filters.rec && p.recommendation !== STATE.filters.rec) return false;
      if (STATE.filters.verdict && !(p.evidence_check || []).some((c) => c.verdict === STATE.filters.verdict)) return false;
      return true;
    });

    const rows = filtered.map((p) => {
      const checks = p.evidence_check || [];
      const counts = { supported: 0, partial: 0, not: 0, cannot: 0 };
      checks.forEach((c) => { counts[statusKind(c.verdict)]++; });
      const tot = Math.max(checks.length, 1);
      return `
        <tr tabindex="0" data-paper="${esc(p.paper_id)}">
          <td><strong>${esc(p.paper_id)}</strong></td>
          <td>${badgeHtml(p.recommendation)}</td>
          <td>${esc(p.confidence || t("no_data"))}</td>
          <td>
            <div style="display:flex;align-items:center;gap:10px;">
              <div class="stacked-bar" title="S:${counts.supported} P:${counts.partial} N:${counts.not} C:${counts.cannot}">
                <div class="sb-sup" style="width:${(counts.supported / tot) * 100}%"></div>
                <div class="sb-par" style="width:${(counts.partial / tot) * 100}%"></div>
                <div class="sb-not" style="width:${(counts.not / tot) * 100}%"></div>
                <div class="sb-can" style="width:${(counts.cannot / tot) * 100}%"></div>
              </div>
              <span style="font-size:0.78rem;color:var(--muted);">${checks.length}</span>
            </div>
          </td>
        </tr>
      `;
    }).join("");

    document.getElementById("app").innerHTML = `
      <div class="kpi-grid">
        <div class="card kpi-card"><div class="kpi-label">${esc(t("kpi_papers"))}</div><div class="kpi-value">${papers.length}</div></div>
        <div class="card kpi-card"><div class="kpi-label">${esc(t("kpi_claims"))}</div><div class="kpi-value">${totalClaims}</div></div>
        <div class="card kpi-card"><div class="kpi-label">${esc(t("kpi_grounding"))}</div><div class="kpi-value">${groundPct}</div></div>
        <div class="card kpi-card"><div class="kpi-label">${esc(t("kpi_time"))}</div><div class="kpi-value">${m.elapsed_seconds ?? "-"}s</div></div>
        <div class="card kpi-card"><div class="kpi-label">${esc(t("kpi_cost"))}</div><div class="kpi-value">$${m.cost_usd ?? 0}</div></div>
      </div>

      <div class="card">
        <div class="filter-bar">
          <input class="input" id="flt-q" placeholder="${esc(t("search_ph"))}" value="${esc(STATE.filters.q)}" />
          <select class="select" id="flt-rec">
            <option value="">${esc(t("all_recs"))}</option>
            ${["Accept", "Minor revision", "Major revision", "Reject"].map((r) => `<option value="${r}" ${STATE.filters.rec === r ? "selected" : ""}>${r}</option>`).join("")}
          </select>
          <select class="select" id="flt-ver">
            <option value="">${esc(t("all_verdicts"))}</option>
            ${["Supported", "Partially supported", "Not supported", "Cannot be assessed"].map((v) => `<option value="${v}" ${STATE.filters.verdict === v ? "selected" : ""}>${v}</option>`).join("")}
          </select>
        </div>

        ${papers.length === 0 ? `<div class="notice">${esc(t("empty_papers"))} <a href="#/upload">${esc(t("nav_upload"))}</a></div>` : `
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>${esc(t("col_paper"))}</th><th>${esc(t("col_rec"))}</th><th>${esc(t("col_conf"))}</th><th>${esc(t("col_verdicts"))}</th></tr></thead>
              <tbody>${rows || `<tr><td colspan="4">${esc(t("no_data"))}</td></tr>`}</tbody>
            </table>
          </div>
        `}
      </div>
    `;

    document.getElementById("flt-q").oninput = (e) => { STATE.filters.q = e.target.value; renderCollection(); };
    document.getElementById("flt-rec").onchange = (e) => { STATE.filters.rec = e.target.value; renderCollection(); };
    document.getElementById("flt-ver").onchange = (e) => { STATE.filters.verdict = e.target.value; renderCollection(); };
    document.querySelectorAll("tr[data-paper]").forEach((tr) => {
      const go = () => { location.hash = `#/paper/${encodeURIComponent(tr.dataset.paper)}`; };
      tr.onclick = go;
      tr.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } };
    });
  }

  // ---------------- VIEW 4: PAPER DOSSIER ----------------
  async function renderPaper(paperId) {
    setActiveNav("collection");
    const data = await fetchDashboard();
    const paper = (data.papers || []).find((p) => p.paper_id === paperId);
    if (!paper) {
      document.getElementById("app").innerHTML = `<div class="card"><p>${esc(t("no_data"))}</p><a class="btn" href="#/collection">${esc(t("back_collection"))}</a></div>`;
      return;
    }

    await fetchChunks(paperId);
    const checks = paper.evidence_check || [];
    const dc = paper.data_and_code_check || {};
    const rg = paper.reporting_gaps || {};

    const claimsHtml = checks.map((c, idx) => {
      const cits = (c.citations || []).map((cit, cIdx) => `
        <button class="cit-chip" type="button" data-claim="${idx}" data-cit="${cIdx}">
          <span>${cit.verified ? "✓" : "?"}</span>
          <span>${esc(cit.source_file)} · ${esc(cit.location)}</span>
        </button>
      `).join("");

      const cannotNote = c.verdict === "Cannot be assessed"
        ? `<div class="notice" style="margin-top:8px;">ⓘ ${esc(t("cannot_explain"))}</div>`
        : "";

      return `
        <div class="claim-card" id="claim-card-${idx}" data-claim-idx="${idx}">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
            <strong>#${c.claim_number}</strong>
            ${badgeHtml(c.verdict)}
          </div>
          <div style="margin-top:6px;font-weight:500;">${esc(c.claim_text)}</div>
          <div style="margin-top:6px;font-size:0.86rem;color:var(--muted);">${esc(c.rationale)}</div>
          ${cannotNote}
          <div>${cits}</div>
        </div>
      `;
    }).join("");

    document.getElementById("app").innerHTML = `
      <div class="card" style="margin-bottom:20px;">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;">
          <div>
            <a href="#/collection" style="font-size:0.84rem;color:var(--accent);text-decoration:none;">${esc(t("back_collection"))}</a>
            <h1 style="margin:6px 0 4px;font-size:1.4rem;">${esc(paper.paper_id)}</h1>
            <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
              ${badgeHtml(paper.recommendation)}
              <span class="step-pill">${esc(t("col_conf"))}: ${esc(paper.confidence || t("no_data"))}</span>
            </div>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <a class="btn btn-sm" href="/api/export/${encodeURIComponent(paperId)}.md">${esc(t("download_md"))}</a>
            <a class="btn btn-sm" href="/api/export/${encodeURIComponent(paperId)}.json">${esc(t("download_json"))}</a>
            <button class="btn btn-sm" id="btn-copy-link" type="button">${esc(t("copy_link"))}</button>
          </div>
        </div>
      </div>

      <div class="dossier-layout">
        <aside class="card dossier-toc" aria-label="Dossier sections">
          <a class="toc-link active" href="#sec-1">1. ${esc(t("sec_summary"))}</a>
          <a class="toc-link" href="#sec-2">2. ${esc(t("sec_claims"))}</a>
          <a class="toc-link" href="#sec-3">3. ${esc(t("sec_evidence"))}</a>
          <a class="toc-link" href="#sec-4">4. ${esc(t("sec_data"))}</a>
          <a class="toc-link" href="#sec-5">5. ${esc(t("sec_gaps"))}</a>
          <a class="toc-link" href="#sec-6">6. ${esc(t("sec_questions"))}</a>
          <a class="toc-link" href="#sec-7">7. ${esc(t("sec_rec"))}</a>
        </aside>

        <div style="display:flex;flex-direction:column;gap:16px;">
          <section class="card dossier-sec" id="sec-1">
            <h2>1. ${esc(t("sec_summary"))}</h2>
            <p>${esc(paper.summary || t("no_data"))}</p>
          </section>

          <section class="card dossier-sec" id="sec-2">
            <h2>2. ${esc(t("sec_claims"))}</h2>
            <ol>${(paper.main_claims || []).map((c) => `<li>${esc(c)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ol>
          </section>

          <section class="card dossier-sec" id="sec-3">
            <h2>3. ${esc(t("sec_evidence"))}</h2>
            ${claimsHtml || `<div class="notice">${esc(t("no_data"))}</div>`}
          </section>

          <section class="card dossier-sec" id="sec-4">
            <h2>4. ${esc(t("sec_data"))}</h2>
            <div><strong>${esc(t("verified_lbl"))}:</strong><ul>${(dc.verified || []).map((x) => `<li>${esc(x)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ul></div>
            <div style="margin-top:10px;"><strong>${esc(t("failed_lbl"))}:</strong><ul>${(dc.failed || []).map((x) => `<li>${esc(x)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ul></div>
            <div style="margin-top:10px;"><strong>${esc(t("not_run_lbl"))}:</strong><ul>${(dc.could_not_run || []).map((x) => `<li>${esc(x)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ul></div>
          </section>

          <section class="card dossier-sec" id="sec-5">
            <h2>5. ${esc(t("sec_gaps"))}</h2>
            <div class="two-col">
              <div class="claim-card">
                <strong>${esc(t("problems_found"))}</strong>
                <ul>${(rg.documented_problems || []).map((x) => `<li>${esc(x)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ul>
              </div>
              <div class="claim-card">
                <strong>${esc(t("missing_info"))}</strong>
                <ul>${(rg.missing_information || []).map((x) => `<li>${esc(x)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ul>
              </div>
            </div>
          </section>

          <section class="card dossier-sec" id="sec-6">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <h2>6. ${esc(t("sec_questions"))}</h2>
              <button class="btn btn-sm" id="btn-copy-q" type="button">${esc(t("copy_questions"))}</button>
            </div>
            <ul>${(paper.questions_for_authors || []).map((q) => `<li>${esc(q)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ul>
          </section>

          <section class="card dossier-sec" id="sec-7">
            <h2>7. ${esc(t("sec_rec"))}</h2>
            <div style="margin-bottom:8px;">${badgeHtml(paper.recommendation)} <span class="step-pill">${esc(paper.confidence)}</span></div>
            <p>${esc(paper.recommendation_rationale || t("no_data"))}</p>
          </section>
        </div>
      </div>
    `;

    document.getElementById("btn-copy-link").onclick = () => {
      navigator.clipboard?.writeText(location.href);
      showToast("Enlace copiado");
    };
    document.getElementById("btn-copy-q").onclick = () => {
      navigator.clipboard?.writeText((paper.questions_for_authors || []).join("\n"));
      showToast("Preguntas copiadas");
    };

    document.querySelectorAll(".cit-chip").forEach((btn) => {
      btn.onclick = () => {
        const claim = checks[Number(btn.dataset.claim)];
        openInspector(paperId, claim.citations || [], Number(btn.dataset.cit));
      };
    });

    // Scrollspy for TOC
    const observer = new IntersectionObserver((entries) => {
      entries.forEach((en) => {
        if (en.isIntersecting) {
          document.querySelectorAll(".toc-link").forEach((l) => l.classList.toggle("active", l.getAttribute("href") === `#${en.target.id}`));
        }
      });
    }, { rootMargin: "-20% 0px -65% 0px" });
    document.querySelectorAll(".dossier-sec").forEach((sec) => observer.observe(sec));
  }

  // ---------------- VIEW 5: EVIDENCE INSPECTOR ----------------
  async function openInspector(paperId, citations, idx) {
    STATE.inspectorPaperId = paperId;
    STATE.inspectorList = citations || [];
    STATE.inspectorIdx = idx || 0;
    STATE.showPdfFrame = false;
    await renderInspectorBody();
    document.getElementById("drawer-backdrop").classList.add("open");
    document.getElementById("evidence-drawer").classList.add("open");
  }

  function closeInspector() {
    document.getElementById("drawer-backdrop").classList.remove("open");
    document.getElementById("evidence-drawer").classList.remove("open");
  }

  async function renderInspectorBody() {
    const cit = STATE.inspectorList[STATE.inspectorIdx];
    const counter = document.getElementById("cit-counter");
    counter.textContent = `${STATE.inspectorIdx + 1} / ${Math.max(STATE.inspectorList.length, 1)}`;
    if (!cit) {
      document.getElementById("drawer-body").innerHTML = `<div class="notice">${esc(t("no_data"))}</div>`;
      return;
    }
    const chunks = await fetchChunks(STATE.inspectorPaperId);
    const chunk = chunks[cit.chunk_id];
    const rawText = chunk ? chunk.text : "";
    let highlighted = esc(rawText);
    const qEsc = esc(cit.evidence_quote);
    const pos = highlighted.toLowerCase().indexOf(qEsc.toLowerCase());
    if (pos !== -1 && qEsc) {
      highlighted = `${highlighted.slice(0, pos)}<mark>${highlighted.slice(pos, pos + qEsc.length)}</mark>${highlighted.slice(pos + qEsc.length)}`;
    }

    const pdfPage = cit.pdf_page || (chunk && chunk.page) || 1;
    const isPdf = (cit.source_file || "").toLowerCase().endsWith(".pdf");
    const fileUrl = `/api/file/${encodeURIComponent(STATE.inspectorPaperId)}/${cit.source_file.split("/").map(encodeURIComponent).join("/")}#page=${pdfPage}`;

    document.getElementById("drawer-body").innerHTML = `
      <div style="margin-bottom:12px;">
        ${cit.verified
          ? `<span class="badge badge-supported">${iconSvg("supported")}<span>${esc(t("verified_seal"))}</span></span>`
          : `<span class="badge badge-not">${iconSvg("not")}<span>${esc(t("unverified_seal"))}</span></span>`}
      </div>

      <div class="claim-card" style="font-size:0.84rem;">
        <div><strong>Archivo:</strong> ${esc(cit.source_file)}</div>
        <div><strong>Sección:</strong> ${esc(chunk?.section || t("no_data"))}</div>
        <div><strong>Página:</strong> PDF p. ${esc(pdfPage)}${cit.printed_page ? ` · imp. ${esc(cit.printed_page)}` : ""}</div>
        <div><strong>Figura/Tabla:</strong> ${esc(cit.figure_table || t("no_data"))}</div>
        <div><strong>Líneas/Chunk:</strong> ${cit.line_start ? `L${cit.line_start}–L${cit.line_end || cit.line_start}` : esc(cit.chunk_id)}</div>
      </div>

      <div class="chunk-box">${highlighted || esc(t("no_data"))}</div>

      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;">
        ${isPdf ? `<button class="btn btn-primary btn-sm" id="btn-open-pdf" type="button">${esc(t("open_pdf"))} ${pdfPage}</button>` : ""}
        <button class="btn btn-sm" id="btn-copy-ref" type="button">${esc(t("copy_ref"))}</button>
      </div>
      ${STATE.showPdfFrame && isPdf ? `<iframe class="pdf-frame" src="${fileUrl}" title="PDF page ${pdfPage}"></iframe>` : ""}
    `;

    const pdfBtn = document.getElementById("btn-open-pdf");
    if (pdfBtn) pdfBtn.onclick = () => { STATE.showPdfFrame = true; renderInspectorBody(); };
    document.getElementById("btn-copy-ref").onclick = () => {
      navigator.clipboard?.writeText(`${STATE.inspectorPaperId} | ${cit.source_file} (${cit.location}): "${cit.evidence_quote}"`);
      showToast("Referencia copiada");
    };
  }

  // ---------------- VIEW 6: COLLECTION SUMMARY ----------------
  async function renderSummary() {
    setActiveNav("summary");
    const data = await fetchDashboard();
    const cs = data.collection_summary || {};
    const papers = data.papers || [];

    const matrixRows = papers.map((p) => `
      <tr>
        <td><a href="#/paper/${encodeURIComponent(p.paper_id)}" style="color:var(--accent);text-decoration:none;">${esc(p.paper_id)}</a></td>
        <td>${badgeHtml(p.recommendation)}</td>
        <td>${(p.reporting_gaps?.documented_problems || []).length}</td>
      </tr>
    `).join("");

    document.getElementById("app").innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:16px;">
        <h1 style="margin:0;font-size:1.35rem;">${esc(t("nav_summary"))}</h1>
        <div style="display:flex;gap:8px;">
          <a class="btn btn-sm" href="/api/export/collection.md">${esc(t("download_md"))}</a>
          <a class="btn btn-sm" href="/api/export/collection.json">${esc(t("download_json"))}</a>
        </div>
      </div>

      <div style="display:grid;gap:16px;">
        <section class="card">
          <h2>${esc(t("conflicts_title"))}</h2>
          <ul>${(cs.conflicting_findings || []).map((x) => `<li>${esc(x)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ul>
        </section>

        <section class="card">
          <h2>${esc(t("shared_title"))}</h2>
          <ul>${(cs.shared_data_studies || []).map((x) => `<li>${esc(x)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ul>
          <div class="table-wrap" style="margin-top:12px;">
            <table class="data-table">
              <thead><tr><th>Paper</th><th>${esc(t("col_rec"))}</th><th>${esc(t("problems_found"))}</th></tr></thead>
              <tbody>${matrixRows}</tbody>
            </table>
          </div>
        </section>

        <section class="card">
          <h2>${esc(t("further_title"))}</h2>
          <ul>${(cs.further_evidence_needed || []).map((x) => `<li>${esc(x)}</li>`).join("") || `<li>${esc(t("no_data"))}</li>`}</ul>
        </section>
      </div>
    `;
  }

  // ---------------- VIEW 7: METRICS ----------------
  async function renderMetrics() {
    setActiveNav("metrics");
    const data = await fetchDashboard(true);
    const m = data.metrics || {};
    const perPaper = m.per_paper_seconds || {};
    const stats = m.grounding_stats || {};

    const rows = Object.keys(stats).map((pid) => {
      const s = stats[pid] || {};
      const g = s.total_citations ? `${s.verified_citations}/${s.total_citations} (${Math.round((s.grounding_rate || 0) * 100)}%)` : "100%";
      return `<tr><td><a href="#/paper/${encodeURIComponent(pid)}" style="color:var(--accent);text-decoration:none;">${esc(pid)}</a></td><td>${perPaper[pid] ?? "-"}s</td><td>${g}</td></tr>`;
    }).join("");

    document.getElementById("app").innerHTML = `
      <div class="kpi-grid">
        <div class="card kpi-card"><div class="kpi-label">Modelo</div><div class="kpi-value" style="font-size:1.1rem;">${esc(m.model || m.mode || "-")}</div></div>
        <div class="card kpi-card"><div class="kpi-label">Proveedor</div><div class="kpi-value" style="font-size:1.1rem;">${esc(m.provider || "Offline")}</div></div>
        <div class="card kpi-card"><div class="kpi-label">Tokens (In / Out)</div><div class="kpi-value" style="font-size:1.1rem;">${m.input_tokens ?? 0} / ${m.output_tokens ?? 0}</div></div>
        <div class="card kpi-card"><div class="kpi-label">${esc(t("kpi_cost"))}</div><div class="kpi-value">$${m.cost_usd ?? 0}</div></div>
        <div class="card kpi-card"><div class="kpi-label">Cache hits</div><div class="kpi-value">${m.cache_hits ?? 0}</div></div>
      </div>

      <div class="card">
        <h2 style="margin-top:0;">Detalle por paper</h2>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Paper</th><th>Tiempo</th><th>Grounding rate</th></tr></thead>
            <tbody>${rows || `<tr><td colspan="3">${esc(t("no_data"))}</td></tr>`}</tbody>
          </table>
        </div>
      </div>
    `;
  }

  // ---------------- ROUTER & GLOBAL CONTROLS ----------------
  function route() {
    clearInterval(STATE.statusTimer);
    closeInspector();
    const h = location.hash || "#/collection";
    if (h === "#/upload") renderUpload();
    else if (h === "#/run") renderRun();
    else if (h === "#/summary") renderSummary();
    else if (h === "#/metrics") renderMetrics();
    else if (h.startsWith("#/paper/")) renderPaper(decodeURIComponent(h.slice("#/paper/".length)));
    else renderCollection();
  }

  document.getElementById("theme-toggle").onclick = () => {
    STATE.theme = STATE.theme === "dark" ? "light" : "dark";
    localStorage.setItem("pa_theme", STATE.theme);
    applyTheme();
  };
  document.getElementById("lang-toggle").onclick = () => {
    STATE.lang = STATE.lang === "es" ? "en" : "es";
    localStorage.setItem("pa_lang", STATE.lang);
    applyI18nChrome();
    route();
  };
  document.getElementById("drawer-close").onclick = closeInspector;
  document.getElementById("drawer-backdrop").onclick = closeInspector;
  document.getElementById("cit-prev").onclick = () => {
    if (STATE.inspectorIdx > 0) { STATE.inspectorIdx--; STATE.showPdfFrame = false; renderInspectorBody(); }
  };
  document.getElementById("cit-next").onclick = () => {
    if (STATE.inspectorIdx < STATE.inspectorList.length - 1) { STATE.inspectorIdx++; STATE.showPdfFrame = false; renderInspectorBody(); }
  };

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { closeInspector(); return; }
    if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
    if (e.key === "j" || e.key === "k") {
      const cards = Array.from(document.querySelectorAll(".claim-card[data-claim-idx]"));
      if (!cards.length) return;
      STATE.activeClaimIdx = Math.max(0, Math.min(cards.length - 1, STATE.activeClaimIdx + (e.key === "j" ? 1 : -1)));
      cards.forEach((c, i) => c.classList.toggle("focused", i === STATE.activeClaimIdx));
      cards[STATE.activeClaimIdx].scrollIntoView({ behavior: "smooth", block: "center" });
    }
  });

  window.addEventListener("hashchange", route);
  applyTheme();
  applyI18nChrome();
  route();
})();

