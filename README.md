# PaperAudit — AI Robotix Hackathon

Sistema automatizado de auditoría científica que revisa colecciones de artículos académicos, contrasta sus afirmaciones contra datos y código suministrados cuando es posible, y genera *Review Dossiers* con ubicaciones de evidencia verificables. El verificador rechaza citas que no aparecen literalmente en el fragmento indexado; esto reduce citas inventadas, pero no garantiza por sí solo que cada interpretación científica sea correcta.

---

## 1. Estructura del repositorio

### Recorrido de la interfaz

Al abrir PaperAudit, la interfaz solicita una clave de OpenAI y valida que sea aceptada por la API. La clave se conserva en memoria del navegador y se envía al servidor local solo para ejecutar el modelo `gpt-4.1-mini`; el servidor restaura su valor anterior al terminar la ejecución, y no la escribe en archivos ni la incluye en este repositorio. Después, el recorrido es secuencial: cargar una carpeta o ZIP, iniciar la auditoría, ver el progreso y, al terminar, abrir el artículo para inspeccionar su dossier, resumen de colección y métricas. El servidor también exige la clave para iniciar una ejecución. Para el Writeup, indica que el proveedor es OpenAI, el modelo `gpt-4.1-mini` y que la variable de ejecución del motor es `OPENAI_API_KEY`; los jueces introducen su propia clave en la pantalla inicial.

```text
ai-robotix-hackathon/
├── Makefile                        # Ejecución con un solo comando: `make run COLLECTION=./collection`
├── Dockerfile                      # Imagen multi-stage: frontend compilado + servidor Python
├── compose.yaml                    # Compose para Dokploy, con volúmenes persistentes
├── compose.local.yaml              # Publica localhost:8765 solo para desarrollo local
├── .dockerignore                   # Excluye claves, datos del concurso y outputs del contexto Docker
├── requirements.txt                # Dependencias fijadas (google-genai, pydantic, pymupdf, openpyxl, xlrd, pytest)
├── README.md                       # Documentación técnica y guía de uso
├── FAILURE.md                      # Fallo real observado en el verificador de citas y su mitigación
├── VIDEO_SCRIPT.md                 # Guion de presentación (3–4 min)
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
- **Uso de la evidencia permitida**: no busca ni utiliza evaluaciones externas. Analiza los archivos suministrados en la carpeta del artículo, incluidas las correcciones o erratas incluidas allí, además del artículo, datos, código y suplementos.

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
- Este control reduce referencias no localizables, pero no garantiza que la evidencia realmente sustente la interpretación científica. La última corrida completa verificó 26/50 citas (52%); véase [Tiempo y costo por paper](#tiempo-y-costo-por-paper-medidos).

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

La CLI lee las claves desde variables de entorno (nunca las incluyas en el repositorio; ver [`.env.example`](.env.example)). La interfaz web solicita y valida una clave OpenAI por sesión y la pasa al motor en tiempo de ejecución. La interfaz usa OpenAI `gpt-4.1-mini`; Gemini sigue disponible para la CLI.

| Variable | Valor por defecto | Proveedor / Modelo exacto | Uso |
| :--- | :--- | :--- | :--- |
| `OPENAI_API_KEY` | *(obligatoria sin `--dry-run` si usas OpenAI)* | OpenAI API | Autenticación de `/chat/completions` (ruta principal) |
| `PAPERAUDIT_PROVIDER` | auto | `openai` o `gemini` | Fuerza el proveedor si hay ambas claves |
| `PAPERAUDIT_MODEL` | `gpt-4.1-mini` si hay `OPENAI_API_KEY` | OpenAI (`gpt-4.1-mini`) | Extracción, veredictos y crítica |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Endpoint compatible con OpenAI | Proxy o gateway opcional |
| `GEMINI_API_KEY` | — | Google Gemini API | Alternativa (`PAPERAUDIT_PROVIDER=gemini`) |
| `PAPERAUDIT_FALLBACK_MODEL` | `gemini-2.5-flash-lite` | Google Gemini | Respaldo automático en la ruta Gemini ante `404`/`403` |
| `PAPERAUDIT_CONCURRENCY` | `5` | Local (ThreadPoolExecutor) | Papers concurrentes (ajustable y sujeto a límites RPM/TPM) |

---

## 4. Instalación y ejecución

> **Nota sobre los datos**: Por las reglas de la competición, los artículos de prueba no se redistribuyen en este repositorio. Coloca tu carpeta de colección en `./collection` (un subdirectorio por paper con `paper.pdf` y opcionalmente `data/`, `supplements/`, `code/`, `README.md` y correcciones o erratas suministradas). El sistema no busca evaluaciones externas; las correcciones o erratas incluidas en la carpeta suministrada sí pueden usarse, conforme a la aclaración oficial del host.

### Docker (recomendado — Windows, Linux y macOS)

La única dependencia es Docker Desktop (Windows/macOS) o Docker Engine con Compose v2 (Linux). No hace falta instalar Python ni Node, ni crear un `.env`: la imagen compila el frontend y la interfaz solicita la clave OpenAI al entrar.

```bash
git clone https://github.com/NIGTHGIT/ai-robotix-hackathon.git
cd ai-robotix-hackathon
docker compose -f compose.yaml -f compose.local.yaml up --build -d
```

Abre **http://127.0.0.1:8765**. Si el puerto está ocupado, elige otro antes del comando:

- Linux/macOS: `PAPERAUDIT_LOCAL_PORT=18765 docker compose -f compose.yaml -f compose.local.yaml up --build -d`
- Windows PowerShell: `$env:PAPERAUDIT_LOCAL_PORT="18765"; docker compose -f compose.yaml -f compose.local.yaml up --build -d`

Comandos de operación:

```bash
docker compose -f compose.yaml -f compose.local.yaml ps
docker compose -f compose.yaml -f compose.local.yaml logs -f paperaudit
docker compose -f compose.yaml -f compose.local.yaml down
```

Los volúmenes `paperaudit_outputs` y `paperaudit_uploads` conservan resultados y subidas entre reinicios. El healthcheck consulta `/api/status`.

### Cómo lo usan los jueces

El repositorio contiene solo el código: la colección de papers no viaja en Git. Desde cero, la ruta recomendada es Docker + subida por la interfaz:

1. Clona y levanta el contenedor con los comandos de arriba.
2. Abre `http://127.0.0.1:8765`, introduce una clave `OPENAI_API_KEY` válida y sube una carpeta o ZIP con los papers.
3. Ejecuta la auditoría y abre el dossier y el inspector de evidencia.

