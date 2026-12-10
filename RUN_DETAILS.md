# Resultados de ejecución

## Corrida pagada más reciente

- Fecha: 9 de diciembre de 2026 (America/Santo_Domingo).
- Colección: cinco artículos de la colección inicial, ejecutados desde `./collection`.
- Modelo y proveedor: OpenAI `gpt-4.1-mini` mediante Chat Completions.
- Versión actual del prompt: `2026-12-09.phase6.v1`.
- Concurrencia: 5 artículos; límite de costo configurado: USD 0,20.
- Resultado: 5/5 dossiers, sin fallos, 5 llamadas aceptadas, 10 intentos HTTP, 0 reintentos y 0 respuestas 429.
- Tiempo de pared: 94,8 s. Suma de tiempos individuales: 438,222 s.
- Tokens medidos por la respuesta de la API: 141.593 de entrada y 28.665 de salida.
- Costo estimado por PaperAudit a partir de esos tokens: USD 0,102502 total (USD 0,020500 por artículo). El costo depende de las tarifas vigentes del modelo.
- Hallazgos del verificador de citas: texto localizado 47/57 (82,5%); ubicación correcta 54/57 (94,7%); archivo correcto 55/57 (96,5%); cita pertinente a la afirmación 44/57 (77,2%). Estas métricas son controles automáticos, no una certificación humana.
- Afirmaciones: 30 en total; 24 Verified y 6 Cannot be assessed. No se emitieron veredictos Contradicted en esta corrida. En 20/30 afirmaciones, el verificador encontró evidencia citada que respalda el reclamo completo.

| Paper | Tiempo individual | Costo estimado | Citas verificadas / total |
|---|---:|---:|---:|
| 01 Meigs 2008 | 92,406 s | USD 0,020079 | 10/14 |
| 02 Cohen 2018 | 94,462 s | USD 0,023128 | 7/8 |
| 03 Strittmatter 1993 | 81,492 s | USD 0,017827 | 9/15 |
| 04 Parsons 2008 | 88,379 s | USD 0,020649 | 9/14 |
| 05 Mathys 2019 | 81,483 s | USD 0,020818 | 7/7 |

## Comparación aproximada con OpenCode

Se compararon los cinco dossiers de OpenCode/SubQ Savant 1.4 Free con los cinco de PaperAudit. El emparejador usa solapamiento de términos y números, por lo que una coincidencia requiere revisión humana y no mide por sí sola la calidad científica.

- Afirmaciones emparejadas: 18/35 (51,4%), frente a 14/35 (40,0%) en la primera corrida pagada.
- Hallazgos emparejados en los dossiers finalizados: 9/41 (22,0%), frente a 8/41 (19,5%) en la primera corrida.
- Dos veredictos de afirmaciones emparejadas difieren entre sistemas.
- En la segunda corrida pagada, la cobertura de hallazgos llegó a 9/41, pero sus citas fueron menos pertinentes. La tercera calibración recuperó pertinencia y, tras el cierre determinista de citas, la comparación final emparejó 9/41 hallazgos; la cobertura de hallazgos sigue siendo un área de mejora.
- La primera corrida (concurrencia 2) tardó 459,92 s y costó USD 0,097386. Las corridas siguientes (concurrencia 5) tardaron 181,6 s y 94,8 s, y costaron USD 0,102092 y USD 0,102502. Los tiempos varían por latencia del proveedor y reintentos; no son una garantía.

## Fallo documentado y corrección

En `outputs/paid_eval_prompt_v3_20261209/01_Meigs_2008_Type_2_Diabetes/dossier.json`, la subafirmación original de C1 decía odds ratio 1,12 e IC del 95% 1,07–1,17. La cita de Table 3 (PDF p. 8, impresa p. 2215) dice 1,11 e IC 1,05–1,17. La primera pasada marcó la cita como pertinente sin detectar que esos valores no coincidían. Se corrigió la verificación numérica para degradar esa subafirmación a `Cannot be assessed`, quitar los números no respaldados de su justificación y evitar que una cita genérica la vuelva a promover. Se añadió una prueba de regresión. Además, el validador reconoce citas literales que cruzan fragmentos contiguos de la misma página. Los cinco dossiers existentes se reprocesaron sin llamadas al modelo y ahora pasan `validate_outputs.py`; la corrida pagada original se conserva como evidencia del fallo.

## Cómo reproducir

Desde la raíz del repositorio, con Python y las dependencias de `requirements.txt` instaladas y la clave en el entorno (no en el repositorio):

```bash
MAX_RUN_COST_USD=0.20 PAPERAUDIT_CONCURRENCY=5 PAPERAUDIT_MAX_RETRIES=2 \
  PYTHONPATH=src python src/main.py --collection ./collection --out outputs/run
```

El modo web solicita y valida la clave al entrar y la exige para iniciar. El pipeline usa `OPENAI_API_KEY`; no copies claves al código, a GitHub ni al Writeup.
