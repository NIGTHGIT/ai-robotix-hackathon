# PaperAudit — AI Robotix Hackathon

Sistema automatizado de auditoría científica que revisa colecciones de artículos académicos, contrasta sus afirmaciones contra datos y código suministrados cuando es posible, y genera *Review Dossiers* con ubicaciones de evidencia verificables. El verificador rechaza citas que no aparecen literalmente en el fragmento indexado; esto reduce citas inventadas, pero no garantiza por sí solo que cada interpretación científica sea correcta.

---

## 1. Estructura del repositorio

```text
ai-robotix-hackathon/
├── Makefile                        # Ejecución con un solo comando: `make run COLLECTION=./collection`
├── requirements.txt                # Dependencias fijadas (google-genai, pydantic, pymupdf, openpyxl, xlrd, pytest)
├── README.md                       # Documentación técnica y guía de uso
├── FAILURE.md                      # Fallo real observado en el verificador de citas y su mitigación
├── RUN_DETAILS.md                  # Métricas medidas (tiempos, tokens, costo USD y versiones)
├── VIDEO_SCRIPT.md                 # Guion de presentación (3–4 min)
├── collection -> data/...          # Enlace/carpeta de entrada para la colección
├── src/
│   ├── models.py                   # Esquemas Pydantic (EvidenceChunk, Citation, ClaimCheck, ReviewDossier, CollectionSummary)
│   ├── indexer.py                  # Indexador con proveniencia exacta (PDF, OCR fallback, CSV, Excel, .Rd, código)
│   ├── data_checker.py             # Verificaciones deterministas (CSV, PDF, chi², IC95); el código suministrado no se ejecuta
│   ├── verifier.py                 # Verificador determinista anti-alucinación de citas literales
│   ├── reviewer.py                 # Ranking BM25, generación de dossier con Gemini, pasada de Revisor-Crítico y resumen
│   ├── main.py                     # Orquestador CLI asíncrono, caché en disco por hash, reintentos y exportación
│   └── web.py                      # Servidor HTTP local (/api/dashboard, /api/chunks, /api/upload, /api/run)
├── frontend/
│   ├── src/                        # SPA en React 19 + TypeScript + Tailwind CSS v4 + Lucide
│   └── dist/                       # Bundle de producción servido offline por src/web.py
├── tests/
│   ├── test_mvp.py                 # Suite pytest del pipeline (grounding, casos dorados, no ejecución de código, caché y fallback)
│   └── test_web.py                 # Tests HTTP del servidor web (status, file con traversal, export, scan y uploads)
└── outputs/                        # Resultados generados (git-ignored)
    ├── <paper_id>/
    │   ├── chunks.jsonl            # Todos los fragmentos indexados con sus metadatos de origen
    │   ├── report.md / dossier.md  # Informe legible de 7 secciones
    │   └── report.json / dossier.json
    ├── collection_summary.md|json  # Síntesis transversal entre papers (conflictos, datos compartidos, brechas)
    └── run_stats.json / run_metrics.json
```

---

## 2. Qué hace cada módulo y cómo funciona por dentro

### 1) Modelos de datos ([`src/models.py`](src/models.py))
Define contratos estrictos con **Pydantic** para evitar salidas malformadas:
- `EvidenceChunk`: unidad mínima de evidencia con `chunk_id`, `paper_id`, `source_file`, `source_type` (`pdf | csv | excel | text | r_doc | code`), `page`, `printed_page`, `section`, `char_start`/`char_end` o `line_start`/`line_end`, y `text`.
- `Citation`: referencia verificable con `chunk_id`, `source_file`, `location`, `evidence_quote`, `pdf_page`, `printed_page`, `figure_table`, `line_start`/`line_end` y bandera booleana `verified`.
- `ReviewDossier`: estructura exacta de 7 secciones exigida por el hackathon (`summary`, `main_claims`, `evidence_check`, `data_and_code_check`, `reporting_gaps`, `questions_for_authors`, `recommendation` + `confidence`).
- `CollectionSummary`: resumen transversal de la colección (`conflicting_findings`, `shared_data_studies`, `further_evidence_needed`).

