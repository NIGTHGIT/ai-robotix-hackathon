# AI Robotix Hackathon — Scientific Paper Reviewer & Evidence Tracer

Sistema automatizado para revisar colecciones de artículos científicos, verificar sus hallazgos contra datos suplementarios y código, y emitir *Review Dossiers* con trazabilidad estricta a la fuente (cero citas fabricadas).

## Arquitectura del MVP

- `src/models.py` — Esquemas Pydantic (`EvidenceChunk`, `Citation`, `ClaimCheck`, `ReviewDossier`, `CollectionSummary`).
- `src/indexer.py` — Indexador con proveniencia exacta para PDFs (`PyMuPDF`: `page`, `section`, `char_start`, `char_end`), CSVs (`line_start`, `line_end`), Excel `.xlsx`/`.xls` (`openpyxl`/`xlrd`), documentos R (`.Rd`) y código.
- `src/data_checker.py` — Inspección determinística de archivos suplementarios, fe de erratas (`correction*.pdf`), tablas y binarios R (`.rda`).
- `src/verifier.py` — Validador determinístico de citas (*grounding check*): elimina cualquier cita cuyo `chunk_id` o `evidence_quote` no exista en la fuente indexada y degrada claims sin evidencia verificada a `Cannot be assessed`.
- `src/reviewer.py` — Generación de dossiers de 7 secciones (`gemini-3.5-flash-lite` vía `google-genai`, más modo `--dry-run` offline).
- `src/main.py` — Punto de entrada de un solo comando.

## Ejecución (un solo comando)

```bash
# Modo offline (smoke test sin API key)
python src/main.py --collection data --out outputs --dry-run

# Modo completo con Gemini API (sin búsqueda web externa)
export GEMINI_API_KEY="tu_api_key"
python src/main.py --collection data --out outputs --model gemini-3.5-flash-lite
```

## Dashboard Web (Inspección visual de Dossiers y Evidencia)

```bash
python src/web.py --out outputs --port 8765
```

Luego abre `http://127.0.0.1:8765` en tu navegador.

## Tests

```bash
pytest -v
```

