# Fase 16: procedencia estructurada, recuperación de evidencias y benchmark reproducible

## 1. Diagnóstico técnico

### 1.1 El Nivel 3 se infería por coincidencia textual

`build_three_level_verification` decidía que una "recalculación independiente" se había ejecutado comparando los números del `QuantitativeCheck` con líneas de texto del motor determinista. Era una inferencia: no existía un registro de la operación, sus parámetros, su entrada ni su salida. Una cifra copiada de una tabla podía coincidir con una línea de texto y contar como recálculo.

### 1.2 Las subafirmaciones no tenían recuperación propia

Cuando el modelo citaba una paráfrasis de un resultado real, el verificador la rechazaba correctamente, pero no había una segunda vía que buscara el texto literal en el documento para esa subafirmación. La recuperación adaptativa existente trabajaba a nivel de afirmación principal, no de subafirmación, y no distinguía el tipo de coincidencia ni conservaba los motivos de rechazo de forma sistemática.

### 1.3 El Nivel 2 confundía "no aplicable" con "no realizado"

Solo uno de cinco artículos alcanzaba el Nivel 2 porque el criterio exigía comparaciones métricas o chequeos de intervalos de confianza generados por el modelo. Un artículo sin intervalos de confianza no podía evaluar ese control, pero se trataba igual que un artículo sin datos. No existía un registro que separara:

- control aplicable y superado;
- control aplicable y fallido;
- control no aplicable;
- control imposible de evaluar por falta de datos.

### 1.4 No existía un benchmark reproducible

No había un mecanismo que fijara documentos, modelo, parámetros, prompt y configuración, repitiera la corrida y distinguiera la variabilidad del modelo de los cambios de código. Las métricas de estabilidad de la variante determinista devolvían valores fijos (`recommendation_agreement: 1.0`, `confidence_variance: 0.0`) en lugar de medirlos.

### 1.5 Se podían inyectar registros de ejecución desde la salida del modelo

El esquema del dossier incluye los registros de ejecución. Si el modelo inventaba uno en su JSON, el post-procesado podía aceptarlo. Era un agujero de procedencia, no solo de formato.

## 2. Arquitectura de procedencia

### 2.1 Registro estructurado

`models.ExecutionRecord` registra cada operación determinista:

| Campo | Contenido |
| :--- | :--- |
| `execution_id` | `EX-<hash>` estable de archivo + hash de entrada + operación + parámetros + salida |
| `source_file` | Archivo de datos o PDF del que se leyó la entrada |
| `input_hash` | SHA-256 truncado de la entrada (16 hex) |
| `operation` | Operación ejecutada (`chi2_contingency_2xn`, `top1_argmax_accuracy`, ...) |
| `parameters` | Columnas, hojas, grupos, páginas |
| `output` | Valores calculados (chi², p, exactitud, subtotales...) |
| `execution_timestamp` | Momento ISO-8601 UTC de la ejecución |
| `software_version` | `ENGINE_VERSION` (`src/version.py`) |
| `execution_status` | `success / failed / skipped / error` |
| `limitations` | Qué no demuestra la operación |

El ID es estable: la misma operación sobre la misma entrada y parámetros produce el mismo `execution_id`, y un cambio en los bytes de entrada produce un ID distinto.

### 2.2 Cadena de procedencia

1. `data_checker.inspect_paper_assets` ejecuta los controles numéricos y registra cada uno en `report["executions"]`.
2. El prompt del revisor recibe la lista estructurada `execution_id | operación | archivo | salida` y se le exige copiar el ID exacto; nunca inventar registros.
3. `precision._execution_records(..., include_dossier=False)` acepta **solo** registros del motor en la fase de ingesta. Un registro inventado por el modelo se descarta.
4. `precision.quantitative_checks_from_executions` materializa chequeos con `execution_id` directamente desde los registros, sin depender de que el modelo los copie.
5. `QuantitativeCheck.execution_id` vincula resultado y ejecución.
6. El Nivel 3 solo cuenta un chequeo vinculado cuyo registro exista, tenga estado ejecutado, nombre el archivo fuente y su salida contenga todos los números presentados, **y** cuya operación sea de recálculo real.

### 2.3 Operaciones de recálculo frente a consistencia

- Recálculo (puede dar Nivel 3): `chi2_contingency_2xn`, `top1_argmax_accuracy`, `fraction_vs_percentage`, `group_subtotal_proportions`.
- Consistencia (solo Nivel 2): `ci_bounds_consistency`, `pdf_ci_bounds`, `pdf_percentage_range`, `simplex_sum`, `excel_simplex_columns`.

Una comprobación de cotas, una suma de simplex o un rango de porcentajes no se presentan como recalculación.

