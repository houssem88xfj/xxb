"""Tool registry with JSON schemas and centralized argument validation."""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable, Literal, Union

from pydantic import ConfigDict, Field, ValidationError, create_model

from oikentic.safety import Safety
from oikentic.tools import files as file_tools, git, patch as patch_tools, search, shell, tests

ToolFunction = Callable[..., dict[str, Any]]


class ToolRegistry:
    """Register callable tools, publish their schemas, and validate dispatch input."""

    def __init__(self, safety: Safety) -> None:
        self.safety = safety
        self._tools: dict[str, ToolFunction] = {
            "list_files": lambda **kw: file_tools.list_files(safety, **kw),
            "read_file": lambda **kw: file_tools.read_file(safety, **kw),
            "write_file": lambda **kw: file_tools.write_file(safety, **kw),
            "apply_patch": lambda **kw: patch_tools.apply_patch(safety, **kw),
            "search_code": lambda **kw: search.search_code(safety, **kw),
            "run_command": lambda **kw: shell.run_command(safety, **kw),
            "run_tests": lambda **kw: tests.run_tests(safety, **kw),
            "git_status": lambda **kw: git.git_status(safety),
            "git_diff": lambda **kw: git.git_diff(safety),
            "git_commit": lambda **kw: git.git_commit(safety, **kw),
            "finish": lambda **kw: finish(**kw),
        }
        self._schemas = (
            file_tools.SCHEMAS + search.SCHEMAS + shell.SCHEMAS + tests.SCHEMAS + git.SCHEMAS
            + [{
                "name": "finish",
                "description": "Finish the task and return a summary.",
                "parameters": {
                    "type": "object",
                    "properties": {"summary": {"type": "string", "minLength": 1, "maxLength": 4000}},
                    "required": ["summary"],
                    "additionalProperties": False,
                },
                "returns": {"type": "object"},
            }]
        )
        self._schemas_by_name = {schema["name"]: schema for schema in self._schemas}
        self._argument_models = {
            name: self._build_argument_model(name, schema["parameters"])
            for name, schema in self._schemas_by_name.items()
        }

    @property
    def schemas(self) -> list[dict[str, Any]]:
        """Return a copy of the JSON schemas advertised to the model."""
        return deepcopy(self._schemas)

    @classmethod
    def _schema_type(cls, specification: dict[str, Any]) -> Any:
        """Map the JSON Schema subset used by tools to strict Pydantic field types."""
        types = specification.get("type")
        if isinstance(types, list):
            annotations = [cls._schema_type({**specification, "type": item}) for item in types]
            annotation = Union[tuple(annotations)]
        elif types == "string":
            annotation = str
        elif types == "integer":
            annotation = int
        elif types == "number":
            annotation = int | float
        elif types == "boolean":
            annotation = bool
        elif types == "null":
            annotation = type(None)
        elif types == "array":
            item_schema = specification.get("items", {})
            annotation = list[cls._schema_type(item_schema)]
        elif types == "object":
            annotation = dict[str, Any]
        else:
            annotation = Any
        if "enum" in specification:
            annotation = Literal[tuple(specification["enum"])]
        return annotation

    @classmethod
    def _build_argument_model(cls, name: str, schema: dict[str, Any]) -> Any:
        """Create one strict Pydantic model from a registered tool's parameter schema."""
        required = set(schema.get("required", []))
        fields: dict[str, tuple[Any, Any]] = {}
        for field_name, specification in schema.get("properties", {}).items():
            default = ... if field_name in required else specification.get("default", None)
            constraints: dict[str, Any] = {}
            for json_name, pydantic_name in (
                ("minLength", "min_length"),
                ("maxLength", "max_length"),
                ("minimum", "ge"),
                ("maximum", "le"),
                ("minItems", "min_length"),
                ("maxItems", "max_length"),
            ):
                if json_name in specification:
                    constraints[pydantic_name] = specification[json_name]
            fields[field_name] = (
                cls._schema_type(specification),
                Field(default, **constraints),
            )
        return create_model(
            f"{name.title().replace('_', '')}Arguments",
            __config__=ConfigDict(extra="forbid", strict=True, allow_inf_nan=False),
            **fields,
        )

    def call(self, name: str, arguments: Any) -> dict[str, Any]:
        """Validate and dispatch one registered tool; unknown names are rejected."""
        if name not in self._tools:
            raise KeyError(f"أداة غير معروفة / Unknown tool: {name}")
        try:
            validated = self._argument_models[name].model_validate(arguments)
        except ValidationError as exc:
            return {"error": f"invalid arguments: {exc}"}
        return self._tools[name](**validated.model_dump(exclude_unset=True))


def finish(summary: str) -> dict[str, Any]:
    """Return a terminal task summary to the agent loop."""
    if not summary.strip():
        raise ValueError("الملخص لا يمكن أن يكون فارغاً / Summary cannot be empty")
    return {"finished": True, "summary": summary}
