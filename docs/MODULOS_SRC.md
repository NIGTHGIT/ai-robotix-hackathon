# Referencia de módulos de `src/`

> Documento técnico del proyecto PaperAudit (AI Robotix Hackathon 2026).
> Cubre los **21 módulos Python** de `src/`.
> Para el flujo funcional completo, ver [`COMO_AUDITA_UN_ARTICULO.md`](COMO_AUDITA_UN_ARTICULO.md).

## Vista general

| Módulo | Líneas | Capa | Rol en una frase |
|---|---:|---|---|
| `version.py` | 3 | Contrato | Versión única del motor, registrada en procedencia y benchmarks. |
| `perf.py` | 203 | Infraestructura | Caché de extracción, recuperación híbrida y telemetría de etapas. |
| `recovery.py` | 212 | Recuperación | Segunda búsqueda acotada de evidencia para claims no resueltos. |
| `validate_outputs.py` | 226 | Validación | Validación fail-closed de dossiers ya generados. |
| `decision.py` | 285 | Política | Única fuente de verdad para comparar cifras y clasificar resultados. |
| `eval_benchmark.py` | 328 | Evaluación | Benchmark independiente de 5 disciplinas + casos adversariales. |
| `benchmark.py` | 350 | Evaluación | Arnés de benchmark reproducible con repeticiones y comparación de versiones. |
| `baseline_compare.py` | — | Evaluación | Compara dossiers por ID exacto de artículo y empareja claims/hallazgos uno a uno con una puntuación léxica y numérica de revisión. |
| `reprocess_dossier.py` | — | Post-proceso | Reaplica las verificaciones deterministas a un dossier guardado en una salida nueva, sin llamada LLM ni sobrescritura del original. |
| `recompute.py` | 400 | Recálculo | Técnicas puras REC/DEN/DTA sobre filas, conteos y valores. |
| `indexer.py` | 492 | Ingesta | Indexación con procedencia de PDFs, tablas, datos y código. |
| `stability.py` | 893 | Estabilidad | Registro canónico de claims, hashes, comparación entre corridas e indicadores. |
| `eval_center.py` | 1004 | Evaluación | Centro de evaluación con criterios, fixtures y historial. |
| `data_checker.py` | 1020 | Inspección | Chequeos deterministas de datos, suplementos y código; despacha recálculos. |
| `main.py` | 1039 | Entrypoint | CLI orquestadora: indexa, revisa, verifica, finaliza y exporta. |
| `dispatch.py` | 1403 | Recálculo | Registro forma de tabla / patrón de texto → técnica → `QuantitativeCheck`. |
| `models.py` | 1420 | Contrato | Esquemas Pydantic de chunks, citas, dossier, métricas y manifiesto. |
| `reviewer.py` | 1428 | Generación LLM | Prompt, llamada al modelo, crítico, caché, presupuesto y resumen de colección. |
| `web.py` | 1556 | Entrypoint | Servidor HTTP local, API, sesiones, historial y servido seguro de archivos. |
| `verifier.py` | 1799 | Verificación | Grounding determinista de citas y compuertas de veredicto. |
| `precision.py` | 5016 | Post-proceso | Capa de precisión científica, coherencia, hallazgos y preguntas. |

El conteo de líneas cambia con cada modificación; la tabla describe la responsabilidad de cada módulo.

## Mapa de dependencias

```text
version.py ──┐
models.py ───┼──> decision.py ──> dispatch.py ──> data_checker.py ──> main.py
             │         │              │                              ▲
             │         └──────────────┼──> precision.py ─────────────┤
             │                        └──> verifier.py ──────────────┤
             │                                                       │
reviewer.py ─┴──> recovery.py                    indexer.py ─────────┘
perf.py ──> indexer.py / reviewer.py
stability.py ──> precision.py / main.py / benchmark.py
web.py ──> main.py
validate_outputs.py ──> models.py / verifier.py
eval_center.py / eval_benchmark.py ──> main.py / models.py
```

Regla de diseño: `decision.py` importa **solo** `models.py`, así que no crea ciclos; los módulos que clasifican el mismo resultado llaman a sus funciones en vez de duplicar reglas.

---

## 1. `version.py`

