from __future__ import annotations

import json
from typing import Any
from unittest.mock import ANY

import httpx2 as httpx
import pytest
from jsonschema import Draft202012Validator, FormatChecker
from starlette.testclient import TestClient

from workstream_mcp.config import Settings
from workstream_mcp.http_gateway import TASK_EXECUTION_OPERATIONS, GatewayResult, WorkstreamGateway
from workstream_mcp.schemas import (
    TASK_EXECUTION_CONTRACT_NAMES,
    TASK_EXECUTION_INPUT_SCHEMAS,
    advertised_input_schema,
)
from workstream_mcp.tools import task_execution

TASK_ID = "019a2a00-0000-7000-8000-000000000701"
PROJECT_ID = "019a2a00-0000-7000-8000-000000000702"
ASSIGNMENT_ID = "019a2a00-0000-7000-8000-000000000703"
PREPARATION_ID = "019a2a00-0000-7000-8000-000000000704"
DOCUMENT_ID = "019a2a00-0000-7000-8000-000000000705"
SUBMISSION_ID = "019a2a00-0000-7000-8000-000000000706"
KEY = "019a2a00-0000-7000-8000-000000000708"
OPERATION_ID = "019a2a00-0000-7000-8000-000000000709"
AUTH_ID = "019a2a00-0000-7000-8000-000000000710"
SHA256 = "sha256:" + "a" * 64
UPLOAD_TOKEN = f"wsu1.{AUTH_ID}." + "A" * 43
Adapter = tuple[TestClient, list[httpx.Request], dict[str, Any]]


def _arguments(name: str) -> dict[str, Any]:
    values: dict[str, dict[str, Any]] = {
        "submission_operation_get": {"task_id": TASK_ID, "operation_id": OPERATION_ID},
        "submission_upload_authorize": {
            "task_id": TASK_ID,
            "assignment_id": ASSIGNMENT_ID,
            "idempotency_key": KEY,
            "byte_count": 1024,
            "sha256": SHA256,
            "feedback": "ready  for review",
        },
        "preparations_list": {"task_id": TASK_ID, "limit": 25, "cursor": "opaque"},
        "preparation_get": {"task_id": TASK_ID, "preparation_id": PREPARATION_ID},
        "task_get": {"task_id": TASK_ID},
        "task_submission_requirements_get": {"task_id": TASK_ID},
        "task_screen": {"task_id": TASK_ID, "idempotency_key": KEY},
        "task_release": {"task_id": TASK_ID, "idempotency_key": KEY},
        "task_claim": {"task_id": TASK_ID, "idempotency_key": KEY},
        "task_skip": {"task_id": TASK_ID, "idempotency_key": KEY},
        "task_work_context_get": {"task_id": TASK_ID},
        "task_assignment_get": {"assignment_id": ASSIGNMENT_ID},
        "project_contributor_guide_get": {"project_id": PROJECT_ID},
        "project_contributor_guide_document_get": {
            "project_id": PROJECT_ID, "guide_id": PREPARATION_ID, "document_id": DOCUMENT_ID,
        },
        "task_guide_document_content_get": {
            "task_id": TASK_ID,
            "document_id": DOCUMENT_ID,
        },
        "task_submissions_list": {"task_id": TASK_ID, "limit": 25},
        "submission_get": {"submission_id": SUBMISSION_ID},
        "management_task_submissions_list": {
            "project_id": PROJECT_ID,
            "task_id": TASK_ID,
            "limit": 25,
        },
        "management_submission_get": {
            "project_id": PROJECT_ID,
            "submission_id": SUBMISSION_ID,
        },
        "management_task_work_context_get": {
            "project_id": PROJECT_ID,
            "task_id": TASK_ID,
        },
        "management_task_submission_requirements_get": {
            "project_id": PROJECT_ID,
            "task_id": TASK_ID,
        },
    }
    return values[name]


