# Fase 15: auditoría del pipeline de verificación, grounding y consistencia

## 1. Diagnóstico de causas raíz

### 1.1 Dos distribuciones distintas de afirmaciones en la misma pantalla

La interfaz mostraba a la vez:

- **Veredictos finales** (barra de `DossierView`/`CollectionView`): 2 verificadas, 0 parciales, 0 contradichas, 3 no evaluables.
- **Indicadores del dossier**: 2 respaldadas, 2 parciales, 0 contradichas, 1 no evaluable.

Causa: cada vista contaba una dimensión distinta del mismo conjunto. La barra usaba
`verdict` (solo admite `Verified | Contradicted | Cannot be assessed`, por lo que
"parcial" valía siempre 0) y los indicadores usaban `scientific_status`
(`SUPPORTED | PARTIALLY_SUPPORTED | CONTRADICTED | INSUFFICIENT_EVIDENCE | NOT_ASSESSABLE`).
Ninguna vista lo declaraba, así que parecían contradecirse.

### 1.2 Métricas agregadas que no particionaban las afirmaciones

`run_metrics.json` calculaba:

```text
claim_metrics = {
  total: 5,
  verified:  veredicto == Verified        -> 2
  partially_supported: scientific_status == PARTIALLY_SUPPORTED -> 2
  contradicted: veredicto == Contradicted -> 0
  cannot_be_assessed: veredicto == Cannot -> 3
}
```

`partially_supported` se sumaba a contadores de veredicto aunque es una dimensión
distinta: 2 + 2 + 0 + 3 = 7 sobre un total de 5. La misma afirmación podía contarse
dos veces (parcial y no evaluable).

### 1.3 Indicadores de referencias con denominador distinto al KPI de grounding

`compute_dossier_indicators` recorría solo `check.citations` (citas principales),
mientras que `grounding_stats` contaba todas las citas procesadas, incluidas las de
subafirmaciones y candidatas rechazadas. Ejemplo real (Meigs): el dossier contenía
4 referencias verificadas mientras el KPI decía 5/8. Los tres rechazos
desaparecían del dossier pero no del KPI.

### 1.4 Nivel 3 (recalculación independiente) marcado como completado sin recálculo

`build_three_level_verification` marcaba el Nivel 3 con cualquier `QuantitativeCheck`
que tuviera texto en `data_used`, `procedure` y `recomputed_result`. En la última
corrida completa los 5 artículos aparecían con Nivel 3 "verified", aunque en la
mayoría solo se repetían cifras publicadas o se describía un método. Ejemplo
(Meigs): `recomputed_result: "C statistic without score: 0.534 ..."` era una copia
de la tabla publicada, no un recálculo.

### 1.4.bis Nivel 2 y Nivel 3 compartían criterios

El Nivel 2 (consistencia) incluía cualquier `metric_comparison` y el Nivel 3 reutilizaba
los mismos `quantitative_checks` con un filtro débil. No había requisitos verificables
separados por nivel ni campo de procedencia.

### 1.5 Rechazos de grounding que parecían errores

Se revisaron los candidatos rechazados de Meigs. Las citas rechazadas eran
condensaciones de filas de tabla, por ejemplo:

- Cita del modelo: `C statistic 0.595 0.615 P value for difference 0.11`
- Texto indexado: `... c statistic 0.595 0.615 95% CI 0.560-0.630 0.579-0.652 p value for difference 0.11 ...`

El verificador hacía lo correcto: no era una subcadena literal. No se relajó el
control. Sí se encontraron defectos reales colaterales:

- La normalización no cubría ligaduras (`ﬁ`), acentos, espacios no separables,
  `≤/≥`, `×`, comillas tipográficas ni `p<.001` (cero inicial omitido).
- Una cita distribuida entre dos páginas se rechazaba aunque cada caracter
  existiera en el índice.
- En fuentes no PDF (CSV/Excel/código), la ubicación se consideraba correcta solo
  si `line_start` coincidía exactamente con el inicio del fragmento; una fila en
  la línea 3 de un bloque de 40 líneas se marcaba como ubicación incorrecta.
- Una sección declarada distinta anulaba toda la ubicación de página.
- `recover_from_omitted_chunks` podía promover a `Verified` una afirmación compuesta
  con subafirmaciones sin verificar, y las citas recuperadas no llevaban los mismos
  IDs ni historial de validación que las del verificador.

## 2. Componentes del pipeline modificados