- **Rol:** única fuente de verdad de la versión del motor.
- **Contenido:** `ENGINE_VERSION` (actualmente `2026-12-08.phase17.v1`).
- **Consumido por:** `data_checker`, `main`, `benchmark`, `web`, `validate_outputs`, `run_log.json` y la metadata de generación de cada dossier.

## 2. `models.py`

- **Rol:** contratos Pydantic de todo el sistema y coerción de enums del LLM.
- **Modelos principales:**
  - Evidencia y procedencia: `EvidenceChunk`, `Citation`, `EvidenceCandidate`, `EvidenceValidationEvent`.
  - Claims: `ClaimCheck`, `SubClaimCheck`, `CanonicalClaimRecord`.
  - Métricas y verificación: `MetricSpec`, `MetricComparison`, `VerificationRecord`, `VerificationSummary`, `VerificationRegister`, `VerificationControl`, `DataVerificationLevel`.
  - Dossier: `ReviewDossier`, `DataCodeCheck`, `ReportingGaps`, `InconsistencyItem`, `Finding`, `SampleSizeInvestigation`, `EconomicAnalysisItem`, `EvidenceRecovery`.
  - Registros auxiliares: `CorrectionRecord`, `InternalContradiction`, `SampleDiscrepancyRecord`, `ClaimChangeLog`, `RecommendationDriver`, `RecommendationExplanation`, `ConfidenceBreakdown`, `ContextCoverageStats`, `PrePublicationReport`, `DossierIndicators`.
  - Corrida: `RunManifest`, `CollectionSummary`.
  - Extracción híbrida: `ReportedStatisticInput`.
- **Mecanismos:** `_coerce_choice` mapea variantes del LLM al literal canónico; cada campo enum tiene su validador. Los literales canónicos válidos se conservan estrictos.
- **Decisión de diseño:** un campo malformado del modelo no debe descartar el dossier completo; se coacciona o se usa un valor conservador por defecto.

## 3. `indexer.py`

- **Rol:** convertir la carpeta del paper en `EvidenceChunk` trazables.
- **Funciones clave:**
  - `is_prohibited_assessment_file` — excluye solo evaluaciones externas (peer reviews, comentarios, réplicas de terceros).
  - `extract_pdf_pages` — texto por página con PyMuPDF.
  - `_chunk_text` — ventanas con solapamiento y offsets.
  - `_detect_section` — sección aproximada (Abstract, Methods, Results, …).
  - `index_pdf`, `index_csv_or_text`, `index_ipynb`, `index_excel`, `index_rdata`, `index_parquet_or_hdf`, `index_compressed_preview`.
  - `discover_paper_dirs` — descubre papers en una colección.
  - `index_paper_folder` — orquesta la indexación de un paper.
- **Invariante:** el ID de chunk codifica paper, ruta, página y orden: `<paper_id>::<rel_path>::p<page>::c<idx>`.

## 4. `perf.py`

- **Rol:** rendimiento y reutilización.
- **Clases/funciones:** `ModelTaskConfig` (configuración centralizada de tareas del modelo), `ExtractionCache` (caché de extracción en disco), `HybridRetriever` (recuperación léxica + embedding hasheado + coseno), `StageTelemetry` (tiempos por etapa), `file_sha256`.
- **Uso:** acelerar la indexación repetida y la selección de contexto sin cambiar resultados.

## 5. `data_checker.py`

- **Rol:** inspección determinista, genérica y basada en patrones sobre datos, suplementos y código.
- **Función pública:** `inspect_paper_assets(paper_dir)` → diccionario con `csv_checks`, `excel_checks`, `r_and_code_checks`, `unreadable_or_binary`, `generic_checks`, `metric_comparisons`, `executions`, `quantitative_checks`, `author_questions`.
- **Internos clave:**
  - `_generic_csv_checks` — rangos de porcentajes/p-valores, ICs, fracciones vs porcentajes, suma simplex (solo distribuciones exhaustivas), tabla 2xN con chi²/Fisher, likelihood ratios positivos.
  - `_generic_pdf_checks` — patrones sobre el texto: ICs, porcentajes >100, conteo(porcentaje), cotas “at most”, rangos teóricos vs observados, tamaños de muestra múltiples.
  - `_record_execution` — escribe `ExecutionRecord` con hash, operación, parámetros, salida, versión y limitaciones.
  - `_metric_comparison` / `_metric_spec` — construyen comparaciones auditables.