### 2) Indexación con proveniencia ([`src/indexer.py`](src/indexer.py))
Descubre recursivamente todos los archivos de cada carpeta `collection/<paper_id>/` sin asumir nombres fijos:
- **PDFs (`index_pdf`)**: extrae texto página por página con `PyMuPDF` (`pymupdf`). Si una página viene escaneada sin texto, intenta OCR con `pytesseract` + `PIL`. Detecta encabezados de sección (`Abstract`, `Methods`, `Results`, etc.), extrae la página impresa (`printed_page`) y divide en ventanas con solapamiento asignando IDs estables `<paper_id>::<rel_path>::p<page>::c<idx>`.
- **CSVs, código y `.Rd` (`index_csv_or_text`)**: indexa bloques de 40 líneas conservando `line_start` y `line_end`.
- **Excel `.xlsx` / `.xls` (`index_excel`)**: lee en modo `read_only` / `on_demand` para no saturar memoria en archivos grandes (ej. tablas suplementarias de 24 MB), indexando nombres de hojas, conteo de filas y muestra de cabecera.

### 3) Verificaciones deterministas sin LLM ([`src/data_checker.py`](src/data_checker.py))
No delega la aritmética al LLM; ejecuta comprobaciones en Python puro:
- **Chequeos genéricos de CSV (`_generic_csv_checks`)**:
  - Porcentajes fuera de `[0, 100]` y `p-values` fuera de `[0, 1]`.
  - Consistencia de intervalos de confianza (`ci_lower <= estimate <= ci_upper`).
  - Sumas de conteos y prueba **chi-cuadrado (`scipy.stats.chi2_contingency`)** cuando existen columnas de casos y totales.
- **Chequeos genéricos de PDF (`_generic_pdf_checks`)**: detecta porcentajes `>100%` y estimadores fuera de sus intervalos de confianza reportados en el texto.
- **Código suministrado**: identifica scripts y notebooks, pero no los ejecuta. El runner actual no proporciona aislamiento seguro para código no confiable; esos resultados se reportan como `Cannot be assessed` salvo que puedan reproducirse desde los datos con verificaciones deterministas.
- **Exclusión de evaluaciones externas**: no indexa ni analiza archivos identificados por nombre o título como peer reviews, correcciones, erratas, retractaciones, replicaciones, reanálisis o comentarios. La evaluación usa el artículo, sus datos/código y suplementos ordinarios permitidos por las reglas del hackathon.

### 4) Selección BM25, Revisión y Crítica Adversarial ([`src/reviewer.py`](src/reviewer.py))
- **`_select_context_chunks` + `_bm25_score`**: prioriza datos/código permitidos, primeras páginas (`Abstract`/introducción) y ordena el resto del PDF mediante un score tipo **BM25** sobre términos de evidencia (`table`, `figure`, `ci`, `p<`, `odds`, `ratio`, `limitation`, `bias`, etc.).
- **`review_paper_llm_with_usage`**: llama al proveedor activo (OpenAI `gpt-4.1-mini` por defecto si `OPENAI_API_KEY` está presente; Google Gemini como alternativa) con búsqueda web deshabilitada, pidiendo salida estructurada `ReviewDossier` + los hallazgos deterministas de `data_checker.py`. En OpenAI usa JSON mode y valida localmente; si el esquema falla, reintenta con el error de validación como instrucción de reparación. Extrae tokens reales de `usage` y calcula `cost_usd`, conservando el consumo incluso cuando la respuesta es rechazada.
- **Segunda pasada de Revisor-Crítico (`CriticPassOutput`)**: evalúa el borrador en busca de sesgos metodológicos (selección, confusión, multiplicidad, sobreajuste, generalización) o afirmaciones sobrestimadas, añadiendo hallazgos `[Critic]` a `reporting_gaps` y nuevas preguntas a `questions_for_authors`.
- **`review_paper_dry_run`**: modo determinista offline para pruebas sin API key.
- **`build_collection_summary`**: cruza afirmaciones entre papers para detectar posibles desacuerdos numéricos y entidades/cohortes compartidas.

### 5) Verificador anti-alucinación ([`src/verifier.py`](src/verifier.py))
Aplica grounding determinista y conserva solo citas que puedan verificarse contra el material indexado:
- `verify_quote_in_chunk`: normaliza espacios, mayúsculas y guiones de salto de línea en PDFs y exige que `evidence_quote` sea **subcadena literal** del `chunk.text` citado (rechazando coincidencias aproximadas).
- `verify_dossier_grounding`: si la cita aparece en otro fragmento de ubicación única, corrige el `chunk_id`; para PDFs también verifica citas exactas que cruzan ventanas de contexto, reconstruyendo una página solo desde texto literal solapado. Puede reconstruir citas con puntos suspensivos solo si sus segmentos están en orden dentro de una fuente única. Si la ubicación es ambigua o el texto no aparece literalmente, no valida la cita.
- Este control reduce referencias no localizables, pero no garantiza que la evidencia realmente sustente la interpretación científica. La última corrida completa verificó 26/50 citas (52%); véase [`RUN_DETAILS.md`](RUN_DETAILS.md).

