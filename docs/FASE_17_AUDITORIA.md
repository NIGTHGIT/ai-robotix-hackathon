# Fase 17: auditoría y estabilización del motor de decisión

## 1. Auditoría inicial

Mapa de responsabilidades del pipeline (todos en `src/`):

| Etapa | Módulo / función |
| :--- | :--- |
| Claim decomposition | `reviewer` (prompt), `models.ReviewDossier.evidence_check[].subclaims` |
| Subclaim verification | `verifier.verify_dossier_grounding` |
| Citation grounding | `verifier` (normalización, ubicación, literalidad, relevancia) |
| Adaptive evidence recovery | `precision._recovery_fallback`, `precision.recover_from_omitted_chunks`, `precision.recover_subclaim_evidence`, `recovery.py` |
| Quantitative verification | `data_checker`, `precision.build_verification_register` |
| Metric comparison | `precision.apply_metric_comparability`, `models.MetricComparison` |
| Finding generation | `precision.classify_findings` + `_finding_from_*` |
| Finding deduplication | `precision.classify_findings` (bloque final) |
| Author questions | `reviewer` (prompt), `precision.derive_questions_from_findings`, `precision.deduplicate_author_questions` |
| Editorial recommendation | `precision.refine_editorial_recommendation_and_questions` |
| Dashboard aggregation | `main.run_pipeline`, `stability.compute_dossier_indicators`, `web.py`, frontend |

### Clasificaciones independientes para el mismo resultado

1. **Veredicto compuesto:** el verificador tenía su propia lógica de subafirmaciones y `precision._rollup_composite_verdict` otra distinta.
2. **Resultado cuantitativo:** `MetricComparison.status`, `QuantitativeCheck.status`, `VerificationRecord.status`, `Finding.finding_type` y los contadores del dashboard clasificaban por separado la misma comparación.
3. **Referencias:** `grounding_stats` contaba intentos; `indicators` contaba citas; el inspector mostraba citas aceptadas. Tres denominadores.
4. **Recomendación:** la justificación se redactaba en texto libre sin referencias a los hallazgos registrados.

### Causas raíz reconstruidas con los historiales

1. **Doble conteo de afirmaciones.** `claim_metrics` sumaba `partially_supported` (dimensión de estado) con `verified`/`cannot_be_assessed` (dimensiones de veredicto). En el historial `20261208-144842_d44be20a`: `2 + 2 + 0 + 3 = 7` sobre `total: 5`.
2. **Tres distribuciones para las mismas afirmaciones.** La barra de veredictos (3 valores), los indicadores (5 estados) y `claim_metrics` (mezcla) se mostraban sin etiquetar en la misma interfaz.
3. **`not_comparable` contado como discrepancia.** `main` recorría `metric_comparisons` por `status == "discrepancy"` sin mirar `comparability`; el registro y los hallazgos repetían la misma regla.
4. **Nivel 3 inferido por texto.** Documentado en la Fase 16: se sustituyó por `ExecutionRecord`; en Fase 17 se consolida la materialización de chequeos desde registros y el rechazo de registros inventados por el modelo.
5. **Hallazgos con ID posicional.** `F-01`, `F-02`... cambiaban entre corridas; no había relaciones ni estado de resolución.
6. **Duplicados de hallazgos fusionados por cifras compartidas.** `_same_finding_issue` devolvía duplicado con solo compartir fuente y dos números, aunque los valores difirieran.
7. **Redondeo demasiado tolerante.** `_is_rounding_difference("0.581", "0.534")` devolvía `True` (diferencia 0.047 ≤ 0.05).
8. **Dimensiones mezcladas en `quantitative_validation`.** Los tamaños de muestra entraban en el mismo denominador que las comparaciones métricas: 49 "unresolved" del historial reciente mezclaban ambos.
9. **Recuperación que cambiaba el estado por sí sola.** `recover_from_omitted_chunks` asignaba `Verified` sin pasar por la política de afirmaciones; los registros de recuperación no tenían contadores ni historial de intentos y el campo `rationale` se perdía silenciosamente (Pydantic ignora campos desconocidos: el modelo define `explanation`).
10. **Preguntas generadas sin límite.** La derivación inicial desde hallazgos produjo 69 preguntas en la corrida de regresión; se limitó a hallazgos accionables (severidad alta/media) con tope de 10.