def _upload_authorization_response(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "authorization_id": AUTH_ID,
        "generation": 1,
        "task_id": TASK_ID,
        "assignment_id": ASSIGNMENT_ID,
        "idempotency_key": KEY,
        "byte_count": 1024,
        "sha256": SHA256,
        "feedback": "ready  for review",
        "expires_at": "2026-11-16T12:10:00Z",
        "token_type": "SubmissionUpload",
        "upload_token": UPLOAD_TOKEN,
        "upload_path": f"/api/v1/tasks/{TASK_ID}/submissions",
    }
    return base | overrides


def _bound_response(name: str) -> dict[str, Any]:
    if name in {"preparations_list", "task_submissions_list", "management_task_submissions_list"}:
        return {"items": [], "next_cursor": None}
    if name == "preparation_get":
        return {"task_id": TASK_ID, "preparation_id": PREPARATION_ID}
    if name == "task_get":
        return {"task_id": TASK_ID, "task_size": "small", "compensation": {"task_size": "small"}}
    if name == "task_submission_requirements_get":
        return {"task_id": TASK_ID}
    if name in {"task_screen", "task_release"}:
        return {"id": TASK_ID}
    if name in {"task_claim", "task_skip"}:
        return {
            "task": {"id": TASK_ID, "status": "in_progress"},
            "assignment": {"task_id": TASK_ID},
        }
    if name == "task_work_context_get":
        return {"task": {
            "task_id": TASK_ID, "task_size": "small", "compensation": {"task_size": "small"},
        }}
    if name == "task_assignment_get":
        return {"assignment": {"task_id": TASK_ID, "assignment_id": ASSIGNMENT_ID}}
    if name == "project_contributor_guide_get":
        return {"project_id": PROJECT_ID}
    if name in {"task_guide_document_content_get", "project_contributor_guide_document_get"}:
        return {
            "media_type": "text/markdown",
            "content_base64": "eA==",
            "byte_count": 1,
            "sha256": "sha256:" + "0" * 64,
        }
    if name == "submission_operation_get":
        return {"task_id": TASK_ID, "operation_id": OPERATION_ID, "idempotency_key": KEY}
    if name == "submission_upload_authorize":
        return _upload_authorization_response()
    if name in {"submission_get", "management_submission_get"}:
        return {"id": SUBMISSION_ID}
    if name == "management_task_work_context_get":
        return {
            "project": {"id": PROJECT_ID},
            "task": {"task_id": TASK_ID, "project_id": PROJECT_ID},
        }
    if name == "management_task_submission_requirements_get":
        return {"project_id": PROJECT_ID, "task_id": TASK_ID}
    raise AssertionError(name)