Para la CLI (requiere la instalación manual de la siguiente sección), crea la colección o apunta `COLLECTION` a los papers descomprimidos:

```bash
mkdir collection   # un subdirectorio por paper, o descomprimir el ZIP de Kaggle
make run COLLECTION=./collection
make run COLLECTION=./data/AI_Robotix_Hackathon_Papers   # alternativa
make run COLLECTION=./collection DRY_RUN=--dry-run       # sin clave
```

La clave `OPENAI_API_KEY` solo es obligatoria sin `--dry-run`. No subas los papers del hackathon al repositorio público.

### Instalación manual (alternativa sin Docker)

Con Python 3.13 y las dependencias de `requirements.txt` (Node 24 solo si recompilas el frontend):

```bash
pip install -r requirements.txt && export OPENAI_API_KEY="tu_clave" && make run COLLECTION=./collection
```

Instalación reproducible en Linux/macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
export OPENAI_API_KEY="tu_clave"
PAPERAUDIT_CONCURRENCY=5 PYTHONPATH=src python src/main.py \
  --collection ./collection --out ./outputs/demo
```

En Windows PowerShell, activa el entorno con `.venv\Scripts\Activate.ps1` y define la clave con `$env:OPENAI_API_KEY="tu_clave"`; el resto del comando Python es el mismo. Descarga la colección desde la pestaña Data de Kaggle y descomprímela localmente en `./collection`. Para procesar un solo artículo, apunta `--collection` a su carpeta, por ejemplo `./collection/01_Meigs_2008_Type_2_Diabetes`. Para probar la interfaz sin Docker, compila primero el frontend (`cd frontend && npm ci && npm run build`), vuelve a la raíz y ejecuta `PYTHONPATH=src python src/web.py --out outputs --port 8765`; abre `http://127.0.0.1:8765`.

> Para usar Google Gemini en su lugar: `export GEMINI_API_KEY="tu_clave" PAPERAUDIT_MODEL="gemini-3.5-flash-lite"`.

> El mismo comando sirve para un solo artículo: `make run COLLECTION=./data/AI_Robotix_Hackathon_Papers/01_Meigs_2008_Type_2_Diabetes`. `COLLECTION` puede apuntar a una carpeta de paper individual o a una colección completa; el pipeline detecta la estructura.

### Otros comandos útiles

Estos comandos usan Python directamente y requieren la instalación manual; con Docker la interfaz ya queda servida y normalmente no hacen falta.