## 2. Políticas canónicas implementadas

### 2.1 `src/decision.py` (nuevo)

Módulo ligero (solo importa `models`) con las decisiones compartidas:

- `aggregate_claim_verdict(check)` → `(verdict, scientific_status, note)`.
  - cualquier subafirmación `Contradicted` → `Contradicted`;
  - todas `Verified` → `Verified`;
  - algunas `Verified` y otras pendientes → `Cannot be assessed` + `PARTIALLY_SUPPORTED`;
  - ninguna verificada → `Cannot be assessed` + `INSUFFICIENT_EVIDENCE`;
  - nunca asciende una afirmación contradicha o protegida por la guarda estadística.
- `classify_metric_comparison` y `classify_quantitative_check` con el conjunto centralizado: `consistent`, `confirmed_discrepancy`, `not_comparable`, `insufficient_information`, `not_performed`, `execution_error`.
- `summarize_quantitative_outcomes`.
- `classify_reference`: etapas separadas `located → literal_match → grounded → direct_support`.

### 2.2 Agregación de subafirmaciones

El verificador y la capa de precisión llaman a la misma función `aggregate_claim_verdict`. Una afirmación compuesta no puede quedar `Verified` mientras una subafirmación obligatoria esté pendiente. Los IDs de subafirmación son estables (hash del texto normalizado) y cada veredicto conserva justificación y citas.

### 2.3 Etapas de referencia separadas

`Citation` conserva `text_exists`, `claim_relevant`, `location_correct`, `source_correct` y `claim_supported` como banderas independientes. `claim_supported` ya no depende del veredicto agregado: la etapa 4 (respaldo) se calcula antes que la etapa 5 (veredicto). Los indicadores del dossier separan `located / literal / grounded / direct_support`.

### 2.4 Clasificación cuantitativa única

`VerificationRecord.outcome` guarda la clase canónica. El registro, los hallazgos, los indicadores y `run_metrics` usan la misma función:

- `not_comparable` → estado `inconclusive`, nunca discrepancia ni hallazgo confirmado.
- `insufficient_information` → `inconclusive`, con la razón exacta.
- `confirmed_discrepancy` → único caso que genera hallazgo confirmado.

`quantitative_validation` ya no mezcla tamaños de muestra: se añadió `sample_size_validation` (`clarified / possible_discrepancy / confirmed_inconsistency`).

### 2.5 Hallazgos

`Finding` incorpora `related_finding_ids`, `merged_finding_ids`, `affected_claim_ids` y `resolution_status`. La deduplicación:

- **exacta**: mismo enunciado normalizado;
- **semántica**: similitud de tokens ≥ 0.6, misma familia de tipo y firmas numéricas compatibles;
- **compuesta**: un enunciado contiene al otro con proporción ≥ 0.5;
- **relacionada**: similitud ≥ 0.35 o cifras en conflicto; se conservan ambos y se enlazan;
- **independiente**: el resto.

Nunca se fusiona por compartir cifras o referencias: cifras distintas fuerzan "relacionada". La fusión conserva citas verificadas, ubicaciones, explicación y evidencias.

### 2.6 Preguntas a autores

Se derivan de hallazgos pendientes accionables (severidad alta/media), se limitan a 10 y se deduplican por tema con guarda numérica. Una pregunta con cifras distintas no se fusiona con otra.

### 2.7 Recomendación editorial

`RecommendationExplanation` registra:

- recomendación y confianza;
- `policy_version`;
- `drivers` con `driver_id`, tipo, referencia al artefacto registrado, severidad, categoría (científica, metodológica, estadística, editorial, documental) y enunciado;
- `excluded` para limitaciones de la auditoría (afectan a la confianza, no son defectos del artículo);
- `severity_summary` y justificación.

`PP-11` bloquea si un motivo referencia un hallazgo/afirmación/contradicción inexistente o si la recomendación no coincide con la explicación. `PP-12` bloquea si la severidad usada difiere de la registrada.

