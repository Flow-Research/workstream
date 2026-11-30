from __future__ import annotations

import asyncio
from hashlib import sha256
import logging
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response, StreamingResponse
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, Field, field_validator
import pytest
from starlette.requests import Request

from app.core.api_controls import ApiErrorResponse, error_response
from app.core.config import Settings
from app.main import create_app


def _assert_uuid(value: str) -> None:
    parsed = UUID(value)
    assert str(parsed) == value
    assert parsed.int != 0
    assert parsed.version in range(1, 9)


def test_error_response_fallback_ids_remain_consistent() -> None:
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": []})

    response = error_response(
        request,
        status_code=500,
        code="internal_error",
        message="Internal server error",
    )

    correlation_id = response.headers["x-correlation-id"]
    assert response.headers["x-request-id"] == correlation_id
    assert f'"correlation_id":"{correlation_id}"'.encode() in response.body


async def _get(app, path: str = "/api/v1/health", **kwargs):
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://testserver",
    ) as client:
        return await client.get(path, **kwargs)


async def test_missing_and_supplied_request_context_propagates() -> None:
    app = create_app()
    generated = await _get(app)
    request_id = str(uuid4())
    correlation_id = str(uuid4())
    supplied = await _get(
        app,
        headers={"X-Request-ID": request_id, "X-Correlation-ID": correlation_id},
    )
    request_only = await _get(app, headers={"X-Request-ID": request_id})
    correlation_only = await _get(app, headers={"X-Correlation-ID": correlation_id})

    _assert_uuid(generated.headers["x-request-id"])
    assert generated.headers["x-correlation-id"] == generated.headers["x-request-id"]
    assert supplied.headers["x-request-id"] == request_id
    assert supplied.headers["x-correlation-id"] == correlation_id
    assert request_only.headers["x-request-id"] == request_id
    assert request_only.headers["x-correlation-id"] == request_id
    _assert_uuid(correlation_only.headers["x-request-id"])
    assert correlation_only.headers["x-correlation-id"] == correlation_id


@pytest.mark.parametrize(
    "invalid_id",
    [
        str(uuid4()).upper(),
        str(uuid4()).replace("-", ""),
        "00000000-0000-0000-0000-000000000000",
        "00000000-0000-9000-8000-000000000001",
        f"{uuid4()}, {uuid4()}",
    ],
)
async def test_invalid_request_context_short_circuits_without_reflection(
    invalid_id: str,
) -> None:
    app = create_app()
    called = False

    @app.get("/_test/not-called")
    async def not_called() -> dict[str, bool]:
        nonlocal called
        called = True
        return {"called": True}

    response = await _get(app, "/_test/not-called", headers={"X-Request-ID": invalid_id})

    assert response.status_code == 400
    assert called is False
    assert response.headers["x-request-id"] == response.headers["x-correlation-id"]
    _assert_uuid(response.headers["x-request-id"])
    assert invalid_id not in response.text
    assert response.json() == {
        "error": {
            "code": "invalid_request",
            "message": "Send at most one canonical UUID in each request/correlation header.",
            "details": {},
            "correlation_id": response.headers["x-correlation-id"],
            "retryable": False,
            "violations": [
                {
                    "path": ["header"],
                    "code": "invalid_request_identifier",
                    "message": "Use one canonical UUID per X-Request-ID or X-Correlation-ID header, or omit these optional headers.",
                }
            ],
            "violations_truncated": False,
        },
    }


@pytest.mark.parametrize(
    "headers",
    [
        [(b"x-request-id", str(uuid4()).encode())] * 2,
        [
            (b"x-request-id", str(uuid4()).encode()),
            (b"X-Request-ID", str(uuid4()).encode()),
        ],
        [(b"x-correlation-id", str(uuid4()).encode())] * 2,
        [(b"x-request-id", b"\xff" * 36)],
    ],
)
async def test_duplicate_and_non_ascii_request_context_is_rejected(
    headers: list[tuple[bytes, bytes]],
) -> None:
    response = await _get(create_app(), headers=headers)

    assert response.status_code == 400
    assert response.headers["x-request-id"] == response.headers["x-correlation-id"]
    assert response.json()["error"]["code"] == "invalid_request"


async def test_concurrent_request_context_remains_isolated() -> None:
    app = create_app()
    identifiers = [(str(uuid4()), str(uuid4())) for _ in range(12)]

    async def call(request_id: str, correlation_id: str):
        return await _get(
            app,
            headers={"X-Request-ID": request_id, "X-Correlation-ID": correlation_id},
        )

    responses = await asyncio.gather(*(call(*pair) for pair in identifiers))

    assert [
        (response.headers["x-request-id"], response.headers["x-correlation-id"])
        for response in responses
    ] == identifiers


async def test_response_context_overwrites_ids_and_preserves_headers() -> None:
    app = create_app()
    request_id = str(uuid4())
    correlation_id = str(uuid4())

    @app.get("/_test/headers")
    async def headers() -> Response:
        response = Response(
            "ok",
            headers={
                "X-Request-ID": str(uuid4()),
                "X-Correlation-ID": str(uuid4()),
                "Retry-After": "7",
            },
        )
        response.raw_headers.extend([(b"set-cookie", b"first=1"), (b"set-cookie", b"second=2")])
        return response

    response = await _get(
        app,
        "/_test/headers",
        headers={"X-Request-ID": request_id, "X-Correlation-ID": correlation_id},
    )

    assert response.status_code == 200
    assert response.content == b"ok"
    assert response.headers["content-length"] == "2"
    assert response.headers["retry-after"] == "7"
    assert response.headers.get_list("set-cookie") == ["first=1", "second=2"]
    assert response.headers["x-request-id"] == request_id
    assert response.headers["x-correlation-id"] == correlation_id


async def test_streaming_and_background_responses_keep_context() -> None:
    app = create_app()
    completed: list[str] = []

    @app.get("/_test/stream")
    async def stream(background_tasks: BackgroundTasks) -> StreamingResponse:
        async def content():
            yield b"first"
            yield b"second"

        background_tasks.add_task(completed.append, "done")
        return StreamingResponse(content(), background=background_tasks)

    response = await _get(app, "/_test/stream")

    assert response.status_code == 200
    assert response.content == b"firstsecond"
    _assert_uuid(response.headers["x-request-id"])
    assert response.headers["x-correlation-id"] == response.headers["x-request-id"]
    assert completed == ["done"]


