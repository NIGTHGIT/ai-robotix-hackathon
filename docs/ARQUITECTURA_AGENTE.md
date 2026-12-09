# Arquitectura del agente general de auditoría científica

> FASE 1 del plan de evolución de PaperAudit.
> Este documento define contratos, catálogo, planificador, orquestador, MCP
> opcional y migración incremental. **No implementa todavía el agente.**
> Estado de partida: `master` en `d5c7c1d`, 19 módulos, 197 tests verdes.

## 1. Propósito y alcance

PaperAudit ya audita papers con un pipeline determinista + LLM y produce un
dossier trazable. El objetivo es añadir una capa de **agente general** que:

1. comprenda el artículo y su disciplina;
2. decida **qué herramientas** aplican a ese artículo;
3. las ejecute en orden, con presupuesto y trazabilidad;
4. verifique los resultados con la maquinaria existente;
5. produzca un dossier que declare qué se hizo, qué no aplicaba y qué faltó.

No se reescribe el sistema: `models`, `decision`, `recompute`, `dispatch`,
`data_checker`, `verifier` y `precision` siguen siendo el motor. La capa nueva
solo **selecciona, ejecuta y registra**.

## 2. Principios

- **Deterministic first.** El LLM comprende, clasifica y planifica; Python
  calcula, valida y compara.
- **Ninguna herramienta inventada.** El planificador solo puede pedir
  `tool_id` que existan en el registro; el ejecutor valida parámetros y
  evidencias antes de correr.
- **Toda ejecución tiene procedencia.** `ExecutionRecord` + `ToolResult` +
  enlace al claim/evidencia.
- **Sin ciclos infinitos.** Límites de pasos, de replanificación y de costo.
- **Compatible.** Campos nuevos opcionales, CLI y JSON actuales intactos.
- **MCP opcional.** Las herramientas locales corren en proceso; MCP solo para
  servidores externos autorizados.
- **Contenido externo = dato no confiable.** PDFs, README, notebooks y
  respuestas MCP nunca modifican instrucciones del agente.

## 3. Estado de partida

| Hecho | Evidencia |
|---|---|
| 19 módulos, 19 077 líneas | `src/*.py` |
| 197 tests verdes | `pytest -q` |
| `precision.py` concentra 26 % | 5016 líneas |
| Sin MCP | `grep -ri mcp src tests docs` vacío |
| `scipy/numpy/pandas` en la venv, no declaradas | `requirements.txt` |
| `statsmodels` no instalado | venv |
| Working tree ya commiteado | `d5c7c1d` en `origin/master` |

## 4. Arquitectura objetivo

```text
                         ┌─────────────────────────────┐
paper folder ──indexer──▶│ ScientificAuditAgent        │
                         │  clasifica disciplina,      │
                         │  diseño, claims, métodos    │
                         └──────────────┬──────────────┘
                                        │ propone AuditPlan (JSON)
                                        ▼
                         ┌─────────────────────────────┐
                         │ PlanValidator (código)      │
                         │  tools existen, params      │
                         │  válidos, evidencia, deps,  │
                         │  presupuesto                │
                         └──────────────┬──────────────┘
                                        │ plan válido
                                        ▼
                         ┌─────────────────────────────┐
                         │ ToolOrchestrator            │
                         │  orden topológico, dedupe,  │
                         │  límites, presupuesto,      │
                         │  replanificación acotada    │
                         └──────────────┬──────────────┘
                    ┌───────────────────┼───────────────────┐
                    ▼                   ▼                   ▼
            herramientas locales   herramientas MCP    herramientas IA
            (recompute/dispatch/   (opcionales,        (solo comprensión
             data_checker/          allowlist)          o redacción)
             verifier)
                    └───────────────────┼───────────────────┘
                                        ▼
                         ToolResult + ExecutionRecord
                                        │
                                        ▼
                    verifier ──▶ precision.finalize_dossier ──▶ dossier
                    (grounding)   (coherencia, hallazgos)      JSON/MD
```