### 2.4 Separación de los cuatro niveles

| Nivel | Qué exige | Qué no acepta |
| :--- | :--- | :--- |
| 1 Documental | Evidencia indexada con proveniencia y comparación literal | Una cita sin ubicación |
| 2 Consistencia | Controles aplicables efectivamente evaluados (cotas, totales, unidades, métricas) | Estar dentro de un IC no es reproducir el modelo |
| 3 Recalculación | `ExecutionRecord` real, reproducible, vinculado al resultado, con operación de recálculo | Cifra copiada, descripción de método, comparación de publicados, coincidencia textual |
| 4 Reproducción | Ejecución aislada del código original con dependencias y microdatos | Inventario de código o descripción del pipeline |

## 3. Mejoras de recuperación y grounding

`precision.recover_subclaim_evidence` separa tres etapas:

**A. Recuperación de candidatos** (solo recall):

- búsqueda por términos (`search_evidence`);
- BM25 (`perf.HybridRetriever`);
- chunks adyacentes al mejor candidato;
- consulta alternativa con la firma numérica de la subafirmación;
- hook semántico opcional (`SEMANTIC_RETRIEVER`). Sin backend de embeddings devuelve vacío: no se simula recuperación semántica.

**B. Verificación independiente**:

- coincidencia literal obligatoria contra el chunk (`verify_quote_in_chunk`);
- ubicación derivada del chunk indexado;
- validación de documento y fragmento;
- relevancia léxica (`verify_quote_relevance`);
- guardas de sobreafirmación y de interpretación estadística.

**C. Presentación**:

- fragmento original (`quote`), archivo y ubicación;
- tipo de coincidencia (`match_type`: literal, terms, bm25, semantic, none);
- estado de verificación (`state`, banderas de ubicación/texto/relevancia);
- motivo de aceptación o rechazo (`rejection_reason`).

Los candidatos rechazados se conservan en `candidate_evidences`. Una paráfrasis o un candidato semántico nunca se convierte en cita: si no es literal, se registra como rechazado con su motivo. Tras la recuperación, `_rollup_composite_verdict` deriva el veredicto principal de las subafirmaciones sin ocultar ninguna, sin promover afirmaciones con guarda estadística y sin convertir una contradicción en verificación.

Además, el verificador conserva la cita aunque la sección declarada no coincida con la del chunk (se registra `location_section_verified`), porque página y línea sí se verificaron; y distingue `source_relocated` cuando la fuente se corrigió de forma única.

## 4. Evaluación del Nivel 2

### 4.1 Registro de aplicabilidad

Cada control del Nivel 2 se clasifica con `VerificationControl`:

- `applicability`: `applicable | not_applicable | cannot_evaluate`;
- `status`: `passed | failed | not_evaluated | inconclusive`;
- `evidence` y `reason`.

Controles genéricos: tamaños de muestra, porcentajes/denominadores, intervalos de confianza, totales/subtotales, unidades y conversiones, comparación tabla-texto, coherencia de métricas, valores de figuras y suplementos.

El nivel se marca como realizado solo si existe al menos un control **aplicable y efectivamente evaluado**. Un control no aplicable o sin datos no penaliza: queda `not_evaluated` con su motivo, nunca `failed`.

### 4.2 Por qué antes solo uno de cinco

Antes el Nivel 2 dependía de que el modelo generase `metric_comparisons` o chequeos de IC. Ahora los controles se derivan de los datos y chequeos realmente disponibles: un artículo con CSV y totales puede evaluar totales; uno sin intervalos de confianza declara el control de IC no aplicable o no evaluado en lugar de arrastrar todo el nivel a "no realizado".

### 4.4 Resultados

Corrida real de la Fase 16 sobre los cinco artículos:

- 5/5 artículos con Nivel 2 realizado (algún control aplicable y evaluado);
- 27 controles aplicables: 12 superados, 1 fallido, 4 inconclusos;
- 13 controles no aplicables y 23 no evaluados (sin datos suficientes), que no cuentan como fallo.

Antes solo 1/5 alcanzaba el Nivel 2 porque el criterio dependía de comparaciones métricas o chequeos de IC generados por el modelo. Ahora cada control se clasifica individualmente y un artículo sin datos no arrastra todo el nivel a "no realizado".

## 5. Benchmark reproducible

`src/benchmark.py` ejecuta la misma colección N veces con una configuración fija y guarda en `benchmark.json`:

- commit de código (`git rev-parse HEAD`) y versión del motor;
- modelo, proveedor y parámetros de generación;
- versión del prompt;
- hash de documentos y de chunks;
- configuración de ejecución (repeticiones, dry-run, concurrencia, colección);
- por repetición: tokens de entrada/salida, costo, tiempo, métricas por artículo, estados y errores;
- variabilidad agregada y métricas de acuerdo entre repeticiones.