async def test_background_failure_is_bounded_after_response_start(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logger = logging.getLogger("app.core.api_controls")
    # In-process Alembic tests disable existing loggers through fileConfig.
    monkeypatch.setattr(logger, "disabled", False)
    caplog.set_level(logging.ERROR, logger=logger.name)
    app = create_app()

    @app.get("/_test/background-failure")
    async def background_failure(background_tasks: BackgroundTasks) -> dict[str, bool]:
        def fail() -> None:
            raise RuntimeError("token=secret-background-value")

        background_tasks.add_task(fail)
        return {"accepted": True}

    response = await _get(app, "/_test/background-failure")

    assert response.status_code == 200
    assert response.json() == {"accepted": True}
    assert response.headers["x-request-id"]
    assert "request_failed_after_response_start" in caplog.text
    assert "secret-background-value" not in caplog.text


@pytest.mark.parametrize(
    ("status_code", "code", "message", "retryable"),
    [
        (400, "invalid_request", "Invalid request", False),
        (401, "invalid_token", "Invalid bearer token", False),
        (403, "permission_not_granted", "Permission not granted", False),
        (409, "conflict", "Request conflict", False),
        (422, "invalid_request", "Invalid request", False),
        (429, "rate_limit_exceeded", "Rate limit exceeded", True),
        (503, "service_unavailable", "Service unavailable", True),
    ],
)
async def test_http_errors_use_stable_mapping_without_exception_detail(
    status_code: int, code: str, message: str, retryable: bool
) -> None:
    app = create_app()

    async def fail() -> None:
        headers = {"Retry-After": "9"} if status_code == 429 else None
        raise HTTPException(status_code=status_code, detail="legacy detail", headers=headers)

    app.add_api_route(f"/_test/error/{status_code}", fail, methods=["GET"])
    response = await _get(app, f"/_test/error/{status_code}")

    assert response.status_code == status_code
    assert "detail" not in response.json()
    assert "legacy detail" not in response.text
    assert response.json()["error"] == {
        "code": code,
        "message": message,
        "details": {},
        "correlation_id": response.headers["x-correlation-id"],
        "retryable": retryable,
        "violations": [],
        "violations_truncated": False,
    }
    ApiErrorResponse.model_validate(response.json())
    if status_code == 429:
        assert response.headers["retry-after"] == "9"


@pytest.mark.parametrize("debug", [False, True])
async def test_not_found_method_not_allowed_and_unhandled_errors_are_private(
    debug: bool,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logger = logging.getLogger("app.core.api_controls")
    monkeypatch.setattr(logger, "disabled", False)
    caplog.set_level(logging.ERROR, logger=logger.name)
    app = create_app(Settings(debug=debug))

    @app.get("/_test/boom")
    async def boom() -> None:
        raise RuntimeError("token=secret database failure")

    not_found = await _get(app, "/_test/missing")
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://testserver",
    ) as client:
        method_not_allowed = await client.post("/api/v1/health")
    failed = await _get(app, "/_test/boom")

    for response, status_code, detail, code, message in [
        (not_found, 404, "Not Found", "resource_not_found", "Resource not found"),
        (
            method_not_allowed,
            405,
            "Method Not Allowed",
            "method_not_allowed",
            "Method not allowed",
        ),
        (
            failed,
            500,
            "Internal server error",
            "internal_error",
            "Internal server error",
        ),
    ]:
        assert response.status_code == status_code
        assert response.json() == {
            "error": {
                "code": code,
                "message": message,
                "details": {},
                "correlation_id": response.headers["x-correlation-id"],
                "retryable": False,
                "violations": [],
                "violations_truncated": False,
            },
        }
        ApiErrorResponse.model_validate(response.json())

    failure_record = next(
        record
        for record in caplog.records
        if record.message == "request_failed_before_response_start"
    )
    assert failure_record.correlation_id == failed.headers["x-correlation-id"]
    assert "secret" not in failed.text
    assert "secret" not in caplog.text


class ManyInvalidValues(BaseModel):
    """Request fixture that can produce more errors than the response cap."""

    values: list[Annotated[int, Field(gt=0)]]


class SafeValidatorMessage(BaseModel):
    """Request fixture whose validator text must not escape."""

    value: str

    @field_validator("value")
    @classmethod
    def reject_value(cls, _value: str) -> str:
        raise ValueError("safe compatibility message")


async def test_validation_corrections_are_bounded_without_validator_messages() -> None:
    app = create_app()

    @app.post("/_test/many-values")
    async def many_values(_payload: ManyInvalidValues) -> None:
        return None

    @app.post("/_test/safe-message")
    async def safe_message(_payload: SafeValidatorMessage) -> None:
        return None

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        many = await client.post("/_test/many-values", json={"values": [-1] * 25})
        safe = await client.post("/_test/safe-message", json={"value": "rejected"})

    assert many.status_code == 422
    errors = many.json()["error"]["violations"]
    assert len(errors) == 20
    assert many.json()["error"]["violations_truncated"] is True
    assert errors[0] == {
        "path": ["body", "values", 0],
        "code": "greater_than",
        "message": "Use a number above this field's documented lower bound.",
    }
    assert errors[-1]["path"] == ["body", "values", 19]
    assert "detail" not in many.json()
    assert safe.status_code == 422
    assert "safe compatibility message" not in safe.text
    assert "rejected" not in safe.text
    assert safe.json()["error"]["violations"][0]["path"] == ["body", "value"]
    assert safe.json()["error"]["violations"][0]["code"] == "invalid_value"


async def test_validation_summary_redacts_unsupported_location_parts() -> None:
    app = create_app()

    @app.get("/_test/unsupported-location")
    async def unsupported_location() -> None:
        raise RequestValidationError(
            [
                {
                    "type": "value_error",
                    "loc": ("query", None),
                    "input": "secret",
                    "ctx": "bounded context",
                }
            ]
        )

    response = await _get(app, "/_test/unsupported-location")

    assert response.status_code == 422
    assert "detail" not in response.json()
    assert "secret" not in response.text
    assert "bounded context" not in response.text
    assert response.json()["error"]["violations"][0]["path"] == ["query"]


def test_openapi_documents_request_error_and_response_context() -> None:
    from fastapi.routing import APIRoute, iter_route_contexts
    from app.api.deps.rate_controls import get_rate_control_service

    app = create_app()
    schema = app.openapi()
    def uses_limiter(dependency):
        return dependency.call is get_rate_control_service or any(uses_limiter(child) for child in dependency.dependencies)

    for route in iter_route_contexts(app.routes):
        if isinstance(route.original_route, APIRoute) and route.include_in_schema:
            for method in route.methods:
                operation = schema["paths"][route.path_format][method.lower()]
                assert operation.get("description"), (method, route.path_format)
                responses = operation["responses"]
                assert ("429" in responses) == uses_limiter(route.dependant)
                if "429" in responses:
                    assert responses["429"]["headers"]["Retry-After"]["schema"]["minimum"] == 1
    for path in ("/api/v1/actors/me/contributions", "/api/v1/projects/{project_id}/contributions/export"):
        cursor = next(p for p in schema["paths"][path]["get"]["parameters"] if p["name"] == "cursor")
        assert cursor["required"] is False
        assert cursor["schema"]["minLength"] == 1 and cursor["schema"]["maxLength"] == 512
    error_schema = schema["components"]["schemas"]["ApiError"]
    assert "HTTPValidationError" not in schema["components"]["schemas"]
    assert "ValidationError" not in schema["components"]["schemas"]

    assert set(error_schema["required"]) == {
        "code",
        "message",
        "details",
        "correlation_id",
        "retryable",
        "violations",
        "violations_truncated",
    }
    response_schema = schema["components"]["schemas"]["ApiErrorResponse"]
    assert response_schema["required"] == ["error"]
    assert set(response_schema["properties"]) == {"error"}
    assert response_schema["additionalProperties"] is False
    methods = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
    route_inventory = sorted(
        f"{method.upper()} {path}"
        for path, path_item in schema["paths"].items()
        for method in path_item
        if method in methods
    )
    protected_inventory = sorted(
        f"{method.upper()} {path}"
        for path, path_item in schema["paths"].items()
        for method, operation in path_item.items()
        if method in methods and operation.get("security")
    )
    proposal_prefix = (
        "/api/v1/projects/{project_id}/guides/{guide_id}/compilations/{compilation_id}"
    )
    proposal_routes = {
        f"GET {proposal_prefix}/proposal",
        f"POST {proposal_prefix}/pre-submission-approval",
        f"POST {proposal_prefix}/corrections",
        f"POST {proposal_prefix}/corrections/{{correction_operation_id}}/dispatch",
    }
    assert proposal_routes <= set(protected_inventory)
    initial_route = "POST /api/v1/projects/{project_id}/guides/{guide_id}/setup"
    assert initial_route in set(protected_inventory)
    assert "POST /api/v1/projects/{project_id}/guides/{guide_id}/requirements/compile" not in set(protected_inventory)
    setup_operation = schema["paths"]["/api/v1/projects/{project_id}/guides/{guide_id}/setup"]["post"]
    assert setup_operation["x-workstream-action-id"] == "project.guide_compilation.request"
    assert "requestBody" in setup_operation
    assert setup_operation["responses"]["202"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/GuideCompilationDispatchResponse"
    }
    assert [item for item in setup_operation["parameters"] if item["name"] == "Idempotency-Key"] == [
        {
            "name": "Idempotency-Key",
            "in": "header",
            "required": True,
            "schema": {"type": "string", "format": "uuid"},
        }
    ]
    post_policy_prefix = f"{proposal_prefix}/post-submission-policies/{{policy_id}}"
    post_policy_routes = {
        f"GET {post_policy_prefix}",
        f"POST {post_policy_prefix}/approval",
        f"POST {post_policy_prefix}/corrections",
    }
    assert post_policy_routes <= set(protected_inventory)
    queue_routes = {
        "GET /api/v1/projects/{project_id}/tasks",
        "GET /api/v1/projects/{project_id}/tasks/ready",
        "GET /api/v1/operations/projects/{project_id}/tasks",
    }
    assert queue_routes <= set(protected_inventory)
    task_read_routes = {
        "GET /api/v1/tasks/{task_id}",
        "GET /api/v1/tasks/{task_id}/submission-requirements",
        "GET /api/v1/projects/{project_id}/tasks/{task_id}",
        "GET /api/v1/projects/{project_id}/tasks/{task_id}/submission-requirements",
    }
    assert task_read_routes <= set(protected_inventory)
    locked_context_routes = {
        "GET /api/v1/projects/{project_id}/tasks/{task_id}/locked-context",
        "GET /api/v1/operations/projects/{project_id}/tasks/{task_id}/locked-context",
        "GET /api/v1/audit/projects/{project_id}/tasks/{task_id}/locked-context",
    }
    assert locked_context_routes <= set(protected_inventory)
    evidence_route = "GET /api/v1/audit/projects/{project_id}/tasks/{task_id}/evidence"
    assert evidence_route in protected_inventory
    assert "/api/v1/tasks/{task_id}/audit-events" not in schema["paths"]
    assert "/api/v1/tasks/{task_id}/locked-context" not in schema["paths"]
    new_manager_reads = (
        {route for route in task_read_routes if "/projects/" in route}
        | locked_context_routes
        | {evidence_route}
    )
    policy_prefix = "/api/v1/projects/{project_id}/contribution-policies"
    policy_actions = {
        f"GET {policy_prefix}/current": "contribution.policy.read",
        f"GET {policy_prefix}/{{policy_id}}": "contribution.policy.read",
        f"POST {policy_prefix}/drafts": "contribution.policy.create_draft",
        f"PUT {policy_prefix}/{{policy_id}}/versions/{{version_id}}": "contribution.policy.update_draft",
        f"POST {policy_prefix}/{{policy_id}}/versions/{{version_id}}/publication": "contribution.policy.publish",
        f"POST {policy_prefix}/{{policy_id}}/versions/{{version_id}}/retirement": "contribution.policy.retire",
    }
    new_manager_reads |= {initial_route}
    assert policy_actions.keys() <= set(protected_inventory)
    new_manager_reads |= policy_actions.keys()
    activation_path = "/api/v1/projects/{project_id}/guides/{guide_id}/activate"
    activation_route = f"POST {activation_path}"
    assert activation_route in protected_inventory
    new_manager_reads.add(activation_route)
    guide_read = {"GET /api/v1/tasks/{task_id}/guide/documents/{document_id}/content"}
    assert guide_read <= set(protected_inventory)
    contribution_reads = {
        "GET /api/v1/actors/me/contributions": "contribution.read_self",
        "GET /api/v1/projects/{project_id}/contributions/export": "contribution.read_project",
    }
    for route, action in contribution_reads.items():
        assert route in protected_inventory
        method, path = route.split(" ", 1)
        assert schema["paths"][path][method.lower()]["x-workstream-action-id"] == action
    contributor_reads = {
        "GET /api/v1/actors/me/projects": "actor.project.list",
        "GET /api/v1/actors/me/assignments": "actor.assignment.list",
        "GET /api/v1/actors/me/assignments/{assignment_id}": "task.assignment.read",
        "GET /api/v1/projects/{project_id}/contributor-guide": "project.contributor_guide.read",
        "GET /api/v1/projects/{project_id}/contributor-guide/{guide_id}/documents/{document_id}/content": "project.contributor_guide.read",
        "GET /api/v1/actors/me/submissions": "actor.submission.list",
        "GET /api/v1/actors/me/summary": "actor.work_summary.read",
    }
    for route, action in contributor_reads.items():
        assert route in protected_inventory
        method, path = route.split(" ", 1)
        operation = schema["paths"][path][method.lower()]
        assert operation["x-workstream-action-id"] == action
        assert operation["security"]
    new_manager_reads |= contributor_reads.keys()
    project = "/api/v1/projects/{project_id}"
    project_reads = {
        "GET /api/v1/projects": "project.catalogue.list",
        f"GET {project}/guides": "project.guide.list",
        f"GET {project}/guides/{{guide_id}}": "project.guide.read",
        f"GET {project}/guides/{{guide_id}}/activation-readiness": "project.guide.activation_readiness.read",
        f"GET {project}/guides/{{guide_id}}/documents/{{document_id}}/content": "project.guide.document.read",
        f"GET {project}/submissions": "project.submission.list",
        f"GET {project}/assignments": "project.assignment.list",
        f"GET {project}/summary": "project.summary.read",
        f"GET {project}/task-import-batches": "project.task.import_batch.list",
        f"GET {project}/contribution-policies": "contribution.policy.list",
    }
    for route, action in project_reads.items():
        assert route in protected_inventory
        method, path = route.split(" ", 1)
        operation = schema["paths"][path][method.lower()]
        assert operation["x-workstream-action-id"] == action
        assert operation["security"]
    new_manager_reads |= project_reads.keys()
    source_prefix = "/api/v1/projects/{project_id}/task-import-sources"
    source_actions = {
        f"GET {source_prefix}/{{source_id}}": "artifact.task_import_source.read",
        f"GET {source_prefix}/{{source_id}}/content": "artifact.task_import_source.read",
    }
    assert f"POST {source_prefix}" not in route_inventory
    assert f"PUT {source_prefix}/{{source_id}}/content" not in route_inventory
    assert source_actions.keys() <= set(protected_inventory)
    for route, action in source_actions.items():
        method, path = route.split(" ", 1)
        assert schema["paths"][path][method.lower()]["x-workstream-action-id"] == action
    new_manager_reads |= source_actions.keys()
    registry_actions = {
        "POST /api/v1/operations/external-checker-registry": "checker.registry.register",
        "GET /api/v1/operations/external-checker-registry/{registry_entry_id}": (
            "checker.registry.read"
        ),
    }
    assert registry_actions.keys() <= set(protected_inventory)
    for route, action in registry_actions.items():
        method, path = route.split(" ", 1)
        operation = schema["paths"][path][method.lower()]
        assert operation["x-workstream-action-id"] == action
        assert operation["security"]
    recovery_actions = {
        "GET /api/v1/operations/projects/{project_id}/checker-retry-sources": (
            "operations.checker_retry_source.list"
        ),
        "POST /api/v1/operations/projects/{project_id}/checker-runs/"
        "{source_run_id}/retry": "operations.checker.retry",
        "GET /api/v1/operations/projects/{project_id}/post-submit-deliveries": (
            "operations.post_submit_delivery.list"
        ),
        "POST /api/v1/operations/projects/{project_id}/post-submit-deliveries/"
        "{event_id}/reconcile": "operations.post_submit_delivery.reconcile",
    }
    assert recovery_actions.keys() <= set(protected_inventory)
    for route, action in recovery_actions.items():
        method, path = route.split(" ", 1)
        operation = schema["paths"][path][method.lower()]
        assert operation["x-workstream-action-id"] == action
        assert operation["security"]
    retry_operation = schema["paths"][
        "/api/v1/operations/projects/{project_id}/checker-runs/{source_run_id}/retry"
    ]["post"]
    assert retry_operation["responses"]["201"]["content"]["application/json"]["schema"][
        "$ref"
    ].endswith("/CheckerRetryPublicResult")
    retry_source = schema["components"]["schemas"]["CheckerRetryDiscoverySource"]
    assert "assignment_id" not in retry_source["properties"]
    delivery_path = "/api/v1/operations/projects/{project_id}/post-submit-deliveries"
    for path, method, response_code, response_name in (
        (delivery_path, "get", "200", "PostSubmitDeliveryPage"),
        (f"{delivery_path}/{{event_id}}/reconcile", "post", "201", "PostSubmitDeliveryResult"),
    ):
        operation = schema["paths"][path][method]
        assert operation["responses"][response_code]["content"]["application/json"]["schema"] == {
            "$ref": f"#/components/schemas/{response_name}"
        }
        assert schema["components"]["schemas"][response_name]["additionalProperties"] is False
    reconcile_operation = schema["paths"][f"{delivery_path}/{{event_id}}/reconcile"]["post"]
    assert [
        parameter
        for parameter in reconcile_operation["parameters"]
        if parameter["in"] == "header" and parameter["name"].lower() == "idempotency-key"
    ] == [
        {
            "name": "Idempotency-Key",
            "in": "header",
            "required": True,
            "schema": {"type": "string", "format": "uuid"},
        }
    ]
    public_entry_actions = {
        "GET /api/v1/tasks/{task_id}/submission-operations": "task.submission_operation.read",
        "POST /api/v1/tasks/{task_id}/submissions": "submission.create",
    }
    assert public_entry_actions.keys() <= set(protected_inventory)
    for route, action in public_entry_actions.items():
        method, path = route.split(" ", 1)
        operation = schema["paths"][path][method.lower()]
        assert operation["x-workstream-action-id"] == action
        assert operation["security"]
    batch_prefix = "/api/v1/projects/{project_id}/task-import-batches"
    batch_actions = {
        f"POST {batch_prefix}": "project.task.import",
        f"GET {batch_prefix}/{{batch_id}}": "project.task.import_batch.read",
        f"POST {batch_prefix}/{{batch_id}}/publish": "project.task.publish",
    }
    for route, action in batch_actions.items():
        assert route in protected_inventory
        method, path = route.split(" ", 1)
        assert schema["paths"][path][method.lower()]["x-workstream-action-id"] == action
    upload = schema["paths"][batch_prefix]["post"]
    assert {"413", "415"} <= upload["responses"].keys()
    example = upload["requestBody"]["content"]["application/json"]["schema"]["example"]
    from app.modules.tasks.api.task_import import TaskImportDocument

    TaskImportDocument.model_validate(example)
    grant_body = schema["paths"]["/api/v1/admin-role-grants"]["post"]["requestBody"]
    grant_ref = grant_body["content"]["application/json"]["schema"]["$ref"]
    grant_schema = schema["components"]["schemas"][grant_ref.rsplit("/", 1)[1]]
    assert grant_schema["additionalProperties"] is False
    assert set(grant_schema["required"]) == {"target_actor_profile_id", "role", "scope_type", "reason"}
    from app.modules.authorization.admin_schemas import AdminRoleGrantIssueBody
    from app.modules.authorization.router import _issue_request

    grant = _issue_request(AdminRoleGrantIssueBody.model_validate(grant_schema["examples"][0]))
    assert grant.role.value == "project_manager" and grant.scope_project_id is not None
    manager_task = schema["paths"]["/api/v1/projects/{project_id}/tasks/{task_id}"]
    for method in ("get", "patch"):
        assert manager_task[method]["responses"]["200"]["headers"]["ETag"]["schema"]["type"] == "string"
    assert manager_task["patch"]["responses"]["412"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ApiErrorResponse",
    }
    assert any(p["name"] == "If-Match" and p["in"] == "header" and p["required"]
               for p in manager_task["patch"]["parameters"])
    new_manager_reads |= batch_actions.keys()
    revision_repair = "POST /api/v1/projects/{project_id}/tasks/{task_id}/revision-context/repair"
    assert revision_repair in protected_inventory
    repair_operation = schema["paths"][revision_repair.split(" ", 1)[1]]["post"]
    assert repair_operation["x-workstream-action-id"] == "project.task.revision.repair"
    assert repair_operation["security"]
    new_manager_reads.add(revision_repair)
    model_actions = {
        "POST /api/v1/operations/projects/{project_id}/model-profiles": "project.model_profile.provision",
        "POST /api/v1/operations/projects/{project_id}/model-budget-configurations": "project.model_budget.configure",
        "GET /api/v1/operations/projects/{project_id}/model-usage/effects/{effect_id}": "project.model_usage.read",
        "POST /api/v1/operations/projects/{project_id}/model-call-attempts/{parent_attempt_id}/recovery-children": "project.model_call.recovery_child.authorize",
    }
    for route, action in model_actions.items():
        assert route in protected_inventory
        method, path = route.split(" ", 1)
        operation = schema["paths"][path][method.lower()]
        assert operation["x-workstream-action-id"] == action
        assert operation["security"]
    assert len(route_inventory) == 125
    contributor_journey_routes = {
        "GET /api/v1/actors/me/assignments/{assignment_id}",
        "GET /api/v1/projects/{project_id}/contributor-guide",
        "GET /api/v1/projects/{project_id}/contributor-guide/{guide_id}/documents/{document_id}/content",
        "POST /api/v1/tasks/{task_id}/submission-upload-authorizations",
    }
    upload_auth_op = schema["paths"]["/api/v1/tasks/{task_id}/submission-upload-authorizations"]["post"]
    assert upload_auth_op["x-workstream-action-id"] == "submission.upload_authorize"
    assert upload_auth_op["security"]
    retained_routes = sorted(
        set(route_inventory)
        - proposal_routes
        - post_policy_routes
        - queue_routes
        - new_manager_reads
        - guide_read
        - contribution_reads.keys()
        - public_entry_actions.keys()
        - registry_actions.keys()
        - recovery_actions.keys()
        - model_actions.keys()
        - contributor_journey_routes
    )
    retained_protected = sorted(
        set(protected_inventory)
        - proposal_routes
        - post_policy_routes
        - queue_routes
        - new_manager_reads
        - guide_read
        - contribution_reads.keys()
        - public_entry_actions.keys()
        - registry_actions.keys()
        - recovery_actions.keys()
        - model_actions.keys()
        - contributor_journey_routes
    )
    assert sha256("\n".join(retained_routes).encode()).hexdigest() == (
        "4f9130c2c9ef58c4af8d48031e979cada99c338331081dc27996d91fc8830382"
    )
    assert len(protected_inventory) == 124
    # API contract hardening regressions:
    project_create_params = schema["paths"]["/api/v1/projects"]["post"]["parameters"]
    assert any(p["name"] == "Idempotency-Key" and p["in"] == "header" and p["required"] for p in project_create_params)
    task_create_params = schema["paths"]["/api/v1/projects/{project_id}/tasks"]["post"]["parameters"]
    project_id_param = next(p for p in task_create_params if p["name"] == "project_id")
    assert project_id_param["schema"]["format"] == "uuid"
    for policy_path in (
        "/api/v1/projects/{project_id}/guides/{guide_id}/review-policy",
        "/api/v1/projects/{project_id}/guides/{guide_id}/revision-policy",
    ):
        if_match_param = next(p for p in schema["paths"][policy_path]["put"]["parameters"] if p["name"] == "If-Match")
        assert if_match_param["required"] is True and if_match_param["schema"]["minLength"] == 1
    from app.core.api_validation import declared_path
    from app.modules.tasks.api.task_input import TaskDraftChanges
    from app.modules.contributions.api.policy_http import PolicyRuleInput
    assert declared_path(TaskDraftChanges, ("title",)) == ("title",)
    assert declared_path(PolicyRuleInput, ("definitions", 0, "unit_code")) == ("definitions", 0, "unit_code")
    assert sha256("\n".join(retained_protected).encode()).hexdigest() == (
        "014714771a9105fc7fbae73a27956cd98968c4068dc827027519db5d08714f97"
    )
    assert "/api/v1/tasks/{task_id}/submission-precheck" not in schema["paths"]
    assignment_route = schema["paths"]["/api/v1/actors/me/assignments/{assignment_id}"]["get"]
    assert [p["name"] for p in assignment_route["parameters"] if p["in"] == "path"] == [
        "assignment_id"
    ]
    assert "/api/v1/tasks/{task_id}/assignments/{assignment_id}" not in schema["paths"]
    assert "/api/v1/workers/me/profile" not in schema["paths"]
    assert "post" in schema["paths"]["/api/v1/tasks/{task_id}/submissions"]
    assert "GET /api/v1/tasks/{task_id}/submissions" in protected_inventory
    assert public_entry_actions.keys() <= set(protected_inventory)
    assert "POST /api/v1/operations/tasks/{task_id}/start" not in protected_inventory
    assert "POST /api/v1/tasks/{task_id}/start" not in protected_inventory
    assert "GET /api/v1/projects/{project_id}/tasks/{task_id}/work-context" in protected_inventory
    assert set(schema["paths"]["/api/v1/health"]["get"]["responses"]) == {"200", "400", "500"}
    assert {"401", "403", "503"} <= set(schema["paths"]["/api/v1/actors/me"]["get"]["responses"])
    service_actor_responses = schema["paths"]["/api/v1/service-actors"]["post"]["responses"]
    assert "409" in service_actor_responses
    assert service_actor_responses["409"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ApiErrorResponse"
    }
    assert {"404"} <= set(schema["paths"]["/api/v1/tasks/{task_id}"]["get"]["responses"])
    assert {"404", "409"} <= set(
        schema["paths"]["/api/v1/tasks/{task_id}/claim"]["post"]["responses"]
    )
    action_declarations = {
        f"{method.upper()} {path}": operation["x-workstream-action-id"]
        for path, path_item in schema["paths"].items()
        for method, operation in path_item.items()
        if method in methods and "x-workstream-action-id" in operation
    }
    assert action_declarations == {
        revision_repair: "project.task.revision.repair",
        **contribution_reads,
        **contributor_reads,
        **project_reads,
        **source_actions,
        **public_entry_actions,
        **registry_actions,
        **recovery_actions,
        **model_actions,
        **batch_actions,
        "GET /api/v1/tasks/{task_id}/submissions": "task.submission.list",
        "GET /api/v1/submissions/{submission_id}": "submission.read",
        "GET /api/v1/submissions/{submission_id}/checker-runs": "submission.checker_run.list",
        "GET /api/v1/submissions/{submission_id}/checker-runs/{checker_run_id}": "checker_run.read",
        "GET /api/v1/projects/{project_id}/tasks/{task_id}/submissions": "project.task.submission.list",
        "GET /api/v1/projects/{project_id}/submissions/{submission_id}": "project.submission.read",
        "GET /api/v1/projects/{project_id}/submissions/{submission_id}/checker-runs": "project.submission.checker_run.list",
        "GET /api/v1/projects/{project_id}/submissions/{submission_id}/checker-runs/{checker_run_id}": "project.checker_run.read",
        **policy_actions,
        activation_route: "project.guide.activate",
        "GET /api/v1/projects/{project_id}/tasks/{task_id}/locked-context": "project.task.locked_context.read",
        "GET /api/v1/operations/projects/{project_id}/tasks/{task_id}/locked-context": "operations.task.locked_context.read",
        "GET /api/v1/audit/projects/{project_id}/tasks/{task_id}/locked-context": "audit.task.locked_context.read",
        "GET /api/v1/audit/projects/{project_id}/tasks/{task_id}/evidence": "audit.task.evidence.read",
        "GET /api/v1/tasks/{task_id}": "task.read",
        "GET /api/v1/tasks/{task_id}/submission-requirements": "task.submission_requirements.read",
        "GET /api/v1/tasks/{task_id}/guide/documents/{document_id}/content": "task.guide.read",
        "GET /api/v1/projects/{project_id}/tasks/{task_id}": "project.task.read",
        "GET /api/v1/projects/{project_id}/tasks/{task_id}/submission-requirements": "project.task.submission_requirements.read",
        f"GET {post_policy_prefix}": "project.guide_compilation.review_package.read",
        f"POST {post_policy_prefix}/approval": "project.post_submit_checker_policy.approve",
        f"POST {post_policy_prefix}/corrections": "project.post_submit_checker_policy.correction.request",
        f"GET {proposal_prefix}/proposal": "project.guide_compilation.review_package.read",
        f"POST {proposal_prefix}/pre-submission-approval": "project.submission_artifact_policy.approve",
        f"POST {proposal_prefix}/corrections": "project.guide_compilation.correction.request",
        f"POST {proposal_prefix}/corrections/{{correction_operation_id}}/dispatch": "project.guide_compilation.request",
        "POST /api/v1/projects/{project_id}/tasks": "project.task.create",
        "GET /api/v1/projects/{project_id}/tasks": "project.task.queue.read",
        "GET /api/v1/projects/{project_id}/tasks/ready": "task.queue.read",
        "GET /api/v1/operations/projects/{project_id}/tasks": "operations.task.queue.read",
        "POST /api/v1/projects/{project_id}/tasks/{task_id}/publish": "project.task.publish",
        "PATCH /api/v1/projects/{project_id}/tasks/{task_id}": "project.task.edit_draft",
        "POST /api/v1/tasks/{task_id}/claim": "task.claim",
        "GET /api/v1/tasks/{task_id}/work-context": "task.work_context.read",
        "GET /api/v1/projects/{project_id}/tasks/{task_id}/work-context": (
            "project.task.work_context.read"
        ),
        "GET /api/v1/actors/me": "actor.profile.read_self",
        "PATCH /api/v1/actors/me": "actor.profile.update_self",
        "GET /api/v1/actors/me/authorization-context": ("actor.authorization_context.read"),
        "GET /api/v1/actors/{actor_profile_id}": "actor.profile.read",
        "GET /api/v1/actors/{actor_profile_id}/identity-links": "actor.identity_link.read",
        "POST /api/v1/actors/{actor_profile_id}/suspend": "actor.profile.suspend",
        "POST /api/v1/actors/{actor_profile_id}/reactivate": "actor.profile.reactivate",
        "POST /api/v1/actors/{actor_profile_id}/deactivate": "actor.profile.deactivate",
        "POST /api/v1/actor-identity-links/{identity_link_id}/revoke": (
            "actor.identity_link.revoke"
        ),
        "POST /api/v1/actor-identity-links/{identity_link_id}/reactivate": (
            "actor.identity_link.reactivate"
        ),
        "POST /api/v1/service-actors": "actor.service.provision",
        "GET /api/v1/authorization/permissions": "authorization.permission_catalogue.read",
        "GET /api/v1/authorization/admin-role-definitions": (
            "authorization.admin_role_definitions.read"
        ),
        "GET /api/v1/admin-role-grants": "admin_role_grant.list",
        "POST /api/v1/admin-role-grants": "admin_role_grant.issue",
        "GET /api/v1/actors/{actor_profile_id}/admin-role-grants": (
            "actor.admin_role_grant_history.read"
        ),
        "POST /api/v1/admin-role-grants/{grant_id}/revoke": "admin_role_grant.revoke",
        "GET /api/v1/projects/{project_id}/contributor-candidates": (
            "project.contributor_candidate.list"
        ),
        "GET /api/v1/projects/{project_id}/role-grants": "project_role_grant.list",
        "GET /api/v1/projects/{project_id}/role-grants/{grant_id}": ("project_role_grant.read"),
        "POST /api/v1/projects/{project_id}/role-grants": "project_role_grant.issue",
        "POST /api/v1/projects/{project_id}/role-grants/{grant_id}/revoke": (
            "project_role_grant.revoke"
        ),
        "GET /api/v1/projects/{project_id}": "project.read",
        "POST /api/v1/projects": "project.create",
        "POST /api/v1/projects/{project_id}/guides": "project.guide.create",
        "POST /api/v1/projects/{project_id}/guides/{guide_id}/setup": "project.guide_compilation.request",
        "PATCH /api/v1/projects/{project_id}/guides/{guide_id}": "project.guide.update",
        "PUT /api/v1/projects/{project_id}/guides/{guide_id}/review-policy": (
            "project.review_policy.update"
        ),
        "PUT /api/v1/projects/{project_id}/guides/{guide_id}/revision-policy": (
            "project.revision_policy.update"
        ),
        "POST /api/v1/projects/{project_id}/guides/{guide_id}/documents/{document_id}/content": (
            "artifact.guide_source.ingest"
        ),
        "GET /api/v1/projects/{project_id}/guides/{guide_id}/setup-runs/latest": (
            "project.setup_run.read"
        ),
        "GET /api/v1/projects/{project_id}/guides/{guide_id}/sufficiency-reports": (
            "project.guide_sufficiency_report.list"
        ),
        "GET /api/v1/projects/{project_id}/guides/{guide_id}/sufficiency-reports/{report_id}": (
            "project.guide_sufficiency_report.read"
        ),
        "GET /api/v1/projects/{project_id}/guides/{guide_id}/submission-artifact-policies": (
            "project.submission_artifact_policy.list"
        ),
        "GET /api/v1/projects/{project_id}/guides/{guide_id}/submission-artifact-policies/{policy_id}": (
            "project.submission_artifact_policy.read"
        ),
        "GET /api/v1/projects/{project_id}/guides/{guide_id}/effective-submission-artifact-policy": (
            "project.effective_submission_artifact_policy.read"
        ),
        "GET /api/v1/projects/{project_id}/guides/{guide_id}/pre-submit-checker-policy": (
            "project.pre_submit_checker_policy.read"
        ),
        "GET /api/v1/projects/{project_id}/active-guide": "project.active_guide.read",
        "POST /api/v1/tasks/{task_id}/submission-upload-authorizations": "submission.upload_authorize",
    }
    project_read_shapes = {
        "/api/v1/projects/{project_id}/contributor-candidates": (
            "ContributorCandidateListResponse"
        ),
        "/api/v1/projects/{project_id}/role-grants": "ProjectRoleGrantListResponse",
        "/api/v1/projects/{project_id}/role-grants/{grant_id}": "ProjectRoleGrantRead",
        "/api/v1/projects/{project_id}/active-guide": "ActiveGuideReadResponse",
        "/api/v1/projects/{project_id}/guides/{guide_id}/effective-submission-artifact-policy": (
            "EffectiveProjectSubmissionArtifactPolicyResponse"
        ),
        "/api/v1/projects/{project_id}/guides/{guide_id}/pre-submit-checker-policy": (
            "PreSubmitCheckerPolicySummaryResponse"
        ),
    }
    for path, schema_name in project_read_shapes.items():
        operation = schema["paths"][path]["get"]
        assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
            "$ref": f"#/components/schemas/{schema_name}"
        }
        assert schema["components"]["schemas"][schema_name]["additionalProperties"] is False
    context_operation = schema["paths"]["/api/v1/actors/me/authorization-context"]["get"]
    assert context_operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ActorAuthorizationContextResponse"
    }
    assert (
        schema["components"]["schemas"]["ActorAuthorizationContextResponse"]["additionalProperties"]
        is False
    )
    for path in (
        "/api/v1/projects/{project_id}/role-grants",
        "/api/v1/projects/{project_id}/role-grants/{grant_id}/revoke",
    ):
        operation = schema["paths"][path]["post"]
        assert operation["responses"]["201" if path.endswith("role-grants") else "200"]["content"][
            "application/json"
        ]["schema"] == {"$ref": "#/components/schemas/ProjectRoleGrantMutationResponse"}
    for path, schema_name in (
        ("/api/v1/actors/{actor_profile_id}", "ActorProfileAdminResponse"),
        (
            "/api/v1/actors/{actor_profile_id}/identity-links",
            "ActorIdentityLinkAdminResponse",
        ),
    ):
        operation = schema["paths"][path]["get"]
        assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
            "$ref": f"#/components/schemas/{schema_name}"
        }
        assert operation["responses"]["404"]["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/ApiErrorResponse"
        }
        assert schema["components"]["schemas"][schema_name]["additionalProperties"] is False
    assert not any("bootstrap" in path for path in schema["paths"])
    for path, method in (
        (activation_path, "post"),
        ("/api/v1/projects/{project_id}/guides", "post"),
        ("/api/v1/projects/{project_id}/guides/{guide_id}", "patch"),
        (
            "/api/v1/projects/{project_id}/guides/{guide_id}/documents/{document_id}/content",
            "post",
        ),
    ):
        idempotency_parameters = [
            parameter
            for parameter in schema["paths"][path][method]["parameters"]
            if parameter["name"] == "Idempotency-Key"
        ]
        assert len(idempotency_parameters) == 1
        assert idempotency_parameters[0]["required"] is True
    for path_item in schema["paths"].values():
        for method, operation in path_item.items():
            if method not in {"get", "put", "post", "delete", "options", "head", "patch"}:
                continue
            request_headers = {parameter["name"] for parameter in operation["parameters"]}
            assert {"X-Request-ID", "X-Correlation-ID"} <= request_headers
            for response in operation["responses"].values():
                assert {"X-Request-ID", "X-Correlation-ID"} <= set(response["headers"])
                assert response["headers"]["X-Request-ID"]["required"] is True
                assert response["headers"]["X-Correlation-ID"]["required"] is True


