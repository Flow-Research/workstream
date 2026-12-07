from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from jsonschema import ValidationError  # type: ignore[import-untyped]
from mcp.types import CallToolResult, TextContent

MAX_VIOLATIONS = 20
_MAX_PATH_PARTS = 8
_MAX_PATH_SEGMENT_CHARS = 64


@dataclass(frozen=True, slots=True)
class SafeFailure:
    error: str
    status: int | None = None
    code: str | None = None
    correlation_id: str | None = None
    retryable: bool = False
    message: str | None = None
    details: dict[str, Any] | None = None
    violations: list[dict[str, Any]] | None = None
    violations_truncated: bool | None = None

    def payload(self) -> dict[str, Any]:
        value: dict[str, Any] = {"error": self.error, "retryable": self.retryable}
        if self.status is not None:
            value["status"] = self.status
        if self.code is not None:
            value["code"] = self.code
        if self.correlation_id is not None:
            value["correlation_id"] = self.correlation_id
        if self.message is not None:
            value["message"] = self.message
        if self.details is not None:
            value["details"] = self.details
        if self.violations is not None:
            value["violations"] = self.violations
        if self.violations_truncated is not None:
            value["violations_truncated"] = self.violations_truncated
        return value

    def result(self) -> CallToolResult:
        payload = self.payload()
        return CallToolResult(
            is_error=True,
            content=[TextContent(type="text", text=json.dumps(payload, separators=(",", ":")))],
            structured_content=payload,
        )


def adapter_failure(error: str, *, status: int | None = None) -> CallToolResult:
    return SafeFailure(error=error, status=status).result()


def _declared_path(exc: ValidationError) -> list[str | int]:
    """Return declared schema path segments and array indices; never undeclared keys."""
    schema_parts = list(exc.absolute_schema_path)
    declared_keys = {
        schema_parts[index + 1]
        for index in range(len(schema_parts) - 1)
        if schema_parts[index] == "properties" and isinstance(schema_parts[index + 1], str)
    }
    path: list[str | int] = []
    for part in list(exc.absolute_path)[:_MAX_PATH_PARTS]:
        if isinstance(part, int) and not isinstance(part, bool) and 0 <= part <= 2_147_483_647:
            path.append(part)
        elif (
            isinstance(part, str)
            and part in declared_keys
            and 0 < len(part) <= _MAX_PATH_SEGMENT_CHARS
        ):
            path.append(part)
        else:
            break
    return path


def _constraint_message(exc: ValidationError) -> str:
    """Build a safe constraint message from declared schema metadata, never exc.instance."""
    validator = exc.validator
    value = exc.validator_value
    if validator == "required":
        return "Provide this required field."
    if validator == "additionalProperties":
        props = exc.schema.get("properties") if isinstance(exc.schema, dict) else None
        if isinstance(props, dict) and props:
            allowed = ", ".join(sorted(k for k in props if isinstance(k, str))[:12])
            if allowed:
                return f"Remove unlisted fields. Allowed fields: {allowed}."
        return "Remove fields that are not listed in this object's input schema."
    if validator == "type":
        if isinstance(value, str):
            return f"Provide a value of type {value}."
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return f"Provide a value of type {' or '.join(value)}."
        return "Provide a value matching the expected type."
    if validator == "format":
        if isinstance(value, str) and len(value) <= 32:
            return f"Provide a valid {value} value."
        return "Provide a value in the required format."
    if validator == "minLength" and isinstance(value, int):
        return f"Provide text of at least {value} characters."
    if validator == "maxLength" and isinstance(value, int):
        return f"Shorten the text to at most {value} characters."
    if validator == "pattern":
        return "Use the format required by this field's input schema."
    if validator == "minimum" and isinstance(value, (int, float)):
        return f"Use a number at or above {value}."
    if validator == "maximum" and isinstance(value, (int, float)):
        return f"Use a number at or below {value}."
    if validator == "exclusiveMinimum" and isinstance(value, (int, float)):
        return f"Use a number above {value}."
    if validator == "exclusiveMaximum" and isinstance(value, (int, float)):
        return f"Use a number below {value}."
    if validator == "minItems" and isinstance(value, int):
        return f"Provide at least {value} item(s)."
    if validator == "maxItems" and isinstance(value, int):
        return f"Provide at most {value} item(s)."
    if validator == "minProperties" and isinstance(value, int):
        return f"Provide at least {value} property/properties."
    if validator == "maxProperties" and isinstance(value, int):
        return f"Provide at most {value} property/properties."
    if validator == "uniqueItems":
        return "Provide unique items without duplicates."
    if validator == "enum":
        if isinstance(value, list) and value:
            formatted = ", ".join(
                "null" if item is None else str(item) for item in value[:12]
            )
            return f"Choose one of: {formatted}."
        return "Choose one of this field's documented values."
    if validator == "const":
        formatted = "null" if value is None else str(value)
        return f"Use the required value: {formatted}."
    if validator in {"anyOf", "oneOf"}:
        if isinstance(value, list):
            branches = []
            for branch in value[:4]:
                if isinstance(branch, dict) and isinstance(branch.get("required"), list):
                    req = ", ".join(str(k) for k in branch["required"][:6])
                    if req:
                        branches.append(req)
            if branches:
                return f"Match exactly one variant (required: {' | '.join(branches)})."
        return "Provide a value matching one of this field's documented schema variants."
    if validator == "not":
        if isinstance(value, dict) and isinstance(value.get("required"), list):
            forbidden = ", ".join(str(k) for k in value["required"][:6])
            if forbidden:
                return f"Omit forbidden field(s) for this combination: {forbidden}."
        return "Remove or change this field to satisfy the input schema constraints."
    return "Provide a value matching this field's input schema."


def field_validation_failure(
    path: list[str], code: str, message: str
) -> CallToolResult:
    """Return a structured 400 failure for a post-schema field validation error."""
    return SafeFailure(
        error="invalid_tool_input",
        status=400,
        message=message,
        violations=[{"path": path, "code": code, "message": message}],
        violations_truncated=False,
    ).result()


def validation_failure(exc: ValidationError) -> CallToolResult:
    """Return a structured 400 failure with declared field paths and safe constraint messages."""
    base_path = _declared_path(exc)
    code = exc.validator if isinstance(exc.validator, str) and exc.validator else "invalid_input"
    violations: list[dict[str, Any]] = []
    truncated = False
    if (
        exc.validator == "required"
        and isinstance(exc.validator_value, list)
        and isinstance(exc.instance, dict)
    ):
        missing = [
            field
            for field in exc.validator_value
            if isinstance(field, str)
            and 0 < len(field) <= _MAX_PATH_SEGMENT_CHARS
            and field not in exc.instance
        ]
        if missing:
            truncated = len(missing) > MAX_VIOLATIONS
            for field in missing[:MAX_VIOLATIONS]:
                path = [*base_path, field] if len(base_path) < _MAX_PATH_PARTS else base_path
                violations.append(
                    {
                        "path": path,
                        "code": "required",
                        "message": "Provide this required field.",
                    }
                )
    if not violations:
        violations.append(
            {
                "path": base_path,
                "code": code[:64],
                "message": _constraint_message(exc)[:256],
            }
        )
    return SafeFailure(
        error="invalid_tool_input",
        status=400,
        message="Tool input failed schema validation.",
        violations=violations,
        violations_truncated=truncated,
    ).result()