Además clasifica cada número como medido o estimado:

- tiempo, tokens y recuentos: medidos;
- costo USD: estimado a partir de tokens y precio del modelo;
- estabilidad: medida entre repeticiones.

`compare_benchmarks(a, b)` solo compara si coinciden documentos, modelo, prompt y modo. Reporta el delta de cada métrica junto a la variabilidad observada y una marca `exceeds_variability`: un cambio de código solo se atribuye al código cuando supera el ruido medido entre repeticiones. Si difieren documentos o configuración, devuelve `comparable: false` con el motivo.

Uso:

```bash
make benchmark COLLECTION=./collection REPEATS=3
make benchmark COLLECTION=./collection REPEATS=3 DRY_RUN=--dry-run
python src/benchmark.py --compare A/benchmark.json B/benchmark.json
```

### 5.1 Repeticiones offline (deterministas)

3 repeticiones sobre los cinco artículos en modo dry-run: tiempo medio 8.52 s (desv. 0.65 s), costo 0, afirmaciones verificadas y grounding con desviación 0. La variación de tiempo es ruido de ejecución; el contenido es determinista.

### 5.2 Repeticiones reales

3 repeticiones reales sobre el artículo Meigs con `openai:gpt-4.1-mini` (mismo conjunto, misma configuración, 778 s de pared en total):

| Métrica | Media | Desv. | Min | Max |
| :--- | ---: | ---: | ---: | ---: |
| Costo USD (estimado) | 0.019547 | 0.000592 | 0.01902 | 0.020374 |
| Tiempo (s) (medido) | 259.39 | 172.58 | 98.26 | 498.71 |
| Tokens de entrada (medidos) | 25635.0 | 9.90 | 25624 | 25648 |
| Tokens de salida (medidos) | 5808.3 | 368.0 | 5479 | 6322 |
| Afirmaciones verificadas | 3.33 | 0.47 | 3 | 4 |
| No evaluables | 1.0 | 0.0 | 1 | 1 |
| Preguntas | 7.0 | 0.82 | 6 | 8 |
| Grounding | 0.642 | 0.123 | 0.5 | 0.8 |

Acuerdo entre repeticiones: veredictos **1.0**, evidencias **0.889**, recomendación **1.0**, varianza de confianza **0**, subafirmaciones **0.0**.

Lectura: los veredictos y la recomendación son estables; la descomposición en subafirmaciones no lo es (el modelo produce subafirmaciones distintas en cada repetición), y el tiempo varía mucho más que el costo o los tokens por latencia del proveedor. El valor 0.0 de subafirmaciones es una limitación real de estabilidad del modelo, no un fallo del benchmark. Solo se compara entre versiones cuando la diferencia supera esta variabilidad observada.

## 6. Métricas de estabilidad

`stability.compute_stability_metrics` agrega ahora, entre repeticiones:

- consistencia de veredictos (`verdict_consistency`);
- estabilidad de subafirmaciones (`subclaim_stability`, Jaccard de textos normalizados);
- estabilidad de evidencias (`evidence_stability`);
- acuerdo de recomendaciones (`recommendation_agreement`, medido, no fijado);
- varianza de confianza (`confidence_variance`, medida);
- variación del número de preguntas (`question_count_variation`);
- variación de costo y tiempo (`cost_variation`, `time_variation`);
- variación de tokens (`token_variation`).

No se usa el porcentaje de afirmaciones verificadas como única métrica de calidad: una corrida más conservadora puede reducir falsos positivos aunque verifique menos.

## 7. Evaluation Center

- `/api/eval/audit-metrics` expone ahora los registros de procedencia (`executions_total`, `executions_linked`, `checks_with_execution`), el registro de controles por aplicabilidad y las evidencias por tipo de coincidencia con motivos de rechazo.
- `/api/benchmarks` lista los benchmarks retenidos bajo `outputs/.benchmarks/` y compara automáticamente los dos más recientes.
- La interfaz muestra tarjetas separadas para veredictos finales y estado científico interno, una tarjeta de procedencia/controles y una sección de benchmark con variabilidad y comparación de versiones.
- Los valores medidos y estimados se etiquetan en la propia tarjeta: tiempo y tokens medidos, costo estimado por precio.

## 8. Resultados de las pruebas