def _raw_submission_request(extra=(), *, omit=()):
    from starlette.requests import Request

    async def unread_body():
        raise AssertionError("Header validation must not consume the ZIP body")

    headers = [
        (b"content-type", b"application/zip"),
        (b"idempotency-key", b"019a0000-0000-7000-8000-000000000001"),
        (b"x-task-assignment-id", b"019a0000-0000-7000-8000-000000000002"),
    ]
    return Request(
        {"type": "http", "headers": [pair for pair in headers if pair[0] not in omit] + list(extra)},
        receive=unread_body,
    )


def test_raw_submission_headers_preserve_feedback_without_consuming_body():
    from uuid import UUID
    from app.api.submission_intake import submission_intake_headers

    task = UUID("019a0000-0000-7000-8000-000000000003")
    parsed = submission_intake_headers(_raw_submission_request([
        (b"x-submission-feedback", b"Exact  spacing"),
        (b"transfer-encoding", b"chunked"),
    ]), task)
    assert parsed.metadata.task_id == task
    assert parsed.metadata.feedback == "Exact  spacing"
    assert parsed.declared_raw_bytes is None


def test_raw_submission_rejects_every_duplicate_packet_or_framing_header():
    from uuid import UUID
    from app.api.submission_intake import submission_intake_headers
    from app.core.api_controls import StructuredHTTPException

    # Deliberately independent of the parser's list: additions cannot silently
    # remove a required ambiguity check from this contract proof.
    names = (
        b"idempotency-key", b"x-task-assignment-id", b"x-submission-feedback",
        b"content-type", b"content-encoding", b"content-length", b"transfer-encoding",
    )
    for name in names:
        request = _raw_submission_request([(name, b"same"), (name, b"same")], omit=(name,))
        with pytest.raises(StructuredHTTPException) as caught:
            submission_intake_headers(request, UUID(int=3))
        assert (caught.value.status_code, caught.value.error_code) == (422, "submission_packet_invalid")