```bash
# Modo offline (--dry-run, sin API key)
make run COLLECTION=./collection DRY_RUN=--dry-run

# Benchmark secuencial sin caché (escribe outputs/bench_details.md con la tabla medida)
make bench COLLECTION=./collection

# Benchmark reproducible: 3 repeticiones del mismo conjunto y configuración
make benchmark COLLECTION=./collection REPEATS=3
make benchmark COLLECTION=./collection REPEATS=3 DRY_RUN=--dry-run

# Comparar dos registros de benchmark (mismos documentos y configuración)
python src/benchmark.py --compare outputs/.benchmarks/v1/benchmark.json outputs/.benchmarks/v2/benchmark.json

# Dashboard Web
python src/web.py --out outputs --port 8765

# Tests (pasan en clon limpio sin datos de la competición)
python -m pytest -q

# Caso negativo reproducible: el texto afirma OR 1.12 / IC 1.07–1.17,
# pero la cita fuente contiene OR 1.11 / IC 1.05–1.17. Debe quedar Cannot be assessed.
python -m pytest -q tests/test_phase6_precision.py -k numeric_mismatch

# Validar invariantes de los dossiers generados (falla con código != 0)
PYTHONPATH=src python src/validate_outputs.py --out outputs/demo
```

El caso negativo es sintético y no redistribuye los papers del concurso. Comprueba que PaperAudit no marque como `Verified` un resultado cuando las cifras de la afirmación no coinciden con la cita. La prueba documenta el fallo detectado durante las corridas pagadas y el comportamiento corregido. Para una prueba integrada de solo lectura, ejecuta el pipeline con `--dry-run`; para medir calidad del modelo se necesita `OPENAI_API_KEY` y cada llamada puede generar costo.

Cada corrida escribe además `outputs/paper_metrics.json` con tiempo, tokens y costo por paper (tiempo y tokens medidos; costo estimado a partir de tokens y precio del modelo).

## 5. Docker y despliegue en Dokploy

La imagen compila React y lo sirve desde el mismo contenedor que el servidor Python. El contexto Docker excluye `.env`, la colección del concurso, `data/`, `uploads/` y `outputs/`; la imagen no contiene la colección ni API keys. Los resultados y archivos subidos se guardan en volúmenes persistentes.

### Probar con Docker local

El arranque local está descrito en la sección 4 (`docker compose -f compose.yaml -f compose.local.yaml up --build -d`). Para comprobar el estado del contenedor y de la API:

```bash
docker compose -f compose.yaml -f compose.local.yaml ps
curl -fsS http://127.0.0.1:8765/api/status
```

Abre `http://127.0.0.1:8765` (o el puerto que hayas definido en `PAPERAUDIT_LOCAL_PORT`). La interfaz pedirá la clave OpenAI cuando entres; no hace falta crear un `.env` con la clave. Para ver los logs usa `docker compose -f compose.yaml -f compose.local.yaml logs -f paperaudit`; para parar sin borrar datos ejecuta `docker compose -f compose.yaml -f compose.local.yaml down`. Los volúmenes `paperaudit_outputs` y `paperaudit_uploads` conservan resultados y subidas entre reinicios.

### Subir a Dokploy

1. Sube el código a un repositorio GitHub accesible para tu servidor. No añadas papers, claves, `.env`, `outputs/` ni `uploads/` al repositorio.
2. En Dokploy crea un **Project** y añade un servicio **Docker Compose** (no Docker Stack), conectado al repositorio y la rama. Define el Compose Path como `./compose.yaml` y despliega.
3. En la pestaña **Domains** del servicio añade tu dominio y selecciona el servicio `paperaudit` con puerto de contenedor `8765`. Configura el DNS del dominio hacia tu servidor antes de pedir HTTPS y vuelve a desplegar después de cambiar el dominio.
4. Cuando el despliegue esté saludable, abre el dominio. Cada usuario introduce su propia clave OpenAI en PaperAudit. No definas `OPENAI_API_KEY` en las variables de Dokploy ni en el Compose.
5. Protege el dominio con Cloudflare Access, VPN u otra capa de autenticación. La pantalla de API key autoriza llamadas a OpenAI; **no** es una cuenta de usuario ni protege por sí sola los dossiers y archivos cargados frente a otras personas que alcancen el dominio.

