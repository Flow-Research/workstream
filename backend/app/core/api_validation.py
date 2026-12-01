"""Bounded request corrections derived from declared schemas, never submitted values."""

from __future__ import annotations

from dataclasses import fields as dataclass_fields, is_dataclass
from types import UnionType
from typing import Annotated, Any, Union, get_args, get_origin, get_type_hints
from typing_extensions import is_typeddict

from fastapi import Request
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

MAX_VIOLATIONS = 20
MAX_PATH_PARTS = 8


class ApiViolation(BaseModel):
    """One safe correction to a declared input field or indexed item."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    path: tuple[
        Annotated[str, Field(max_length=64)] | Annotated[int, Field(ge=0, le=2147483647)], ...
    ] = Field(max_length=MAX_PATH_PARTS, strict=False)
    code: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=256)


_MESSAGES = {
    "missing": "Provide this required field.",
    "extra_forbidden": "Remove fields that are not listed in this object's request schema.",
    "json_invalid": "Send valid JSON with no incomplete or malformed values.",
    "string_type": "Provide a text value.",
    "string_too_short": "Provide text meeting this field's minimum length.",
    "string_too_long": "Shorten the text to this field's maximum length.",
    "string_pattern_mismatch": "Use the format shown for this field in the request schema.",
    "int_type": "Provide a whole number.",
    "int_parsing": "Provide a whole number.",
    "int_from_float": "Provide a whole number without a fractional part.",
    "float_type": "Provide a number.",
    "float_parsing": "Provide a number.",
    "finite_number": "Provide a finite number; NaN and infinity are not accepted.",
    "greater_than": "Use a number above this field's documented lower bound.",
    "greater_than_equal": "Use a number at or above this field's documented lower bound.",
    "less_than": "Use a number below this field's documented upper bound.",
    "less_than_equal": "Use a number at or below this field's documented upper bound.",
    "bool_type": "Provide true or false.",
    "bool_parsing": "Provide true or false.",
    "uuid_type": "Provide a UUID identifier.",
    "uuid_parsing": "Provide a valid UUID identifier.",
    "uuid_version": "Use the UUID version required by this field.",
    "list_type": "Provide a JSON array.",
    "dict_type": "Provide a JSON object.",
    "model_type": "Provide an object with the fields listed in the request schema.",
    "model_attributes_type": "Provide an object with the fields listed in the request schema.",
    "enum": "Choose one of this field's documented values.",
    "literal_error": "Use one of this field's documented values.",
    "too_short": "Provide at least the documented minimum number of items.",
    "too_long": "Reduce the items to the documented maximum.",
    "datetime_parsing": "Provide a valid date and time in the documented format.",
    "datetime_from_date_parsing": "Provide a valid date and time in the documented format.",
    "timezone_aware": "Include the UTC offset in this date and time.",
    "submission_operation_selector": "Supply either operation_id or idempotency_key. Use the original upload key to recover a lost receipt.",
    "model_budget_allowance_exceeded": "externally_reconciled_prior_spend_nanodollars + lifetime_limit_nanodollars must not exceed authorized_total_nanodollars.",
    "profile_field_invalid_character": "Remove unsupported control characters from this field.",
    "profile_field_blank": "Provide a non-blank text value.",
    "profile_update_empty": "Provide at least one editable profile field.",
    "qualification_reference_uri_forbidden": "Use opaque reference IDs without URI schemes (://).",
    "qualification_available_shape": "When availability is 'available', provide at least one reference_id and set unavailable_reason to null.",
    "qualification_unavailable_shape": "When availability is 'unavailable', set reference_ids to [] and provide unavailable_reason.",
}


def _unwrap(annotation: Any) -> Any:
    """Unwrap metadata and nullable single-type fields, not ambiguous unions."""
    while True:
        origin = get_origin(annotation)
        if origin is Annotated:
            annotation = get_args(annotation)[0]
        elif origin in (Union, UnionType):
            choices = tuple(value for value in get_args(annotation) if value is not type(None))
            if len(choices) != 1:
                return None
            annotation = choices[0]
        else:
            return annotation


def declared_path(annotation: Any, location: tuple[object, ...]) -> tuple[str | int, ...]:
    """Stop before unknown fields, mapping keys, or implementation union labels."""
    path: list[str | int] = []
    for part in location[:MAX_PATH_PARTS]:
        annotation = _unwrap(annotation)
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            if not isinstance(part, str) or len(part) > 64:
                break
            field = next(
                (
                    field
                    for name, field in annotation.model_fields.items()
                    if part
                    == (
                        field.validation_alias
                        if isinstance(field.validation_alias, str)
                        else field.alias or name
                    )
                ),
                None,
            )
            if field is None:
                break
            path.append(part)
            annotation = field.annotation
        elif isinstance(annotation, type) and is_dataclass(annotation):
            if not isinstance(part, str) or len(part) > 64:
                break
            try:
                hints = get_type_hints(annotation, include_extras=True)
            except Exception:
                hints = {}
            dc_field = next((f for f in dataclass_fields(annotation) if f.name == part), None)
            if dc_field is None:
                break
            path.append(part)
            annotation = hints.get(part, dc_field.type)
        elif is_typeddict(annotation):
            if not isinstance(part, str) or len(part) > 64:
                break
            try:
                hints = get_type_hints(annotation, include_extras=True)
            except Exception:
                hints = getattr(annotation, "__annotations__", {})
            if part not in hints:
                break
            path.append(part)
            annotation = hints[part]
        elif type(part) is int and 0 <= part <= 2147483647:
            origin, arguments = get_origin(annotation), get_args(annotation)
            if origin is list and arguments:
                item_type = arguments[0]
            elif origin is tuple and len(arguments) == 2 and arguments[1] is Ellipsis:
                item_type = arguments[0]
            else:
                break
            path.append(part)
            annotation = item_type
        else:
            break
    return tuple(path)


def _request_path(request: Request, location: tuple[object, ...]) -> tuple[str | int, ...]:
    if not location or location[0] not in ("body", "query", "path", "header", "cookie"):
        return ()
    source = location[0]
    route = request.scope.get("route")
    if not isinstance(route, APIRoute):
        return (source,)
    if source == "body":
        annotation = route.body_field.field_info.annotation if route.body_field else None
        return (source, *declared_path(annotation, location[1:]))[:MAX_PATH_PARTS]
    dependencies = [route.dependant]
    visited: set[int] = set()
    while dependencies:
        dependency = dependencies.pop()
        if id(dependency) in visited:
            continue
        visited.add(id(dependency))
        dependencies.extend(dependency.dependencies)
        for field in getattr(dependency, source + "_params", ()):
            annotation = _unwrap(field.field_info.annotation)
            if isinstance(annotation, type) and issubclass(annotation, BaseModel):
                path = declared_path(annotation, location[1:])
                if path:
                    return (source, *path)[:MAX_PATH_PARTS]
            elif len(location) > 1 and location[1] == field.alias and len(field.alias) <= 64:
                return (source, field.alias, *declared_path(annotation, location[2:]))[
                    :MAX_PATH_PARTS
                ]
    return (source,)


def validation_violations(
    errors: list[dict[str, Any]],
    *,
    request: Request | None = None,
    model: type[BaseModel] | None = None,
) -> tuple[ApiViolation, ...]:
    """Project bounded diagnostics from either an HTTP or owner-validated input schema."""
    result = []
    for error in errors[:MAX_VIOLATIONS]:
        raw_type = error.get("type")
        code = raw_type if isinstance(raw_type, str) and raw_type in _MESSAGES else "invalid_value"
        raw_location = error.get("loc")
        location = tuple(raw_location) if isinstance(raw_location, (list, tuple)) else ()
        if code == "json_invalid":
            path = ("body",)
        elif model is not None:
            path = ("body", *declared_path(model, location))[:MAX_PATH_PARTS]
        elif request is not None:
            path = _request_path(request, location)
        else:
            path = ()
        result.append(
            ApiViolation(
                path=path,
                code=code,
                message=_MESSAGES.get(
                    code, "Correct this value using the field's documented requirements."
                ),
            )
        )
    return tuple(result)