def test_raw_submission_headers_preserve_declared_limit_without_optional_feedback():
    from app.api.submission_intake import submission_intake_headers
    from app.modules.artifacts.api.submission_archive import MAXIMUM_SUBMISSION_ZIP_BYTES

    parsed = submission_intake_headers(_raw_submission_request([
        (b"content-length", str(MAXIMUM_SUBMISSION_ZIP_BYTES).encode()),
        (b"content-encoding", b"identity"),
    ]), uuid4())
    assert parsed.declared_raw_bytes == MAXIMUM_SUBMISSION_ZIP_BYTES
    assert parsed.metadata.feedback is None


@pytest.mark.parametrize("extra,omit,status,code", [
    ([], [b"idempotency-key"], 422, "submission_packet_invalid"),
    ([], [b"x-task-assignment-id"], 422, "submission_packet_invalid"),
    ([(b"idempotency-key", b"private-input")], [b"idempotency-key"], 422, "submission_packet_invalid"),
    ([(b"x-task-assignment-id", b"private-input")], [b"x-task-assignment-id"], 422, "submission_packet_invalid"),
    ([(b"content-type", b"multipart/form-data")], [b"content-type"], 415, "submission_media_type_unsupported"),
    ([(b"content-encoding", b"gzip")], [], 415, "submission_media_type_unsupported"),
    ([(b"content-length", b"12"), (b"transfer-encoding", b"chunked")], [], 422, "submission_packet_invalid"),
    ([(b"transfer-encoding", b"gzip, chunked")], [], 422, "submission_packet_invalid"),
    ([(b"content-length", b"+12")], [], 422, "submission_packet_invalid"),
    ([(b"content-length", b"0")], [], 422, "submission_packet_invalid"),
    ([(b"content-length", b"524288001")], [], 413, "submission_archive_limit_exceeded"),
    ([(b"x-submission-feedback", b" trimmed ")], [], 422, "submission_packet_invalid"),
    ([(b"x-submission-feedback", b"\xff")], [], 422, "submission_packet_invalid"),
    ([(b"x-submission-feedback", b"x" * 4097)], [], 422, "submission_packet_invalid"),
])
def test_raw_submission_invalid_headers_refuse_before_body(extra, omit, status, code):
    from uuid import UUID
    from app.api.submission_intake import submission_intake_headers
    from app.core.api_controls import StructuredHTTPException

    with pytest.raises(StructuredHTTPException) as caught:
        submission_intake_headers(_raw_submission_request(extra, omit=omit), UUID(int=3))
    assert (caught.value.status_code, caught.value.error_code) == (status, code)
    [violation] = caught.value.violations
    header = extra[-1][0] if extra else omit[0]
    assert violation.path == ("header", header.decode("ascii"))
    assert violation.message and "private-input" not in violation.message


