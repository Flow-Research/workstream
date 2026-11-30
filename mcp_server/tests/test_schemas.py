from __future__ import annotations

import json

import pytest

from workstream_mcp import schemas


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        ({"output_schema": {"type": "object"}}, {"type": "object"}),
        ({"outputSchema": {"type": "string"}}, {"type": "string"}),
        ({"schema": {"type": "array"}}, {"type": "array"}),
        ({"type": "object"}, {"type": "object"}),
        (
            {
                "operation": {
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Profile"}
                                }
                            }
                        }
                    }
                },
                "components": {"schemas": {"Profile": {"type": "object"}}},
            },
            {"type": "object"},
        ),
    ],
)
def test_selected_schema_supports_reviewed_contract_shapes(
    document: dict[str, object], expected: dict[str, object]
) -> None:
    assert schemas._selected_schema(document) == expected  # noqa: SLF001


def test_selected_schema_rejects_unusable_document() -> None:
    with pytest.raises(schemas.ContractError):
        schemas._selected_schema({})  # noqa: SLF001


def test_profile_schema_and_validator_are_cached_and_valid() -> None:
    schemas._contract_output_schema.cache_clear()  # noqa: SLF001
    schemas._contract_output_validator.cache_clear()  # noqa: SLF001
    schema = schemas.profile_output_schema()
    assert schema["title"] == "ActorProfileSelfResponse"
    assert schemas.profile_output_schema() is schema
    assert schemas.profile_output_validator() is schemas.profile_output_validator()
    assert schemas.profile_update_output_schema()["title"] == "ActorProfileSelfResponse"
    assert (
        schemas.authorization_context_output_schema()["title"]
        == "ActorAuthorizationContextResponse"
    )


def test_invalid_packaged_document_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    schemas._contract_output_schema.cache_clear()  # noqa: SLF001

    class BrokenResource:
        def read_text(self, *, encoding: str) -> str:
            assert encoding == "utf-8"
            return json.dumps({"schema": {"not": "a valid schema node"}})

    class BrokenFiles:
        def joinpath(self, _: str) -> BrokenResource:
            return BrokenResource()

    monkeypatch.setattr(schemas, "files", lambda _: BrokenFiles())
    with pytest.raises(schemas.ContractError):
        schemas.profile_output_schema()
    schemas._contract_output_schema.cache_clear()  # noqa: SLF001


def test_cursor_schemas_require_non_empty_string() -> None:
    assert schemas.ACCESS_READ_INPUT_SCHEMAS["admin_grants_list"]["properties"]["cursor"][
        "minLength"
    ] == 1
    assert schemas.PROJECT_GRANT_INPUT_SCHEMAS["project_grants_list"]["properties"]["cursor"][
        "minLength"
    ] == 1


def test_validation_failure_reports_declared_paths_without_reflecting_values() -> None:
    from jsonschema import Draft202012Validator, ValidationError

    from workstream_mcp.errors import validation_failure

    schema = schemas.ACCESS_READ_INPUT_SCHEMAS["admin_grants_list"]
    validator = Draft202012Validator(schema)
    try:
        validator.validate({"scope_type": "secret-value", "secret_key": "secret-extra"})
    except ValidationError as exc:
        result = validation_failure(exc)
    else:  # pragma: no cover
        raise AssertionError("expected ValidationError")

    payload = result.structured_content
    assert payload is not None
    assert payload["error"] == "invalid_tool_input"
    assert payload["status"] == 400
    assert payload["violations"]
    serialized = json.dumps(payload)
    assert "secret-value" not in serialized
    assert "secret_key" not in serialized
    assert "secret-extra" not in serialized