- **Integración:** llama a `dispatch_table` / `dispatch_text` / `dispatch_cross_text` de `dispatch.py` para cada CSV, hoja Excel y página del PDF principal.

## 6. `recompute.py`

- **Rol:** motor de recálculo puro, sin dominio ni nombre de paper.
- **Funciones:** `classify_table_shape`, `extract_numbers_with_context`, `contingency` (REC-02), `difference_from_reported_se` (REC-02 variante SE: `Z = (a-b)/sqrt(se_a²+se_b²)` cuando el paper da media ± EE y no denominadores), `implied_count` (REC-06), `count_unique` (REC-05), `summary_stats` (REC-03), `reconcile_denominators` (DEN-01), `exactly_vs_at_least` (DEN-03), `median_stratum_vs_global` (REC-07), `classification_metrics` (REC-04), `compare_object_to_text` (DTA-01), `label_order_consistency` (DTA-02).
- **Contrato de salida:** diccionario con `status` canónico compatible con `decision.QUANTITATIVE_OUTCOMES` y los inputs usados, para que el llamador solo tenga que renderizar.

## 7. `dispatch.py`

- **Rol:** conectar formas de tabla y patrones de texto con las técnicas de `recompute.py` y convertirlas en `QuantitativeCheck`.
- **Tipos:** `DispatchOutcome` (técnica, estado, check, ejecución, comparación, pregunta), `TextRule`, `TableRule`.
- **Registros:** `TEXT_RULES` (REC-06+REC-02 y REC-02+SE), `TABLE_RULES` (REC-05, REC-03, REC-04, DEN-02, DEN-03, REC-07, DTA-02).
- **Funciones públicas:** `collect` (inyecta resultados en el reporte de assets), `dispatch_text`, `dispatch_table`, `dispatch_cross_text` (DTA-01 objeto vs texto), `extract_category_counts`, `dispatch_reported_statistics` (híbrido: el LLM transcribe frecuencias, denominadores o errores estándar; el motor calcula).
- **Invariante:** si ninguna regla aplica → `not_applicable`, sin hallazgo ni pregunta.

## 8. `decision.py`

- **Rol:** políticas únicas compartidas por verificador, precisión y dashboard.
- **Funciones clave:**
  - `contexts_comparable` (MAG-01) junto con `metric_topic`, `number_unit`, `number_role`, `roles_comparable`.
  - `aggregate_claim_verdict` — veredicto de claims compuestos.
  - `classify_metric_comparison` y `classify_quantitative_check` — mapean a `QUANTITATIVE_OUTCOMES`.
  - `summarize_quantitative_outcomes`, `classify_reference`.
- **Invariante:** `not_comparable` nunca es una discrepancia.

## 9. `reviewer.py`

- **Rol:** generación del dossier con LLM y resumen de colección; también el modo offline.
- **Presupuesto y caché:** `RunBudgetExceeded`, `configure_run_budget`, `charge_run_budget`, `run_budget_spent`, `_llm_cache_key/read/write`.
- **Proveedores:** `resolve_provider`, `_openai_chat_json`, `_generate_with_backoff`, `_call_with_model_fallback`, `estimate_cost_usd`, `classify_api_error`.
- **Prompts y parseo:** `_build_review_prompt`, `_select_context_chunks`, `_format_chunks_for_prompt`, `_repair_note`.
- **Entradas públicas:** `review_paper_dry_run`, `review_paper_llm_with_usage`, `review_paper_openai_with_usage`, `review_paper_gemini_with_usage`, `recover_claims_*`, `build_collection_summary`, `render_dossier_markdown`.
- **Invariante:** el modelo no inventa cifras; si una cifra no está en el contexto o en una ejecución, no debe aparecer como verificada.

## 10. `recovery.py`

- **Rol:** pasada acotada de recuperación para claims que fallaron el primer grounding.
- **Funciones:** `claim_key`, `unresolved_claims`, `build_candidates`, `build_recovery_prompt`, `apply_recovery_output`, `_verify_citation`.
- **Invariante:** cada cita devuelta se re-verifica contra el chunk; una sola cita fabricada invalida esa recuperación.