def _catalogue(client: TestClient) -> list[dict[str, Any]]:
    response = client.post(
        "/mcp",
        headers={
            "accept": "application/json, text/event-stream",
            "authorization": "Bearer fixture-token",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    assert response.status_code == 200
    return response.json()["result"]["tools"]


@pytest.mark.parametrize("name", ["task_get", "task_work_context_get"])
@pytest.mark.asyncio
async def test_contributor_detail_rejects_size_substitution(
    monkeypatch: pytest.MonkeyPatch, name: str,
) -> None:
    """A valid size from a different tier must not describe the locked terms."""
    returned: dict[str, Any] = {}

    async def request(_: WorkstreamGateway, *args: Any, **kwargs: Any) -> GatewayResult:
        return GatewayResult(data=returned)

    monkeypatch.setattr(WorkstreamGateway, "_request", request)
    async with httpx.AsyncClient(base_url="http://workstream.test") as client:
        gateway = WorkstreamGateway(Settings(api_url="http://127.0.0.1:8000"), client)
        for size in ("small", "medium", "large", "missing", None, "Small"):
            returned.clear()
            returned.update(_bound_response(name))
            task = returned["task"] if name == "task_work_context_get" else returned
            if size == "missing":
                task.pop("task_size")
            else:
                task["task_size"] = size
            result = await gateway.task_execution_operation(
                name, "Bearer caller-token", _arguments(name), "request-correlation",
            )
            if size == "small":
                assert result.failure is None
            else:
                assert result.data is None
                assert result.failure is not None
                assert result.failure.error == "invalid_api_response"


def test_task_execution_catalogue_is_exact_closed_and_does_not_dispatch(
    adapter: Adapter,
) -> None:
    client, received, _ = adapter
    catalogue = {tool["name"]: tool for tool in _catalogue(client)}
    selected = [catalogue[name] for name in task_execution.TOOL_NAMES]
    assert [tool["name"] for tool in selected] == list(task_execution.TOOL_NAMES)
    for name, tool in zip(TASK_EXECUTION_CONTRACT_NAMES, selected, strict=True):
        assert tool["inputSchema"] == advertised_input_schema(TASK_EXECUTION_INPUT_SCHEMAS[name])
        Draft202012Validator.check_schema(tool["inputSchema"])
        Draft202012Validator.check_schema(tool["outputSchema"])
        Draft202012Validator(
            tool["inputSchema"], format_checker=FormatChecker()
        ).validate(_arguments(name))
        assert tool["inputSchema"]["additionalProperties"] is False
        assert tool["annotations"]["readOnlyHint"] is (name not in task_execution._MUTATIONS)
    auth_tool = catalogue["workstream_submission_upload_authorize"]
    assert auth_tool["annotations"] == {
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": False,
    }
    assert "workstream_submission_create" not in catalogue
    assert "workstream_preparation_create" not in catalogue
    assert received == []


@pytest.mark.parametrize(
    "name",
    [name for name in TASK_EXECUTION_CONTRACT_NAMES
     if name not in {"task_guide_document_content_get", "project_contributor_guide_document_get"}],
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
            Settings(api_url="http://127.0.0.1:8000", public_api_url="https://api.workstream.test"),
            client,
        ).task_execution_operation(
            name,
            "Bearer caller-token",
            arguments,
            "request-correlation",
        )

    method, path_template, status = TASK_EXECUTION_OPERATIONS[name]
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
    if name == "submission_upload_authorize":
        assert captured["kwargs"]["json_body"] == {
            "assignment_id": ASSIGNMENT_ID,
            "byte_count": 1024,
            "sha256": SHA256,
            "feedback": "ready  for review",
        }
        assert result.data is not None
        assert result.data["upload"]["url"] == (
            f"https://api.workstream.test/api/v1/tasks/{TASK_ID}/submissions"
        )
    else:
        assert captured["kwargs"]["json_body"] == arguments.get("body")
    assert captured["kwargs"]["idempotency_key"] == (
        arguments.get("idempotency_key") if name in task_execution._MUTATIONS else None
    )


@pytest.mark.asyncio
async def test_assignment_feedback_uses_one_selector_and_rejects_substitution(monkeypatch):
    name = "task_assignment_get"
    args = {"assignment_id": ASSIGNMENT_ID, "limit": 2, "cursor": "next"}
    validator = Draft202012Validator(TASK_EXECUTION_INPUT_SCHEMAS[name])
    assert validator.is_valid(args)
    assert not validator.is_valid(args | {"task_id": TASK_ID})
    assert not validator.is_valid({"task_id": TASK_ID})
    assert not validator.is_valid(args | {"cursor": "x" * 513})

    async def request(_gateway, method, path, bearer, _validator, _correlation, **kwargs):
        assert (method, path, bearer) == (
            "GET", f"/api/v1/actors/me/assignments/{ASSIGNMENT_ID}", "Bearer caller",
        )
        assert kwargs["params"] == {"limit": "2", "cursor": "next"}
        return GatewayResult(data={
            "assignment": {"assignment_id": SUBMISSION_ID, "task_id": TASK_ID},
        })

    monkeypatch.setattr(WorkstreamGateway, "_request", request)
    async with httpx.AsyncClient(base_url="http://workstream.test") as client:
        gateway = WorkstreamGateway(Settings(api_url="http://127.0.0.1:8000"), client)
        result = await gateway.task_execution_operation(name, "Bearer caller", args)
    assert result.failure is not None and result.failure.error == "invalid_api_response"


@pytest.mark.asyncio
async def test_claim_dispatches_one_atomic_claim_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths: list[str] = []

    async def request(
        _gateway: WorkstreamGateway,
        _method: str,
        path: str,
        *args: Any,
        **kwargs: Any,
    ) -> GatewayResult:
        del args, kwargs
        paths.append(path)
        return GatewayResult(data=_bound_response("task_claim"))

    monkeypatch.setattr(WorkstreamGateway, "_request", request)
    async with httpx.AsyncClient(base_url="http://workstream.test") as client:
        result = await WorkstreamGateway(
            Settings(api_url="http://127.0.0.1:8000"), client
        ).task_execution_operation(
            "task_claim", "Bearer opaque", _arguments("task_claim")
        )

    assert result.failure is None
    assert paths == [f"/api/v1/tasks/{TASK_ID}/claim"]
    assert result.data is not None
    assert result.data["task"]["status"] == "in_progress"


@pytest.mark.asyncio
async def test_assigned_guide_document_uses_only_the_fixed_binary_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    async def request_binary(
        _: WorkstreamGateway,
        path: str,
        bearer: str,
        correlation_id: str | None,
    ) -> GatewayResult:
        captured.update(path=path, bearer=bearer, correlation_id=correlation_id)
        return GatewayResult(data=_bound_response("task_guide_document_content_get"))

    monkeypatch.setattr(WorkstreamGateway, "_request_binary", request_binary)
    async with httpx.AsyncClient(base_url="http://workstream.test") as client:
        result = await WorkstreamGateway(
            Settings(api_url="http://127.0.0.1:8000"), client
        ).task_execution_operation(
            "task_guide_document_content_get",
            "Bearer caller-token",
            _arguments("task_guide_document_content_get"),
            "request-correlation",
        )

    assert result.failure is None
    assert captured == {
        "path": f"/api/v1/tasks/{TASK_ID}/guide/documents/{DOCUMENT_ID}/content",
        "bearer": "Bearer caller-token",
        "correlation_id": "request-correlation",
    }


def test_submission_upload_authorize_returns_closed_descriptor_without_text_duplication(
    adapter: Adapter,
) -> None:
    client, received, upstream = adapter
    upstream["status"] = 200
    upstream["json"] = _upload_authorization_response()
    response = client.post(
        "/mcp",
        headers={
            "authorization": "Bearer fixture-token",
            "accept": "application/json, text/event-stream",
            "idempotency-key": "019a2a00-0000-7000-8000-000000009999",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "workstream_submission_upload_authorize",
                "arguments": _arguments("submission_upload_authorize"),
            },
        },
    )
    result = response.json()["result"]
    assert result["isError"] is False
    assert result["content"] == []
    structured = result["structuredContent"]
    assert structured["status"] == "upload_authorized"
    assert structured["authorization_id"] == AUTH_ID
    assert structured["generation"] == 1
    assert structured["byte_count"] == 1024
    assert structured["sha256"] == SHA256
    assert "upload_token" not in structured
    assert structured["upload"] == {
        "method": "POST",
        "url": f"http://127.0.0.1:8000/api/v1/tasks/{TASK_ID}/submissions",
        "headers": {
            "Authorization": f"SubmissionUpload {UPLOAD_TOKEN}",
            "Content-Type": "application/zip",
            "Content-Length": "1024",
            "Idempotency-Key": KEY,
            "X-Task-Assignment-Id": ASSIGNMENT_ID,
            "X-Submission-Feedback": "ready  for review",
        },
    }
    assert structured["recovery"] == {
        "tool": "workstream_submission_operation_get",
        "arguments": {"task_id": TASK_ID, "idempotency_key": KEY},
    }
    request = received[0]
    assert request.method == "POST"
    assert request.url.path == f"/api/v1/tasks/{TASK_ID}/submission-upload-authorizations"
    assert request.headers["authorization"] == "Bearer api-fixture-token"
    assert request.headers["idempotency-key"] == KEY
    assert json.loads(request.content) == {
        "assignment_id": ASSIGNMENT_ID,
        "byte_count": 1024,
        "sha256": SHA256,
        "feedback": "ready  for review",
    }


@pytest.mark.parametrize("text", ["ready\n", " edge", "café", "x" * 4097])
def test_submission_feedback_rejects_non_wire_text(
    adapter: Adapter, text: str,
) -> None:
    client, received, _ = adapter
    arguments = {**_arguments("submission_upload_authorize"), "feedback": text}
    response = client.post(
        "/mcp",
        headers={
            "authorization": "Bearer fixture-token",
            "accept": "application/json, text/event-stream",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "workstream_submission_upload_authorize",
                "arguments": arguments,
            },
        },
    )

    result = response.json()["result"]
    assert result["isError"] is True
    assert result["structuredContent"]["error"] == "invalid_tool_input"
    assert received == []


