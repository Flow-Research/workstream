from __future__ import annotations

import base64
import hashlib
from typing import Any
from unittest.mock import ANY

import httpx2 as httpx
import pytest
from jsonschema import Draft202012Validator, FormatChecker
from starlette.testclient import TestClient

from workstream_mcp.config import Settings
from workstream_mcp.http_gateway import TASK_OPERATIONS, GatewayResult, WorkstreamGateway
from workstream_mcp.schemas import (
    TASK_OPERATION_CONTRACT_NAMES,
    task_operation_input_schema,
)
from workstream_mcp.tools import task_operations

PROJECT_ID = "019a2a00-0000-7000-8000-000000002001"
TASK_ID = "019a2a00-0000-7000-8000-000000002002"
BATCH_ID = "019a2a00-0000-7000-8000-000000002003"
SOURCE_ID = "019a2a00-0000-7000-8000-000000002004"
EFFECT_ID = "019a2a00-0000-7000-8000-000000002005"
ATTEMPT_ID = "019a2a00-0000-7000-8000-000000002006"
KEY = "019a2a00-0000-7000-8000-000000002007"
DIGEST = "sha256:" + "a" * 64
Adapter = tuple[TestClient, list[httpx.Request], dict[str, Any]]


def _arguments(name: str) -> dict[str, Any]:
    values: dict[str, dict[str, Any]] = {
        "projects_list": {"limit": 25, "cursor": "opaque"},
        "service_actor_create": {
            "body": {"service_identity": {"issuer": "flow", "subject": "worker"}},
            "idempotency_key": KEY,
        },
        "task_import_batch_create": {
            "project_id": PROJECT_ID,
            "body": {"tasks": [{"title": "Draft", "description": "Details"}]},
            "idempotency_key": KEY,
        },
        "management_tasks_list": {"project_id": PROJECT_ID, "limit": 25},
        "management_task_create": {
            "project_id": PROJECT_ID,
            "body": {},
            "idempotency_key": KEY,
        },
        "operational_tasks_list": {"project_id": PROJECT_ID, "limit": 25},
        "task_import_batch_publish": {
            "project_id": PROJECT_ID,
            "batch_id": BATCH_ID,
            "body": {},
            "idempotency_key": KEY,
        },
        "task_import_batch_get": {"project_id": PROJECT_ID, "batch_id": BATCH_ID},
        "management_task_get": {"project_id": PROJECT_ID, "task_id": TASK_ID},
        "management_task_edit_draft": {
            "project_id": PROJECT_ID,
            "task_id": TASK_ID,
            "if_match": '"v1"',
            "body": {"title": "Updated"},
            "idempotency_key": KEY,
        },
        "management_task_publish": {
            "project_id": PROJECT_ID,
            "task_id": TASK_ID,
            "body": None,
            "idempotency_key": KEY,
        },
        "management_task_locked_context_get": {
            "project_id": PROJECT_ID,
            "task_id": TASK_ID,
        },
        "operational_task_locked_context_get": {
            "project_id": PROJECT_ID,
            "task_id": TASK_ID,
        },
        "audit_task_locked_context_get": {"project_id": PROJECT_ID, "task_id": TASK_ID},
        "task_revision_context_repair": {
            "project_id": PROJECT_ID,
            "task_id": TASK_ID,
            "body": {},
            "idempotency_key": KEY,
        },
        "audit_task_evidence_get": {
            "project_id": PROJECT_ID,
            "task_id": TASK_ID,
            "limit": 25,
        },
        "project_model_profile_provision": {
            "project_id": PROJECT_ID,
            "body": {"project_id": PROJECT_ID},
            "idempotency_key": KEY,
        },
        "project_model_budget_configure": {
            "project_id": PROJECT_ID,
            "body": {"project_id": PROJECT_ID},
            "idempotency_key": KEY,
        },
        "project_model_usage_effect_get": {
            "project_id": PROJECT_ID,
            "effect_id": EFFECT_ID,
        },
        "project_model_recovery_child_create": {
            "project_id": PROJECT_ID,
            "parent_attempt_id": ATTEMPT_ID,
            "body": {},
        },
        "task_import_source_content_get": {
            "project_id": PROJECT_ID,
            "source_id": SOURCE_ID,
        },
        "task_import_source_get": {"project_id": PROJECT_ID, "source_id": SOURCE_ID},
    }
    return values[name]


