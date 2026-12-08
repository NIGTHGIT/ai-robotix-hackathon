# Fase 13 — Validación final, evidencia cuantitativa y causas raíz

## Qué cambió

- **Validación por etapas de citas (`src/verifier.py`, `src/precision.py`, `src/models.py`)**: las citas y los candidatos de evidencia guardan resultados separados para existencia literal (`text_exists`), exactitud de ubicación (`location_correct`, incluyendo página PDF, página impresa declarada o en `location`, sección, tabla/figura u hoja/celdas), exactitud de fuente (`source_correct`), relevancia (`claim_relevant`) y respaldo de la afirmación (`claim_supported`). El campo heredado `verified` solo describe grounding literal; no equivale a respaldo científico.
- **Preservación de candidatos y recuperación completa (`src/precision.py`)**: `recover_from_omitted_chunks` conserva en `candidate_evidences` los candidatos rechazados por relevancia, sobreafirmación o guardia estadística, y asigna los cinco indicadores booleanos de validación cuando una cita recuperada supera todas las comprobaciones.
- **Extracción de evidencia cuantitativa y multimodelo (`src/precision.py`, `src/models.py`)**: `QuantitativeCheck` incorpora `p_value`, `sample_size`, `statistical_model` y `associated_table_or_figure` junto con `unit`, `denominator` y `confidence_interval`. El extractor determinista `extract_quantitative_evidence` (y `split_model_results`) identifica valores, unidades, denominadores, intervalos de confianza, valores P, tamaños muestrales, modelos estadísticos y tablas/figuras asociadas, separando resultados por modelo cuando una afirmación menciona más de uno.
- **Separación de 4 niveles de verificación (`src/models.py`, `src/precision.py`, `src/main.py`)**: `DataVerificationLevel` diferencia de forma independiente `documental_validation`, `quantitative_consistency`, `independent_recalculation` y `computational_reproduction`. Las comprobaciones que solo verifican inclusión dentro de un intervalo de confianza se clasifican como `quantitative_consistency` y no se declaran como recálculo independiente ni reproducción estadística.
- **Auditoría de denominadores y consistencia (`src/precision.py`)**: los chequeos cuantitativos registran `discrepancy_classification` (`CONFIRMED_ERROR`, `APPARENT_DISCREPANCY`, `EXPLAINED_DIFFERENCE`, `UNRESOLVED`). `validate_dossier_consistency` verifica cotas numéricas entre resumen y citas, degrada afirmaciones `Verified` sin citas respaldadas, marca sobreafirmaciones en el resumen cuando hay afirmaciones `Cannot be assessed` o `Contradicted`, y valida la coherencia de estados de citas. Se eliminaron constantes numéricas específicas de un artículo en `_question_topic_bucket`.
- **Evaluation Center (`src/main.py`, `frontend/src/views/EvaluationCenterView.tsx`)**: `run_metrics.json` y la vista de Evaluation Center exponen contadores con numerador y denominador explícitos para `citation_validation` (`text_exists`, `location_correct`, `source_correct`, `claim_relevant`, `claim_supported`) y `quantitative_validation` (`values_recalculated`, `complete_reproductions`, `discrepancies_explained`, `unresolved_problems`), además de los 4 niveles de verificación.

## Causas raíz

1. El campo heredado `verified` representaba presencia textual y se podía interpretar como veredicto científico.
2. El índice conocía la página PDF, página impresa y sección reales, pero no siempre se contrastaban contra lo declarado en el dossier (incluido `printed p. X` dentro de `location`).
3. Las citas recuperadas en `recover_from_omitted_chunks` no rellenaban los 5 flags booleanos de validación y los candidatos rechazados por relevancia o sobreafirmación se descartaban sin quedar registrados.
4. La presencia de tablas o comprobaciones de intervalo de confianza podía confundirse con recálculo independiente o reproducción estadística si no existía un nivel separado de consistencia cuantitativa.
5. `validate_dossier_consistency` solo verificaba cotas de porcentaje en el resumen y no comprobaba coherencia entre afirmaciones `Verified`, citas respaldadas y sobreafirmaciones del resumen.

## Comparación archivada antes/después

Se usó la última ejecución archivada que contenía los cinco artículos (`20261208-024228_40a5a6`). El historial original en `outputs/.history/20261208-024228_40a5a6/` permanece intacto. Los dossiers derivados están en `outputs/phase13_review_20261208-024228_40a5a6/`; son una revalidación determinista de citas, consistencia y postprocesamiento, no una nueva corrida LLM.

| Artículo | Afirmaciones verificadas antes → después | Texto presente | Ubicación correcta | Fuente correcta | Evidencias con respaldo | Resultado |
|---|---:|---:|---:|---:|---:|---|
| Meigs | 3/4 → 2/4 | 3/3 | 2/3 | 3/3 | 2 | Una cita no superó la comprobación completa de ubicación y la afirmación quedó no evaluable. |
| Cohen | 7/7 → 7/7 | 7/7 | 7/7 | 7/7 | 7 | Citas consistentes con los metadatos indexados. |
| Strittmatter | 1/4 → 1/4 | 4/4 | 2/4 | 4/4 | 1 | Se recuperó una cita archivada con metadatos completos; las citas con ubicación inconsistente conservan incertidumbre. |
| Parsons | 5/5 → 5/5 | 9/9 | 9/9 | 9/9 | 7 | Citas y ubicaciones consistentes. |
| Mathys | 5/5 → 5/5 | 5/5 | 5/5 | 5/5 | 5 | Citas y ubicaciones consistentes. |

## Validación ejecutada

- `cd frontend && npm run build` (`tsc -b && vite build`): completado sin errores.
- Suite principal (`tests/test_phase13_validation.py`, `tests/test_web.py`, `tests/test_mvp.py`, `tests/test_phase6_precision.py`, `tests/test_phase8_consistency.py`, `tests/test_phase9_recovery.py`): **58 pasaron** en 14.43s.
- Suite de estabilidad (`tests/test_phase5_stability.py`, 5 repeticiones sobre los 5 artículos de regresión): **18 pasaron** en 27.78s.
- Total de pruebas automatizadas ejecutadas tras la última edición: **76 pasaron, 0 fallaron**.

## Limitaciones pendientes

- Los dossiers derivados en `outputs/phase13_review_20261208-024228_40a5a6/` son reproducciones deterministas de la última ejecución archivada; no se volvió a invocar un LLM ni se regeneraron análisis desde cero.
- La reproducción computacional (`computational_reproduction`) permanece no ejecutada (`not_performed` / `not_reproducible`) por ausencia de un sandbox aislado para código no confiable y, en varios artículos, por falta de microdatos o scripts completos.
- La extracción automática de unidades, denominadores, intervalos de confianza, valores P, modelos estadísticos y relaciones tabla/figura depende de la calidad de extracción del PDF/tablas y de patrones deterministas generales; no sustituye una auditoría estadística experta completa.