def test_retired_revision_selector_never_dispatches(adapter: Adapter) -> None:
    client, received, _ = adapter
    arguments = {
        **_arguments("submission_upload_authorize"),
        "revision_preparation_id": PREPARATION_ID,
    }
    response = client.post(
        "/mcp",
        headers={
            "authorization": "Bearer fixture-token",
            "accept": "application/json, text/event-stream",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "workstream_submission_upload_authorize",
                "arguments": arguments,
            },
        },
    )
    result = response.json()["result"]
    assert result["isError"] is True
    assert result["structuredContent"]["error"] == "invalid_tool_input"
    assert received == []


@pytest.mark.asyncio
async def test_substituted_mutation_response_fails_uncertain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def request(_: WorkstreamGateway, *args: Any, **kwargs: Any) -> GatewayResult:
        return GatewayResult(
            data={"task": {"id": PROJECT_ID}, "assignment": {"task_id": PROJECT_ID}}
        )

    monkeypatch.setattr(WorkstreamGateway, "_request", request)
    async with httpx.AsyncClient(base_url="http://workstream.test") as client:
        result = await WorkstreamGateway(
            Settings(api_url="http://127.0.0.1:8000"), client
        ).task_execution_operation(
            "task_claim", "Bearer opaque", _arguments("task_claim")
        )

    assert result.failure is not None
    assert result.failure.error == "workstream_execution_uncertain"