def _bound_response(name: str, upload: bytes | None = None) -> dict[str, Any]:
    if name in {"projects_list"}:
        return {"items": [], "next_cursor": None}
    if name == "service_actor_create":
        return {"service_identity": {"issuer": "flow", "subject": "worker"}}
    if name == "task_import_batch_create":
        return {"project_id": PROJECT_ID, "batch_id": BATCH_ID, "row_count": 1}
    if name in {"management_tasks_list", "operational_tasks_list"}:
        return {"project_id": PROJECT_ID, "items": [], "next_cursor": None}
    if name == "management_task_create":
        return {"project_id": PROJECT_ID, "task_size": "small"}
    if name == "task_import_batch_publish":
        return {"project_id": PROJECT_ID, "batch_id": BATCH_ID}
    if name == "task_import_batch_get":
        return {"creation": {"project_id": PROJECT_ID, "batch_id": BATCH_ID}}
    if name in {"management_task_edit_draft", "management_task_publish"}:
        return {"project_id": PROJECT_ID, "id": TASK_ID}
    if name in {
        "management_task_get",
        "management_task_locked_context_get",
        "operational_task_locked_context_get",
        "audit_task_locked_context_get",
        "audit_task_evidence_get",
    }:
        return {"project_id": PROJECT_ID, "task_id": TASK_ID}
    if name == "task_revision_context_repair":
        return {}
    if name in {"project_model_profile_provision", "project_model_budget_configure"}:
        return {"spec": {"project_id": PROJECT_ID}}
    if name == "project_model_usage_effect_get":
        return {"project_id": PROJECT_ID, "effect_id": EFFECT_ID}
    if name == "project_model_recovery_child_create":
        return {"slot_key": None, "request_sha256": None}
    if name == "task_import_source_get":
        return {"project_id": PROJECT_ID, "source_id": SOURCE_ID}
    raise AssertionError(name)


