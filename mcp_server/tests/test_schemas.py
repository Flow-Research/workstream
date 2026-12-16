from __future__ import annotations

import json

import pytest
from jsonschema import Draft202012Validator, FormatChecker, ValidationError

from workstream_mcp import schemas
from workstream_mcp.errors import validation_failure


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


def test_all_advertised_mcp_tool_schemas_avoid_client_breaking_combinators() -> None:
    """Every advertised MCP inputSchema must avoid oneOf/allOf/if/then/not/multi-anyOf."""
    from workstream_mcp import server as srv
    from workstream_mcp.tools import (
        access_reads,
        actor_lifecycle,
        admin_grants,
        checker_artifacts,
        contribution_policies,
        finance,
        guide_lifecycle,
        guides,
        policies,
        project_grants,
        projects,
        reviews,
        task_execution,
        task_operations,
        workspace_reads,
    )

    all_tools = [srv.get_definition(), srv.update_definition(), srv.context_definition()]
    for mod in (
        access_reads,
        actor_lifecycle,
        admin_grants,
        checker_artifacts,
        contribution_policies,
        finance,
        guide_lifecycle,
        guides,
        policies,
        project_grants,
        projects,
        reviews,
        task_execution,
        task_operations,
        workspace_reads,
    ):
        all_tools.extend(mod.definitions())

    forbidden_keywords = {
        "oneOf",
        "allOf",
        "if",
        "then",
        "else",
        "not",
        "contains",
        "minContains",
        "maxContains",
        "$ref",
        "$defs",
    }
    violations: list[str] = []

    def walk(node: object, tool_name: str, path: str) -> None:
        if isinstance(node, dict):
            for kw in forbidden_keywords:
                if kw in node:
                    violations.append(f"{tool_name}@{path}:{kw}")
            if "anyOf" in node and isinstance(node["anyOf"], list):
                non_null = [item for item in node["anyOf"] if item != {"type": "null"}]
                if len(non_null) > 1:
                    violations.append(f"{tool_name}@{path}:multi-anyOf({len(non_null)})")
            for key, value in node.items():
                walk(value, tool_name, f"{path}.{key}")
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                walk(item, tool_name, f"{path}[{idx}]")

    for tool in all_tools:
        Draft202012Validator.check_schema(tool.input_schema)
        walk(tool.input_schema, tool.name, "$")

    assert violations == []


def test_grant_issue_and_contribution_policy_advertised_schemas_expose_flat_properties() -> None:
    """Grant-issue and contribution-policy schemas stay flat while runtime stays strict."""
    from workstream_mcp.schemas import (
        ADMIN_GRANT_INPUT_SCHEMAS,
        CONTRIBUTION_POLICY_INPUT_SCHEMAS,
        PROJECT_GRANT_INPUT_SCHEMAS,
        advertised_input_schema,
    )

    proj_adv = advertised_input_schema(PROJECT_GRANT_INPUT_SCHEMAS["project_grants_issue"])
    assert set(proj_adv["properties"]["body"]["properties"]) == {
        "target_actor_profile_id",
        "target_actor_email",
        "role",
        "qualification",
        "reason",
    }
    assert "oneOf" not in proj_adv["properties"]["body"]

    # Runtime validator still enforces XOR between target_actor_profile_id and target_actor_email.
    runtime_validator = Draft202012Validator(
        PROJECT_GRANT_INPUT_SCHEMAS["project_grants_issue"],
        format_checker=FormatChecker(),
    )
    assert not runtime_validator.is_valid(
        {
            "project_id": "019a2a00-0000-7000-8000-000000000001",
            "idempotency_key": "019a2a00-0000-7000-8000-000000000002",
            "body": {"role": "submitter", "reason": "missing target"},
        }
    )

    admin_adv = advertised_input_schema(ADMIN_GRANT_INPUT_SCHEMAS["admin_grants_issue"])
    assert "target_actor_profile_id" in admin_adv["properties"]["body"]["properties"]
    assert "target_actor_email" in admin_adv["properties"]["body"]["properties"]
    assert "allOf" not in admin_adv["properties"]["body"]

    cp_adv = advertised_input_schema(
        CONTRIBUTION_POLICY_INPUT_SCHEMAS["contribution_policy_update"]
    )
    rule_item = cp_adv["properties"]["body"]["properties"]["rules"]["items"]
    assert set(rule_item["properties"]) == {
        "contribution_type",
        "compensation_mode",
        "quantities",
        "quantity",
    }
    assert rule_item["required"] == ["compensation_mode", "contribution_type"]

    for op in ("contribution_policy_publish", "contribution_policy_retire"):
        assert "body" not in CONTRIBUTION_POLICY_INPUT_SCHEMAS[op]["required"]
        op_validator = Draft202012Validator(
            CONTRIBUTION_POLICY_INPUT_SCHEMAS[op],
            format_checker=FormatChecker(),
        )
        op_validator.validate(
            {
                "project_id": "019a2a00-0000-7000-8000-000000000001",
                "policy_id": "019a2a00-0000-7000-8000-000000000002",
                "version_id": "019a2a00-0000-7000-8000-000000000003",
                "idempotency_key": "019a2a00-0000-7000-8000-000000000004",
            }
        )


def test_enriched_validation_failure_surfaces_safe_static_metadata_without_echoing_input() -> None:
    """Validation messages name allowed enum/fields without echoing caller input values."""
    from workstream_mcp.errors import field_validation_failure
    from workstream_mcp.schemas import PROJECT_GRANT_INPUT_SCHEMAS

    validator = Draft202012Validator(
        PROJECT_GRANT_INPUT_SCHEMAS["project_grants_issue"],
        format_checker=FormatChecker(),
    )
    try:
        validator.validate(
            {
                "project_id": "019a2a00-0000-7000-8000-000000000001",
                "idempotency_key": "019a2a00-0000-7000-8000-000000000002",
                "body": {
                    "target_actor_profile_id": "019a2a00-0000-7000-8000-000000000003",
                    "role": "super-secret-invalid-role",
                    "reason": "test",
                },
            }
        )
    except ValidationError as exc:
        result = validation_failure(exc)
    else:  # pragma: no cover
        raise AssertionError("expected ValidationError")

    payload = result.structured_content
    assert payload is not None
    msg = payload["violations"][0]["message"]
    assert "submitter" in msg and "reviewer" in msg
    assert "super-secret-invalid-role" not in json.dumps(payload)

    custom = field_validation_failure(["body", "reason"], "invalid_reason", "Bad reason.")
    assert custom.structured_content is not None
    assert custom.structured_content["violations"] == [
        {"path": ["body", "reason"], "code": "invalid_reason", "message": "Bad reason."}
    ]
