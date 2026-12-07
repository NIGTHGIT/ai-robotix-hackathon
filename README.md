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


## Meigs golden case and one-command run

Install the pinned Python dependencies with `pip install -r requirements.txt`, then run `make run COLLECTION=./collection`. In this workspace, `collection` points to the locally supplied `data/` tree; input collections are git-ignored and must be provided separately in another checkout. Reports are written to `outputs/<paper_id>/report.md|json`; collection synthesis and measured run metadata are at `outputs/collection_summary.md|json` and `outputs/run_metrics.json`.

The locally supplied Meigs input includes the article, official correction, Figure 1B counts CSV, and Table 3 discrimination CSV. The supplementary appendix is unavailable; participant-level data are controlled access and no analysis code is included. The offline run marks those gaps as unassessed. Its deterministic checks recalculate Figure 1B totals/likelihood ratios, flag the Table 2 THADA percentage and the 4% vs 4.1% discrepancy, distinguish the explained 2434/2377 figure populations, and apply the correction notice to Figure 1A.

The citation verifier accepts only normalized literal substrings; approximate string similarity is rejected. Model citations are checked against indexed chunks and dropped/downgraded if they fail. See `FAILURE.md`, `RUN_DETAILS.md`, and `VIDEO_SCRIPT.md`.