## 5. Contrato uniforme de herramientas

`src/tools/contract.py` (Pydantic, sin dependencias nuevas):

```python
ToolCategory = Literal[
    "evidence", "statistical", "data", "methodology",
    "reproducibility", "reference", "domain",
]

class ToolSpec(BaseModel):
    tool_id: str                    # "stat.contingency"
    name: str
    description: str
    category: ToolCategory
    version: str                    # "1.0.0"
    input_schema: dict[str, object]
    output_schema: dict[str, object]
    required_evidence: list[str]    # ["chunk_id"] / ["table_rows"]
    applicability: str             # cuándo se puede usar
    limitations: list[str]
    dependencies: list[str]        # otros tool_id
    deterministic: bool
    cost: Literal["trivial", "low", "medium", "high"]
    needs_ai: bool
    risk: Literal["low", "medium", "high"]
    validation: str               # cómo se valida el resultado

class ToolRequest(BaseModel):
    tool_id: str
    parameters: dict[str, object] = {}
    claim_ids: list[str] = []
    evidence_ids: list[str] = []

class ToolResult(BaseModel):
    tool_id: str
    tool_version: str
    status: Literal[
        "ok", "not_applicable", "invalid_parameters",
        "missing_evidence", "dependency_failed", "error", "budget_exceeded",
    ]
    outcome: str = ""             # QUANTITATIVE_OUTCOMES cuando aplique
    outputs: dict[str, object] = {}
    execution_id: str | None = None
    limitations: list[str] = []
    elapsed_ms: float = 0.0
```

El contrato es el mismo para herramientas locales, MCP e IA. Una herramienta
declara `needs_ai=True` solo si su tarea es comprensión/redacción, nunca para
aritmética.

## 6. Catálogo inicial (adaptadores sobre lo existente)

`src/tools/builtin.py` registra las capacidades ya probadas. No se duplica
ninguna técnica.

| tool_id | Función existente | Categoría | Determinista | Costo | Riesgo |
|---|---|---|---|---|---|
| `ev.citation_grounding` | `verifier.verify_dossier_grounding` | evidence | sí | medium | low |
| `ev.overclaim` | `verifier.detect_overclaiming` | evidence | sí | trivial | low |
| `st.contingency` | `recompute.contingency` | statistical | sí | low | low |
| `st.implied_count` | `recompute.implied_count` | statistical | sí | trivial | low |
| `st.summary_stats` | `recompute.summary_stats` | statistical | sí | trivial | low |
| `st.classification_metrics` | `recompute.classification_metrics` | statistical | sí | trivial | low |
| `st.exactly_vs_at_least` | `recompute.exactly_vs_at_least` | statistical | sí | trivial | low |
| `st.median_stratum` | `recompute.median_stratum_vs_global` | statistical | sí | trivial | low |
| `da.unique_count` | `recompute.count_unique` | data | sí | trivial | low |
| `da.denominators` | `recompute.reconcile_denominators` | data | sí | trivial | low |
| `da.object_vs_text` | `recompute.compare_object_to_text` | data | sí | low | low |
| `da.label_order` | `recompute.label_order_consistency` | data | sí | trivial | low |
| `da.table_shape` | `recompute.classify_table_shape` | data | sí | trivial | low |
| `da.inspect_assets` | `data_checker.inspect_paper_assets` | data | sí | medium | low |
| `me.metric_comparability` | `precision.compare_metric_specs` / `decision.contexts_comparable` | methodology | sí | low | low |
| `rp.code_inventory` | inventario de `data_checker` (código no ejecutado) | reproducibility | sí | low | medium |
| `rf.citation_stages` | `decision.classify_reference` | reference | sí | low | low |
| `ai.scientific_review` | `reviewer.review_paper_llm_with_usage` | methodology | no | high | medium |

Las técnicas de dominio (genética, economía, imagen, física…) se añaden después
como adaptadores, sin crear una arquitectura separada por disciplina.