@pytest.mark.parametrize("change", [
    {"task_id": PROJECT_ID},
    {"assignment_id": PROJECT_ID},
    {"idempotency_key": OPERATION_ID},
    {"byte_count": 2048},
    {"sha256": "sha256:" + "b" * 64},
    {"feedback": "tampered"},
    {"token_type": "Bearer"},
    {"upload_token": "not-a-valid-token"},
    {"upload_path": "/api/v1/other"},
    {"extra_field": "unexpected"},
])
def test_upload_authorize_refuses_substitution_and_invalid_responses(
    adapter: Adapter, change: dict[str, Any]
) -> None:
    client, received, upstream = adapter
    upstream["status"] = 200
    upstream["json"] = _upload_authorization_response(**change)
    response = client.post(
        "/mcp",
        headers={"authorization": "Bearer fixture-token",
                 "accept": "application/json, text/event-stream"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "workstream_submission_upload_authorize",
                         "arguments": _arguments("submission_upload_authorize")}},
    )
    result = response.json()["result"]
    assert result["isError"] is True
    assert result["structuredContent"]["error"] == "workstream_execution_uncertain"
    assert len(received) == 1


@pytest.mark.parametrize("fields", [
    {"predecessor_submission_id": SUBMISSION_ID},
    {"revision_preparation_id": PREPARATION_ID,
     "revision_preparation_sha256": "sha256:" + "a" * 64},
    {"zip_base64": "UEsDBAo="},
])
def test_submission_has_no_revision_acknowledgement_or_zip_inputs(
    fields: dict[str, Any],
) -> None:
    validator = Draft202012Validator(
        TASK_EXECUTION_INPUT_SCHEMAS["submission_upload_authorize"], format_checker=FormatChecker()
    )
    assert not validator.is_valid(_arguments("submission_upload_authorize") | fields)
    assert validator.is_valid(
        {
            key: value
            for key, value in _arguments("submission_upload_authorize").items()
            if key != "feedback"
        }
    )
    assert validator.is_valid(_arguments("submission_upload_authorize") | {"feedback": None})


