# Fase 14 — Consistencia lógica, contradicciones y calibración de recomendaciones editoriales

## 1. Diagnóstico de problemas previos

1. **Comparabilidad métrica incompleta**: `MetricSpec` no incluía tamaño de muestra, modelo estadístico, subgrupo, periodo de seguimiento ni versión del documento/tabla, y `_field_difference` fallaba en cadenas cortas idénticas como `"k/n"` cuando `_tokens` filtraba tokens de longitud `< 3`.
2. **Clasificación de diferencias**: las comparaciones métricas no distinguían explícitamente entre contradicción real, diferencia por población/subgrupo, diferencia metodológica, redondeo, diferencia entre texto/tabla/figura e información insuficiente.
3. **Auditoría de consistencia parcial**: `validate_dossier_consistency` no cruzaba discrepancias métricas entre resultados principales y suplementos, inconsistencias de denominadores confirmadas ni contradicciones entre conclusiones y limitaciones.
4. **Confianza global acoplada a citas**: no existía un desglose separado entre extracción documental, verificación de evidencias, evaluación metodológica y recomendación editorial, ni un tope explícito ante limitaciones o contradicciones pendientes.
5. **Ausencia de puerta previa a publicación**: faltaba un validador obligatorio previo a la emisión final del dossier que verificara todos los invariantes y expusiera errores bloqueantes o pendientes en el Evaluation Center.

## 2. Cambios arquitectónicos y técnicos

- **Esquemas (`src/models.py`)**:
  - `MetricSpec` amplía dimensiones con `sample_size`, `statistical_model`, `subgroup`, `follow_up_period` y `document_version`.
  - `MetricComparison` añade `difference_category` (`real_contradiction`, `population_difference`, `methodology_difference`, `rounding_difference`, `text_table_figure_difference`, `insufficient_information`, `consistent`).
  - `InternalContradiction` añade `compared_values`.
  - Nuevos modelos `ConfidenceBreakdown`, `PrePublicationCheckItem` y `PrePublicationReport`, más `problem_classification` en `ReviewDossier`.
- **Comparabilidad, consistencia, calibración y puerta previa (`src/precision.py`)**:
  - `compare_metric_specs` y `apply_metric_comparability` evalúan todas las dimensiones documentadas, detectan redondeo (`_is_rounding_difference`) y clasifican `difference_category` sin inventar explicaciones cuando falta información.
  - `validate_dossier_consistency` audita resumen vs afirmaciones, afirmaciones vs evidencias, discrepancias métricas/suplementarias, denominadores confirmados y conclusiones vs limitaciones.
  - `refine_editorial_recommendation_and_questions` clasifica problemas en 6 categorías y alinea `recommendation_rationale` con `recommendation` (la falta de código/datos/suplementos por sí sola no fuerza `Major revision`).
  - `calibrate_confidence` separa los 4 ejes de confianza y limita `overall` cuando hay limitaciones, datos faltantes, contradicciones pendientes o afirmaciones no evaluables.
  - `run_pre_publication_validator` ejecuta 9 comprobaciones obligatorias (`PP-01`..`PP-09`) al final de `finalize_dossier`, reparando lo corregible de forma determinista y conservando explícitamente errores bloqueantes y pendientes.
- **Pipeline y Evaluation Center (`src/main.py`, `frontend/src/views/EvaluationCenterView.tsx`)**:
  - `run_metrics.json` añade `consistency_validation` (`contradictions_detected`, `contradictions_resolved`, `contradictions_pending`, `summary_consistent`, `recommendation_consistent`, `confidence_calibrated`, `pre_publication_passed`, `pre_publication_blocking_errors`).
  - El Evaluation Center muestra las métricas reales de consistencia lógica, calibración de confianza y puerta previa a publicación.

## 3. Validación ejecutada

- **Frontend**: `cd frontend && npm run build` (`tsc -b && vite build`) completado sin errores.
- **Pruebas automatizadas**: suite de Fase 14 (`tests/test_phase14_consistency.py`), Fase 13 (`tests/test_phase13_validation.py`), web (`tests/test_web.py`) y regresión (`test_mvp.py`, `test_phase6_precision.py`, `test_phase8_consistency.py`, `test_phase9_recovery.py`) ejecutadas tras la última edición.

## 4. Limitaciones pendientes

- Las pruebas de regresión sobre los 5 artículos reales se ejecutan en modo determinista (`dry-run` / postprocesamiento); no sustituyen una nueva ejecución completa contra LLM externo ni ejecución de scripts de los artículos en sandbox aislado.
- Si una justificación editorial o resumen proviene de un dossier archivado con contradicciones internas reales, el validador previo a publicación las conserva explícitamente como pendientes o bloqueantes en `pre_publication_report` en lugar de ocultarlas.