### 2.8 Recuperación

`EvidenceRecovery` incorpora `attempts`, `candidates_found`, `candidates_discarded`, `evidences_grounded`, `evidences_relevant`, `subclaims_supported` y `verdict_changed`. `consolidate_recovery_registry` deja un registro por afirmación/subafirmación y conserva todos los intentos. Los candidatos no verificados permanecen como candidatos con su motivo; no se presentan como evidencias.

## 3. Archivos modificados

| Archivo | Motivo |
| :--- | :--- |
| `src/decision.py` (nuevo) | Políticas canónicas compartidas |
| `src/version.py` | Versión del motor `2026-12-08.phase17.v1` |
| `src/verifier.py` | Agregación compartida, etapas de referencia separadas, `match_type` |
| `src/stability.py` | Indicadores canónicos por etapas, estabilidad de subafirmaciones, preguntas y costo/tiempo |
| `src/precision.py` | Clasificación cuantitativa, deduplicación de hallazgos, preguntas, recomendación estructurada, recuperación consolidada, redondeo |
| `src/main.py` | Métricas por resultado canónico, dimensiones separadas, indicadores por artículo |
| `src/models.py` | Campos de relación de hallazgos, resultados canónicos, explicación de recomendación, historial de recuperación, etapas de referencia |
| `src/benchmark.py` | Sin cambios de contrato; consume la nueva versión del motor |
| `frontend/src/views/EvaluationCenterView.tsx` | Tarjetas de resultados cuantitativos y etapas de referencia |
| `frontend/src/types.ts` | Tipos de métricas canónicas |
| `tests/test_phase17_decision_engine.py` (nuevo) | 16 regresiones |
| `tests/test_phase6_precision.py`, `tests/test_phase15_verification_audit.py`, `tests/test_precision_ledger.py` | Contratos actualizados a IDs estables y registros de ejecución |

No se tocaron los documentos fuente. Python sigue siendo el lenguaje principal; no se añadió Rust.

## 4. Pruebas

Suite completa: **132 passed** (`pytest -q`, Python 3.13.5).

Nuevas en `tests/test_phase17_decision_engine.py` (16):

1. Afirmación compuesta no verificada con subafirmación pendiente.
2. Afirmación parcialmente respaldada.
3. Guarda estadística y contradicción nunca ascienden.
4. Afirmaciones equivalentes comparten evidencia.
5. Afirmaciones similares con cifras distintas permanecen independientes.
6. Comparación `not_comparable` no produce discrepancia confirmada ni hallazgo confirmado.
7. Porcentaje sin denominador conocido → `insufficient_information`.
8. Discrepancia aritmética confirmada con métricas equivalentes → hallazgo confirmado.
9. Todas las categorías cuantitativas existen aunque valgan cero.
10. Poblaciones analíticas distintas → aclarado, control superado, no error.
11. Redondeo reconocido; diferencia real no.
12. Hallazgos duplicados se fusionan conservando evidencias.
13. Hallazgos relacionados con cifras distintas no se fusionan y quedan enlazados.
14. Preguntas redundantes se deduplican; cifras distintas se conservan.
15. La explicación de recomendación referencia hallazgos existentes.
16. Referencias inexistentes o severidad distinta → PP-11/PP-12 fallan.

Regresión sobre los cinco artículos: corrida offline completa (`--dry-run`) de `collection/` sin reglas por artículo. Los cinco dossieres procesan y reconcile indicadores con `run_metrics`; PP-10, PP-11 y PP-12 pasan en los cinco.

## 5. Benchmark comparativo

Mismo conjunto de cinco artículos, misma configuración dry-run, 3 repeticiones por versión. Comparación con `compare_benchmarks`:

| Métrica | Fase 16 | Fase 17 | Δ | Variabilidad observada | ¿Supera el ruido? |
| :--- | ---: | ---: | ---: | ---: | :---: |
| Grounding rate | 1.0 | 1.0 | 0 | 0 | No |
| Afirmaciones verificadas | 5.0 | 5.0 | 0 | 0 | No |
| No evaluables | 0 | 0 | 0 | 0 | No |
| Costo USD | 0 | 0 | 0 | 0 | No |
| Tiempo (s) | 8.52 | 9.46 | +0.94 | 0.80 | Sí (peor) |
| Preguntas | 5.0 | 8.0 | +3.0 | 0 | Sí |

