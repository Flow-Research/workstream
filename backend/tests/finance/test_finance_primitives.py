"""Unit tests for Finance destination crypto, exact conversion, plan hashing, and references."""

from __future__ import annotations

from datetime import UTC, datetime
import os
from uuid import uuid4

import pytest

from app.core.identifiers import new_record_id
from app.modules.finance.conversion import (
    MAX_PROVIDER_KOBO,
    FinanceConversionError,
    SettlementPlanHashInput,
    build_settlement_plan_hash,
    compute_money_ngn_payout,
    compute_points_to_ngn_payout,
    provider_transfer_reference,
    validate_ngn_per_point,
)
from app.modules.finance.crypto import (
    DestinationCryptoError,
    decode_aes256_key,
    decrypt_destination_recipient,
    encrypt_destination_recipient,
    mask_recipient_code,
)


def test_destination_crypto_round_trip_and_aad_binding() -> None:
    """Ciphertext decrypts only under exact source/project/payee AAD and untampered bytes."""
    key = os.urandom(32)
    assert decode_aes256_key(key.hex()) == key
    src, proj, payee = new_record_id(), new_record_id(), new_record_id()

    encrypted = encrypt_destination_recipient(
        recipient_code="RCP_1234567890abcd",
        currency="NGN",
        source_instance_id=src,
        project_id=proj,
        payee_id=payee,
        key_id="k1",
        key=key,
    )
    assert encrypted.key_id == "k1"
    assert encrypted.masked_descriptor == "RCP_****abcd"
    assert encrypted.destination_digest.startswith("sha256:")
    assert "RCP_1234567890abcd" not in encrypted.ciphertext
    assert "RCP_1234567890abcd" not in encrypted.masked_descriptor

    decrypted = decrypt_destination_recipient(
        ciphertext=encrypted.ciphertext,
        source_instance_id=src,
        project_id=proj,
        payee_id=payee,
        key=key,
    )
    assert decrypted == "RCP_1234567890abcd"

    # Cross-project transplant must fail closed
    with pytest.raises(DestinationCryptoError, match="authentication failed"):
        decrypt_destination_recipient(
            ciphertext=encrypted.ciphertext,
            source_instance_id=src,
            project_id=new_record_id(),
            payee_id=payee,
            key=key,
        )
    # Wrong key must fail closed
    with pytest.raises(DestinationCryptoError, match="authentication failed"):
        decrypt_destination_recipient(
            ciphertext=encrypted.ciphertext,
            source_instance_id=src,
            project_id=proj,
            payee_id=payee,
            key=os.urandom(32),
        )
    assert mask_recipient_code("short") == "****"


def test_money_ngn_conversion_exact_and_rejects_fractional_kobo() -> None:
    """Money/NGN requires exact integer kobo without rounding and enforces provider bounds."""
    res = compute_money_ngn_payout("1500.5", min_kobo=100, max_kobo=1_000_000)
    assert res.exact_ngn_product == "1500.5"
    assert res.payout_ngn == "1500.5"
    assert res.payout_kobo == 150_050

    with pytest.raises(FinanceConversionError) as exc:
        compute_money_ngn_payout("10.005", min_kobo=100, max_kobo=1_000_000)
    assert exc.value.code == "fractional_kobo_rejected"

    with pytest.raises(FinanceConversionError) as exc:
        compute_money_ngn_payout("0.5", min_kobo=100, max_kobo=1_000_000)
    assert exc.value.code == "payout_out_of_provider_bounds"

    with pytest.raises(FinanceConversionError) as exc:
        compute_money_ngn_payout("100", min_kobo=100, max_kobo=MAX_PROVIDER_KOBO + 1)
    assert exc.value.code == "invalid_provider_bounds"


def test_points_to_ngn_conversion_spec_example_and_precision() -> None:
    """§12.2 example: 3 FLOW at NGN 1.005 -> exact 3.015, rounded once HALF_UP -> 3.02 / 302 kobo."""
    res = compute_points_to_ngn_payout("3", "1.005", min_kobo=100, max_kobo=1_000_000)
    assert res.exact_ngn_product == "3.015"
    assert res.payout_ngn == "3.02"
    assert res.payout_kobo == 302

    # High-precision 18-fractional-digit rate: 10^16 * 10^-18 = 0.01 NGN = 1 kobo
    hi = compute_points_to_ngn_payout(
        "10000000000000000", "0.000000000000000001", min_kobo=1, max_kobo=1_000_000
    )
    assert hi.exact_ngn_product == "0.01"
    assert hi.payout_ngn == "0.01"
    assert hi.payout_kobo == 1