def _casefold_packet_headers():
    return [
        (b'content-type', b'application/zip'),
        (b'idempotency-key', b'019a0000-0000-7000-8000-000000000001'),
        (b'x-task-assignment-id', b'019a0000-0000-7000-8000-000000000002'),
        (b'x-submission-feedback', b'Exact  text'),
        (b'content-encoding', b'identity'),
        (b'content-length', b'1'),
    ]


def test_submission_mutation_is_one_raw_zip_acceptance_contract():
    from app.api.routes.artifact_submissions import router as intake_router
    from app.modules.tasks.router import router as task_router

    app = create_app()
    path = "/api/v1/tasks/{task_id}/submissions"
    # Inspect both route owners; the application lazily includes their router.
    routes = [*intake_router.routes, *task_router.routes]
    assert len([route for route in routes if getattr(route, "path", None) == "/tasks/{task_id}/submissions"
                and "POST" in getattr(route, "methods", set())]) == 1
    assert "post" not in app.openapi()["paths"].get("/api/v1/tasks/{task_id}/submission-bundle-preparations", {})
    operation = app.openapi()["paths"][path]["post"]
    assert operation["x-workstream-action-id"] == "submission.create"
    assert {value["name"] for value in operation["parameters"] if value["in"] == "header"} == {
        "X-Task-Assignment-Id", "Idempotency-Key", "X-Submission-Feedback", "X-Request-ID", "X-Correlation-ID",
    }
    assert set(operation["requestBody"]["content"]) == {"application/zip"}
    assert "202" in operation["responses"] and "201" not in operation["responses"]
    receipt = app.openapi()["components"]["schemas"]["SubmissionAcceptedResponse"]
    assert set(receipt["required"]) == {"operation_id", "task_id", "assignment_id", "status", "accepted_at",
        "task_status_at_acceptance", "processing_stage_at_acceptance", "replayed", "pre_submission_results"}
    assert receipt["additionalProperties"] is False