Acuerdo en Fase 17: veredictos 1.0, subafirmaciones 1.0, evidencias 1.0, recomendación 1.0, varianza de confianza 0.

Lectura: el contenido determinista no cambia. El tiempo sube ~0.9 s por el trabajo adicional de políticas y deduplicación; es un costo medido, no estimado. Las preguntas aumentan porque ahora se derivan de hallazgos accionables.

El benchmark real de la Fase 16 (3 repeticiones sobre Meigs, `gpt-4.1-mini`) sigue siendo la referencia de variabilidad del proveedor: tiempo ±172 s, costo ±$0.0006, veredictos 1.0, subafirmaciones 0.0. No se ejecutó una nueva corrida real para la Fase 17; la comparación de arriba es offline y así se declara.

## 6. Ejemplos antes/después

| Caso | Antes | Después |
| :--- | :--- | :--- |
| Contadores (Meigs, historial) | `2 + 2 + 0 + 3 = 7` sobre `total 5` | Veredictos `2 + 0 + 3 = 5`; estados `2 + 2 + 0 + 0 + 1 = 5` |
| Barra vs indicadores | `2/0/0/3` y `2/2/0/1` sin etiqueta | Dos vistas etiquetadas: veredictos finales y estado interno |
| Nivel 3 | 5/5 por coincidencia textual | 2/5 con registro de ejecución vinculado (Fase 16) |
| `not_comparable` | Contado como discrepancia | `not_comparable`, sin hallazgo confirmado |
| Corrida offline cuantitativa | 18 discrepancias confirmadas | 11 confirmadas, 10 insuficientes, 2 no comparables |
| Tamaños de muestra | Mezclados con métricas (49 unresolved) | `sample_size_validation`: 5 aclarados, 0 confirmados |
| Redondeo | `0.581` vs `0.534` = redondeo | Diferencia real |
| IDs de hallazgos | `F-01`, `F-02` por posición | `F-<hash>` por contenido |
| Preguntas derivadas | 69 | 8 (accionables, deduplicadas) |
| Registro de recuperación | `rationale` perdido; sin contadores | `explanation`, intentos y contadores conservados |

## 7. Limitaciones pendientes

- La política de recomendación sigue siendo heurística: umbrales por severidad. La explicación hace reconstruible el porqué, pero no demuestra que la recomendación óptima sea única.
- La deduplicación de hallazgos y preguntas es léxica; dos paráfrasis con poco solapamiento pueden quedar separadas.
- La relevancia afirmación-evidencia no es entailment semántico entrenado; el hook de embeddings no está disponible en esta configuración.
- El Nivel 4 (reproducción computacional) sigue sin sandbox.
- La derivación de preguntas desde hallazgos depende de la calidad del registro de hallazgos.
- El benchmark comparativo de esta fase es offline; la variabilidad real del modelo proviene de la Fase 16 (3 repeticiones medidas).
- Los historiales antiguos conservan sus métricas previas y no se migran.

## 8. Dictamen técnico

El motor está **preparado para la evaluación del hackathon con salvedades documentadas**:

- Procesa los cinco artículos sin reglas específicas.
- Las afirmaciones compuestas no quedan verificadas con subafirmaciones pendientes.
- Las comparaciones no comparables no se presentan como discrepancias confirmadas.
- Las recomendaciones solo referencian hallazgos existentes y usan su severidad registrada.
- La recuperación mantiene separados candidatos, evidencias y veredictos.
- Markdown, JSON, API y dashboard se derivan de la misma estructura canónica y coinciden en la regresión.
- La suite completa pasa (132 pruebas).

Lo que no puede afirmarse aún: que el respaldo semántico de cada afirmación sea científicamente correcto (sigue dependiendo del modelo y de comprobaciones léxicas) ni que el análisis original de cada artículo pueda reproducirse computacionalmente (Nivel 4 deshabilitado). Ambas limitaciones están declaradas en cada dossier y en este informe.
