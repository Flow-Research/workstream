"""Tests for MCP human review tools and bounded HTTP Range packet reads."""

from __future__ import annotations

import base64

import httpx2 as httpx
import pytest

from workstream_mcp.config import Settings
from workstream_mcp.http_gateway import WorkstreamGateway
from workstream_mcp.tools import reviews

PROJECT_ID = "0194f0f0-0000-7000-8000-000000000000"
LEASE_ID = "0194f0f0-0000-7000-8000-000000000001"
IDEM_KEY = "0194f0f0-0000-7000-8000-000000000002"
PACKET_ID = "0194f0f0-0000-7000-8000-000000000003"
FINDING_ID = "0194f0f0-0000-7000-8000-000000000004"


def _gateway_with_transport(handler) -> WorkstreamGateway:
    settings = Settings(api_url="https://api.example.test")
    client = httpx.AsyncClient(
        base_url="https://api.example.test",
        transport=httpx.MockTransport(handler),
    )
    return WorkstreamGateway(settings, client)


def test_review_tool_definitions_present():
    names = {tool.name for tool in reviews.definitions()}
    assert names == {
        "workstream_review_current",
        "workstream_review_claim",
        "workstream_review_context",
        "workstream_review_release",
        "workstream_review_decline_preference",
        "workstream_review_decide",
        "workstream_review_chain",
        "workstream_review_packet_read",
        "workstream_operations_review_lifecycle_get",
        "workstream_operations_review_lifecycle_transition",
    }


@pytest.mark.anyio
async def test_review_current_and_decide():
    import json

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/reviews/current":
            assert request.url.params["project_id"] == PROJECT_ID
            return httpx.Response(200, json={"selection": "none"})
        if request.url.path == f"/api/v1/reviews/leases/{LEASE_ID}/decision":
            assert request.headers["Idempotency-Key"] == IDEM_KEY
            sent = json.loads(request.content.decode("utf-8"))
            assert sent == {
                "decision": "accept",
                "summary": "All checks and guide criteria satisfied.",
                "findings": [],
                "resolutions": [
                    {
                        "finding_id": FINDING_ID,
                        "result": "resolved",
                        "rationale": "Edge case test added.",
                    }
                ],
            }
            return httpx.Response(201, json={"decision": "accept", "review_id": PACKET_ID})
        return httpx.Response(404, json={"error": {"code": "not_found", "message": "not found"}})

    gw = _gateway_with_transport(handler)
    res = await reviews.invoke(
        gw, "workstream_review_current", "Bearer tok", None, {"project_id": PROJECT_ID}
    )
    assert not res.is_error
    assert res.structured_content == {"selection": "none"}

    res2 = await reviews.invoke(
        gw,
        "workstream_review_decide",
        "Bearer tok",
        None,
        {
            "lease_id": LEASE_ID,
            "idempotency_key": IDEM_KEY,
            "decision": "accept",
            "summary": "All checks and guide criteria satisfied.",
            "resolutions": [
                {
                    "finding_id": FINDING_ID,
                    "result": "resolved",
                    "rationale": "Edge case test added.",
                }
            ],
        },
    )
    assert not res2.is_error
    assert res2.structured_content["decision"] == "accept"


@pytest.mark.anyio
async def test_review_packet_read_enforces_206_range_and_1mib_limit():
    chunk = b"PK\x03\x04hello-world!"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/api/v1/reviews/leases/{LEASE_ID}/packet/submission"
        assert request.headers["Range"] == "bytes=0-15"
        return httpx.Response(
            206,
            content=chunk,
            headers={
                "Content-Type": "application/zip",
                "Content-Range": f"bytes 0-{len(chunk) - 1}/{len(chunk)}",
                "X-Workstream-Review-Packet-Id": PACKET_ID,
            },
        )

    gw = _gateway_with_transport(handler)
    res = await reviews.invoke(
        gw,
        "workstream_review_packet_read",
        "Bearer tok",
        None,
        {"lease_id": LEASE_ID, "member_kind": "submission", "offset": 0, "max_bytes": 16},
    )
    assert not res.is_error
    body = res.structured_content
    assert body["packet_manifest_id"] == PACKET_ID
    assert body["eof"] is True
    assert base64.b64decode(body["data_base64"]) == chunk

    # Rejects max_bytes > 1 MiB at input schema boundary.
    too_large = await reviews.invoke(
        gw,
        "workstream_review_packet_read",
        "Bearer tok",
        None,
        {
            "lease_id": LEASE_ID,
            "member_kind": "submission",
            "offset": 0,
            "max_bytes": reviews.MAX_REVIEW_PACKET_READ_BYTES + 1,
        },
    )
    assert too_large.is_error


