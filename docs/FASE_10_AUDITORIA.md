# Fase 10: auditoría de arquitectura y resultados

## Mapa del flujo actual

`main.py` coordina la ejecución por artículo. `indexer.py` extrae y divide PDFs y otros archivos en `EvidenceChunk`; `reviewer.py` elige contexto y solicita el dossier al modelo; `verifier.py` comprueba citas contra los fragmentos indexados; `precision.py` añade comprobaciones cuantitativas, recuperación, consistencia y recomendación; `stability.py` registra IDs y compara ejecuciones. `data_checker.py` inspecciona archivos de datos y código. `eval_center.py` ejecuta pruebas y benchmarks; `web.py` conserva historial y sirve los resultados al frontend.

## Causas raíz confirmadas y cambios de esta fase

1. **Cita real partida entre fragmentos:** el texto de una página PDF se divide en ventanas con solapamiento. La cita extensa de C2 de Meigs cruza las ventanas `p1::c1` y `p1::c2`, por lo que una comprobación estricta de un solo chunk la rechazaba. El verificador ahora reconstruye cada página únicamente desde solapamientos literales y busca la cita exacta dentro de una página y archivo únicos. La ubicación sigue siendo la página PDF; no se acepta una paráfrasis.
2. **Variación tipográfica en operadores estadísticos:** ahora se normalizan espacios alrededor de `=`, `<` y `>` durante la coincidencia de citas. Números y palabras siguen requiriendo coincidencia literal normalizada.
3. **Clave de caché débil:** `main._hash_paper_dir` usaba tamaño y fecha de modificación, lo que podía servir un resultado viejo si se reemplazaba un archivo por otro del mismo tamaño dentro de la misma resolución temporal. Ahora usa SHA-256 del contenido de cada archivo incluido.
4. **Comparación de porcentajes de métricas distintas:** la consistencia no debe comparar cifras solo porque ambas lleven `%`. El detector ahora exige términos de métrica compartidos en el contexto local antes de declarar contradicción. En ausencia de una coincidencia temática clara, se abstiene.
5. **Métricas mezcladas:** `run_metrics.json` ahora separa recuentos de afirmaciones, candidatos de evidencia, grounding de citas y niveles de verificación documental/recalculación/reproducción. Cada recuento tiene su propio total. Los datos se agregan desde el dossier, no se infieren del porcentaje de citas.
6. **La ejecución paralela podía quedar colgada:** la coordinación de artículos pasaba por `asyncio.to_thread`; en las corridas observadas, el trabajo terminaba pero no siempre se reanudaba el coordinador. Ahora el pipeline usa un `ThreadPoolExecutor` acotado y recoge los resultados en el orden de entrada.
7. **Referencias a evaluaciones externas dentro del README:** el índice podía incluir líneas que apuntaban a correcciones/erratas u otras evaluaciones prohibidas como evidencia de revisión. Se filtran esas referencias al indexar el README y se versionó la caché de extracción para invalidar fragmentos antiguos.
8. **El estado de evidencia no explicaba su recorrido:** citas y candidatos ahora conservan eventos ordenados de ubicación, coincidencia textual, filtro de relevancia y resultado determinista, con método y justificación. Es un historial de validación implementado en el verificador, no una prueba automática de entailment científico; los casos sin candidatos todavía no generan un evento `UNAVAILABLE` por afirmación.
9. **El Evaluation Center agregaba dimensiones distintas:** se añadió `/api/eval/audit-metrics` y una vista que presenta por separado veredictos, etapas de grounding y nivel de reproducción. La interfaz aclara que una cita textual correcta no implica que la afirmación esté científicamente demostrada.

## Comparación que sí se pudo medir

Se revalidaron los 17 candidatos que el historial de la ejecución archivada rechazó por falta de coincidencia literal. Antes: 0/17 pasaban el verificador guardado. Con la comprobación ampliada: 2/17 se localizaron literalmente en la página original, ambos en Meigs. Los otros 15 siguen rechazados por el verificador determinista; la inspección humana previa encontró apoyo temático en algunos artículos, pero no una cita literal exacta en el fragmento extraído. No se cambia su estado a verificado automáticamente.

La recuperación de esas dos citas demuestra una mejora de **grounding de citas**, no una mejora medida de exactitud científica ni de cobertura de afirmaciones. No se hizo una nueva corrida LLM de la colección, así que la tabla completa antes/después de veredictos, recomendaciones, tiempo y costo queda pendiente.

Se ejecutó además el pipeline `dry-run` sobre los cinco directorios de prueba: produjo cinco resultados en 11.35 s y coste API de $0. En esa modalidad las cinco afirmaciones y cinco citas son comprobaciones estructurales/proveniencia sintéticas; **no son cinco artículos científicamente revisados** ni sirven para comparar calidad con la corrida histórica. El baseline histórico archivado tenía 25 afirmaciones y 23/40 citas exactas (57.5%) en 895.76 s con GPT-4.1-mini, pero cambió el modo y la cantidad de afirmaciones, así que no es una comparación antes/después válida.

## Métricas no disponibles

- Recall y precisión de extracción de afirmaciones: no hay anotación de referencia independiente para los cinco artículos.
- Exactitud de veredictos científicos: el benchmark sintético no sustituye una evaluación ciega de revisores expertos.
- Estabilidad entre ejecuciones tras estos cambios: requiere al menos dos corridas completas comparables con modelo, prompt, configuración y archivos fijados.
- Reproducción computacional completa: depende de datos individuales/código de cada estudio y de su disponibilidad. Una comparación con valores publicados no cuenta como reproducción.

## Limitaciones arquitectónicas pendientes

- `HybridRetriever` combina BM25 con una proyección hash de palabras y n-gramas; es un ranking léxico determinista, **no un embedding semántico aprendido**. Puede recuperar paráfrasis solo cuando comparten suficientes términos.
- La máquina de estados registra eventos ordenados para las citas y candidatos evaluados. Queda pendiente emitir `UNAVAILABLE` explícitamente por afirmación cuando la recuperación no encuentre candidatos, y distinguir mejor candidatos sugeridos por el modelo de fragmentos recuperados por el motor.
- Extracción general de tablas PDF, cifras de gráficos y suplementos sigue dependiendo de texto extraíble y reglas deterministas. No hay lectura visual robusta universal.
- La revisión metodológica y la relación afirmación-evidencia dependen del modelo; la verificación de cita comprueba procedencia y texto, no demuestra por sí sola entailment científico.
- El código del artículo no se ejecuta automáticamente. Para hacerlo de forma segura hace falta un entorno aislado, límites de recursos y declaración explícita de dependencias; por ahora se informa como no ejecutado.
- El Evaluation Center incluye fixtures sintéticos y un benchmark multiárea generado por el proyecto. Es útil para regresiones de componentes, pero no mide cobertura ni validez en artículos reales no anotados.

## Suite y archivos

Se agregaron regresiones para una cita exacta que cruza chunks PDF, comparación de porcentajes de métricas distintas, cache keys sensibles al contenido y exposición separada de las métricas del Evaluation Center. La suite completa pasó fuera del sandbox: **73 passed en 39.35 s**. Dentro del sandbox, los tests web no podían enlazar sockets locales, por lo que esa primera ejecución dio 64 passed y 9 errores de entorno. `npm` no está instalado, por lo que no se verificó el build del frontend.