## 11. `verifier.py`

- **Rol:** verificador determinista de citas y grounding; cero citas fabricadas.
- **Normalización:** `_normalize`, `normalize_quote`, `_normalize_with_offsets`, `_ocr_normalize`, `_snap_ocr_quote` (espacios, guiones de fin de línea, operadores, OCR).
- **Etapas de referencia:** localización, literalidad, ubicación, fuente, relevancia y soporte.
- **Compuertas:** `_source_not_evidence` (README/título/metadata), `_asserts_result`, `detect_overclaiming` (hipótesis/causalidad), `detect_statistical_misinterpretation`, `classify_statistical_domain`, `_missing_numbers`, `_construct_conflict`.
- **Salida:** `verify_dossier_grounding(dossier, chunks_by_id)` → dossier verificado + estadísticas de citas.
- **Invariante:** una cita que no es subcadena literal normalizada se descarta; nunca se acepta por similitud semántica.

## 12. `precision.py`

- **Rol:** capa de precisión científica y post-proceso final del dossier (el módulo más grande).
- **Comparabilidad:** `compare_metric_specs`, `apply_metric_comparability`, `_classify_difference_category`, `_comparison_status`, `_is_rounding_difference`.
- **Claims y evidencia:** recuperación de subclaims, consolidación del registro de recuperación, `_reapply_evidence_floor`, `_rollup_composite_verdict`, `split_measurement_and_significance` (separa una afirmación de significación no reproducida de las mediciones verificadas), `add_main_table_claims` (claim descriptivo y verificado para una tabla principal ya usada por un chequeo), `add_sample_composition_claims` (transcribe divisiones explícitas de la muestra con cita literal), `deduplicate_semantic_claims` (vía `stability`).
- **Hallazgos:** `add_deterministic_findings` (diferencias descriptivas en controles y redondeo tabular identificable), `classify_findings`, `_finding_from_metric`, `_finding_from_quantitative`, `_finding_from_inconsistency`, `_finding_from_sample`, `_finding_from_economic`, `_finding_from_recovery`, deduplicación y merge.
- **Preguntas:** `derive_questions_from_findings`, `deduplicate_author_questions`, `sanitize_author_questions`, `refine_editorial_recommendation_and_questions`.
- **Tamaños de muestra:** `find_sample_size_mentions`, `validate_sample_size_investigations`, `classify_sample_discrepancies`.
- **Correcciones:** `extract_corrections` (COR-01).
- **Análisis económico:** `_merge_economic_items`, `validate_economic_analysis`.
- **Registro y niveles:** `build_verification_register`, `build_three_level_verification`.
- **Orquestación:** `finalize_dossier(dossier, chunks, assets, initial_chunk_ids)` ejecuta todo en orden antes de exportar.
- **Invariante:** no relaja el grounding; solo añade coherencia, comparabilidad y clasificación.

## 13. `stability.py`

- **Rol:** estabilidad entre corridas y registro canónico de claims.
- **Claims:** `normalize_claim_text`, `claims_are_compatible`, `claim_similarity`, `compute_claim_id`, `classify_claim_type`, `build_canonical_claim_registry`, `align_claims_between_runs`, `deduplicate_semantic_claims`.
- **Hashes y corridas:** `compute_documents_hash`, `compute_chunks_hash`, `classify_run_kind`, `compare_two_runs`, `compute_stability_metrics`, `run_stability_benchmark`.
- **Métricas:** `summarize_claim_outcomes`, `claim_metrics_payload`, `compute_grounding_stats`, `compute_dossier_indicators`.
- **Utilidades:** `collect_unique_citations`, `collect_reference_records`, `iter_dossier_citations`, `citation_identity`.
- **Constantes:** `PROMPT_VERSION`, `LLM_DETERMINISTIC_CONFIG`, `FINAL_CLAIM_VERDICTS`, `SCIENTIFIC_STATUS_ORDER`.

## 14. `benchmark.py`

- **Rol:** arnés de benchmark reproducible.
- **Funciones:** `run_benchmark` (N repeticiones con configuración fija), `_rep_snapshot`, `_aggregate_variability`, `render_benchmark_markdown`, `compare_benchmarks` (solo compara registros con los mismos documentos/configuración), `main`.
- **Esquema:** `paperaudit.benchmark.v1`; registra commit, versión del motor, modelo, parámetros, prompt, hashes, tokens, costo, tiempo, resultados y errores.