@pytest.mark.anyio
async def test_operations_review_lifecycle_get_and_transition():
    import json

    transition_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal transition_calls
        if request.url.path == "/api/v1/operations/review-lifecycle":
            assert request.method == "GET"
            return httpx.Response(
                200,
                json={
                    "singleton_id": PROJECT_ID,
                    "phase": "disabled",
                    "generation": 0,
                    "new_effects_enabled": False,
                    "fulfillment_source_instance_id": None,
                    "allowed_next_phases": ["shadow"],
                    "last_transition_id": None,
                    "last_transition_operation_id": None,
                    "last_transition_at": None,
                    "created_at": "2026-12-15T00:00:00Z",
                },
            )
        if request.url.path == "/api/v1/operations/review-lifecycle/transition":
            assert request.method == "POST"
            assert request.headers["Idempotency-Key"] == IDEM_KEY
            sent = json.loads(request.content.decode("utf-8"))
            assert sent == {
                "expected_generation": 0,
                "current_phase": "disabled",
                "target_phase": "shadow",
                "reason": "Enable shadow review lifecycle",
            }
            transition_calls += 1
            if transition_calls == 1:
                return httpx.Response(
                    201,
                    json={
                        "operation_id": IDEM_KEY,
                        "singleton_id": PROJECT_ID,
                        "previous_phase": "disabled",
                        "phase": "shadow",
                        "generation": 1,
                        "new_effects_enabled": False,
                        "authorization_decision_event_id": PACKET_ID,
                        "created_at": "2026-12-15T00:00:01Z",
                        "replayed": False,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "operation_id": IDEM_KEY,
                    "singleton_id": PROJECT_ID,
                    "previous_phase": "disabled",
                    "phase": "shadow",
                    "generation": 1,
                    "new_effects_enabled": False,
                    "authorization_decision_event_id": PACKET_ID,
                    "created_at": "2026-12-15T00:00:01Z",
                    "replayed": True,
                },
            )
        return httpx.Response(404, json={"error": {"code": "not_found", "message": "not found"}})

    gw = _gateway_with_transport(handler)
    status = await reviews.invoke(
        gw, "workstream_operations_review_lifecycle_get", "Bearer tok", None, {}
    )
    assert not status.is_error
    assert status.structured_content["phase"] == "disabled"
    assert status.structured_content["allowed_next_phases"] == ["shadow"]

    tr_args = {
        "idempotency_key": IDEM_KEY,
        "expected_generation": 0,
        "current_phase": "disabled",
        "target_phase": "shadow",
        "reason": "Enable shadow review lifecycle",
    }
    res1 = await reviews.invoke(
        gw, "workstream_operations_review_lifecycle_transition", "Bearer tok", None, tr_args
    )
    assert not res1.is_error
    assert res1.structured_content["generation"] == 1
    assert res1.structured_content["replayed"] is False

    res2 = await reviews.invoke(
        gw, "workstream_operations_review_lifecycle_transition", "Bearer tok", None, tr_args
    )
    assert not res2.is_error
    assert res2.structured_content["replayed"] is True

    same_phase = await reviews.invoke(
        gw,
        "workstream_operations_review_lifecycle_transition",
        "Bearer tok",
        None,
        {**tr_args, "target_phase": "disabled"},
    )
    assert same_phase.is_error

    blank_reason = await reviews.invoke(
        gw,
        "workstream_operations_review_lifecycle_transition",
        "Bearer tok",
        None,
        {**tr_args, "reason": "   "},
    )
    assert blank_reason.is_error

    gen_zero_non_disabled = await reviews.invoke(
        gw,
        "workstream_operations_review_lifecycle_transition",
        "Bearer tok",
        None,
        {**tr_args, "expected_generation": 0, "current_phase": "shadow", "target_phase": "live"},
    )
    assert gen_zero_non_disabled.is_error

    gen_overflow = await reviews.invoke(
        gw,
        "workstream_operations_review_lifecycle_transition",
        "Bearer tok",
        None,
        {**tr_args, "expected_generation": 9_223_372_036_854_775_807},
    )
    assert gen_overflow.is_error


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status_code", "error_code"),
    [
        (403, "forbidden"),
        (409, "lifecycle_transition_conflict"),
        (409, "lifecycle_transition_unavailable"),
        (503, "lifecycle_unavailable"),
        (503, "auth_unavailable"),
    ],
)
async def test_operations_review_lifecycle_error_codes_pass_through(
    status_code: int, error_code: str
):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code,
            json={
                "error": {
                    "code": error_code,
                    "message": "failed",
                    "retryable": status_code == 503,
                }
            },
        )

    gw = _gateway_with_transport(handler)
    res = await reviews.invoke(
        gw,
        "workstream_operations_review_lifecycle_transition",
        "Bearer tok",
        None,
        {
            "idempotency_key": IDEM_KEY,
            "expected_generation": 0,
            "current_phase": "disabled",
            "target_phase": "shadow",
            "reason": "Error pass-through check",
        },
    )
    assert res.is_error
    assert res.structured_content["error"] == "workstream_request_failed"
    assert res.structured_content["code"] == error_code