### 6) Orquestador CLI asíncrono y caché ([`src/main.py`](src/main.py))
- Ejecuta todos los papers en paralelo (`asyncio` + `asyncio.to_thread`, concurrencia máxima `5`).
- **Caché en disco por hash (`outputs/.cache/`)**: calcula un SHA-256 del contenido de cada carpeta de paper y modelo; si no cambió, reutiliza el resultado en `~0 s` y `\$0.00`.
- **Reintento automático**: si alguna cita falla el verificador en modo online, reintenta una vez con `repair_invalid_citations=True`.
- **Fallback garantizado**: si un paper falla al procesarse, captura la excepción y genera igualmente un informe válido con `Cannot be assessed` y confianza `Low`.
- **Límite de resumen**: recorta `summary` limpiamente a `≤ 150` palabras.
- **Métricas**: guarda `outputs/run_metrics.json` y `outputs/run_stats.json` con tiempos, tokens y costo; separa trazabilidad de citas (`grounding_stats`), resultados de afirmaciones (`claim_metrics`), etapas de candidatos de evidencia (`evidence_validation`) y nivel de validación de datos/código (`verification_level_metrics`). Sus denominadores son independientes.

La auditoría de causas raíz, el alcance de las métricas y las limitaciones pendientes de esta fase están en [`docs/FASE_10_AUDITORIA.md`](docs/FASE_10_AUDITORIA.md).

### 7) Interfaz Web interactiva ([`src/web.py`](src/web.py) + [`frontend/`](frontend/src/App.tsx))
- SPA en **React 19 + TypeScript + Tailwind CSS v4 + shadcn/ui (Radix UI) + Lucide React**, compilada en `frontend/dist/` y servida 100% offline por `web.py` (sin CDN ni fuentes remotas). Shell de producto con barra lateral de navegación (hoja deslizante en móvil), modo claro/oscuro (respeta `prefers-color-scheme`), interruptor **ES / EN** completo, rutas con hash (`#/upload`, `#/run`, `#/collection`, `#/paper/<id>`, `#/summary`, `#/metrics`), atajos (`j`/`k` entre afirmaciones, `Esc` para cerrar el inspector) y accesibilidad (skip link, `aria-current`, foco visible, diálogos Radix con *focus trap*, contraste AA).
- Flujo por fases: subida (ZIP, carpeta recursiva o colección de ejemplo con progreso por archivo) → vista previa con árbol detectado, tarjetas por paper y advertencias accionables → auditoría → panorama → dossier → inspector de evidencia.
- El **Inspector de Evidencia** muestra archivo, sección, página PDF e impresa, figura/tabla, líneas y el fragmento con la cita literal resaltada, con sello "Verificada", visor PDF en `#page=N` y copia de referencia.
- API servida:
  - `POST /api/upload` y `POST /api/upload-zip`: subida multipart o ZIP (extracción segura anti *zip-slip* y límites de tamaño) hacia `uploads/<sesión>/`.
  - `GET /api/scan?session=` y `POST /api/run`: detección de papers/estructura y ejecución de `run_pipeline` (síncrona o en segundo plano con `async: true`).
  - `GET /api/status`: estado en vivo por paper y porcentaje de avance (polling cada 1 s).
  - `GET /api/file/<paper_id>/<ruta>`: sirve el PDF original para el visor embebido (protegido contra *path traversal*).
  - `GET /api/paper/<paper_id>/meta`: título y DOI extraídos del README del paper.
  - `GET /api/export/<paper_id>.md|json` y `GET /api/export/collection.md|json`: descarga directa de informes.
  - `GET /api/dashboard` y `GET /api/chunks/<paper_id>`: KPIs, dossiers y fragmentos de evidencia para el inspector.
- Capturas de las vistas clave en [`docs/screenshots/`](docs/screenshots/).

---

## 3. Modelos, proveedores y claves

Las claves se leen únicamente desde variables de entorno (nunca en el repositorio; ver [`.env.example`](.env.example)).