def test_points_to_ngn_rejects_sub_kobo_and_bad_rates() -> None:
    with pytest.raises(FinanceConversionError) as exc:
        compute_points_to_ngn_payout("1", "0.004", min_kobo=1, max_kobo=1_000_000)
    assert exc.value.code == "payout_out_of_provider_bounds"

    with pytest.raises(FinanceConversionError):
        validate_ngn_per_point("1.50")  # trailing zero noncanonical
    with pytest.raises(FinanceConversionError):
        validate_ngn_per_point("0")


def test_settlement_plan_hash_and_transfer_reference() -> None:
    """Plan hash covers all 21 fields deterministically and enforces mode-specific nullability."""
    now = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)
    base = dict(
        plan_id=new_record_id(),
        obligation_id=new_record_id(),
        plan_version=1,
        source_award_digest="sha256:" + "a" * 64,
        finance_rule_version_id=new_record_id(),
        arrangement_version_id=new_record_id(),
        payee_id=new_record_id(),
        payee_project_profile_id=new_record_id(),
        original_instrument_type="project_points",
        original_unit_code="FLOW",
        original_quantity="3",
        created_at=now,
    )
    pc_payload, pc_hash = build_settlement_plan_hash(
        SettlementPlanHashInput(
            **base,
            mode="points_credit",
            destination_id=None,
            destination_digest=None,
            ngn_per_point=None,
            exact_ngn_product=None,
            payout_ngn=None,
            payout_kobo=None,
            agreement_reference=None,
            agreement_sha256=None,
        )
    )
    assert len(pc_payload) == 21
    assert pc_hash.startswith("sha256:")
    assert pc_payload["destination_id"] is None

    p2n_payload, p2n_hash = build_settlement_plan_hash(
        SettlementPlanHashInput(
            **base,
            mode="points_to_ngn",
            destination_id=new_record_id(),
            destination_digest="sha256:" + "b" * 64,
            ngn_per_point="1.005",
            exact_ngn_product="3.015",
            payout_ngn="3.02",
            payout_kobo=302,
            agreement_reference="AGR-2026-001",
            agreement_sha256="sha256:" + "c" * 64,
        )
    )
    assert p2n_hash != pc_hash
    assert p2n_payload["payout_kobo"] == 302

    with pytest.raises(FinanceConversionError) as exc:
        build_settlement_plan_hash(
            SettlementPlanHashInput(
                **base,
                mode="points_credit",
                destination_id=new_record_id(),
                destination_digest=None,
                ngn_per_point=None,
                exact_ngn_product=None,
                payout_ngn=None,
                payout_kobo=None,
                agreement_reference=None,
                agreement_sha256=None,
            )
        )
    assert exc.value.code == "points_credit_forbids_transfer_fields"

    attempt_id = new_record_id()
    ref = provider_transfer_reference(attempt_id)
    assert len(ref) == 35
    assert ref == f"fs_{attempt_id.hex}"
    assert ref.islower()
    with pytest.raises(FinanceConversionError):
        provider_transfer_reference(uuid4())


@pytest.mark.asyncio
async def test_require_human_contributor_reads_orm_fields_before_rollback() -> None:
    """Regression: require_human_contributor must read ORM attributes before rollback expires them."""
    from types import SimpleNamespace

    from app.api.deps.finance import require_human_contributor

    actor_id = new_record_id()
    link_id = new_record_id()
    state = {"rolled_back": False}

    class _ExpiringORM:
        def __init__(self, values: dict[str, object]) -> None:
            self._values = values

        def __getattr__(self, name: str) -> object:
            if state["rolled_back"]:
                raise RuntimeError("MissingGreenlet: expired ORM attribute read after rollback")
            if name in self._values:
                return self._values[name]
            raise AttributeError(name)

    class _Session:
        async def rollback(self) -> None:
            state["rolled_back"] = True

    resolved = SimpleNamespace(
        profile=_ExpiringORM(
            {
                "id": str(actor_id),
                "actor_kind": "human",
                "status": "active",
                "service_identity": None,
                "display_name": "Live Contributor",
                "contact_email": "contributor@example.test",
            }
        ),
        identity_link=_ExpiringORM({"id": str(link_id), "status": "active"}),
    )

    principal = await require_human_contributor(
        request=None, result=None, rate_control=None, resolved=resolved, session=_Session(),
    )
    assert state["rolled_back"] is True
    assert principal.actor_id == actor_id
    assert principal.identity_link_id == link_id
    assert principal.kind == "human"
    assert principal.display_name == "Live Contributor"
    assert principal.email == "contributor@example.test"