## 15. `eval_benchmark.py`

- **Rol:** benchmark independiente de 5 disciplinas + casos adversariales con ground truth no visto.
- **Funciones:** `run_independent_benchmark`, `_pdf` (fixtures sintéticos).
- **Salida:** métricas de documentos evaluados y casos adversariales superados.

## 16. `eval_center.py`

- **Rol:** Centro de Evaluación real y basado en evidencia.
- **Funciones:** `_build_eval_fixtures`, `_subtest`, `run_evaluation_suite`, `render_eval_markdown`, `list_eval_runs`, `get_eval_run`, `_load_eval_history`, `_save_eval_run`.
- **Datos:** `CRITERIA_META` define los criterios de la rúbrica; el historial vive en `outputs/.db/eval_history.json`.

## 17. `validate_outputs.py`

- **Rol:** validación fail-closed de dossiers ya generados.
- **Funciones:** `validate_dossier(dossier, paper_dir)` y `validate_output_dir(out_dir, require_collection_summary=True)`.
- **Comprueba:** veredicto derivado de subclaims, citas literales y no truncadas, notas que contradicen un veredicto Verified, preguntas mezcladas de idioma, `published_result` que dice “same as recomputed”, “selected 0 chunks”, “Initial prompt context” en gaps, recomendación Major/Reject sin sustento, metadata de generación incompleta.

## 18. `web.py`

- **Rol:** servidor HTTP local para la UI y la API.
- **Seguridad:** `MAX_FILE_BYTES`, `MAX_ZIP_UPLOAD_BYTES`, `MAX_ZIP_BYTES`, `ALLOWED_EXTS`, `_sanitize_relative_path`, `_safe_extract_zip` (path traversal y tamaño).
- **Sesiones y colecciones:** `cleanup_old_sessions`, `scan_collection`, `_find_collection_root`, `_extract_collection_metadata`, `_prepare_filtered_collection`.
- **Corridas e historial:** `_create_run_record`, `_run_background_audit`, `_snapshot_run_paper`, `_archive_run`, `_sync_history_db`, `_list_history_runs`, `_recover_interrupted_runs`, `_resolve_run_dir`.
- **Archivos:** `_load_json`, `_load_chunks`, `_classify_file`, `_clear_output_papers`.
- **Entrypoint:** `main` con `--out` y `--port`.

## 19. `main.py`

- **Rol:** CLI única que orquesta una corrida completa.
- **Funciones:**
  - `_load_dotenv`, `_git_commit`, `_generation_metadata`, `_hash_paper_dir` (procedencia).
  - `_process_single_paper` (indexa + inspecciona en paralelo, revisa, aplica extracción híbrida, verifica, finaliza, exporta JSON/MD y checkpoints).
  - `run_pipeline` (pool concurrente, reintento secuencial acotado, agregación de métricas, resumen de colección, `run_metrics.json`, `run_stats.json`, `run_log.json`, `paper_metrics.json`).
  - `write_bench_report`.
  - `main` (argparse: `--collection`, `--out`, `--model`, `--dry-run`, `--use-cache`, `--bench`, `--fetch-cited-data`).

---

## Convenciones comunes

- `from __future__ import annotations` y docstrings de módulo.
- Funciones pequeñas, deterministas y tipadas cuando aporta claridad.
- Los errores de un paper no abortan la colección: se genera un dossier de contingencia válido.
- Nada se marca como verificado sin una ejecución o una cita literal verificada.
- Los tests no usan nombres de papers como lógica; los ejemplos son regresión.

*Última actualización: commit `015cb80` + este documento.*

> **FASE 2–3 del agente (posterior a este documento):** se añade el paquete
> `src/tools/` con `contract.py`, `registry.py`, `executor.py` y `builtin.py`,
> más `src/planner.py` (AuditPlan y validación) y `src/orchestrator.py`
> (ejecución acotada). El diseño está en
> [`ARQUITECTURA_AGENTE.md`](ARQUITECTURA_AGENTE.md). Los 19 módulos raíz
> descritos arriba no cambian.