| Variable | Valor por defecto | Proveedor / Modelo exacto | Uso |
| :--- | :--- | :--- | :--- |
| `OPENAI_API_KEY` | *(obligatoria sin `--dry-run` si usas OpenAI)* | OpenAI API | Autenticación de `/chat/completions` (ruta principal) |
| `PAPERAUDIT_PROVIDER` | auto | `openai` o `gemini` | Fuerza el proveedor si hay ambas claves |
| `PAPERAUDIT_MODEL` | `gpt-4.1-mini` si hay `OPENAI_API_KEY` | OpenAI (`gpt-4.1-mini`) | Extracción, veredictos y crítica |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Endpoint compatible con OpenAI | Proxy o gateway opcional |
| `GEMINI_API_KEY` | — | Google Gemini API | Alternativa (`PAPERAUDIT_PROVIDER=gemini`) |
| `PAPERAUDIT_FALLBACK_MODEL` | `gemini-2.5-flash-lite` | Google Gemini | Respaldo automático en la ruta Gemini ante `404`/`403` |
| `PAPERAUDIT_CONCURRENCY` | `2` | Local (`asyncio`) | Papers concurrentes (respeta límites RPM) |

---

## 4. Instalación y ejecución

> **Nota sobre los datos**: Por las reglas de la competición, los artículos de prueba no se redistribuyen en este repositorio. Coloca tu carpeta de colección en `./collection` (un subdirectorio por paper con `paper.pdf` y opcionalmente `data/`, suplementos ordinarios, `code/`, `README.md`). Los archivos de evaluaciones externas —incluidos peer reviews, correcciones, erratas, retractaciones, replicaciones, reanálisis o comentarios— se excluyen por nombre y título del análisis.

### Instalación y ejecución en un comando
```bash
pip install -r requirements.txt && export OPENAI_API_KEY="tu_clave" && make run COLLECTION=./collection
```

> Para usar Google Gemini en su lugar: `export GEMINI_API_KEY="tu_clave" PAPERAUDIT_MODEL="gemini-3.5-flash-lite"`.

> El mismo comando sirve para un solo artículo: `make run COLLECTION=./data/AI_Robotix_Hackathon_Papers/01_Meigs_2008_Type_2_Diabetes`. `COLLECTION` puede apuntar a una carpeta de paper individual o a una colección completa; el pipeline detecta la estructura.

### Otros comandos útiles
```bash
# Modo offline (--dry-run, sin API key)
make run COLLECTION=./collection DRY_RUN=--dry-run

# Benchmark secuencial sin caché (actualiza RUN_DETAILS.md con tabla medida)
make bench COLLECTION=./collection

# Benchmark reproducible: 3 repeticiones del mismo conjunto y configuración
make benchmark COLLECTION=./collection REPEATS=3
make benchmark COLLECTION=./collection REPEATS=3 DRY_RUN=--dry-run

# Comparar dos registros de benchmark (mismos documentos y configuración)
python src/benchmark.py --compare outputs/.benchmarks/v1/benchmark.json outputs/.benchmarks/v2/benchmark.json

# Dashboard Web
python src/web.py --out outputs --port 8765

# Tests (pasan en clon limpio sin datos de la competición)
pytest -v

# Validar invariantes de los dossiers generados (falla con código != 0)
python src/validate_outputs.py --out outputs
```

Cada corrida escribe además `outputs/paper_metrics.json` con tiempo, tokens y costo por paper (tiempo y tokens medidos; costo estimado a partir de tokens y precio del modelo).

---

## 5. Créditos y licencias

| Componente | Versión / Fuente | Licencia | Notas |
| :--- | :--- | :--- | :--- |
| `PyMuPDF` | `1.26.3` | **AGPL-3.0** | Motor PDF principal (con respaldo automático a `pdfplumber` MIT) |
| `pdfplumber` | `0.11.11` | **MIT** | Motor PDF de respaldo si `PyMuPDF` no está instalado |
| `google-genai` | `3.7.0` | **Apache-2.0** | Cliente oficial de Google Gemini |
| `pydantic` | `2.14.4` | **MIT** | Validación estricta de esquemas JSON |
| `openpyxl` | `3.1.5` | **MIT** | Lectura de libros `.xlsx` |
| `xlrd` | `2.0.2` | **BSD-3-Clause** | Lectura de libros `.xls` legacy |
| `rdata` | `>=0.11.0` | **MIT** | Lectura nativa en Python de binarios R (`.rda`/`.rds`) |
| `pytest` | `8.4.1` | **MIT** | Suite de pruebas automatizadas |

---