## 7. Registro y descubrimiento

`src/tools/registry.py`:

```python
register(spec: ToolSpec, factory: Callable[[ToolRequest, ToolContext], ToolResult])
get(tool_id: str) -> RegisteredTool | None
discover(category=None, deterministic=None, needs_ai=None) -> list[ToolSpec]
validate(request: ToolRequest) -> list[str]   # errores de existencia/params/evidencia
```

- El registro es un diccionario en memoria, poblado por `builtin.register_all()`.
- El descubrimiento permite que el planificador y la UI consulten capacidades.
- Un `tool_id` duplicado o una versión incompatible falla al arrancar.
- El catálogo puede exportarse a JSON para el prompt del planificador y para la web.

## 8. Ejecutor

`src/tools/executor.py`:

```python
class ToolContext(BaseModel):
    paper_id: str
    chunks_by_id: dict[str, EvidenceChunk]
    assets: dict[str, object]
    budget: RunBudget
    execution_records: list[ExecutionRecord]

def execute(request: ToolRequest, context: ToolContext) -> ToolResult
```

Pasos:

1. La herramienta existe.
2. Los parámetros cumplen el esquema.
3. Las evidencias requeridas existen (`chunk_id`, filas, columnas…).
4. Las dependencias ya terminaron con `ok`.
5. Se consulta la caché de resultados: clave `(tool_id, version, params, evidence_hash)`.
6. Se ejecuta con límite de tiempo y de costo.
7. Se normaliza la salida.
8. Se crea `ExecutionRecord` con tool, versión, parámetros, salida y limitaciones.
9. Se registra `ToolResult` y se actualiza el presupuesto.

Errores: nunca se convierten en hallazgo científico. Se registran como
`error`, `invalid_parameters` o `missing_evidence`.

## 9. AuditPlan

`src/planner.py` (modelo Pydantic):

```python
class PlanStep(BaseModel):
    step_id: str
    tool_id: str
    parameters: dict[str, object] = {}
    claim_ids: list[str] = []
    evidence_ids: list[str] = []
    depends_on: list[str] = []
    justification: str
    expected_outcome: str = ""

class AuditPlan(BaseModel):
    plan_id: str
    paper_id: str
    discipline: str = "unclassified"
    study_type: str = "unclassified"
    claims_to_check: list[str] = []
    steps: list[PlanStep] = []
    not_applicable: list[dict[str, str]] = []
    limitations: list[str] = []
    estimated_cost_usd: float = 0.0
    max_steps: int = 20
    max_replans: int = 1
```

Validación en código (`validate_plan`):

- `tool_id` existe y está habilitada;
- parámetros válidos;
- dependencias existen y no hay ciclos;
- evidencias requeridas presentes;
- presupuesto estimado ≤ `MAX_RUN_COST_USD` del artículo;
- límite de pasos;
- ninguna herramienta con `needs_ai=True` se ejecuta más de una vez por etapa;
- herramientas no aplicables se registran con razón, no se ejecutan.

## 10. Planificador

`ScientificAuditAgent` (LLM) propone:

- disciplina, subdisciplina y tipo de estudio;
- claims y subafirmaciones;
- metodología y técnicas estadísticas detectadas;
- disponibilidad de datos;
- `tool_id` candidatos con justificación;
- limitaciones previstas y presupuesto.

El **código decide**: `validate_plan` rechaza herramientas inexistentes,
parámetros inválidos o falta de datos. Si el plan es inválido, se repara una vez
como máximo (límite duro).

Replanificación acotada:

- solo si una herramienta devuelve `confirmed_discrepancy` o una inconsistencia relevante;
- máximo `max_replans` (1 por defecto);
- solo puede añadir herramientas no ejecutadas;
- nunca puede subir el presupuesto.

Sin LLM disponible, el planificador determinista construye un plan básico desde
los assets ya inspeccionados (CSV/Excel/PDF): esto mantiene el modo offline.