Dokploy permite configurar el dominio de Compose desde su interfaz y enrutar al puerto interno del servicio; no hace falta publicar el puerto del contenedor directamente al host. Los cambios de dominio requieren un nuevo despliegue y los volúmenes deben ser persistentes para conservar archivos entre despliegues. Consulta la [guía oficial de Compose](https://docs.dokploy.com/docs/core/docker-compose), [dominios de Compose](https://docs.dokploy.com/docs/core/docker-compose/domains) y [solución de problemas de dominios](https://docs.dokploy.com/docs/core/troubleshooting/domains).

---

## 6. Créditos y licencias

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
- Ver [`FAILURE.md`](FAILURE.md), [`docs/DOCUMENTED_FAILURE.md`](docs/DOCUMENTED_FAILURE.md) (fallo real documentado), [`docs/FASE_15_AUDITORIA_VERIFICACION.md`](docs/FASE_15_AUDITORIA_VERIFICACION.md) (auditoría de grounding y consistencia de métricas), [`docs/FASE_16_PROCEDENCIA_BENCHMARK.md`](docs/FASE_16_PROCEDENCIA_BENCHMARK.md) (procedencia estructurada y benchmark reproducible), [`docs/FASE_17_AUDITORIA.md`](docs/FASE_17_AUDITORIA.md) (motor de decisión y consistencia de evidencias) y [`VIDEO_SCRIPT.md`](VIDEO_SCRIPT.md).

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

Corrida pagada más reciente: 9 de diciembre de 2026 (America/Santo_Domingo), cinco artículos de la colección inicial, `gpt-4.1-mini` mediante Chat Completions, prompt `2026-12-09.phase6.v1`, concurrencia 5 y límite de costo USD 0,20. Resultado: 5/5 dossiers sin fallos, 5 llamadas aceptadas, 10 intentos HTTP, 0 reintentos y 0 respuestas 429.

- **Tiempo de pared:** 94,8 s (suma de tiempos individuales: 438,222 s).
- **Tokens medidos por la API:** 141.593 de entrada y 28.665 de salida.
- **Costo estimado:** USD 0,102502 total (≈USD 0,020500 por artículo), calculado con $0,40/1M tokens de entrada y $1,60/1M de salida. Puede cambiar si cambia la tarifa.
- **Citas:** texto localizado 47/57 (82,5%); ubicación correcta 54/57 (94,7%); archivo correcto 55/57 (96,5%); cita pertinente a la afirmación 44/57 (77,2%). Son controles automáticos, no una certificación humana.
- **Afirmaciones:** 30 en total; 24 `Verified` y 6 `Cannot be assessed`; 0 `Contradicted`. En 20/30 el verificador encontró evidencia citada que respalda el reclamo completo.

| Paper | Tiempo individual | Costo estimado | Citas verificadas / total |
|---|---:|---:|---:|
| 01 Meigs 2008 | 92,406 s | USD 0,020079 | 10/14 |
| 02 Cohen 2018 | 94,462 s | USD 0,023128 | 7/8 |
| 03 Strittmatter 1993 | 81,492 s | USD 0,017827 | 9/15 |
| 04 Parsons 2008 | 88,379 s | USD 0,020649 | 9/14 |
| 05 Mathys 2019 | 81,483 s | USD 0,020818 | 7/7 |

La comparación con OpenCode es una heurística léxica revisable (emparejamiento por términos y números), no una calificación del jurado: en la última comparación se emparejaron 18/35 afirmaciones y 9/41 hallazgos.

**Fallo documentado y corrección:** en la subafirmación C1 de Meigs el texto afirmaba OR 1,12 e IC 1,07–1,17, pero la cita de la Table 3 decía OR 1,11 e IC 1,05–1,17. La primera pasada marcó la cita como pertinente sin detectar la diferencia; se corrigió la verificación numérica para degradar la subafirmación a `Cannot be assessed`, quitar los números no respaldados y evitar que una cita genérica la promoviera de nuevo. Se añadió una prueba de regresión; el detalle está en [`FAILURE.md`](FAILURE.md) y [`docs/DOCUMENTED_FAILURE.md`](docs/DOCUMENTED_FAILURE.md).

### Cómo reproducir

Desde la raíz del repositorio, con Python y las dependencias de `requirements.txt` instaladas y la clave en el entorno (no en el repositorio):

```bash
MAX_RUN_COST_USD=0.20 PAPERAUDIT_CONCURRENCY=5 PAPERAUDIT_MAX_RETRIES=2 \
  PYTHONPATH=src python src/main.py --collection ./collection --out outputs/run
```

El modo web solicita y valida la clave al entrar y la exige para iniciar. El pipeline usa `OPENAI_API_KEY`; no copies claves al código, a GitHub ni al Writeup.

Guion de demostración en español, alineado con el flujo y los entregables del hackathon: [`docs/GUION_VIDEO_DEMO.md`](docs/GUION_VIDEO_DEMO.md).