- Suite completa: **116 passed** (`pytest -q`, Python 3.13.5).
- Nuevas regresiones de la Fase 16 en `tests/test_phase16_provenance_benchmark.py` (14 pruebas):
  1. Registros estructurados con todos los campos requeridos y `execution_id` estable.
  2. El hash de entrada cambia con los bytes de entrada.
  3. Inspección de un CSV real: ejecuciones trazables; los archivos de evaluación externa nunca se tocan.
  4. Los registros materializan `QuantitativeCheck` con `execution_id` y categoría correcta.
  5. El modelo no puede fabricar registros de ejecución.
  6. El Nivel 3 exige registro vinculado: falla sin ID, con estado `error`, con salida distinta o con archivo distinto.
  7. Nivel 2: la falta de datos no penaliza (no aplicable ≠ fallido).
  8. Nivel 2 cuenta controles efectivamente evaluados cuando hay datos.
  9. Recuperación de subafirmación: acepta solo cita literal.
  10. Una propuesta semántica nunca se promueve a cita.
  11. Una ubicación incorrecta no produce afirmación respaldada.
  12. Benchmark: repeticiones, variabilidad, comparación de versiones y no comparabilidad con documentos distintos.
  13. Métricas de estabilidad exponen todas las dimensiones pedidas.
  14. Auditoría del resumen sobre la salida del pipeline.

## 9. Comparación de calidad, tiempo y costo

Corridas completas sobre los cinco artículos con `openai:gpt-4.1-mini`. No son replays exactos: la variabilidad del modelo medida en §5.2 llega a ±172 s de tiempo y ±0.47 afirmaciones verificadas entre repeticiones.

| Métrica | Antes de F15 (`024228`) | F15 (real) | F16 (real) |
| :--- | :---: | :---: | :---: |
| Afirmaciones | 25 | 24 | 24 |
| `Verified` / `Contradicted` / `Cannot be assessed` | 21 / 0 / 4 | 13 / 0 / 11 | 13 / 0 / 11 |
| Suma de la partición de veredictos | 25 | 24 | 24 |
| Estado interno (supported / partial / insufficient / not assessable) | 21 / 0 / 0 / 4 | 13 / 5 / 0 / 6 | 13 / 0 / 4 / 7 |
| Suma de la partición de estados | 25 | 24 | 24 |
| Referencias verificadas / propuestas | 23 / 40 | 26 / 47 | 40 / 61 |
| Nivel 2 completado | no existía | 1 / 5 | 5 / 5 |
| Nivel 3 completado | 5 / 5 (por texto) | 2 / 5 (por texto) | 2 / 5 (por registro) |
| Nivel 4 completado | 0 / 5 | 0 / 5 | 0 / 5 |
| Costo USD (estimado) | 0.084601 | 0.094128 | 0.101447 |
| Tiempo (s) (medido) | 895.76 | 502.43 | 708.19 |

Lectura:

- El Nivel 3 baja de 5/5 a 2/5 al exigir un registro real de ejecución; en F16 los 2 artículos restantes tienen registros de chi-cuadrado y de exactitud argmax reproducidos. No se pierde ninguna afirmación verificada: las 13 se mantienen.
- El Nivel 2 llega a 5/5 no porque se haya relajado un control, sino porque ahora se distingue aplicabilidad: cada artículo tiene al menos un control aplicable efectivamente evaluado, y 23 controles quedan explícitamente "no evaluados" en lugar de mezclarse con fallos.
- La diferencia de tiempo y costo entre F15 y F16 está dentro de la variabilidad observada del proveedor (desviación de tiempo de 172 s en tres repeticiones idénticas); con una sola corrida por versión no se atribuye al código.
- La calidad no se resume en el número de afirmaciones verificadas: F16 conserva la trazabilidad, reduce inferencias no demostradas y hace que dashboard, Markdown y JSON coincidan en los cinco dossieres.

## 10. Limitaciones pendientes

- No hay backend de embeddings: el hook semántico existe pero no se ejecuta; BM25 y términos son léxicos. No se presenta como recuperación semántica.
- La relevancia afirmación-evidencia sigue siendo léxica; no hay entailment entrenado.
- El Nivel 4 sigue deshabilitado: no hay sandbox para ejecutar código no confiable ni microdatos completos.
- El modelo todavía puede omitir `execution_id`; los chequeos materializados desde registros cubren las operaciones conocidas del motor, no cualquier operación futura.
- La clasificación de controles del Nivel 2 es heurística: distingue aplicabilidad, pero algunos estados "no evaluado" podrían resolverse con más formatos de datos.
- La deduplicación de preguntas y la auditoría del resumen son heurísticas léxicas.
- Las repeticiones reales son costosas: la variabilidad medida corresponde al conjunto de las repeticiones ejecutadas, no a infinitas réplicas.
- Los historiales anteriores conservan sus métricas antiguas; no se migran retroactivamente.
