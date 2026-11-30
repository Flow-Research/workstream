"""Real FastAPI HTTP + PostgreSQL 16 proof for Finance contributor bank & webhook routes."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import time

import httpx
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.deps.finance import (
    FinanceCallerPrincipal,
    _principal_from_identity,
    require_human_contributor,
)
from app.modules.authorization.api import ActorIdentityFacts, ActorKind as PublicActorKind
from app.core.config import Settings
from app.core.identifiers import new_record_id
from app.db.session import get_db_session
from app.main import create_app


async def test_finance_me_bank_accounts_and_paystack_webhook_http_postgresql(
    clean_postgres_database: str,
    tmp_path: Path,
) -> None:
    """Exercise /api/v1/finance/me/* bank accounts and /api/v1/finance/webhooks/paystack over HTTP."""
    engine = create_async_engine(clean_postgres_database, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    enc_key_file = tmp_path / "finance.key"
    enc_key_file.write_text(os.urandom(32).hex(), encoding="utf-8")
    ps_key_file = tmp_path / "paystack.key"
    ps_key_file.write_text("sk_test_http_123\n", encoding="utf-8")
    wh_keys_file = tmp_path / "whsec.json"
    wh_secret = "whsec_http_test_secret"
    wh_keys_file.write_text(json.dumps([wh_secret]), encoding="utf-8")

    src_id = new_record_id()
    contributor_id = new_record_id()
    link_id = new_record_id()
    settings = Settings(
        environment="development",
        database_url=clean_postgres_database,
        source_instance_id=src_id,
        finance_encryption_key_file=enc_key_file,
        finance_paystack_secret_key_file=ps_key_file,
        finance_paystack_webhook_auth_mode="timestamped",
        finance_paystack_signing_keys_file=wh_keys_file,
        finance_paystack_expected_domain="test",
        finance_paystack_integration_id="4242",
        finance_paystack_api_base_url="http://paystack.local",
    )
    app = create_app(settings)
    app.state.session_factory = session_factory

    def paystack_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/bank":
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": [
                        {"code": "058", "name": "Guaranty Trust Bank", "currency": "NGN", "active": True},
                        {"code": "044", "name": "Access Bank", "currency": "NGN", "active": True},
                    ],
                },
            )
        if request.url.path == "/bank/resolve":
            acct = request.url.params.get("account_number", "")
            return httpx.Response(
                200,
                json={"status": True, "data": {"account_number": acct, "account_name": "ADA LOVELACE"}},
            )
        if request.url.path == "/transferrecipient":
            body = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                201,
                json={
                    "status": True,
                    "data": {
                        "id": 7001,
                        "recipient_code": f"RCP_{body['bank_code']}_{body['account_number'][-4:]}",
                        "name": body["name"],
                        "currency": "NGN",
                        "domain": "test",
                        "integration": 4242,
                        "details": {"bank_code": body["bank_code"], "bank_name": "Guaranty Trust Bank"},
                    },
                },
            )
        return httpx.Response(404, json={"status": False})

    app.state.finance_payout_transport = httpx.MockTransport(paystack_handler)

    async def _override_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # 1) Principal extraction from real ActorIdentityFacts.actor_kind works
            extracted = _principal_from_identity(
                ActorIdentityFacts(
                    actor_profile_id=contributor_id,
                    identity_link_id=link_id,
                    actor_kind=PublicActorKind.HUMAN,
                    service_identity=None,
                )
            )
            assert extracted.kind == "human" and extracted.actor_id == contributor_id

            # Unauthenticated contributor & admin routes return 401
            assert (await client.get("/api/v1/finance/me/bank-accounts")).status_code == 401
            assert (await client.get(f"/api/v1/finance/admin/obligations?project_id={new_record_id()}")).status_code == 401

            # 2) Authenticated contributor bank account self-service flow
            app.dependency_overrides[require_human_contributor] = lambda: FinanceCallerPrincipal(
                actor_id=contributor_id,
                identity_link_id=link_id,
                kind="human",
                service_identity=None,
            )
            banks_resp = await client.get("/api/v1/finance/me/banks")
            assert banks_resp.status_code == 200
            assert len(banks_resp.json()["items"]) == 2

            add1 = await client.post(
                "/api/v1/finance/me/bank-accounts",
                json={"bank_code": "058", "account_number": "0123456789", "set_as_default": False},
            )
            assert add1.status_code == 201
            b1 = add1.json()
            assert b1["is_default"] is True
            assert b1["account_name"] == "ADA LOVELACE"
            assert b1["account_last4"] == "6789"
            assert "0123456789" not in add1.text

            add2 = await client.post(
                "/api/v1/finance/me/bank-accounts",
                json={"bank_code": "044", "account_number": "9988776655", "set_as_default": False},
            )
            assert add2.status_code == 201
            b2 = add2.json()
            assert b2["is_default"] is False

            sw = await client.post(f"/api/v1/finance/me/bank-accounts/{b2['bank_account_id']}/default")
            assert sw.status_code == 200 and sw.json()["is_default"] is True

            listed = await client.get("/api/v1/finance/me/bank-accounts")
            assert listed.status_code == 200
            assert listed.json()["items"][0]["bank_account_id"] == b2["bank_account_id"]

            rev = await client.delete(f"/api/v1/finance/me/bank-accounts/{b2['bank_account_id']}")
            assert rev.status_code == 200 and rev.json()["status"] == "revoked"

            # 3) Paystack webhook authentication & deduplication over HTTP
            wh_payload = json.dumps(
                {
                    "event": "transfer.success",
                    "id": "wh_evt_http_001",
                    "data": {
                        "id": 999,
                        "reference": "fs_" + "b" * 32,
                        "transfer_code": "TRF_http_1",
                        "amount": 5000,
                        "currency": "NGN",
                        "domain": "test",
                        "updated_at": "2026-05-01T12:00:00Z",
                    },
                }
            ).encode("utf-8")

            bad_wh = await client.post(
                "/api/v1/finance/webhooks/paystack",
                content=wh_payload,
                headers={"Paystack-Signature": "t=123,v1=k1:" + "0" * 128},
            )
            assert bad_wh.status_code == 401

            now_ts = int(time.time())
            sig = hmac.new(
                wh_secret.encode("utf-8"),
                f"{now_ts}.".encode("ascii") + wh_payload,
                hashlib.sha512,
            ).hexdigest()
            ok_wh = await client.post(
                "/api/v1/finance/webhooks/paystack",
                content=wh_payload,
                headers={"Paystack-Signature": f"t={now_ts},v1=k1:{sig}"},
            )
            assert ok_wh.status_code == 200
            assert ok_wh.json()["status"] == "admitted"

            dup_wh = await client.post(
                "/api/v1/finance/webhooks/paystack",
                content=wh_payload,
                headers={"Paystack-Signature": f"t={now_ts},v1=k1:{sig}"},
            )
            assert dup_wh.status_code == 200
            assert dup_wh.json()["status"] == "duplicate"
    finally:
        await engine.dispose()