async def test_submission_route_refuses_ambiguous_packet_before_body_or_command():
    from app.adapters.artifacts import get_submission_intake_command

    app, consumed = create_app(), []
    def forbidden_command():
        pytest.fail("Ambiguous packet reached command construction")
    app.dependency_overrides[get_submission_intake_command] = forbidden_command
    async def body():
        consumed.append(True)
        yield b"not consumed"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        response = await client.post(f"/api/v1/tasks/{uuid4()}/submissions", content=body(), headers=[
            ("Content-Type", "application/zip"), ("Idempotency-Key", str(uuid4())),
            ("X-Task-Assignment-Id", str(uuid4())), ("X-Submission-Feedback", "one"),
            ("x-submission-feedback", "two"),
        ])
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "submission_packet_invalid"
    assert consumed == []


def _casefold_request(headers):
    async def forbidden_read():
        raise AssertionError('Header parsing consumed the body')
    return Request({'type': 'http', 'headers': headers}, receive=forbidden_read)


@pytest.mark.parametrize('header', [
    b'content-type', b'idempotency-key', b'x-task-assignment-id',
    b'x-submission-feedback',
    b'content-encoding', b'content-length',
    b'transfer-encoding',
])
def test_raw_submission_mixed_case_duplicates_reject_valid_packet(header):
    from app.api.submission_intake import submission_intake_headers
    from app.core.api_controls import StructuredHTTPException

    headers = _casefold_packet_headers()
    if header == b'transfer-encoding':
        headers = [pair for pair in headers if pair[0] != b'content-length']
        headers.append((header, b'chunked'))
    task = UUID(int=3)
    # Valid control prevents an unrelated packet/framing error from satisfying
    # the duplicate refusal assertion.
    assert submission_intake_headers(_casefold_request(headers), task).metadata.feedback == 'Exact  text'
    value = next(value for name, value in headers if name == header)
    with pytest.raises(StructuredHTTPException) as caught:
        submission_intake_headers(_casefold_request(headers + [(header.upper(), value)]), task)
    assert caught.value.status_code == 422
    assert caught.value.error_code == 'submission_packet_invalid'
    assert caught.value.violations[0].path == ("header", header.decode("ascii"))