| Archivo | Cambio |
| :--- | :--- |
| `src/stability.py` | Nueva clasificación canónica por afirmación (`canonical_scientific_status`, `summarize_claim_outcomes`, `claim_metrics_payload`). Indicadores reescritos para usar una única partición de 5 estados y un registro único de referencias (`collect_reference_records`) que incluye candidatas rechazadas y subafirmaciones. `compute_grounding_stats` usa ese mismo registro. La deduplicación de afirmaciones conserva subafirmaciones, citas y candidatas del duplicado. |
| `src/main.py` | `claim_metrics` se deriva de la clasificación canónica. Los `grounding_stats` se recalculan desde el dossier finalizado (antes se calculaban antes del post-procesado). |
| `src/verifier.py` | Normalización única con NFKD y mapa de caracteres (ligaduras, acentos, `≤/≥`, `×`, comillas, `%`, `±`, operadores, cero inicial), con seguimiento de offsets. Reconstrucción de citas entre chunks/páginas adyacentes del mismo archivo, exigiendo unicidad. La sección declarada ya no anula la ubicación de página: se registra en `location_section_verified`. `source_relocated` distingue una fuente corregida de una acertada. IDs estables de subafirmación (`ensure_subclaim_ids`). Sellado de procedencia de citas recuperadas (`stamp_citation_provenance`). Validación de rangos de línea dentro del chunk. Nota explícita de grounding parcial en la justificación. |
| `src/precision.py` | Niveles 1-4 con requisitos y procedencia separados; Nivel 3 solo cuenta recálculos trazables a una línea del motor determinista que nombre el archivo fuente. Auditoría del resumen (valores, redondeos, porcentajes/denominadores, significación vs importancia clínica) sin reescribir valores. Deduplicación semántica única de preguntas reutilizada por `PP-07`. `PP-10` comprueba que los contadores particionan las afirmaciones. La recuperación adaptativa no promueve afirmaciones compuestas con subafirmaciones pendientes. Indicadores recalculados tras la compuerta final. |
| `src/models.py` | Campos de auditoría: `source_relocated`, `location_section_verified` en `Citation`; `provenance`, `limitations` en `DataVerificationLevel`. |
| `frontend/src/views/DossierView.tsx` | Separa y etiqueta "Veredictos finales" (3) y "Estado científico interno" (5). La barra de veredictos ya no muestra la categoría "parcial", que no existe entre los veredictos finales. |
| `frontend/src/views/CollectionView.tsx` | Barra de distribución limitada a los 3 veredictos oficiales. |
| `frontend/src/views/EvaluationCenterView.tsx` | Tarjeta de veredictos y tarjeta separada de estado científico interno. |
| `frontend/src/types.ts` | Tipos de `claim_metrics` con ambas vistas. |

## 3. Pruebas automatizadas nuevas

`tests/test_phase15_verification_audit.py` (11 pruebas):

1. Fila de tabla condensada rechazada; fila exacta aceptada; el rechazo queda registrado como candidata.
2. Variaciones Unicode/espacios/símbolos siguen coincidiendo literalmente (sin fuzzy matching).
3. Cita repartida entre dos páginas PDF se acepta solo si el texto es exacto y la coincidencia es única.
4. Cita de una fila CSV con encabezado; se registran las líneas reales (3-3).
5. Subafirmaciones con IDs estables y únicos; una subafirmación fallida no borra la evidencia de la otra; el veredicto compuesto queda coherente.
6. Verificación parcial de citas explícita en el estado y la justificación.
7. Contadores que particionan el total; indicadores, Markdown y JSON coinciden.
8. Nivel 3 falso sin traza determinista y verdadero con ella; Nivel 4 nunca se marca sin ejecución.
9. Preguntas duplicadas semánticamente fusionadas; preguntas con cifras distintas conservadas.
10. Discrepancia de valor entre resumen y evidencia registrada sin reescribir el resumen.
11. Importancia clínica afirmada sobre evidencia no significativa registrada como contradicción interna.

Resultado de la suite completa: **102 passed** (`pytest -q`, Python 3.13.5).

## 4. Resultados reales antes y después

Ambas corridas usan `openai:gpt-4.1-mini` sobre los cinco artículos de `data/AI_Robotix_Hackathon_Papers`.

**Antes**: última corrida completa archivada `outputs/.history/20261208-024228_40a5a6` (895.76 s, $0.084601).

**Después**: nueva corrida completa en `/tmp/opencode/fase15_real_run` (502.43 s, $0.094128).

| Métrica | Antes | Después |
| :--- | :---: | :---: |
| Afirmaciones | 25 | 24 |
| Veredictos `Verified` | 21 | 13 |
| Veredictos `Contradicted` | 0 | 0 |
| Veredictos `Cannot be assessed` | 4 | 11 |
| Estado `SUPPORTED` | 21 | 13 |
| Estado `PARTIALLY_SUPPORTED` | 0 | 5 |
| Estado `INSUFFICIENT_EVIDENCE` | 0 | 0 |
| Estado `NOT_ASSESSABLE` | 4 | 6 |
| Suma de la partición de estados | 25 | 24 |
| Suma de la partición de veredictos | 25 | 24 |
| Referencias verificadas / propuestas | 23 / 40 | 26 / 47 |
| Nivel 3 "recalculación" completado | 5 / 5 | 2 / 5 |
| Nivel 4 "reproducción" completado | 0 / 5 | 0 / 5 |
| Dossieres con indicadores == run_metrics | 0 / 5 | 5 / 5 |
| Exportaciones MD/JSON idénticas a las mostradas | Sí | Sí |

