"""Tool registry: register, discover and validate audit capabilities.

The registry is the only authority on which tools exist. A planner cannot
invent a tool: an unknown ``tool_id`` is rejected before execution.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from tools.contract import ToolRequest, ToolResult, ToolSpec

ToolFactory = Callable[[ToolRequest, object], ToolResult]


@dataclass(frozen=True)
class RegisteredTool:
    spec: ToolSpec
    factory: ToolFactory


_REGISTRY: dict[str, RegisteredTool] = {}


def register(spec: ToolSpec, factory: ToolFactory) -> RegisteredTool:
    """Register one tool; a duplicate id is a programming error."""
    if spec.tool_id in _REGISTRY:
        raise ValueError(f"tool already registered: {spec.tool_id}")
    entry = RegisteredTool(spec=spec, factory=factory)
    _REGISTRY[spec.tool_id] = entry
    return entry


def get(tool_id: str) -> RegisteredTool | None:
    return _REGISTRY.get(tool_id)


def all_tools() -> list[RegisteredTool]:
    return [_REGISTRY[key] for key in sorted(_REGISTRY)]


def discover(
    *,
    category: str | None = None,
    deterministic: bool | None = None,
    needs_ai: bool | None = None,
) -> list[ToolSpec]:
    """Capability discovery with the filters the planner and UI need."""
    specs: list[ToolSpec] = []
    for entry in all_tools():
        spec = entry.spec
        if category is not None and spec.category != category:
            continue
        if deterministic is not None and spec.deterministic != deterministic:
            continue
        if needs_ai is not None and spec.needs_ai != needs_ai:
            continue
        specs.append(spec)
    return specs


def clear_registry() -> None:
    """Test helper: start from an empty registry."""
    _REGISTRY.clear()


# ---------------------------------------------------------------------------
# Minimal JSON-schema subset (no new dependency)
# ---------------------------------------------------------------------------

_TYPE_MAP: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list, tuple),
    "string": (str,),
    "number": (int, float),
    "integer": (int,),
    "boolean": (bool,),
    "null": (type(None),),
}


def validate_value(value: object, schema: dict[str, object], path: str = "parameters") -> list[str]:
    """Validate a value against the small schema subset used by ToolSpec.

    Supported: type, required, properties, items, enum, minimum, maximum.
    Unknown keywords are ignored (they are documentation for the planner).
    """
    errors: list[str] = []
    if not schema:
        return errors
    expected = schema.get("type")
    if isinstance(expected, str):
        python_type = _TYPE_MAP.get(expected)
        if python_type is not None and not isinstance(value, python_type):
            return [f"{path}: expected {expected}, got {type(value).__name__}"]
        if expected == "integer" and isinstance(value, bool):
            return [f"{path}: expected integer, got boolean"]
    if "enum" in schema and value not in (schema.get("enum") or []):
        errors.append(f"{path}: {value!r} not in {schema.get('enum')}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if schema.get("minimum") is not None and value < float(schema["minimum"]):  # type: ignore[arg-type]
            errors.append(f"{path}: {value} < minimum {schema['minimum']}")
        if schema.get("maximum") is not None and value > float(schema["maximum"]):  # type: ignore[arg-type]
            errors.append(f"{path}: {value} > maximum {schema['maximum']}")
    if isinstance(value, dict):
        for required in schema.get("required") or []:
            if required not in value:
                errors.append(f"{path}.{required}: required")
        properties = schema.get("properties") or {}
        if isinstance(properties, dict):
            for key, sub_schema in properties.items():
                if key in value and isinstance(sub_schema, dict):
                    errors.extend(validate_value(value[key], sub_schema, f"{path}.{key}"))
    if isinstance(value, (list, tuple)) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            errors.extend(validate_value(item, schema["items"], f"{path}[{index}]"))  # type: ignore[arg-type]
    return errors


def validate_request(request: ToolRequest) -> list[str]:
    """Check that the tool exists and that its parameters match its schema."""
    entry = get(request.tool_id)
    if entry is None:
        return [f"unknown tool_id: {request.tool_id}"]
    return validate_value(request.parameters, entry.spec.input_schema)