def test_raw_submission_single_mixed_case_names_preserve_exact_values():
    from app.api.submission_intake import submission_intake_headers

    lower = _casefold_packet_headers()
    upper = [(name.upper(), value) for name, value in lower]
    task = UUID(int=3)
    assert submission_intake_headers(_casefold_request(upper), task) == submission_intake_headers(_casefold_request(lower), task)


@pytest.mark.parametrize("size", [1024 * 1024 - 1, 1024 * 1024, 1024 * 1024 + 1, 2 * 1024 * 1024 + 3])
async def test_submission_http_body_preserves_bytes_and_backpressure(size):
    from app.api.submission_intake import submission_intake_body
    from app.modules.artifacts.api.submission_intake import MAXIMUM_INGRESS_CHUNK_BYTES

    payload, received = b"z" * size, []
    async def receive():
        received.append(True)
        if len(received) == 1:
            return {"type": "http.request", "body": payload, "more_body": True}
        assert len(received) == 2
        return {"type": "http.request", "body": b"tail", "more_body": False}
    stream = submission_intake_body(Request({"type": "http"}, receive))
    chunks = []
    while sum(map(len, chunks)) < len(payload):
        chunk = await anext(stream)
        assert 0 < len(chunk) <= MAXIMUM_INGRESS_CHUNK_BYTES
        assert len(received) == 1  # Do not pull the next ASGI frame early.
        chunks.append(chunk)
    assert b"".join(chunks) == payload
    assert await anext(stream) == b"tail" and len(received) == 2
    with pytest.raises(StopAsyncIteration):
        await anext(stream)


