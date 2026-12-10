# Cómo audita PaperAudit un artículo

> Descripción técnica del flujo completo de auditoría.
> Entradas: carpeta de un paper (`paper.pdf`, `README.md`, `data/`, `supplements/`).
> Salidas: `dossier.json`, `report.json`, `report.md`, `dossier.md` y métricas de corrida.

## Índice

1. [Principio general](#1-principio-general)
2. [Entrada: la carpeta del paper](#2-entrada-la-carpeta-del-paper)
3. [Indexación y procedencia](#3-indexación-y-procedencia)
4. [Inspección determinista de datos y código](#4-inspección-determinista-de-datos-y-código)
5. [El motor de recálculo](#5-el-motor-de-recálculo)
6. [Revisión con LLM](#6-revisión-con-llm)
7. [Verificación anti-alucinación](#7-verificación-anti-alucinación)
8. [Capa de precisión y post-proceso](#8-capa-de-precisión-y-post-proceso)
9. [Decisión y recomendación](#9-decisión-y-recomendación)
10. [Salida: el dossier](#10-salida-el-dossier)
11. [Presupuesto, caché y repetibilidad](#11-presupuesto-caché-y-repetibilidad)
12. [Interfaz web](#12-interfaz-web)
13. [Calidad y validación](#13-calidad-y-validación)
14. [Límites que el sistema declara](#14-límites-que-el-sistema-declara)

---

## 1. Principio general

El sistema separa tres cosas que nunca se mezclan:

1. **Lo que el paper dice** (texto, tablas, cifras publicadas).
2. **Lo que el sistema puede recalcular o comprobar** (aritmética, estadística, consistencia, procedencia).
3. **Lo que el LLM interpreta** (qué afirmación es central, si una cita es relevante, cómo redactar el dossier).

La regla es *determinista primero*: todo número verificable se recalcula con código; el modelo no inventa cifras ni las presenta como verificadas. Toda salida numérica queda ligada a una ejecución registrada.

---

## 2. Entrada: la carpeta del paper

Cada paper es una carpeta con la misma estructura:

```text
03_Strittmatter_1993_APOE_Alzheimers/
├── paper.pdf
├── README.md
├── data/            (csv, xlsx, xls, rda, parquet, …)
└── supplements/     (PDFs, correcciones, tablas)
```

Puede faltar `data/` o `supplements/`: el sistema debe funcionar igual y decir qué no pudo evaluar. Todo lo que está dentro de la carpeta es material permitido, incluidas correcciones y errata. Solo se excluyen evaluaciones externas (peer reviews, comentarios, retractaciones o correcciones publicadas por terceros), porque la regla 5b prohíbe usarlas.

---

## 3. Indexación y procedencia

`src/indexer.py` recorre la carpeta y convierte cada archivo en fragmentos de evidencia (`EvidenceChunk`):

- **PDFs**: extracción de texto con PyMuPDF, con OCR de respaldo; se guardan página, sección, offsets de caracteres y rangos de línea.
- **CSV/TSV, Excel, código, `.Rd`, datos R binarios**: se indexan como fuente estructurada o textual.
- Cada chunk recibe un **ID estable y trazable**: `<paper_id>::<ruta_relativa>::p<página>::c<índice>`.
- Se calcula un hash de los documentos y otro de los chunks; el dossier y las cachés quedan ligados a esos hashes.
- Los archivos prohibidos se excluyen; ante duda se indexan y se dejan en metadata.

Esto es lo que permite que una cita del dossier apunte a un archivo, página y fragmento exactos, y que el inspector de evidencia resalte el mismo texto que el backend verificó.

---

## 4. Inspección determinista de datos y código

`src/data_checker.py` ejecuta comprobaciones sin LLM sobre la carpeta:

- Inventario de CSV/Excel, hojas, filas, columnas y objetos R.
- Rangos de porcentajes y p-valores, ICs coherentes, fracciones `a/b` frente a porcentajes, sumas simples, subtotales de grupos, matrices de confusión, exactitud top-1, coeficientes de modelo, etc.
- Cada operación real se registra como `ExecutionRecord`: ID, archivo fuente, hash de entrada, operación, parámetros, salida, versión del motor y limitaciones.
- El código suministrado por los autores **nunca se ejecuta**: se reporta como `Cannot be assessed` / limitación computacional.

Aquí está también el despachador `src/dispatch.py`, que conecta formas de tabla o patrones de texto con técnicas puras de `src/recompute.py`:

| Forma o patrón | Técnica |
|---|---|
| frecuencias + n + estadístico publicado | REC-06 + REC-02 |
| frecuencias/estimaciones ± EE + Z publicado (sin n) | REC-02 + SE |
| claves de entidad | REC-05 |
| valores individuales y resúmenes | REC-03 (con guarda de censura) |
| filas por muestra con etiqueta y predicción | REC-04 |
| partes y total | DEN-01 / DEN-02 |
| exactly-k vs at-least-k | DEN-03 |
| estratos con numerador/denominador | REC-07 |
| objeto de datos vs cifras del texto | DTA-01 |
| orden de etiquetas | DTA-02 |

Si ninguna técnica aplica, el resultado es `not_applicable`: no hay fila, hallazgo ni pregunta.

---

## 5. El motor de recálculo

`src/recompute.py` contiene funciones puras, sin dominio ni nombre de paper. Cada una devuelve un diccionario con un `status` canónico:

- `consistent`
- `confirmed_discrepancy`
- `not_comparable`
- `insufficient_information`
- `not_performed`
- `execution_error`

Reglas clave:

- **MAG-01** (`decision.contexts_comparable`): antes de comparar una cifra del texto con otra, se comprueba que describan la misma magnitud (tema, rol, unidad, subpoblación). Si no, `not_comparable`.
- **FND-01**: un hallazgo solo puede ser confirmado con misma magnitud, ambas cifras citadas y diferencia mayor que el redondeo. Si falta algo, es “posible inconsistencia”, que no cuenta como driver de la recomendación.
- Un estimador no declarado o distinto (Z agrupada vs no agrupada, chi² con/sin Yates, Fisher, KM vs mediana ingenua) nunca se declara contradicción: se marca `not_comparable` y se pregunta.

---

## 6. Revisión con LLM

`src/reviewer.py` construye el prompt con los chunks seleccionados y los resultados deterministas, y pide un `ReviewDossier` estructurado (JSON validado con Pydantic). El modelo:

- identifica claims principales y subafirmaciones;
- cuando el paper incluye una tabla de resultados principal, añade un claim que resuma su resultado con una cita literal de la fila o celda de la tabla, sin enumerar todas las tablas ni introducir valores ausentes;
- propone citas literales de chunks concretos;
- redacta el dossier y las preguntas;
- pasa por un crítico adversarial que añade sesgos metodológicos o preguntas extra.

El contexto se selecciona equilibrando tablas, páginas iniciales y secciones de Resultados/Métodos con BM25. Si el contexto se omite, queda registrado como metadata de ejecución, no como “información faltante”.

En modo híbrido, el modelo puede transcribir cifras declaradas (frecuencias, n o errores estándar, estadístico publicado y estimador) en `reported_statistics`; el motor determinista es quien recalcula. Si el paper da `media ± EE` y no da denominadores, el motor usa `Z = (a-b)/sqrt(se_a²+se_b²)` y nunca inventa un conteo; un Z que no se reproduce queda como discrepancia aparente (severidad media, no error confirmado) porque el método de varianza puede no estar declarado.

Si el modelo deja una tabla principal solo en los chequeos, `add_main_table_claims` añade un claim descriptivo `Verified` a partir de la tabla suministrada ya usada por un chequeo verificado: cita literalmente el CSV y el pie de tabla (tamaño de la serie), y no infiere ningún resultado que la tabla no contenga. Si ya hay un claim que cita esa tabla, no la duplica.

El postproceso también extrae claims verificados para divisiones de muestra expresas en el texto, como los conteos por subgrupo. `add_deterministic_findings` registra por separado una falta de detalle cuando el resumen y Métodos describen los controles con criterios distintos, y señala sumas tabulares próximas a uno cuando la columna CSV correspondiente se identifica sin ambigüedad. Ambos casos usan citas literales; la suma redondeada es una observación de baja severidad, no un error confirmado.

Cuando un claim compuesto mezcla mediciones verificadas con una afirmación de significación que un chequeo determinista enlazado no reproduce, `split_measurement_and_significance` separa la afirmación en un claim propio con su veredicto pendiente y reconstruye el claim descriptivo solo con las mediciones verificadas. Es una descomposición: la afirmación pendiente no se eleva ni se oculta, y el claim compuesto nunca queda `Verified` con una subafirmación obligatoria sin resolver.

---

## 7. Verificación anti-alucinación

`src/verifier.py` no confía en el modelo. Cada cita pasa por etapas separadas:

1. **Localizada**: el `chunk_id` existe.
2. **Literal**: la cita es subcadena exacta del texto del chunk (normalizando espacios y guiones de fin de línea).
3. **Ubicación correcta**: página/hoja/línea declarada.
4. **Fuente correcta**: no es README, título, metadata ni una evaluación externa.
5. **Relevante**: tiene relación con el claim.
6. **Soporta el claim**: el contenido respalda lo afirmado.

Una cita que falla se descarta; nunca se “arregla” por semejanza semántica. Reglas adicionales:

- El **abstract no es evidencia de sí mismo**: si un claim de resultado solo se apoya en el abstract, máximo `Cannot be assessed`.
- Una **hipótesis o afirmación causal** no puede ser `Verified` sin datos mecanísticos.
- Cifras del claim que no aparecen en las citas validadas bloquean el veredicto.
- Si no hay evidencia, se busca de nuevo en toda la carpeta (recuperación), y lo recuperado se verifica con las mismas reglas.

---

## 8. Capa de precisión y post-proceso

`src/precision.py` corre después de la revisión y antes de exportar. Aquí se decide qué es un error, qué es una diferencia aparente y qué es solo información faltante:

- **Comparabilidad métrica**: definición, unidad, denominador, población, inclusión, método y agregación. Sin equivalencia no hay discrepancia confirmada.
- **Suelo de evidencia final**: se vuelve a aplicar el tope abstract/introducción y el tope de tablas sin estadístico después de las recuperaciones, para que un claim no “resucite” como Verified.
- **Hallazgos**: `confirmed_error`, `confirmed_contradiction`, `apparent_discrepancy`, `methodological_limitation`, `missing_information`, `not_reproducible`, `insufficient_evidence`.
- **Preguntas**: una por problema abierto, con cifra A + ubicación y cifra B + ubicación, en el idioma del paper, deduplicadas por tema y firma numérica.
- **Tamaños de muestra**: se investigan poblaciones, exclusiones y subcohortes; una diferencia solo se “aclara” si hay subcohorte o exclusión documentada, no por tener un uso analítico distinto.
- **Correcciones**: se leen las correcciones de la carpeta, se comprueba si el valor corregido ya está en el paper, se mapean claims afectados y se anota una sola lista `[COR-01: …]` por claim.
- **Análisis económico**: se distingue costo/precio de costo-efectividad real.
- **Registro de verificaciones**: cada chequeo, comparación y hallazgo se convierte en un `VerificationRecord` inspeccionable.
- **Niveles de verificación**: validación documental, consistencia cuantitativa, recálculo independiente (solo con `ExecutionRecord` enlazado) y reproducción computacional (solo con ejecución aislada real).
- **Pre-publicación**: un validador interno comprueba coherencia entre resumen, veredictos, recomendación y confianza.

---

## 9. Decisión y recomendación

`src/decision.py` es la única fuente de verdad para clasificar:

- una comparación métrica → `consistent`, `confirmed_discrepancy`, `not_comparable`, etc.;
- un chequeo cuantitativo → el mismo conjunto de resultados;
- un claim compuesto → veredicto agregado (`Verified`, `Contradicted`, `Cannot be assessed`);
- la recomendación editorial: **Major/Reject solo con claim contradicho, hallazgo confirmado de severidad alta o discrepancia cuantitativa confirmada**. La falta de acceso o de código baja la confianza, no sube la severidad.

---

## 10. Salida: el dossier

El `ReviewDossier` contiene:

1. Resumen del paper.
2. Claims principales.
3. Verificación de evidencia claim por claim, con subafirmaciones y citas.
4. Chequeos de datos y código, con registros de ejecución.
5. Brechas de reporte (problemas documentados, posibles inconsistencias, información faltante, limitaciones de diseño).
6. Preguntas a autores.
7. Recomendación, confianza y justificación.

Además: registro de verificaciones, comparaciones métricas, investigaciones de tamaño muestral, análisis económico, hallazgos, recuperación de evidencia, indicadores, niveles de verificación, discrepancias muestrales, changelog de claims, registro de correcciones, contradicciones internas, cobertura de contexto, desglose de confianza y reporte pre-publicación.

Se exporta como `dossier.json`, `report.json`, `report.md` y `dossier.md`, más `collection_summary.json/md` y `run_metrics.json`, `run_stats.json`, `paper_metrics.json` y `run_log.json` con tiempo, tokens, modelo, costo y cache hits. Cada dossier incluye `generation_metadata` (commit, timestamp UTC, comando, modelo, versiones e hash de inputs).

---

## 11. Presupuesto, caché y repetibilidad

- Caché en disco por paper (hash de contenido + modelo + modo): repetir no cuesta.
- Caché de respuestas LLM por hash de modelo + prompt + esquema + parámetros (`PAPERAUDIT_LLM_CACHE`).
- Tope `MAX_RUN_COST_USD` (0.10 por defecto): al superarlo se aborta sin reintentos y se conserva un dossier parcial marcado.
- Perfil `--fast`: mantiene todas las comprobaciones deterministas, solicita una sola revisión LLM sin pase crítico ni reparación LLM de citas, limita cada petición a un reintento y abre un circuit breaker tras dos timeouts consecutivos de una petición. Procesa artículos de uno en uno y, al alcanzar el tope de costo, sigue con las comprobaciones deterministas sin nuevas llamadas LLM. Configurable también para la web con `PAPERAUDIT_FAST_MODE=1` al iniciar el backend.
- `run_log.json` registra modelo, versión del motor, tokens, costo, tiempo y cache hits por paper.
- `src/benchmark.py` mide repeticiones controladas y compara versiones del motor.
- `src/baseline_compare.py` compara dossiers por el mismo ID de carpeta del artículo, y exporta emparejamientos candidatos de claims y hallazgos con métricas y veredictos. La puntuación léxica/numérica sirve para priorizar revisión; no demuestra equivalencia semántica.
- Modo `--dry-run`: todo el pipeline sin LLM, para validar indexación, datos y coherencia.

Revisión rápida de una colección y reprocesamiento determinista sin una llamada nueva al modelo:

```bash
MAX_RUN_COST_USD=0.05 PYTHONPATH=src python src/main.py --collection ./data/AI_Robotix_Hackathon_Papers --out ./outputs/fast --fast
PYTHONPATH=src python src/reprocess_dossier.py \
  --dossier ./outputs/.history/ID/carpeta_paper/dossier.json \
  --chunks ./outputs/.history/ID/carpeta_paper/chunks.jsonl \
  --out ./outputs/reprocessed/ID/carpeta_paper
```

El reprocesamiento solo acepta dossiers que ya tengan un borrador de revisión; rechaza fallbacks técnicos y nunca sobrescribe los archivos fuente. Registra que no llamó al LLM.

El tope de costo se contabiliza al recibir una respuesta; por eso una última llamada ya iniciada puede cruzarlo. En `--fast` solo hay una llamada activa y el siguiente artículo no se inicia después de alcanzar el tope.

Ejemplo de comparación offline:

```bash
PYTHONPATH=src python src/baseline_compare.py \
  --baseline ./baseline \
  --system ./outputs/.history/ID_DE_CORRIDA \
  --markdown-out ./outputs/baseline_comparisons/ID_DE_CORRIDA.md \
  --json-out ./outputs/baseline_comparisons/ID_DE_CORRIDA.json
```

---

## 12. Interfaz web

`src/web.py` sirve la UI React compilada y la API local: subida de carpetas/ZIP, escaneo, ejecución, estado en vivo, historial de corridas, exportaciones, dashboard, inspector de evidencia y panel de precisión. Protege contra path traversal, limita tamaño de subida y sirve los dossiers desde `outputs/` y `outputs/.history/`.

---

## 13. Calidad y validación

- `pytest`: suite de MVP, fases 5–19, precisión, procedencia, decisión, presupuesto/caché, despacho, compuertas de diagnóstico, web y benchmark.
- `src/validate_outputs.py`: comprueba invariantes del dossier generado (citas literales, coherencia de veredictos, notas que contradicen veredictos, metadatos de generación, “selected 0 chunks”, etc.).
- `src/benchmark.py` + `docs/`: procedencia, repetibilidad y comparación entre versiones.
- Metadatos de generación en cada dossier: commit, timestamp UTC, comando, modelo, versiones de motor/prompt y hash de inputs.

---

## 14. Límites que el sistema declara

- No ejecuta código de autores sin sandbox aislado: lo marca como no evaluable.
- No puede probar un modelo estadístico completo si faltan microdatos, código o parámetros.
- Una cita literal no equivale a soporte científico: se registran por separado localización, literalidad, relevancia y respaldo.
- La similitud semántica nunca verifica evidencia; solo puede recuperar candidatos que después se comprueban.
- La mediana ingenua no sustituye a Kaplan-Meier en datos censurados.
- Las evaluaciones externas (reviews, retractaciones de terceros) quedan fuera por regla.

---

*Documento de arquitectura. Para el detalle de cada módulo, ver `AGENTS.md` y los tests de `tests/`.*