def _operation_progress() -> dict[str, Any]:
    return {
        "operation_id": OPERATION_ID,
        "task_id": TASK_ID,
        "assignment_id": ASSIGNMENT_ID,
        "idempotency_key": KEY,
        "operation_state": "finalization_pending",
        "processing_stage": "finalization_pending",
        "accepted_at": "2026-11-16T12:00:00Z",
        "task_status_at_acceptance": "evaluation_pending",
        "current_task_status": None,
        "submission_id": None,
        "submission_version": None,
        "evaluation_request_id": None,
        "pre_submission_results": [],
        "failure_code": None,
        "operationally_stalled": False,
        "post_submission_progress": None,
        "next_action": "wait",
    }


@pytest.mark.parametrize(
    "selector,value", [("operation_id", OPERATION_ID), ("idempotency_key", KEY)]
)
def test_operation_progress_uses_one_get_and_binds_selector(
    adapter: Adapter, selector, value
) -> None:
    client, received, upstream = adapter
    upstream["json"] = _operation_progress()
    arguments = {"task_id": TASK_ID, selector: value}

    def read():
        return client.post(
            "/mcp",
            headers={
                "authorization": "Bearer fixture-token",
                "accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "workstream_submission_operation_get", "arguments": arguments},
            },
        ).json()["result"]

    assert read()["isError"] is False
    assert len(received) == 1
    assert received[0].method == "GET"
    assert received[0].url.path == f"/api/v1/tasks/{TASK_ID}/submission-operations"
    assert dict(received[0].url.params) == {selector: value}
    assert "idempotency-key" not in received[0].headers
    upstream["json"][selector] = ASSIGNMENT_ID
    assert read()["isError"] is True


@pytest.mark.parametrize(
    "selectors",
    [
        {},
        {"operation_id": OPERATION_ID, "idempotency_key": KEY},
        {"operation_id": "bad"},
        {"idempotency_key": KEY, "actor_id": ASSIGNMENT_ID},
    ],
)
def test_operation_progress_invalid_selectors_never_dispatch(adapter: Adapter, selectors) -> None:
    client, received, _ = adapter
    response = client.post(
        "/mcp",
        headers={"authorization": "Bearer fixture-token",
                 "accept": "application/json, text/event-stream"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "workstream_submission_operation_get",
                "arguments": {"task_id": TASK_ID, **selectors},
            },
        },
    )
    assert response.json()["result"]["isError"] is True
    assert received == []


@pytest.mark.parametrize(
    "change", ["foreign_task", "private_field", "missing_nullable", "unknown_stage"]
)
def test_operation_progress_rejects_unbound_or_noncontract_response(
    adapter: Adapter, change
) -> None:
    client, received, upstream = adapter
    progress = _operation_progress()
    if change == "foreign_task":
        progress["task_id"] = ASSIGNMENT_ID
    elif change == "private_field":
        progress["provider_key"] = "private"
    elif change == "missing_nullable":
        del progress["evaluation_request_id"]
    else:
        progress["processing_stage"] = "invented"
    upstream["json"] = progress
    response = client.post("/mcp", headers={"authorization": "Bearer fixture-token",
                 "accept": "application/json, text/event-stream"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "workstream_submission_operation_get",
            "arguments": {"task_id": TASK_ID, "operation_id": OPERATION_ID}}})
    assert response.json()["result"]["isError"] is True
    assert len(received) == 1


@pytest.mark.parametrize(
    ("status_code", "code"),
    [
        (409, "submission_upload_binding_conflict"),
        (409, "submission_operation_exists"),
        (429, "submission_upload_authorization_limit"),
    ],
)
def test_upload_authorize_preserves_safe_error_codes(
    adapter: Adapter, status_code: int, code: str
) -> None:
    client, received, upstream = adapter
    upstream["status"] = status_code
    upstream["json"] = {
        "error": {
            "code": code,
            "message": "Safe error",
            "details": {},
            "correlation_id": KEY,
            "retryable": False,
        }
    }
    response = client.post(
        "/mcp",
        headers={
            "authorization": "Bearer fixture-token",
            "accept": "application/json, text/event-stream",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "workstream_submission_upload_authorize",
                "arguments": _arguments("submission_upload_authorize"),
            },
        },
    )
    result = response.json()["result"]
    assert result["isError"] is True
    assert result["structuredContent"]["status"] == status_code
    assert result["structuredContent"]["code"] == code
    assert len(received) == 1