def _catalogue(client: TestClient) -> dict[str, dict[str, Any]]:
    response = client.post(
        "/mcp",
        headers={
            "accept": "application/json, text/event-stream",
            "authorization": "Bearer fixture-token",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    assert response.status_code == 200
    return {tool["name"]: tool for tool in response.json()["result"]["tools"]}


def test_task_operation_catalogue_is_exact_closed_and_does_not_dispatch(
    adapter: Adapter,
) -> None:
    client, received, _ = adapter
    catalogue = _catalogue(client)
    assert len(task_operations.TOOL_NAMES) == 22
    for name, tool_name in zip(
        TASK_OPERATION_CONTRACT_NAMES, task_operations.TOOL_NAMES, strict=True
    ):
        tool = catalogue[tool_name]
        assert tool["inputSchema"] == task_operation_input_schema(name)
        Draft202012Validator.check_schema(tool["inputSchema"])
        Draft202012Validator.check_schema(tool["outputSchema"])
        assert tool["inputSchema"]["additionalProperties"] is False
    assert received == []


@pytest.mark.parametrize(
    "name",
    [name for name in TASK_OPERATION_CONTRACT_NAMES if name != "task_import_source_content_get"],
)
@pytest.mark.asyncio
async def test_every_json_operation_forwards_only_its_fixed_request(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    captured: dict[str, Any] = {}

    async def request(_: WorkstreamGateway, *args: Any, **kwargs: Any) -> GatewayResult:
        captured.update(args=args, kwargs=kwargs)
        return GatewayResult(data=_bound_response(name))

    monkeypatch.setattr(WorkstreamGateway, "_request", request)
    arguments = _arguments(name)
    async with httpx.AsyncClient(base_url="http://workstream.test") as client:
        result = await WorkstreamGateway(
            Settings(api_url="http://127.0.0.1:8000"), client
        ).task_operation(
            name,
            "Bearer caller-token",
            arguments,
            "request-correlation",
        )

    method, path_template, status = TASK_OPERATIONS[name]
    expected_path = path_template
    for key, value in arguments.items():
        expected_path = expected_path.replace("{" + key + "}", str(value))
    assert result.failure is None
    assert captured["args"][:5] == (
        method,
        expected_path,
        "Bearer caller-token",
        ANY,
        "request-correlation",
    )
    assert captured["kwargs"]["expected_status"] == status
    assert captured["kwargs"]["json_body"] == arguments.get("body")
    assert captured["kwargs"]["idempotency_key"] == arguments.get("idempotency_key")
    assert captured["kwargs"]["if_match"] == arguments.get("if_match")
    params = captured["kwargs"]["params"] or {}
    assert "if_match" not in params


@pytest.mark.asyncio
async def test_management_task_get_and_edit_draft_surface_etag_and_forward_if_match() -> None:
    seen: list[httpx.Request] = []
    detail = {
        "task_id": TASK_ID,
        "project_id": PROJECT_ID,
        "task_size": "small",
        "title": "Draft",
        "description": "Details",
        "task_type": None,
        "difficulty": None,
        "skill_tags": [],
        "estimated_time_minutes": None,
        "status": "draft",
        "acceptance_criteria": None,
        "rejection_criteria": None,
        "deadline_at": None,
        "created_at": "2026-10-25T10:00:00Z",
        "updated_at": "2026-10-25T10:00:00Z",
        "can_edit": True,
        "source_type": "manual",
        "source_ref": None,
        "source_payload_hash": None,
        "import_batch_id": None,
        "external_task_id": None,
        "created_by": TASK_ID,
        "assigned_to": None,
        "last_assignment_outcome": None,
        "revision_context": None,
        "pending_submission_operation": None,
    }
    edited = {
        "id": TASK_ID,
        "project_id": PROJECT_ID,
        "task_size": "small",
        "locked_contribution_policy_version_id": TASK_ID,
        "locked_guide_version": "1",
        "locked_review_policy_id": TASK_ID,
        "locked_review_policy_generation": 1,
        "locked_review_policy_hash": "a" * 64,
        "locked_revision_policy_id": TASK_ID,
        "locked_revision_policy_generation": 1,
        "locked_revision_policy_hash": "b" * 64,
        "locked_guide_source_snapshot_id": TASK_ID,
        "locked_guide_source_snapshot_hash": "c" * 64,
        "locked_effective_project_submission_artifact_policy_id": TASK_ID,
        "locked_effective_project_submission_artifact_policy_hash": "d" * 64,
        "locked_pre_submit_checker_policy_id": TASK_ID,
        "locked_pre_submit_checker_bundle_hash": "e" * 64,
        "source_type": "manual",
        "source_ref": None,
        "source_payload_hash": None,
        "import_batch_id": None,
        "external_task_id": None,
        "title": "Updated",
        "description": "Details",
        "task_type": None,
        "difficulty": None,
        "skill_tags": [],
        "estimated_time_minutes": None,
        "status": "draft",
        "acceptance_criteria": None,
        "rejection_criteria": None,
        "deadline_at": None,
        "created_by": TASK_ID,
        "assigned_to": None,
        "created_at": "2026-10-25T10:00:00Z",
        "updated_at": "2026-10-25T10:01:00Z",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(
                200,
                json=detail,
                headers={"content-type": "application/json", "etag": '"etag-v1"'},
            )
        return httpx.Response(
            200,
            json=edited,
            headers={"content-type": "application/json", "etag": '"etag-v2"'},
        )

    async with httpx.AsyncClient(
        base_url="http://workstream.test", transport=httpx.MockTransport(handler)
    ) as client:
        gateway = WorkstreamGateway(Settings(api_url="http://127.0.0.1:8000"), client)
        read_result = await task_operations.invoke(
            gateway,
            "workstream_management_task_get",
            "Bearer token",
            None,
            {"project_id": PROJECT_ID, "task_id": TASK_ID},
        )
        assert read_result.is_error is False
        assert any(
            getattr(block, "text", "") == 'ETag: "etag-v1"' for block in read_result.content
        )
        edit_result = await task_operations.invoke(
            gateway,
            "workstream_management_task_edit_draft",
            "Bearer token",
            None,
            {
                "project_id": PROJECT_ID,
                "task_id": TASK_ID,
                "if_match": '"etag-v1"',
                "idempotency_key": KEY,
                "body": {"title": "Updated"},
            },
        )
        assert edit_result.is_error is False
        assert any(
            getattr(block, "text", "") == 'ETag: "etag-v2"' for block in edit_result.content
        )
    assert seen[1].method == "PATCH"
    assert seen[1].headers["if-match"] == '"etag-v1"'
    assert "if_match" not in seen[1].url.params


def test_source_content_read_returns_only_bounded_integrity_projection(adapter: Adapter) -> None:
    client, _, upstream = adapter
    content = b'{"tasks":[]}'
    upstream.update(content=content, headers={"content-type": "application/json"})
    response = client.post(
        "/mcp",
        headers={"authorization": "Bearer fixture-token", "accept": "application/json"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "workstream_task_import_source_content_get",
                "arguments": {"project_id": PROJECT_ID, "source_id": SOURCE_ID},
            },
        },
    )
    data = response.json()["result"]["structuredContent"]
    assert data == {
        "media_type": "application/json",
        "content_base64": base64.b64encode(content).decode(),
        "byte_count": len(content),
        "sha256": "sha256:" + hashlib.sha256(content).hexdigest(),
    }
    assert "fixture-token" not in response.text


def test_model_path_and_body_project_mismatch_never_dispatches(adapter: Adapter) -> None:
    client, received, _ = adapter
    schema = task_operation_input_schema("project_model_profile_provision")
    body = {
        property_name: _minimal_value(property_schema)
        for property_name, property_schema in schema["properties"]["body"]["properties"].items()
        if property_name in schema["properties"]["body"].get("required", [])
    }
    body["project_id"] = TASK_ID
    response = client.post(
        "/mcp",
        headers={"authorization": "Bearer fixture-token", "accept": "application/json"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "workstream_project_model_profile_provision",
                "arguments": {
                    "project_id": PROJECT_ID,
                    "body": body,
                    "idempotency_key": KEY,
                },
            },
        },
    )
    assert response.json()["result"]["structuredContent"]["error"] == "invalid_tool_input"
    assert received == []


@pytest.mark.asyncio
async def test_substituted_mutation_response_fails_uncertain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def request(_: WorkstreamGateway, *args: Any, **kwargs: Any) -> GatewayResult:
        return GatewayResult(data={"project_id": PROJECT_ID, "batch_id": TASK_ID})

    monkeypatch.setattr(WorkstreamGateway, "_request", request)
    async with httpx.AsyncClient(base_url="http://workstream.test") as client:
        result = await WorkstreamGateway(
            Settings(api_url="http://127.0.0.1:8000"), client
        ).task_operation(
            "task_import_batch_publish",
            "Bearer opaque",
            _arguments("task_import_batch_publish"),
        )
    assert result.failure is not None
    assert result.failure.error == "workstream_execution_uncertain"


@pytest.mark.asyncio
async def test_substituted_read_response_fails_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def request(_: WorkstreamGateway, *args: Any, **kwargs: Any) -> GatewayResult:
        return GatewayResult(data={"project_id": TASK_ID, "task_id": TASK_ID})

    monkeypatch.setattr(WorkstreamGateway, "_request", request)
    async with httpx.AsyncClient(base_url="http://workstream.test") as client:
        result = await WorkstreamGateway(
            Settings(api_url="http://127.0.0.1:8000"), client
        ).task_operation(
            "management_task_get",
            "Bearer opaque",
            _arguments("management_task_get"),
        )
    assert result.failure is not None
    assert result.failure.error == "invalid_api_response"


@pytest.mark.asyncio
async def test_revision_repair_binds_predecessor_without_confusing_new_digest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent_id = "019a2a00-0000-7000-8000-000000002099"
    arguments = {
        **_arguments("task_revision_context_repair"),
        "body": {
            "reason": "restore context",
            "parent_preparation_id": parent_id,
            "parent_preparation_sha256": DIGEST,
        },
    }

    async def request(_: WorkstreamGateway, *args: Any, **kwargs: Any) -> GatewayResult:
        return GatewayResult(
            data={
                "predecessor_preparation_id": parent_id,
                "preparation_sha256": "sha256:" + "b" * 64,
            }
        )

    monkeypatch.setattr(WorkstreamGateway, "_request", request)
    async with httpx.AsyncClient(base_url="http://workstream.test") as client:
        result = await WorkstreamGateway(
            Settings(api_url="http://127.0.0.1:8000"), client
        ).task_operation(
            "task_revision_context_repair",
            "Bearer opaque",
            arguments,
        )
    assert result.failure is None


@pytest.mark.asyncio
async def test_recovery_child_accepts_server_filled_slot_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    input_schema = task_operation_input_schema("project_model_recovery_child_create")
    body_schema = input_schema["properties"]["body"]
    body = _minimal_value(body_schema)
    body["slot"].pop("slot_index", None)

    async def request(_: WorkstreamGateway, *args: Any, **kwargs: Any) -> GatewayResult:
        assert kwargs["json_body"]["slot"] == body["slot"]
        assert "slot_index" not in kwargs["json_body"]["slot"]
        slot_key = {**body["slot"], "slot_index": 0}
        return GatewayResult(
            data={"slot_key": slot_key, "request_sha256": body["request_sha256"]}
        )

    monkeypatch.setattr(WorkstreamGateway, "_request", request)
    arguments = {
        **_arguments("project_model_recovery_child_create"),
        "body": body,
    }
    async with httpx.AsyncClient(base_url="http://workstream.test") as client:
        result = await WorkstreamGateway(
            Settings(api_url="http://127.0.0.1:8000"), client
        ).task_operation(
            "project_model_recovery_child_create",
            "Bearer opaque",
            arguments,
        )
    assert result.failure is None


def _minimal_value(schema: dict[str, Any]) -> Any:
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return schema["enum"][0]
    if schema.get("format") == "uuid":
        return TASK_ID
    if schema.get("type") == "string":
        return "x"
    if schema.get("type") == "integer":
        return max(1, int(schema.get("minimum", 1)))
    if schema.get("type") == "array":
        return []
    if schema.get("type") == "object":
        properties = schema.get("properties", {})
        return {
            key: _minimal_value(properties[key])
            for key in schema.get("required", [])
        }
    raise AssertionError(schema)


def test_source_and_cursor_bounds_are_explicit() -> None:
    edit = task_operation_input_schema("management_task_edit_draft")
    assert "if_match" in edit["properties"]
    assert "if_match" in edit["required"]
    publish = task_operation_input_schema("management_task_publish")
    assert "body" in publish["properties"]
    assert "body" not in publish["required"]
    Draft202012Validator(publish, format_checker=FormatChecker()).validate(
        {"project_id": PROJECT_ID, "task_id": TASK_ID, "idempotency_key": KEY}
    )
    Draft202012Validator(publish, format_checker=FormatChecker()).validate(
        {"project_id": PROJECT_ID, "task_id": TASK_ID, "idempotency_key": KEY, "body": None}
    )
    audit = task_operation_input_schema("audit_task_evidence_get")
    assert audit["properties"]["cursor"]["anyOf"][0]["maxLength"] == 512
    Draft202012Validator(
        audit, format_checker=FormatChecker()
    ).validate({"project_id": PROJECT_ID, "task_id": TASK_ID, "cursor": "x" * 512})


def test_task_creation_size_is_closed_and_omission_only_defaults() -> None:
    validator = Draft202012Validator(
        task_operation_input_schema("management_task_create"),
        format_checker=FormatChecker(),
    )
    arguments = _arguments("management_task_create")
    for fields in ({}, {"task_size": "small"}, {"task_size": "medium"}, {"task_size": "large"}):
        validator.validate(arguments | {"body": {"title": "T", "description": "D", **fields}})
    for fields in (
        {"task_size": None}, {"task_size": "Small"}, {"task_size": True},
        {"quantity": "10"}, {"unit_code": "USD"},
    ):
        assert list(validator.iter_errors(
            arguments | {"body": {"title": "T", "description": "D", **fields}}
        ))
