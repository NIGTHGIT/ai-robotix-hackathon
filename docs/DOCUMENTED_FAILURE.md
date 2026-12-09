# Fallo documentado: claim "Cannot be assessed" con todas sus subafirmaciones "Verified"

## Qué se observó

En la corrida archivada `outputs/.history/20261208-183256_3d681161` (artículo `01_Meigs_2008_Type_2_Diabetes`) dos afirmaciones tenían **todas** sus subafirmaciones verificadas y, sin embargo, el veredicto final era `Cannot be assessed`:

```text
claim 3: Cannot be assessed | INSUFFICIENT_EVIDENCE | subafirmaciones: ['Verified', 'Verified']
claim 4: Cannot be assessed | INSUFFICIENT_EVIDENCE | subafirmaciones: ['Verified', 'Verified']
```

La justificación contenía notas contradictorias del tipo `[Downgraded: ...]` y `[Consistencia: degradada a Cannot be assessed ...]` mientras las subafirmaciones decían `Verified`.

El mismo patrón reapareció en la corrida real de Fase 16 (`/tmp/opencode/fase16_real_run`) en Parsons, donde el validador de salida lo detectó automáticamente:

```text
claim 2: verdict 'Cannot be assessed' != derived 'Verified' (sub-claims: ['Verified', 'Verified'])
claim 3: verdict 'Cannot be assessed' != derived 'Verified' (sub-claims: ['Verified', 'Verified'])
```

## Causa raíz

Había **dos políticas de agregación independientes** (verificador y capa de precisión) y ambas eran asimétricas:

- El verificador solo degradaba. Si el modelo dejaba un claim como `Cannot be assessed` y todas sus subafirmaciones se verificaban después, ningún código recalculaba el veredicto principal.
- Las notas de degradación se conservaban aunque el veredicto cambiara, así que la justificación podía contradecir el veredicto mostrado.
- La capa de precisión tenía su propia regla, distinta de la del verificador.

## Corrección

1. Una sola política en `src/decision.py` (`aggregate_claim_verdict`):
   - cualquier subafirmación contradicha → `Contradicted`;
   - todas verificadas → `Verified`;
   - algunas verificadas y otras pendientes → `Cannot be assessed` + `PARTIALLY_SUPPORTED`;
   - ninguna verificada → `Cannot be assessed` + `INSUFFICIENT_EVIDENCE`;
   - nunca asciende un claim contradicho o protegido por la guarda estadística.
2. El verificador y la capa de precisión llaman a esa misma función.
3. Una subafirmación solo permanece `Verified` si al menos una de sus citas superó respaldo, ubicación y relevancia.
4. `clean_verdict_rationale` elimina notas `[Downgraded]/[Adjusted]/[degradada]` cuando el veredicto final es `Verified`; si sigue degradado, la nota explica el veredicto actual.
5. `src/validate_outputs.py` falla si un claim no coincide con el veredicto derivado de sus subafirmaciones.

## Verificación

Re-ejecutando el verificador determinista sobre el dossier y los chunks archivados:

```text
BEFORE: claim 3 Cannot be assessed ... ['Verified','Verified']
        claim 4 Cannot be assessed ... ['Verified','Verified']
AFTER:  claim 3 Verified / SUPPORTED ... ['Verified','Verified']
        claim 4 Verified / SUPPORTED ... ['Verified','Verified']
        grounding: 14/14 citas literales
```

Es una re-verificación determinista del dossier archivado, no una nueva corrida del LLM. La corrida completa de regresión de Fase 17 en los cinco artículos pasa el validador sin violaciones.
