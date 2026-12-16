from __future__ import annotations

import json
from typing import Any

import httpx2 as httpx
import pytest

from workstream_mcp.config import Settings
from workstream_mcp.http_gateway import WorkstreamGateway
from workstream_mcp.tools import finance

SOURCE_ID = "019b9ba2-4100-7000-8000-000000000301"
PROJECT_ID = "019b9ba2-4100-7000-8000-000000000302"
BINDING_ID = "019b9ba2-4100-7000-8000-000000000303"
PAYEE_ID = "019b9ba2-4100-7000-8000-000000000304"
CONTRIB_ID = "019b9ba2-4100-7000-8000-000000000305"
DEST_ID = "019b9ba2-4100-7000-8000-000000000306"
RULE_ID = "019b9ba2-4100-7000-8000-000000000307"
OBLIG_ID = "019b9ba2-4100-7000-8000-000000000308"
ATTEMPT_ID = "019b9ba2-4100-7000-8000-000000000309"
BANK_ACC_ID = "019b9ba2-4100-7000-8000-000000000310"
DIGEST_71 = "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


def _gateway_with_handler(handler: Any) -> tuple[WorkstreamGateway, httpx.AsyncClient]:
    settings = Settings(api_url="https://api.example.test")
    client = httpx.AsyncClient(
        base_url="https://api.example.test",
        transport=httpx.MockTransport(handler),
    )
    return WorkstreamGateway(settings, client), client


def test_finance_definitions_are_30_flat_closed_tools() -> None:
    defs = finance.definitions()
    assert len(defs) == 30
    assert [d.name for d in defs] == list(finance.TOOL_NAMES)
    for tool in defs:
        assert tool.input_schema["type"] == "object"
        assert tool.input_schema["additionalProperties"] is False
        assert tool.annotations is not None