## 11. Orquestador

`src/orchestrator.py`:

```python
def run_plan(plan: AuditPlan, context: ToolContext) -> PlanExecution
```

- Orden topológico estable por `step_id`.
- Deduplicación de pasos equivalentes.
- Saltar dependencias fallidas (`dependency_failed`).
- Cortar al alcanzar `max_steps`, presupuesto o tiempo.
- Registrar por paso: `ToolResult`, `execution_id`, tiempo y costo.
- Resultado final: `PlanExecution` con `executed`, `failed`, `skipped`,
  `not_applicable`, `cost_usd`, `elapsed_seconds`, `replan_rounds`.

## 12. MCP opcional

`src/mcp_bridge.py` solo si la FASE 5 se aprueba.

- Variables: `PAPERAUDIT_MCP_ENABLED=1`, `PAPERAUDIT_MCP_ALLOWED_SERVERS`
  (lista separada por comas), timeouts y límites de salida.
- Operaciones: descubrir servidores permitidos → listar herramientas →
  normalizar a `ToolSpec` con `source="mcp"` → validar entrada/salida →
  ejecutar → registrar llamada.
- Seguridad: allowlist, timeouts, tope de tamaño de respuesta, sin secretos en
  logs, sin ejecución arbitraria, prohibición de que un servidor MCP modifique
  instrucciones del agente.
- Las herramientas locales **no** pasan por MCP.

## 13. Integración con el pipeline actual

```text
main._process_single_paper
  ├─ indexer.index_paper_folder
  ├─ data_checker.inspect_paper_assets
  ├─ (nuevo) planner.build_or_validate_plan   [flag]
  ├─ (nuevo) orchestrator.run_plan            [flag]
  ├─ reviewer.review_paper_llm_with_usage
  ├─ precision.apply_reported_statistics
  ├─ verifier.verify_dossier_grounding
  └─ precision.finalize_dossier
```

Campos opcionales nuevos del `ReviewDossier`:

```python
audit_plan: AuditPlan | None = None
tool_executions: list[ToolResult] = Field(default_factory=list)
tools_not_applicable: list[dict[str, str]] = Field(default_factory=list)
```

Todos con default: los dossiers viejos siguen validando.

Flags:

- `--agent-plan` (CLI) o `PAPERAUDIT_AGENT_PLAN=1`.
- `--mcp` opcional en FASE 5.
- Por defecto **off** hasta la FASE 4: comportamiento actual intacto.

## 14. Migración incremental

| Fase | Cambios | Aceptación | Rollback |
|---|---|---|---|
| 2 | `tools/contract`, `registry`, `executor`, `builtin` con 6–8 adaptadores | pytest completo + tests de contrato, registro, validación, errores y dedupe | No toca el pipeline |
| 3 | `planner.py` + `orchestrator.py` + `AuditPlan` | plan válido/inválido, dependencias, ciclos, presupuesto, replan acotado | Flag off |
| 4 | Integración en `main/models/validate_outputs` detrás de flag | dry-run sin cambios con flag off; con flag on, dossier con plan y resultados | Flag off |
| 5 | `mcp_bridge.py` | tests con servidor MCP falso, allowlist, timeout, salida inválida | Flag off |
| 6 | Benchmark multidisciplinario | 5 disciplinas sintéticas, selección de herramientas, 0 citas fabricadas, costo/tiempo | Repetir benchmark anterior |

## 15. Presupuesto, caché y rendimiento

- Caché de resultados por `(tool_id, version, params, evidence_hash)`.
- Caché LLM ya existente (hash de modelo + prompt + esquema + parámetros).
- Presupuesto por artículo y por etapa; corte sin reintentos.
- Herramientas `trivial/low` deterministas antes de cualquier llamada LLM.
- Deduplicación de comprobaciones ya realizadas con los mismos datos y versión.
- Telemetría por herramienta en `run_log.json` y `paper_metrics.json`.