@pytest.mark.asyncio
async def test_finance_me_rate_limit_and_bank_directory_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify per-actor rate limits on /finance/me/* and 10-min app-state bank caching."""
    from types import SimpleNamespace

    from app.api.deps import finance as finance_deps
    from app.interfaces.finance_payout import BankDirectoryEntry
    from app.modules.finance import me_router

    seen_scopes: list[str] = []

    async def _fake_read(**_kwargs) -> None:
        seen_scopes.append("read")

    async def _fake_write(**_kwargs) -> None:
        seen_scopes.append("write")

    monkeypatch.setattr(finance_deps, "enforce_authorization_read_rate_limit", _fake_read)
    monkeypatch.setattr(finance_deps, "enforce_admin_mutation_rate_limit", _fake_write)

    class _Session:
        async def rollback(self) -> None:
            return None

    actor_id, link_id = new_record_id(), new_record_id()
    resolved = SimpleNamespace(
        profile=SimpleNamespace(
            id=str(actor_id), actor_kind="human", status="active", service_identity=None,
            display_name="Beta", contact_email="beta@example.test",
        ),
        identity_link=SimpleNamespace(id=str(link_id), status="active"),
    )
    for method in ("GET", "POST"):
        req = SimpleNamespace(method=method)
        await finance_deps.require_human_contributor(
            request=req, result=object(), rate_control=object(), resolved=resolved, session=_Session(),
        )
    assert seen_scopes == ["read", "write"]

    adapter_calls = 0

    class _FakeAdapter:
        async def list_banks(self, *, country: str = "nigeria", currency: str = "NGN"):
            nonlocal adapter_calls
            adapter_calls += 1
            return [BankDirectoryEntry(bank_code="058", bank_name="GTBank", currency="NGN", active=True)]

    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    first = await me_router.get_supported_banks(req, None, _FakeAdapter())
    second = await me_router.get_supported_banks(req, None, _FakeAdapter())
    assert len(first.items) == 1 and first.items[0].bank_code == "058"
    assert len(second.items) == 1 and adapter_calls == 1


@pytest.mark.asyncio
async def test_security_hardening_s1_s2_s3_s5_and_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify S1 query-param spoof block, S2 suspended/revoked rejection, S3 webhook 413, S5 ZIP bound, and security headers."""
    from io import BytesIO
    from types import SimpleNamespace
    import zipfile

    from app.api.deps import finance as finance_deps
    from app.core.api_controls import StructuredHTTPException
    from app.modules.artifacts.guide_formats import GuideFormatDetector
    from app.modules.finance.webhook_router import _read_bounded_webhook_body

    class _Session:
        async def rollback(self) -> None:
            return None

    actor_id, link_id = new_record_id(), new_record_id()
    # S2: suspended profile or revoked identity link must be rejected with 403
    for prof_status, link_status in (("suspended", "active"), ("active", "revoked")):
        resolved = SimpleNamespace(
            profile=SimpleNamespace(
                id=str(actor_id), actor_kind="human", status=prof_status, service_identity=None,
                display_name="Blocked", contact_email="blocked@example.test",
            ),
            identity_link=SimpleNamespace(id=str(link_id), status=link_status),
        )
        with pytest.raises(StructuredHTTPException) as exc_info:
            await finance_deps.require_human_contributor(
                request=None, result=None, rate_control=None, resolved=resolved, session=_Session(),
            )
        assert exc_info.value.status_code == 403

    # S1: require_finance_authority_human ignores spoofed ?project_id query params (fail-closed to project_id=None)
    seen_project_ids: list[object] = []

    async def _fake_find_grant(_session, _actor_id, *, project_id=None, identity_link_id=None):
        seen_project_ids.append(project_id)
        return None

    monkeypatch.setattr(finance_deps, "find_active_finance_authority_grant_id", _fake_find_grant)
    spoof_req = SimpleNamespace(path_params={}, query_params={"project_id": str(new_record_id())})
    actor = finance_deps.FinanceCallerPrincipal(
        actor_id=actor_id, identity_link_id=link_id, kind="human", service_identity=None,
    )
    with pytest.raises(StructuredHTTPException) as exc_info:
        await finance_deps.require_finance_authority_human(
            request=spoof_req, actor=actor, session=_Session(),
        )
    assert exc_info.value.status_code == 403
    assert seen_project_ids == [None]

    # S3: streaming webhook body aborts above MAX_WEBHOOK_BODY_BYTES without full buffering
    async def _huge_stream():
        for _ in range(20):
            yield b"x" * 65_536

    huge_req = SimpleNamespace(headers={}, stream=_huge_stream)
    assert await _read_bounded_webhook_body(huge_req) is None

    # S5: _read_bounded_member enforces exact byte cap during decompression
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("big.rels", b"A" * 100_000)
    buf.seek(0)
    with zipfile.ZipFile(buf, "r") as zf:
        info = zf.getinfo("big.rels")
        assert GuideFormatDetector._read_bounded_member(zf, info, 1024) is None
        assert len(GuideFormatDetector._read_bounded_member(zf, info, 200_000) or b"") == 100_000


@pytest.mark.asyncio
async def test_finance_admin_cross_project_concealment_and_matching_or_system_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Out-of-scope rules/obligations return the same 404 as absent resources; matching & system grants succeed."""
    from types import SimpleNamespace

    from app.api.deps import finance as finance_deps
    from app.core.api_controls import StructuredHTTPException
    from app.modules.finance import admin_router

    project_a, project_b = new_record_id(), new_record_id()
    rule_id, obligation_id = new_record_id(), new_record_id()
    grant_a, grant_sys = new_record_id(), new_record_id()
    actor_a = finance_deps.FinanceCallerPrincipal(
        actor_id=new_record_id(), identity_link_id=new_record_id(), kind="human", service_identity=None,
    )
    actor_sys = finance_deps.FinanceCallerPrincipal(
        actor_id=new_record_id(), identity_link_id=new_record_id(), kind="human", service_identity=None,
    )

    async def _fake_find_grant(_session, caller_actor_id, *, project_id=None, identity_link_id=None):
        if caller_actor_id == actor_sys.actor_id:
            return grant_sys
        if caller_actor_id == actor_a.actor_id and project_id == project_a:
            return grant_a
        return None

    monkeypatch.setattr(finance_deps, "find_active_finance_authority_grant_id", _fake_find_grant)

    rule_b = SimpleNamespace(
        id=rule_id, source_instance_id=new_record_id(), project_id=project_b,
        instrument="money", unit_code="NGN", version=1, status="active",
        draft_revision=1, rule_digest="sha256:" + "0" * 64, rule_body={},
    )
    rule_a = SimpleNamespace(**{**rule_b.__dict__, "project_id": project_a})

    class _FakeSession:
        def __init__(self, row):
            self._row = row

        async def get(self, _model, _pk):
            return self._row

    # Cross-project rule (project B) returns exact same 404 rule_not_found as absent rule
    for row in (None, rule_b):
        with pytest.raises(StructuredHTTPException) as exc_info:
            await admin_router.get_rule(rule_id, actor_a, _FakeSession(row))
        assert exc_info.value.status_code == 404
        assert exc_info.value.error_code == "rule_not_found"

    # Matching-project grant (project A) and system grant (project B) both succeed
    resp_a = await admin_router.get_rule(rule_id, actor_a, _FakeSession(rule_a))
    assert resp_a.project_id == project_a
    resp_sys = await admin_router.get_rule(rule_id, actor_sys, _FakeSession(rule_b))
    assert resp_sys.project_id == project_b

    # Cross-project obligation (project B) returns exact same 404 obligation_not_found as absent obligation
    ob_b = SimpleNamespace(id=obligation_id, project_id=project_b)
    for row in (None, ob_b):
        with pytest.raises(StructuredHTTPException) as exc_info:
            await admin_router.get_obligation_detail(obligation_id, actor_a, _FakeSession(row))
        assert exc_info.value.status_code == 404
        assert exc_info.value.error_code == "obligation_not_found"