## 6. Documentación adicional

- **Tests (`pytest -v`)**: la suite está en `tests/`; ejecutar localmente después de instalar `requirements.txt`.
- Ver [`RUN_DETAILS.md`](RUN_DETAILS.md) (tabla medida por paper), [`FAILURE.md`](FAILURE.md), [`docs/DOCUMENTED_FAILURE.md`](docs/DOCUMENTED_FAILURE.md) (fallo real documentado), [`docs/FASE_15_AUDITORIA_VERIFICACION.md`](docs/FASE_15_AUDITORIA_VERIFICACION.md) (auditoría de grounding y consistencia de métricas), [`docs/FASE_16_PROCEDENCIA_BENCHMARK.md`](docs/FASE_16_PROCEDENCIA_BENCHMARK.md) (procedencia estructurada y benchmark reproducible), [`docs/FASE_17_AUDITORIA.md`](docs/FASE_17_AUDITORIA.md) (motor de decisión y consistencia de evidencias) y [`VIDEO_SCRIPT.md`](VIDEO_SCRIPT.md).

---

## 7. Reglas de decisión

### Veredictos de afirmaciones (3 valores finales)

`Verified`, `Contradicted`, `Cannot be assessed`.

- Una afirmación compuesta se agrega con **una sola política** (`src/decision.py`): todas sus subafirmaciones verificadas → `Verified`; alguna contradicha → `Contradicted`; algunas verificadas y otras pendientes → `Cannot be assessed` (estado interno `PARTIALLY_SUPPORTED`); ninguna verificada → `Cannot be assessed` (`INSUFFICIENT_EVIDENCE`).
- Una subafirmación solo es `Verified` si al menos una cita superó coincidencia literal, ubicación, relevancia y respaldo.
- Una afirmación hipotética o interpretativa (`puede`, `sugiere`, `podría`) no es `Verified` solo porque el artículo lo afirme; sin datos que la respalden queda `Cannot be assessed`.
- Si todas las citas de una afirmación provienen del Abstract, el máximo es `Cannot be assessed`: el resumen del artículo no es evidencia de sus resultados.
- Las cifras estadísticas de una afirmación (decimales, porcentajes, p-valores, n) deben aparecer en alguna cita validada.
- Las citas deben ser literales, completas (no cortadas a mitad de palabra) y del mismo constructo estadístico que la afirmación. Un README o una hoja "Summary" no son evidencia de un resultado.

Estado interno (no es veredicto): `SUPPORTED`, `PARTIALLY_SUPPORTED`, `CONTRADICTED`, `INSUFFICIENT_EVIDENCE`, `NOT_ASSESSABLE`.

### Recomendación editorial (regla explícita)

- **Reject**: ≥2 afirmaciones contradichas **o** ≥2 hallazgos confirmados de severidad alta.
- **Major revision**: ≥1 afirmación contradicha, ≥1 hallazgo confirmado de severidad alta, o ≥1 contradicción interna de severidad alta.
- **Accept**: todas las afirmaciones verificadas, sin hallazgos abiertos de severidad alta/media, sin contradicciones internas pendientes, sin problemas documentados ni información faltante.
- **Minor revision**: todo lo demás con problemas pendientes (parciales, no evaluables, discrepancias aparentes, documentación).

Solo un hallazgo **confirmado** cuenta para la severidad: una `apparent_discrepancy` con denominador no declarado es una pregunta pendiente, no una contradicción. La falta de código o de datos de acceso controlado baja la confianza, pero no sube la severidad de la recomendación.

### Niveles de verificación

1. **Documental**: cita indexada con ubicación + comparación literal.
2. **Consistencia cuantitativa**: controles aplicables efectivamente evaluados (IC, totales, unidades, métricas). Un control no aplicable no penaliza.
3. **Recalculación independiente**: solo con `ExecutionRecord` real del motor determinista, vinculado por `execution_id`.
4. **Reproducción computacional**: solo con ejecución aislada del código original (no disponible en este entorno).

### Tiempo y costo por paper (medidos)

Corrida real de 5 artículos con `gpt-4.1-mini`: **502 s** y **$0.094** en total (≈100 s y ≈$0.019 por paper). Benchmark de 3 repeticiones sobre Meigs: **$0.0195 ± 0.0006** y **259 s ± 173 s** de pared. Los tokens son medidos de la respuesta del proveedor; el costo USD es estimado con el precio del modelo ($0.40/1M entrada, $1.60/1M salida).