@pytest.mark.asyncio
async def test_finance_all_30_tools_dispatch_and_payload_shape() -> None:
    captured: dict[str, Any] = {}
    next_status = 200
    next_payload: Any = {"ok": True}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["path"] = request.url.path
        captured["query"] = dict(request.url.params)
        captured["raw_body"] = request.content.decode("utf-8") if request.content else ""
        return httpx.Response(next_status, json=next_payload)

    gw, client = _gateway_with_handler(handler)
    try:
        cases: list[
            tuple[str, dict[str, Any], int, Any, str, str, dict[str, str], dict[str, Any] | None]
        ] = [
            # 6 /me/* tools
            (
                "workstream_finance_me_earnings_get",
                {},
                200,
                {"currency": "NGN"},
                "GET",
                "/api/v1/finance/me/earnings",
                {},
                None,
            ),
            (
                "workstream_finance_me_banks_list",
                {},
                200,
                {"items": []},
                "GET",
                "/api/v1/finance/me/banks",
                {},
                None,
            ),
            (
                "workstream_finance_me_bank_accounts_list",
                {},
                200,
                {"items": []},
                "GET",
                "/api/v1/finance/me/bank-accounts",
                {},
                None,
            ),
            (
                "workstream_finance_me_bank_accounts_add",
                {"bank_code": "058", "account_number": "0123456789"},
                201,
                {"bank_account_id": BANK_ACC_ID},
                "POST",
                "/api/v1/finance/me/bank-accounts",
                {},
                {"bank_code": "058", "account_number": "0123456789", "set_as_default": True},
            ),
            (
                "workstream_finance_me_bank_accounts_set_default",
                {"bank_account_id": BANK_ACC_ID},
                200,
                {"bank_account_id": BANK_ACC_ID, "is_default": True},
                "POST",
                f"/api/v1/finance/me/bank-accounts/{BANK_ACC_ID}/default",
                {},
                None,
            ),
            (
                "workstream_finance_me_bank_accounts_revoke",
                {"bank_account_id": BANK_ACC_ID},
                200,
                {"bank_account_id": BANK_ACC_ID, "status": "revoked"},
                "DELETE",
                f"/api/v1/finance/me/bank-accounts/{BANK_ACC_ID}",
                {},
                None,
            ),
            # 24 /admin/* tools
            (
                "workstream_finance_source_instance_get",
                {"source_instance_id": SOURCE_ID},
                200,
                {"source_instance_id": SOURCE_ID},
                "GET",
                f"/api/v1/finance/admin/source-instances/{SOURCE_ID}",
                {},
                None,
            ),
            (
                "workstream_finance_source_instance_configure",
                {"source_instance_id": SOURCE_ID, "enabled": True},
                201,
                {"source_instance_id": SOURCE_ID, "enabled": True},
                "PUT",
                f"/api/v1/finance/admin/source-instances/{SOURCE_ID}",
                {},
                {"enabled": True, "expected_revision": None},
            ),
            (
                "workstream_finance_source_bindings_list",
                {"source_instance_id": SOURCE_ID, "project_id": PROJECT_ID},
                200,
                {"items": []},
                "GET",
                f"/api/v1/finance/admin/source-instances/{SOURCE_ID}/bindings",
                {"project_id": PROJECT_ID},
                None,
            ),
            (
                "workstream_finance_source_binding_configure",
                {
                    "source_instance_id": SOURCE_ID,
                    "binding_id": BINDING_ID,
                    "unit_code": "NGN",
                    "enabled": True,
                },
                201,
                {"canonical_binding_id": BINDING_ID},
                "PUT",
                f"/api/v1/finance/admin/source-instances/{SOURCE_ID}/bindings/{BINDING_ID}",
                {},
                {"unit_code": "NGN", "enabled": True, "expected_revision": None},
            ),
            (
                "workstream_finance_project_execution_set",
                {
                    "project_id": PROJECT_ID,
                    "source_instance_id": SOURCE_ID,
                    "enabled": True,
                    "expected_revision": 1,
                    "payout_cadence": "weekly",
                },
                200,
                {"project_id": PROJECT_ID, "enabled": True},
                "POST",
                f"/api/v1/finance/admin/projects/{PROJECT_ID}/execution",
                {},
                {
                    "source_instance_id": SOURCE_ID,
                    "enabled": True,
                    "expected_revision": 1,
                    "payout_cadence": "weekly",
                },
            ),
            (
                "workstream_finance_payout_batch_preview",
                {"project_id": PROJECT_ID, "cutoff_at": "2026-12-18T18:00:00Z"},
                200,
                {"project_id": PROJECT_ID, "total_obligations": 0},
                "GET",
                f"/api/v1/finance/admin/projects/{PROJECT_ID}/payout-batches/preview",
                {"cutoff_at": "2026-12-18T18:00:00Z"},
                None,
            ),
            (
                "workstream_finance_payout_batch_release",
                {"project_id": PROJECT_ID, "max_total_kobo": 500000},
                202,
                {"project_id": PROJECT_ID, "authorized_count": 1},
                "POST",
                f"/api/v1/finance/admin/projects/{PROJECT_ID}/payout-batches/release",
                {},
                {"max_total_kobo": 500000},
            ),
            (
                "workstream_finance_payee_create",
                {
                    "source_instance_id": SOURCE_ID,
                    "project_id": PROJECT_ID,
                    "contributor_id": CONTRIB_ID,
                    "verification_reference": "kyc-1",
                },
                201,
                {"payee_id": PAYEE_ID},
                "POST",
                f"/api/v1/finance/admin/source-instances/{SOURCE_ID}/projects/{PROJECT_ID}/payees",
                {},
                {"contributor_id": CONTRIB_ID, "verification_reference": "kyc-1"},
            ),
            (
                "workstream_finance_payee_get",
                {
                    "source_instance_id": SOURCE_ID,
                    "project_id": PROJECT_ID,
                    "payee_id": PAYEE_ID,
                },
                200,
                {"payee_id": PAYEE_ID},
                "GET",
                f"/api/v1/finance/admin/source-instances/{SOURCE_ID}/projects/{PROJECT_ID}/payees/{PAYEE_ID}",
                {},
                None,
            ),
            (
                "workstream_finance_payee_suspension_set",
                {
                    "source_instance_id": SOURCE_ID,
                    "project_id": PROJECT_ID,
                    "payee_id": PAYEE_ID,
                    "suspended": True,
                    "reason": "review",
                },
                200,
                {"payee_id": PAYEE_ID, "suspended": True},
                "POST",
                f"/api/v1/finance/admin/source-instances/{SOURCE_ID}/projects/{PROJECT_ID}/payees/{PAYEE_ID}/suspension",
                {},
                {"suspended": True, "reason": "review"},
            ),
            (
                "workstream_finance_destination_create",
                {
                    "source_instance_id": SOURCE_ID,
                    "project_id": PROJECT_ID,
                    "payee_id": PAYEE_ID,
                    "recipient_code": "RCP_1234",
                    "verification_reference": "ver-1",
                },
                201,
                {"destination_id": DEST_ID},
                "POST",
                f"/api/v1/finance/admin/source-instances/{SOURCE_ID}/projects/{PROJECT_ID}/payees/{PAYEE_ID}/destinations",
                {},
                {
                    "recipient_code": "RCP_1234",
                    "currency": "NGN",
                    "verification_reference": "ver-1",
                },
            ),
            (
                "workstream_finance_destination_activate",
                {
                    "source_instance_id": SOURCE_ID,
                    "project_id": PROJECT_ID,
                    "payee_id": PAYEE_ID,
                    "destination_id": DEST_ID,
                    "expected_destination_digest": DIGEST_71,
                },
                200,
                {"destination_id": DEST_ID, "status": "active"},
                "POST",
                f"/api/v1/finance/admin/source-instances/{SOURCE_ID}/projects/{PROJECT_ID}/payees/{PAYEE_ID}/destinations/{DEST_ID}/activation",
                {},
                {"expected_destination_digest": DIGEST_71},
            ),
            (
                "workstream_finance_destination_revoke",
                {
                    "source_instance_id": SOURCE_ID,
                    "project_id": PROJECT_ID,
                    "payee_id": PAYEE_ID,
                    "destination_id": DEST_ID,
                    "reason": "rotated",
                },
                200,
                {"destination_id": DEST_ID, "status": "revoked"},
                "POST",
                f"/api/v1/finance/admin/source-instances/{SOURCE_ID}/projects/{PROJECT_ID}/payees/{PAYEE_ID}/destinations/{DEST_ID}/revocation",
                {},
                {"reason": "rotated"},
            ),
            (
                "workstream_finance_arrangement_create",
                {
                    "source_instance_id": SOURCE_ID,
                    "project_id": PROJECT_ID,
                    "payee_id": PAYEE_ID,
                    "instrument_type": "money",
                    "unit_code": "NGN",
                    "mode": "money_ngn",
                },
                201,
                {"arrangement_id": DEST_ID},
                "POST",
                f"/api/v1/finance/admin/source-instances/{SOURCE_ID}/projects/{PROJECT_ID}/payees/{PAYEE_ID}/arrangements",
                {},
                {
                    "instrument_type": "money",
                    "unit_code": "NGN",
                    "mode": "money_ngn",
                    "destination_id": None,
                    "agreement_reference": None,
                    "agreement_sha256": None,
                    "expected_active_arrangement_id": None,
                },
            ),
            (
                "workstream_finance_rule_draft_create",
                {
                    "source_instance_id": SOURCE_ID,
                    "project_id": PROJECT_ID,
                    "instrument_type": "money",
                    "unit_code": "NGN",
                    "points_credit_enabled": False,
                },
                201,
                {"rule_id": RULE_ID},
                "POST",
                "/api/v1/finance/admin/rules/drafts",
                {},
                {
                    "source_instance_id": SOURCE_ID,
                    "project_id": PROJECT_ID,
                    "instrument_type": "money",
                    "unit_code": "NGN",
                    "points_credit_enabled": False,
                    "ngn_per_point": None,
                },
            ),
            (
                "workstream_finance_rule_get",
                {"rule_id": RULE_ID},
                200,
                {"rule_id": RULE_ID},
                "GET",
                f"/api/v1/finance/admin/rules/{RULE_ID}",
                {},
                None,
            ),
            (
                "workstream_finance_rule_draft_update",
                {
                    "rule_id": RULE_ID,
                    "expected_revision": 1,
                    "points_credit_enabled": True,
                    "ngn_per_point": "100",
                },
                200,
                {"rule_id": RULE_ID, "draft_revision": 2},
                "PUT",
                f"/api/v1/finance/admin/rules/{RULE_ID}",
                {},
                {
                    "expected_revision": 1,
                    "points_credit_enabled": True,
                    "ngn_per_point": "100",
                },
            ),
            (
                "workstream_finance_rule_publish",
                {"rule_id": RULE_ID, "expected_revision": 2},
                200,
                {"rule_id": RULE_ID, "status": "active"},
                "POST",
                f"/api/v1/finance/admin/rules/{RULE_ID}/publication",
                {},
                {"expected_revision": 2, "expected_active_rule_id": None},
            ),
            (
                "workstream_finance_obligations_list",
                {"project_id": PROJECT_ID, "status": "planned", "limit": 20},
                200,
                [{"obligation_id": OBLIG_ID}],
                "GET",
                "/api/v1/finance/admin/obligations",
                {"project_id": PROJECT_ID, "status": "planned", "limit": "20"},
                None,
            ),
            (
                "workstream_finance_obligation_get",
                {"obligation_id": OBLIG_ID},
                200,
                {"obligation_id": OBLIG_ID},
                "GET",
                f"/api/v1/finance/admin/obligations/{OBLIG_ID}",
                {},
                None,
            ),
            (
                "workstream_finance_obligation_plan",
                {"obligation_id": OBLIG_ID},
                200,
                {"obligation_id": OBLIG_ID, "operational_status": "planned"},
                "POST",
                f"/api/v1/finance/admin/obligations/{OBLIG_ID}/planning",
                {},
                {},
            ),
            (
                "workstream_finance_obligation_plan_replace",
                {
                    "obligation_id": OBLIG_ID,
                    "expected_plan_hash": DIGEST_71,
                    "reason": "destination_change",
                },
                200,
                {"obligation_id": OBLIG_ID},
                "POST",
                f"/api/v1/finance/admin/obligations/{OBLIG_ID}/plan-replacements",
                {},
                {"expected_plan_hash": DIGEST_71, "reason": "destination_change"},
            ),
            (
                "workstream_finance_obligation_authorize",
                {
                    "obligation_id": OBLIG_ID,
                    "expected_plan_hash": DIGEST_71,
                    "expected_source_award_digest": DIGEST_71,
                    "prior_payment_checked": True,
                    "prior_payment_result": "not_fulfilled",
                    "verification_reference": "ver-1",
                },
                202,
                {"obligation_id": OBLIG_ID, "attempt_id": ATTEMPT_ID},
                "POST",
                f"/api/v1/finance/admin/obligations/{OBLIG_ID}/fulfillment-authorizations",
                {},
                {
                    "expected_plan_hash": DIGEST_71,
                    "expected_source_award_digest": DIGEST_71,
                    "agreement_reference": None,
                    "agreement_sha256": None,
                    "prior_payment_checked": True,
                    "prior_payment_result": "not_fulfilled",
                    "verification_reference": "ver-1",
                    "expected_previous_attempt_id": None,
                },
            ),
            (
                "workstream_finance_transfer_otp_submit",
                {
                    "attempt_id": ATTEMPT_ID,
                    "expected_attempt_revision": 1,
                    "otp": "654321",
                },
                200,
                {"attempt_id": ATTEMPT_ID, "status": "dispatched"},
                "POST",
                f"/api/v1/finance/admin/transfer-attempts/{ATTEMPT_ID}/otp",
                {},
                {"expected_attempt_revision": 1, "otp": "654321"},
            ),
        ]
        assert len(cases) == 30
        for (
            tool_name,
            args,
            status,
            payload,
            want_method,
            want_path,
            want_query,
            want_body,
        ) in cases:
            next_status = status
            next_payload = payload
            res = await finance.invoke(gw, tool_name, "Bearer tok", None, args)
            assert not res.is_error, f"{tool_name} failed: {res}"
            assert captured["method"] == want_method
            assert captured["path"] == want_path
            assert captured["query"] == want_query
            if want_body is None:
                assert captured["raw_body"] == ""
            else:
                assert json.loads(captured["raw_body"]) == want_body
            if tool_name == "workstream_finance_obligations_list":
                assert res.structured_content == {"items": [{"obligation_id": OBLIG_ID}]}
            else:
                assert res.structured_content == payload
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_finance_otp_and_nuban_privacy_and_mutation_uncertainty() -> None:
    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("upstream dropped", request=request)

    gw, client = _gateway_with_handler(failing_handler)
    try:
        # Invalid NUBAN never echoes raw account_number
        bad_nuban = await finance.invoke(
            gw,
            "workstream_finance_me_bank_accounts_add",
            "Bearer tok",
            None,
            {"bank_code": "058", "account_number": "999888777X"},
        )
        assert bad_nuban.is_error
        assert "999888777X" not in json.dumps(bad_nuban.structured_content)

        # Blank OTP rejected locally without leaking secret
        blank_otp = await finance.invoke(
            gw,
            "workstream_finance_transfer_otp_submit",
            "Bearer tok",
            None,
            {"attempt_id": ATTEMPT_ID, "expected_attempt_revision": 1, "otp": "   "},
        )
        assert blank_otp.is_error

        # Transport error on mutation returns workstream_execution_uncertain (retryable=False)
        # without leaking the transient OTP secret.
        uncertain = await finance.invoke(
            gw,
            "workstream_finance_transfer_otp_submit",
            "Bearer tok",
            None,
            {"attempt_id": ATTEMPT_ID, "expected_attempt_revision": 1, "otp": "SECRET_OTP_999"},
        )
        assert uncertain.is_error
        assert uncertain.structured_content is not None
        assert uncertain.structured_content["error"] == "workstream_execution_uncertain"
        assert uncertain.structured_content["retryable"] is False
        assert "SECRET_OTP_999" not in json.dumps(uncertain.structured_content)

        # Trailing newline UUID rejected locally by strict UUID pattern
        bad_uuid = await finance.invoke(
            gw,
            "workstream_finance_obligation_get",
            "Bearer tok",
            None,
            {"obligation_id": "019b9ba2-4100-7000-8000-00000000030\n"},
        )
        assert bad_uuid.is_error
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_finance_mutation_uncertainty_error_codes_and_secret_scrubbing() -> None:
    response_to_return: httpx.Response = httpx.Response(200, json={"ok": True})

    def handler(request: httpx.Request) -> httpx.Response:
        return response_to_return

    gw, client = _gateway_with_handler(handler)
    try:
        # 1. 502/503/504/302/unexpected-200 on Finance mutations -> workstream_execution_uncertain
        for bad_status in (502, 503, 504, 302, 200):
            response_to_return = httpx.Response(
                bad_status,
                json={
                    "error": {
                        "code": "payout_provider_unavailable",
                        "message": "Upstream error",
                        "retryable": True,
                    }
                },
            )
            res = await finance.invoke(
                gw,
                "workstream_finance_payout_batch_release",
                "Bearer SUPER_SECRET_BEARER_12345",
                None,
                {"project_id": PROJECT_ID},
            )
            assert res.is_error
            assert res.structured_content is not None
            assert res.structured_content["error"] == "workstream_execution_uncertain"
            assert res.structured_content["retryable"] is False

        # 2. 503 on GET keeps retryable=True
        response_to_return = httpx.Response(
            503,
            json={"error": {"code": "service_unavailable", "message": "Down", "retryable": True}},
        )
        get_503 = await finance.invoke(
            gw,
            "workstream_finance_me_earnings_get",
            "Bearer SUPER_SECRET_BEARER_12345",
            None,
            {},
        )
        assert get_503.is_error
        assert get_503.structured_content is not None
        assert get_503.structured_content["retryable"] is True

        # 3. Finance domain error codes preserved (409 revision_conflict, 404 obligation_not_found)
        for status_code, err_code in (
            (409, "revision_conflict"),
            (422, "bank_account_name_mismatch"),
            (404, "obligation_not_found"),
        ):
            response_to_return = httpx.Response(
                status_code,
                json={"error": {"code": err_code, "message": "Domain error", "retryable": False}},
            )
            err_res = await finance.invoke(
                gw,
                "workstream_finance_obligation_get",
                "Bearer SUPER_SECRET_BEARER_12345",
                None,
                {"obligation_id": OBLIG_ID},
            )
            assert err_res.is_error
            assert err_res.structured_content is not None
            assert err_res.structured_content["code"] == err_code

        # 4. 422 reflecting raw bearer token and OTP scrubs message without leaking secrets
        response_to_return = httpx.Response(
            422,
            json={
                "error": {
                    "code": "attempt_not_awaiting_otp",
                    "message": "Bad SUPER_SECRET_BEARER_12345 and SECRET_OTP_778899",
                    "retryable": False,
                }
            },
        )
        scrubbed = await finance.invoke(
            gw,
            "workstream_finance_transfer_otp_submit",
            "Bearer SUPER_SECRET_BEARER_12345",
            None,
            {"attempt_id": ATTEMPT_ID, "expected_attempt_revision": 1, "otp": "SECRET_OTP_778899"},
        )
        assert scrubbed.is_error
        assert scrubbed.structured_content is not None
        assert scrubbed.structured_content["code"] == "attempt_not_awaiting_otp"
        dumped = json.dumps(scrubbed.structured_content)
        assert "SUPER_SECRET_BEARER_12345" not in dumped
        assert "SECRET_OTP_778899" not in dumped

        # 5. PUT 200 update paths with non-null expected_revision
        response_to_return = httpx.Response(200, json={"source_instance_id": SOURCE_ID})
        upd_src = await finance.invoke(
            gw,
            "workstream_finance_source_instance_configure",
            "Bearer tok",
            None,
            {"source_instance_id": SOURCE_ID, "enabled": False, "expected_revision": 2},
        )
        assert not upd_src.is_error

        response_to_return = httpx.Response(200, json={"canonical_binding_id": BINDING_ID})
        upd_bind = await finance.invoke(
            gw,
            "workstream_finance_source_binding_configure",
            "Bearer tok",
            None,
            {
                "source_instance_id": SOURCE_ID,
                "binding_id": BINDING_ID,
                "unit_code": "NGN",
                "enabled": False,
                "expected_revision": 2,
            },
        )
        assert not upd_bind.is_error

        # 6. Non-list obligations_list payload & non-JSON Content-Type rejected
        response_to_return = httpx.Response(200, json={"not": "a list"})
        bad_list = await finance.invoke(
            gw,
            "workstream_finance_obligations_list",
            "Bearer tok",
            None,
            {"project_id": PROJECT_ID},
        )
        assert bad_list.is_error
        assert bad_list.structured_content is not None
        assert bad_list.structured_content["error"] == "invalid_api_response"

        response_to_return = httpx.Response(200, text="<html>oops</html>")
        bad_ct = await finance.invoke(
            gw,
            "workstream_finance_me_earnings_get",
            "Bearer tok",
            None,
            {},
        )
        assert bad_ct.is_error
        assert bad_ct.structured_content is not None
        assert bad_ct.structured_content["error"] == "invalid_api_response"

        # 7. Short 3-char OTP scrubbed from 422 message & details while keeping safe detail
        response_to_return = httpx.Response(
            422,
            json={
                "error": {
                    "code": "attempt_not_awaiting_otp",
                    "message": "Invalid OTP 123",
                    "retryable": False,
                    "details": {
                        "next_action": "Retry with OTP 123 or SUPER_SECRET_BEARER_12345",
                        "status": "otp_required",
                    },
                }
            },
        )
        short_otp_err = await finance.invoke(
            gw,
            "workstream_finance_transfer_otp_submit",
            "Bearer SUPER_SECRET_BEARER_12345",
            None,
            {"attempt_id": ATTEMPT_ID, "expected_attempt_revision": 1, "otp": "123"},
        )
        assert short_otp_err.is_error
        assert short_otp_err.structured_content is not None
        dumped_short = json.dumps(short_otp_err.structured_content)
        assert "123" not in dumped_short
        assert "SUPER_SECRET_BEARER_12345" not in dumped_short
        assert short_otp_err.structured_content.get("details") == {"status": "otp_required"}

        # 8. JSON-escaped OTP in decoded 200 payload rejected as workstream_execution_uncertain
        response_to_return = httpx.Response(
            200,
            headers={"content-type": "application/json"},
            content=b'{"attempt_id":"'
            + ATTEMPT_ID.encode()
            + b'","echo":"\\u0036\\u0035\\u0034\\u0033\\u0032\\u0031"}',
        )
        escaped_otp = await finance.invoke(
            gw,
            "workstream_finance_transfer_otp_submit",
            "Bearer tok",
            None,
            {"attempt_id": ATTEMPT_ID, "expected_attempt_revision": 1, "otp": "654321"},
        )
        assert escaped_otp.is_error
        assert escaped_otp.structured_content is not None
        assert escaped_otp.structured_content["error"] == "workstream_execution_uncertain"
        assert "654321" not in json.dumps(escaped_otp.structured_content)
    finally:
        await client.aclose()


def test_finance_tool_end_to_end_server_jsonrpc_dispatch(adapter: Any) -> None:
    client, received, upstream = adapter
    upstream["status"] = 200
    upstream["json"] = {"currency": "NGN", "accrued_pending_kobo": 150000}
    resp = client.post(
        "/mcp",
        headers={
            "accept": "application/json, text/event-stream",
            "authorization": "Bearer fixture-token",
        },
        json={
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {"name": "workstream_finance_me_earnings_get", "arguments": {}},
        },
    )
    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["accrued_pending_kobo"] == 150000
    assert received[-1].method == "GET"
    assert received[-1].url.path == "/api/v1/finance/me/earnings"