@pytest.mark.anyio
async def test_operations_review_lifecycle_mutation_timeout_and_response_mismatch():
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    gw_timeout = _gateway_with_transport(timeout_handler)
    res = await reviews.invoke(
        gw_timeout,
        "workstream_operations_review_lifecycle_transition",
        "Bearer tok",
        None,
        {
            "idempotency_key": IDEM_KEY,
            "expected_generation": 0,
            "current_phase": "disabled",
            "target_phase": "shadow",
            "reason": "Timeout uncertainty check",
        },
    )
    assert res.is_error
    assert res.structured_content["error"] == "workstream_execution_uncertain"
    assert res.structured_content["retryable"] is False

    def mismatch_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            201,
            json={
                "operation_id": FINDING_ID,
                "singleton_id": PROJECT_ID,
                "previous_phase": "disabled",
                "phase": "shadow",
                "generation": 1,
                "new_effects_enabled": False,
                "authorization_decision_event_id": PACKET_ID,
                "created_at": "2026-12-15T00:00:01Z",
                "replayed": False,
            },
        )

    gw_mismatch = _gateway_with_transport(mismatch_handler)
    bad = await reviews.invoke(
        gw_mismatch,
        "workstream_operations_review_lifecycle_transition",
        "Bearer tok",
        None,
        {
            "idempotency_key": IDEM_KEY,
            "expected_generation": 0,
            "current_phase": "disabled",
            "target_phase": "shadow",
            "reason": "Mismatch check",
        },
    )
    assert bad.is_error
    assert bad.structured_content["error"] == "workstream_execution_uncertain"
    assert bad.structured_content["retryable"] is False

    def unhashable_phase_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "singleton_id": PROJECT_ID,
                "phase": [],
                "generation": 0,
                "new_effects_enabled": False,
                "allowed_next_phases": ["shadow"],
                "created_at": "2026-12-15T00:00:00Z",
            },
        )

    gw_unhashable = _gateway_with_transport(unhashable_phase_handler)
    bad_get = await reviews.invoke(
        gw_unhashable, "workstream_operations_review_lifecycle_get", "Bearer tok", None, {}
    )
    assert bad_get.is_error
    assert bad_get.structured_content["error"] == "invalid_api_response"