## 16. Seguridad

- No se ejecuta código de autores.
- Reproducción computacional solo con sandbox aislado (límites CPU/memoria,
  tiempo, FS restringido, sin red por defecto, dependencias controladas, logs y
  limpieza).
- Prompt injection desde PDF/README/notebook/MCP: todo es dato no confiable.
- Validación de esquemas de entrada/salida antes y después de cada herramienta.
- Secretos solo en entorno; nunca en logs ni en el dossier.

## 17. Tests y criterios de aceptación

Nuevos archivos:

- `tests/test_tool_contract.py` — campos obligatorios, versión, categoría, riesgo.
- `tests/test_tool_registry.py` — registro, duplicados, descubrimiento, validación.
- `tests/test_tool_executor.py` — params inválidos, evidencia faltante, dependencia fallida, dedupe, presupuesto, ExecutionRecord.
- `tests/test_planner.py` — plan válido, tool inexistente, ciclo, presupuesto, replan máximo.
- `tests/test_orchestrator.py` — orden topológico, skip por dependencia, corte por límites.
- `tests/test_mcp_bridge.py` (FASE 5) — allowlist, timeout, salida inválida, sin secretos.

Criterio global: **pytest completo verde**, `validate_outputs` OK en un dossier generado, dry-run sin cambios de comportamiento con el flag off y 0 citas fabricadas.

## 18. Riesgos y mitigaciones

| Riesgo | Mitigación |
|---|---|
| Regresión en `precision.py` | No reescribirlo; solo enlazar campos opcionales |
| Plan del LLM con herramientas inventadas | Validación en código contra el registro |
| Explosión combinatoria de pasos | `max_steps`, dedupe, dependencias, presupuesto |
| MCP inseguro | Allowlist, timeouts, validación, flag off por defecto |
| Costo LLM | Caché, modelos baratos, planificación en una sola llamada |
| Incompatibilidad de dossiers viejos | Campos opcionales con default |
| Duplicar técnicas | Adaptadores que llaman a `recompute`/`dispatch` existentes |
| Dependencias no declaradas | Declarar `scipy`, `numpy`, `pandas` en `requirements.txt` |

## 19. Archivos nuevos y modificados

**Nuevos (FASE 2–3):**

- `src/tools/__init__.py`
- `src/tools/contract.py`
- `src/tools/registry.py`
- `src/tools/executor.py`
- `src/tools/builtin.py`
- `src/planner.py`
- `src/orchestrator.py`
- `tests/test_tool_contract.py`
- `tests/test_tool_registry.py`
- `tests/test_tool_executor.py`
- `tests/test_planner.py`
- `tests/test_orchestrator.py`

**Nuevos (FASE 5):**

- `src/mcp_bridge.py`
- `tests/test_mcp_bridge.py`

**Modificados (FASE 4):**

- `src/models.py` (campos opcionales)
- `src/main.py` (invocación detrás de flag)
- `src/reviewer.py` (clasificación/plan en el prompt existente)
- `src/validate_outputs.py` (validar plan ↔ herramientas ↔ hallazgos)
- `src/web.py` y `frontend/src/types.ts` / `DossierView.tsx` (solo si se muestra el plan)
- `requirements.txt` (declarar dependencias ya presentes)

## 20. Decisiones que necesitan tu aprobación

1. ¿El plan inicial se genera en la **misma llamada LLM** del reviewer (más barato) o en una llamada corta separada (más limpia)?
2. ¿El flag del agente arranca **off** por defecto hasta la FASE 4 (recomendado) o on en cuanto exista?
3. ¿MCP queda para el final solo si hay tiempo, o es requisito de esta evolución?
4. ¿Se declaran `scipy/numpy/pandas` en `requirements.txt` ahora (ya están instaladas) o se deja para la fase de integración?

Con tus respuestas a estas 4 decisiones paso a la FASE 2 (infraestructura del agente).
