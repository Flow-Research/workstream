"""Real PostgreSQL 16 + HTTP proof for contributor bank accounts and single-default enforcement."""

from __future__ import annotations

import json
import os

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.adapters.finance.paystack import PaystackAdapterConfig, PaystackPayoutAdapter
from app.core.identifiers import new_record_id
from app.modules.finance.contributor_bank_service import (
    add_contributor_bank_account,
    decrypt_contributor_bank_recipient,
    get_default_contributor_bank_account,
    list_contributor_bank_accounts,
    list_supported_banks,
    revoke_contributor_bank_account,
    set_default_contributor_bank_account,
)


async def test_contributor_bank_accounts_lifecycle_and_single_default_postgresql(
    clean_postgres_database: str,
) -> None:
    """Prove bank directory, NUBAN resolve, recipient encryption, single default, and soft revoke."""
    engine = create_async_engine(clean_postgres_database, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    enc_key = os.urandom(32)
    src_id = new_record_id()
    contributor_id = new_record_id()

    bank_map = {"058": "Guaranty Trust Bank", "044": "Access Bank", "057": "Zenith Bank"}
    recipient_counter = {"n": 0}
    recipient_by_account: dict[tuple[str, str], int] = {}

    def paystack_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/bank":
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": [
                        {"code": code, "name": name, "currency": "NGN", "active": True}
                        for code, name in bank_map.items()
                    ],
                },
            )
        if request.url.path == "/bank/resolve":
            acct = request.url.params.get("account_number", "")
            code = request.url.params.get("bank_code", "")
            if code not in bank_map or len(acct) != 10:
                return httpx.Response(422, json={"status": False, "message": "Could not resolve"})
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": {"account_number": acct, "account_name": f"JANE DOE ({code})"},
                },
            )
        if request.url.path == "/transferrecipient":
            body = json.loads(request.content.decode("utf-8"))
            code = body["bank_code"]
            key = (code, body["account_number"])
            if key not in recipient_by_account:
                recipient_counter["n"] += 1
                recipient_by_account[key] = recipient_counter["n"]
            n = recipient_by_account[key]
            return httpx.Response(
                201,
                json={
                    "status": True,
                    "data": {
                        "id": 5000 + n,
                        "recipient_code": f"RCP_contrib_{n:04d}",
                        "name": body["name"],
                        "currency": "NGN",
                        "domain": "test",
                        "integration": 4242,
                        "details": {"bank_code": code, "bank_name": bank_map[code]},
                    },
                },
            )
        return httpx.Response(404, json={"status": False})

    adapter = PaystackPayoutAdapter(
        PaystackAdapterConfig(
            api_base_url="http://paystack.local",
            expected_domain="test",
            expected_integration_id="4242",
        ),
        "sk_test_contrib",
        transport=httpx.MockTransport(paystack_handler),
    )

    try:
        banks = await list_supported_banks(adapter)
        assert {b.bank_code for b in banks} == {"058", "044", "057"}

        # 1st account auto-becomes default even when set_as_default=False
        acct1 = await add_contributor_bank_account(
            session_factory,
            source_instance_id=src_id,
            contributor_id=contributor_id,
            expected_holder_name="Jane Doe",
            bank_code="058",
            account_number="0123456789",
            set_as_default=False,
            encryption_key=enc_key,
            encryption_key_id="k1",
            payout_adapter=adapter,
        )
        assert acct1.is_default is True
        assert acct1.account_last4 == "6789"
        assert acct1.account_name == "JANE DOE (058)"
        assert acct1.masked_label == "Guaranty Trust Bank ****6789"
        assert "0123456789" not in acct1.masked_label

        # 2nd account with set_as_default=False keeps 1st as default
        acct2 = await add_contributor_bank_account(
            session_factory,
            source_instance_id=src_id,
            contributor_id=contributor_id,
            expected_holder_name="Jane Doe",
            bank_code="044",
            account_number="9876543210",
            set_as_default=False,
            encryption_key=enc_key,
            encryption_key_id="k1",
            payout_adapter=adapter,
        )
        assert acct2.is_default is False

        # 3rd account with set_as_default=True atomically switches default to 3rd
        acct3 = await add_contributor_bank_account(
            session_factory,
            source_instance_id=src_id,
            contributor_id=contributor_id,
            expected_holder_name="Jane Doe",
            bank_code="057",
            account_number="1122334455",
            set_as_default=True,
            encryption_key=enc_key,
            encryption_key_id="k1",
            payout_adapter=adapter,
        )
        assert acct3.is_default is True

        async with session_factory() as session:
            listed = await list_contributor_bank_accounts(
                session, source_instance_id=src_id, contributor_id=contributor_id
            )
            assert len(listed) == 3
            assert listed[0].bank_account_id == acct3.bank_account_id
            assert sum(1 for a in listed if a.is_default) == 1

            # Partial unique index rejects forcing a second active default directly in SQL
            with pytest.raises(IntegrityError):
                async with session.begin_nested():
                    await session.execute(
                        text(
                            "UPDATE public.finance_contributor_bank_accounts "
                            "SET is_default = true WHERE id = :id"
                        ),
                        {"id": acct1.bank_account_id},
                    )

        # Switch default to acct2 via service
        async with session_factory() as session:
            async with session.begin():
                switched = await set_default_contributor_bank_account(
                    session,
                    source_instance_id=src_id,
                    contributor_id=contributor_id,
                    bank_account_id=acct2.bank_account_id,
                )
                assert switched.is_default is True
                default_row = await get_default_contributor_bank_account(
                    session, source_instance_id=src_id, contributor_id=contributor_id
                )
                assert default_row is not None and default_row.id == acct2.bank_account_id
                assert (
                    decrypt_contributor_bank_recipient(default_row, encryption_key=enc_key)
                    == "RCP_contrib_0002"
                )

        # Duplicate active bank account is rejected with 409 conflict
        from app.modules.finance.errors import FinanceConflictError

        with pytest.raises(FinanceConflictError) as dup_exc:
            await add_contributor_bank_account(
                session_factory,
                source_instance_id=src_id,
                contributor_id=contributor_id,
                expected_holder_name="Jane Doe",
                bank_code="058",
                account_number="0123456789",
                set_as_default=True,
                encryption_key=enc_key,
                encryption_key_id="k1",
                payout_adapter=adapter,
            )
        assert dup_exc.value.code == "BANK_ACCOUNT_ALREADY_EXISTS"
        assert dup_exc.value.status_code == 409

        # Soft-revoke acct2 clears default and leaves row auditable
        async with session_factory() as session:
            async with session.begin():
                revoked = await revoke_contributor_bank_account(
                    session,
                    source_instance_id=src_id,
                    contributor_id=contributor_id,
                    bank_account_id=acct2.bank_account_id,
                )
                assert revoked.status == "revoked" and revoked.is_default is False
                active_after = await list_contributor_bank_accounts(
                    session, source_instance_id=src_id, contributor_id=contributor_id
                )
                assert len(active_after) == 2

        # Re-adding a previously revoked account succeeds cleanly
        readded = await add_contributor_bank_account(
            session_factory,
            source_instance_id=src_id,
            contributor_id=contributor_id,
            expected_holder_name="Jane Doe",
            bank_code="044",
            account_number="9876543210",
            set_as_default=False,
            encryption_key=enc_key,
            encryption_key_id="k1",
            payout_adapter=adapter,
        )
        assert readded.status == "active" and readded.account_last4 == "3210"
    finally:
        await engine.dispose()