class ValidationRow(BaseModel):
    model_config = {"extra": "forbid"}
    count: Annotated[int, Field(gt=0, alias="itemCount")]
    attributes: dict[str, int] = Field(default_factory=dict)


class ValidationPacket(BaseModel):
    rows: list[ValidationRow]


async def test_validation_paths_exclude_untrusted_keys_and_keep_indexed_corrections() -> None:
    app = create_app()
    accepted = []

    @app.post("/_test/typed-packet")
    async def typed_packet(payload: ValidationPacket):
        accepted.append(payload)
        return {"accepted": True}

    secret = "private-token-do-not-reflect"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        failed = await client.post(
            "/_test/typed-packet",
            json={
                "rows": [
                    {
                        "itemCount": secret,
                        "attributes": {secret: secret},
                        secret: secret,
                    }
                ]
            },
        )
        malformed = await client.post(
            "/_test/typed-packet",
            content='{"rows": [' + secret,
            headers={"Content-Type": "application/json"},
        )
        valid = await client.post("/_test/typed-packet", json={"rows": [{"itemCount": 2}]})
    assert failed.status_code == malformed.status_code == 422
    assert secret not in failed.text and secret not in malformed.text
    ApiErrorResponse.model_validate(failed.json())
    ApiErrorResponse.model_validate(malformed.json())
    violations = failed.json()["error"]["violations"]
    assert [(value["path"], value["code"]) for value in violations] == [
        (["body", "rows", 0, "itemCount"], "int_parsing"),
        (["body", "rows", 0, "attributes"], "int_parsing"),
        (["body", "rows", 0], "extra_forbidden"),
    ]
    assert malformed.json()["error"]["violations"][0]["path"] == ["body"]
    assert malformed.json()["error"]["violations"][0]["code"] == "json_invalid"
    assert valid.status_code == 200
    assert len(accepted) == 1 and accepted[0].rows[0].count == 2


@pytest.mark.parametrize("query", [{}, {"operation_id": str(UUID(int=1)), "idempotency_key": str(UUID(int=2))}])
def test_submission_progress_selector_explains_how_to_recover_a_receipt(query):
    from pydantic import ValidationError
    from app.core.api_validation import validation_violations
    from app.modules.artifacts.api.submission_command import SubmissionOperationSelector

    with pytest.raises(ValidationError) as caught:
        SubmissionOperationSelector.model_validate(query)
    [violation] = validation_violations(caught.value.errors())
    assert violation.code == "submission_operation_selector"
    assert "operation_id or idempotency_key" in violation.message


def test_canonical_error_schema_covers_validation_locked_context_and_raw_zip() -> None:
    schema = create_app().openapi()
    routes = [
        ("/api/v1/tasks/{task_id}/submission-operations", "get", "422"),
        ("/api/v1/tasks/{task_id}/submissions", "post", "415"),
        ("/api/v1/tasks/{task_id}/submissions", "post", "422"),
    ]
    locked = [
        (path, method, "422")
        for path, item in schema["paths"].items()
        for method in item
        if "locked-context" in path and method == "get"
    ]
    assert locked
    for path, method, status in routes + locked:
        response = schema["paths"][path][method]["responses"][status]
        assert response["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/ApiErrorResponse"
        }
        assert response["description"]
        assert "X-Correlation-ID" in response["headers"]
    assert "HTTPValidationError" not in str(schema)


def test_validation_preserves_real_approval_tuple_attachment_field() -> None:
    from pydantic import TypeAdapter, ValidationError
    from app.core.api_validation import validation_violations
    from app.core.identifiers import new_record_id
    from app.modules.projects.api.guide_proposals import GuideProposalApprovalInput

    adapter = TypeAdapter(GuideProposalApprovalInput.model_fields["pre_submit_attachments"].annotation)
    attachment = {"requirement_id": "project.pre", "registry_entry_id": new_record_id(),
                  "registry_entry_digest": "sha256:" + "a" * 64, "configuration": {}}
    assert len(adapter.validate_python([attachment])) == 1
    with pytest.raises(ValidationError) as caught:
        adapter.validate_python([attachment | {"registry_entry_id": "private-invalid-id"}])
    errors = [error | {"loc": ("pre_submit_attachments", *error["loc"])}
              for error in caught.value.errors()]
    violations = validation_violations(errors, model=GuideProposalApprovalInput)
    assert len(violations) == 1
    assert violations[0].path == ("body", "pre_submit_attachments", 0, "registry_entry_id")
    assert violations[0].code == "uuid_parsing"
    assert "private-invalid-id" not in violations[0].model_dump_json()


@pytest.mark.parametrize("kind,expected", [
    ("external_task_id_conflict", "Choose an external task identifier"),
    ("idempotency_mismatch", "This key belongs to different inputs"),
    ("idempotency_pending", "Keep its key"),
    ("task_replay_state_changed", "Read its current state"),
])
async def test_task_replay_errors_give_the_correct_recovery_instruction(kind, expected):
    from app.modules.tasks.command_replay import TaskReplayConflict
    from app.modules.tasks.http_errors import task_http_error

    app = create_app()

    @app.get("/task-error-proof")
    async def fail():
        raise task_http_error(TaskReplayConflict(kind))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/task-error-proof")
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == kind
    assert expected in error["message"]
    assert error["retryable"] is False


@pytest.mark.asyncio
async def test_duplicate_grant_key_is_rejected_before_grant_resolution():
    from app.api.deps.api_controls import enforce_admin_mutation_rate_limit
    from app.api.deps.authorization import get_authorization_actor

    app = create_app()
    app.dependency_overrides[enforce_admin_mutation_rate_limit] = lambda: None

    def unexpected_actor_lookup():
        pytest.fail("Duplicate grant key reached grant resolution")

    app.dependency_overrides[get_authorization_actor] = unexpected_actor_lookup
    keys = [str(uuid4()), str(uuid4())]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/admin-role-grants",
            headers=[("Idempotency-Key", keys[0]), ("idempotency-key", keys[1])],
            json={"target_actor_profile_id": str(uuid4()), "role": "project_manager",
                  "scope_type": "project", "scope_project_id": str(uuid4()), "reason": "Manage project"},
        )
    assert response.status_code == 422, response.text
    [violation] = response.json()["error"]["violations"]
    assert violation["path"] == ["header", "Idempotency-Key"]
    assert violation["code"] == "invalid_idempotency_key"
    assert all(key not in response.text for key in keys)