La caída de afirmaciones verificadas (21 → 13) y el aumento de parciales/no evaluables
(4 → 11) no se presentan como una mejora: reflejan la regla más conservadora de
afirmaciones compuestas y la variación del modelo entre corridas. Prevalece el
principio de precisión sobre cantidad. Las corridas no son un replay exacto: los
dossiers del modelo difieren, por lo que la comparación de recuentos no aísla por sí
sola el efecto del código.

### Niveles de reproducción medida

| Nivel | Requisito implementado | Antes | Después |
| :--- | :--- | :---: | :---: |
| 1 Documental | Cita localizada + comparación literal de valores publicados | 5/5 | 5/5 |
| 2 Consistencia cuantitativa | Cotas, intervalos, totales y comparaciones dimensionales efectivamente evaluadas | No separado | 1/5 |
| 3 Recalculación independiente | Resultado numérico ejecutado y traceable a una línea del motor determinista que nombra la fuente | 5/5 | 2/5 |
| 4 Reproducción computacional | Ejecución aislada del código original con dependencias y microdatos | 0/5 | 0/5 |

## 5. Evidencias recuperadas y verificadas

Las citas recuperadas que cuentan como Nivel 3 en la corrida "después" tienen traza
determinista exacta:

- **Meigs** (`data/figure_1b_diabetes_incidence_counts.csv`):
  `PASS: ... totals incident_diabetes_cases=255, participants_at_risk=2434; chi2=20.603, p=3.358e-05; positive_LRs=[0.62, 1.04, 1.73]`
  coincide número a número con el chequeo cuantitativo del dossier.
- **Cohen** (`data/supplementary_tables_S1_to_S11.xlsx`, Table S8):
  `PASS: ... recomputed top-1 argmax classification accuracy = 268/397 (67.51%)`
  coincide con el `67.51%` del dossier.

Citas rechazadas y conservadas como rechazadas (correctamente):

- `C statistic 0.595 0.615 P value for difference 0.11` (omite los IC intermedios; no es literal).
- `Model 1: adjusted for sex... C statistic 0.534 without genotype score and 0.581 with score` (paráfrasis del modelo).

No se desactivó ningún control para aumentar el número de citas verificadas.

## 6. Diferencias entre dashboard, Markdown y JSON

### Antes

- Misma pantalla, dos distribuciones: barra de veredictos `2 / 0 / 0 / 3` e indicadores `2 / 2 / 0 / 1` (Meigs).
- `run_metrics.json`: `claim_metrics` con suma 7 sobre `total: 5`.
- `grounding_stats` (5/8) distinto de las referencias visibles en el dossier (4 verificadas).
- `dossier.verification_levels`: Nivel 3 "verified" en los 5 artículos.

### Después

- `claim_metrics` de la corrida: `total 24`; veredictos `13 / 0 / 11`; estados `13 / 5 / 0 / 0 / 6`. Ambas sumas son 24.
- Los cinco dossieres cumplen `indicators == run_metrics.per_paper` para afirmaciones y referencias.
- `dossier.md == report.md` y `dossier.json == report.json` en los cinco.
- Cada veredicto del JSON aparece en el Markdown.
- Nivel 3: 2/5, solo con traza determinista.

## 7. Limitaciones pendientes

- La recuperación de citas exactas a nivel de subafirmación no está implementada: si el modelo cita una paráfrasis, la subafirmación queda `Cannot be assessed` aunque el texto exacto exista en el chunk.
- La relevancia afirmación-evidencia sigue siendo léxica (BM25 + proyección de tokens); no hay entailment semántico entrenado.
- El Nivel 3 se apoya en que el modelo copie los chequeos deterministas; la procedencia se demuestra por coincidencia numérica con una línea del motor, no por un identificador estructurado de procedencia en cada `QuantitativeCheck`.
- El Nivel 4 sigue deshabilitado: no hay runner aislado para código no confiable ni microdatos completos.
- La auditoría del resumen es heurística (valores, redondeos, porcentajes, significación/importancia clínica); puede tener falsos positivos y falsos negativos. Nunca sustituye valores.
- La deduplicación de preguntas es léxica y por tema; dos preguntas muy distintas sobre el mismo tema podrían fusionarse si comparten muchas palabras.
- La corrida "antes" y la "después" no son comparables 1:1: prompt, dossiers y salidas del modelo varían. Los historiales antiguos conservan sus métricas mezcladas; no se migran retroactivamente.