async def test_default_contributor_bank_auto_materializes_for_arrangement_postgresql(
    clean_postgres_database: str,
) -> None:
    """create_arrangement(destination_id=None) auto-materializes contributor's active default NGN bank."""
    from app.modules.finance.config_service import FinanceConfigService
    from app.modules.finance.crypto import decrypt_destination_recipient
    from app.modules.finance.models import FinancePayeeDestinationVersion

    engine = create_async_engine(clean_postgres_database, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    enc_key = os.urandom(32)
    src_id = new_record_id()
    project_id = new_record_id()
    contributor_id = new_record_id()

    def paystack_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/bank/resolve":
            return httpx.Response(
                200,
                json={"status": True, "data": {"account_number": "0123456789", "account_name": "ADA LOVELACE"}},
            )
        if request.url.path == "/transferrecipient":
            return httpx.Response(
                201,
                json={
                    "status": True,
                    "data": {
                        "id": 9101,
                        "recipient_code": "RCP_default_bridge_01",
                        "name": "ADA LOVELACE",
                        "currency": "NGN",
                        "domain": "test",
                        "integration": 4242,
                        "details": {"bank_code": "058", "bank_name": "Guaranty Trust Bank"},
                    },
                },
            )
        return httpx.Response(404, json={"status": False})

    adapter = PaystackPayoutAdapter(
        PaystackAdapterConfig(
            api_base_url="http://paystack.local",
            expected_domain="test",
            expected_integration_id="4242",
        ),
        "sk_test_bridge",
        transport=httpx.MockTransport(paystack_handler),
    )

    try:
        bank = await add_contributor_bank_account(
            session_factory,
            source_instance_id=src_id,
            contributor_id=contributor_id,
            expected_holder_name="Ada Lovelace",
            bank_code="058",
            account_number="0123456789",
            set_as_default=True,
            encryption_key=enc_key,
            encryption_key_id="k1",
            payout_adapter=adapter,
        )
        assert bank.is_default is True

        async with session_factory() as session:
            async with session.begin():
                cfg = FinanceConfigService(session, encryption_key=enc_key, encryption_key_id="k1")
                await cfg.configure_source_instance(
                    source_instance_id=src_id,
                    workstream_origin="https://api.workstream.example",
                    sender_actor_id=new_record_id(),
                    reporter_actor_id=new_record_id(),
                    enabled=False,
                    expected_revision=None,
                )
                from app.modules.finance.models import FinanceSourceBinding

                session.add(
                    FinanceSourceBinding(
                        id=new_record_id(),
                        source_instance_id=src_id,
                        canonical_binding_id=new_record_id(),
                        project_id=project_id,
                        instrument="money",
                        unit_code="NGN",
                        route_key="paystack_ngn_bank",
                        adapter_actor_id=new_record_id(),
                        enabled=True,
                        revision=1,
                    )
                )
                await session.flush()
                payee, _profile = await cfg.create_payee(
                    source_instance_id=src_id,
                    project_id=project_id,
                    contributor_id=contributor_id,
                    verification_reference="kyc-ref-bridge-01",
                )
                arr = await cfg.create_arrangement(
                    source_instance_id=src_id,
                    project_id=project_id,
                    payee_id=payee.id,
                    instrument_type="money",
                    unit_code="NGN",
                    mode="money_ngn",
                    destination_id=None,
                    agreement_reference="agr-default-bank-01",
                    agreement_sha256="sha256:" + "a" * 64,
                    expected_active_arrangement_id=None,
                )
                assert arr.destination_version_id is not None
                dest = await session.get(FinancePayeeDestinationVersion, arr.destination_version_id)
                assert dest is not None and dest.status == "active"
                assert dest.masked_label == "Guaranty Trust Bank ****6789"
                assert (
                    decrypt_destination_recipient(
                        ciphertext=dest.encrypted_recipient_payload,
                        source_instance_id=src_id,
                        project_id=project_id,
                        payee_id=payee.id,
                        key=enc_key,
                    )
                    == "RCP_default_bridge_01"
                )
    finally:
        await engine.dispose()


async def test_bank_account_holder_name_matching_cross_contributor_uniqueness_and_limit_postgresql(
    clean_postgres_database: str,
) -> None:
    """Enforce verified legal-name match, cross-contributor uniqueness, and active account cap."""
    from app.modules.finance.errors import FinanceConflictError, FinanceValidationError

    src_id = new_record_id()
    contrib_a = new_record_id()
    contrib_b = new_record_id()
    enc_key = b"K" * 32
    recipient_calls = {"count": 0}
    acct_names = {
        "9024471634": "ABIOLA ADEDAYO ADESHINA",
        "1000000001": "ADESHINA ABIOLA",
        "1000000002": "MR. ABIOLA A. ADESHINA",
        "1000000003": "ABIOLA ADESHINA",
        "1000000004": "ADESHINA ADEDAYO ABIOLA",
        "1000000005": "ABIOLA ADEDAYO ADESHINA",
        "9999999991": "JOHN CHUKWUEMEKA OKAFOR",
        "9999999992": "ABIOLA OKAFOR",
    }

    def paystack_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/bank/resolve":
            acct = request.url.params.get("account_number", "")
            return httpx.Response(
                200,
                json={"status": True, "data": {"account_number": acct, "account_name": acct_names[acct]}},
            )
        if request.url.path == "/transferrecipient":
            recipient_calls["count"] += 1
            body = json.loads(request.content.decode("utf-8"))
            acct = body["account_number"]
            return httpx.Response(
                201,
                json={
                    "status": True,
                    "data": {
                        "id": int(acct[-6:]) + 700000,
                        "recipient_code": f"RCP_safe_{acct[-4:]}",
                        "name": body["name"],
                        "currency": "NGN",
                        "domain": "test",
                        "integration": 4242,
                        "details": {"bank_code": body["bank_code"], "bank_name": "OPay"},
                    },
                },
            )
        return httpx.Response(404, json={"status": False})

    adapter = PaystackPayoutAdapter(
        PaystackAdapterConfig(
            api_base_url="http://paystack.local",
            expected_domain="test",
            expected_integration_id="4242",
        ),
        "sk_test_safeguards",
        transport=httpx.MockTransport(paystack_handler),
    )

    engine = create_async_engine(clean_postgres_database)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        # 1. Missing or single-word profile name fails BEFORE calling Paystack
        for bad_name in (None, "", "Abiola"):
            with pytest.raises(FinanceValidationError) as exc:
                await add_contributor_bank_account(
                    session_factory,
                    source_instance_id=src_id,
                    contributor_id=contrib_a,
                    expected_holder_name=bad_name,
                    bank_code="999992",
                    account_number="9024471634",
                    set_as_default=True,
                    encryption_key=enc_key,
                    encryption_key_id="k1",
                    payout_adapter=adapter,
                )
            assert exc.value.code == "CONTRIBUTOR_FULL_NAME_REQUIRED"
        assert recipient_calls["count"] == 0

        # 2. Friend's account or partial first-name-only match fails BEFORE creating a recipient
        for mismatched_acct in ("9999999991", "9999999992"):
            with pytest.raises(FinanceValidationError) as exc:
                await add_contributor_bank_account(
                    session_factory,
                    source_instance_id=src_id,
                    contributor_id=contrib_a,
                    expected_holder_name="Abiola Adeshina",
                    bank_code="999992",
                    account_number=mismatched_acct,
                    set_as_default=True,
                    encryption_key=enc_key,
                    encryption_key_id="k1",
                    payout_adapter=adapter,
                )
            assert exc.value.code == "BANK_ACCOUNT_NAME_MISMATCH"
        assert recipient_calls["count"] == 0

        # 3. Valid order-independent / middle-name / honorific matches succeed (up to 5 active accounts)
        for idx, valid_acct in enumerate(
            ("9024471634", "1000000001", "1000000002", "1000000003", "1000000004")
        ):
            view = await add_contributor_bank_account(
                session_factory,
                source_instance_id=src_id,
                contributor_id=contrib_a,
                expected_holder_name="Abiola Adeshina",
                bank_code="999992",
                account_number=valid_acct,
                set_as_default=(idx == 0),
                encryption_key=enc_key,
                encryption_key_id="k1",
                payout_adapter=adapter,
            )
            assert view.status == "active"

        # 4. 6th active account is rejected by cap
        with pytest.raises(FinanceConflictError) as limit_exc:
            await add_contributor_bank_account(
                session_factory,
                source_instance_id=src_id,
                contributor_id=contrib_a,
                expected_holder_name="Abiola Adeshina",
                bank_code="999992",
                account_number="1000000005",
                set_as_default=False,
                encryption_key=enc_key,
                encryption_key_id="k1",
                payout_adapter=adapter,
            )
        assert limit_exc.value.code == "BANK_ACCOUNT_LIMIT_REACHED"

        # 5. Another contributor (even with identical name) cannot link an already-active bank account
        with pytest.raises(FinanceConflictError) as cross_exc:
            await add_contributor_bank_account(
                session_factory,
                source_instance_id=src_id,
                contributor_id=contrib_b,
                expected_holder_name="Abiola Adeshina",
                bank_code="999992",
                account_number="9024471634",
                set_as_default=True,
                encryption_key=enc_key,
                encryption_key_id="k1",
                payout_adapter=adapter,
            )
        assert cross_exc.value.code == "BANK_ACCOUNT_IN_USE_BY_ANOTHER_CONTRIBUTOR"
    finally:
        await engine.dispose()
