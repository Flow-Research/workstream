"""Focused tests for strict runner-cache, input_schema requirement_id, and activation validation."""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.adapters.checkers import probe_runner_image_digests
from app.adapters.checkers.external_service import RemoteTlsExternalCheckerAdapter
from app.adapters.runner import RunnerImage, RunnerPlacement, RunnerReadiness
from app.core.identifiers import new_record_id
from app.core.runner_endpoints import ExternalRunnerEndpoint
from app.interfaces.external_checker_execution import ExternalCheckerServiceHealth
from app.modules.checkers.api.external import (
    ExternalCheckerImageNotCached,
    ExternalCheckerRegistrationAuthorityReceipt,
    ExternalCheckerRegistrationCommand,
    ExternalCheckerRegistryEntry,
    ExternalCheckerRegistrySpec,
    ExternalCheckerRegistryUnavailable,
    ExternalCheckerResourceLimits,
    ExternalCheckerSchema,
    external_checker_json_hash,
)
from app.modules.checkers.api.external_policy import (
    ExternalCheckerImageAttachment,
    ExternalCheckerPolicyCompileRequest,
    ExternalCheckerPolicyError,
    compile_external_checker_policy_bundle,
)
from app.modules.checkers.external_registry import ExternalCheckerRegistryService
from app.modules.projects.api.guide_activation import (
    GuideActivationCondition,
    _UNMET_MESSAGES,
)
from app.modules.projects.guide_activation.service import GuideActivationService
from workstream_external_services import ExternalServiceUnavailableError


DIGEST_A = "sha256:" + "a" * 64
DIGEST_B = "sha256:" + "b" * 64
DIGEST_C = "sha256:" + "c" * 64
CONFIG_A = "sha256:" + "1" * 64
CONFIG_B = "sha256:" + "2" * 64


def _schema(schema_id: str, document: dict) -> ExternalCheckerSchema:
    return ExternalCheckerSchema(
        schema_id=schema_id,
        schema_version="v1",
        document=document,
        schema_sha256=external_checker_json_hash(document),
    )


def _entry(
    *,
    phase: str,
    image_digest: str = DIGEST_A,
    input_document: dict | None = None,
    config_document: dict | None = None,
) -> ExternalCheckerRegistryEntry:
    spec = ExternalCheckerRegistrySpec(
        capability_id="terminal.incident_summary",
        capability_version="v1",
        phase=phase,
        image_digest=image_digest,
        configuration_schema=_schema(
            "checker.configuration",
            config_document
            if config_document is not None
            else {"type": "object", "additionalProperties": False},
        ),
        input_schema=_schema(
            f"external_checker_{phase}_input",
            input_document if input_document is not None else {"type": "object"},
        ),
        output_schema=_schema("external_checker_result", {"type": "object"}),
        resources=ExternalCheckerResourceLimits(
            cpu_millis=500,
            memory_bytes=128 * 1024 * 1024,
            deadline_ms=30_000,
            maximum_output_bytes=32_768,
        ),
    )
    return ExternalCheckerRegistryEntry(
        registry_entry_id=new_record_id(),
        entry_digest=spec.spec_digest,
        registration_operation_id=uuid4(),
        registered_by_actor_profile_id=new_record_id(),
        authorization_decision_event_id=new_record_id(),
        created_at=datetime.now(UTC),
        **spec.model_dump(),
    )


class _StubRegistry:
    def __init__(self, *entries: ExternalCheckerRegistryEntry) -> None:
        self._by_key = {(e.registry_entry_id, e.entry_digest): e for e in entries}

    async def read_exact(self, entry_id, entry_digest):
        key = (entry_id, entry_digest)
        if key not in self._by_key:
            raise ExternalCheckerRegistryUnavailable("missing")
        return self._by_key[key]


def _make_placement(server_name: str, images: list[tuple[str, str]], *, draining: bool = False) -> RunnerPlacement:
    endpoint = ExternalRunnerEndpoint(
        host="127.0.0.1",
        port=9443,
        server_name=server_name,
        config_sha256="sha256:" + "d" * 64,
    )
    health = ExternalCheckerServiceHealth(
        operating_system="linux",
        architecture="amd64",
        runtime="smolvm",
        isolation_mode="smol-microvm",
        cached_platform_manifests=len(images),
        sandbox_uid=10001,
        sandbox_gid=10001,
    )
    readiness = RunnerReadiness(
        protocol_version="external_checker_service.v1",
        operation="placement",
        config_sha256=endpoint.config_sha256,
        epoch="e" * 64,
        health=health,
        draining=draining,
        drained=False,
        fits_admission=None,
        images=tuple(
            RunnerImage(platform_manifest_digest=d, config_image_id=c)
            for d, c in images
        ),
        pre=None,
        intake=None,
        callback_relay=False,
        trial_authority_manifest_sha256=None,
    )
    return RunnerPlacement(endpoint=endpoint, readiness=readiness)


@pytest.mark.asyncio
async def test_runner_inventory_deduplicates_healthy_runners_and_fails_when_empty():
    p1 = _make_placement("runner-1.internal", [(DIGEST_B, CONFIG_B), (DIGEST_A, CONFIG_A)])
    p2 = _make_placement("runner-2.internal", [(DIGEST_A, CONFIG_A)])

    adapter = object.__new__(RemoteTlsExternalCheckerAdapter)
    adapter._identity = SimpleNamespace(capability_key="external_checker", provider_key="remote_tls")
    adapter._transport = SimpleNamespace(probe_all=AsyncMock(return_value=(p1, p2)))

    snapshot = await adapter.runner_inventory()
    assert snapshot.healthy_runners == 2
    assert snapshot.runtime == "smolvm"
    assert snapshot.isolation_mode == "smol-microvm"
    assert [img.platform_manifest_digest for img in snapshot.images] == [DIGEST_A, DIGEST_B]
    assert snapshot.digests == frozenset({DIGEST_A, DIGEST_B})

    adapter._transport = SimpleNamespace(probe_all=AsyncMock(return_value=()))
    with pytest.raises(ExternalServiceUnavailableError):
        await adapter.runner_inventory()


@pytest.mark.asyncio
async def test_probe_runner_image_digests_returns_none_when_unconfigured():
    settings = SimpleNamespace(external_runner_endpoints=None)
    digests, unavailable = await probe_runner_image_digests(settings)
    assert digests is None
    assert unavailable is False


@pytest.mark.asyncio
async def test_compile_policy_enforces_input_schema_requirement_id_and_runner_cache():
    pre = _entry(
        phase="pre_submit",
        image_digest=DIGEST_A,
        input_document={
            "type": "object",
            "properties": {"requirement_id": {"const": "terminal.pre.incident_summary_layout"}},
            "required": ["requirement_id"],
        },
    )
    post = _entry(
        phase="post_submit",
        image_digest=DIGEST_B,
        input_document={
            "type": "object",
            "properties": {"requirement_id": {"const": "terminal.post.incident_summary_counts"}},
            "required": ["requirement_id"],
        },
    )
    registry = _StubRegistry(pre, post)

    # 1. Mismatched requirement_id fails closed at compile/approve-pre time.
    bad_req = ExternalCheckerPolicyCompileRequest(
        pre_submit_attachments=(
            ExternalCheckerImageAttachment(
                requirement_id="incident_summary_layout",
                registry_entry_id=pre.registry_entry_id,
                registry_entry_digest=pre.entry_digest,
                configuration={},
            ),
        ),
        post_submit_attachments=(
            ExternalCheckerImageAttachment(
                requirement_id="terminal.post.incident_summary_counts",
                registry_entry_id=post.registry_entry_id,
                registry_entry_digest=post.entry_digest,
                configuration={},
            ),
        ),
    )
    with pytest.raises(ExternalCheckerPolicyError, match="requirement_id"):
        await compile_external_checker_policy_bundle(bad_req, registry)

    # 2. Exact requirement_id passes when cached digests include both images.
    good_req = ExternalCheckerPolicyCompileRequest(
        pre_submit_attachments=(
            ExternalCheckerImageAttachment(
                requirement_id="terminal.pre.incident_summary_layout",
                registry_entry_id=pre.registry_entry_id,
                registry_entry_digest=pre.entry_digest,
                configuration={},
            ),
        ),
        post_submit_attachments=(
            ExternalCheckerImageAttachment(
                requirement_id="terminal.post.incident_summary_counts",
                registry_entry_id=post.registry_entry_id,
                registry_entry_digest=post.entry_digest,
                configuration={},
            ),
        ),
    )
    compiled = await compile_external_checker_policy_bundle(
        good_req,
        registry,
        cached_image_digests=frozenset({DIGEST_A, DIGEST_B}),
    )
    assert compiled.pre_submit.entries[0].requirement_id == "terminal.pre.incident_summary_layout"
    assert compiled.post_submit.entries[0].requirement_id == "terminal.post.incident_summary_counts"

    # 3. Uncached image fails closed.
    with pytest.raises(ExternalCheckerPolicyError, match="not cached"):
        await compile_external_checker_policy_bundle(
            good_req,
            registry,
            cached_image_digests=frozenset({DIGEST_A}),
        )

    # 4. Unavailable runner fails closed.
    with pytest.raises(ExternalCheckerPolicyError, match="unavailable"):
        await compile_external_checker_policy_bundle(
            good_req,
            registry,
            runner_unavailable=True,
        )


def test_incident_summary_example_registry_constrains_requirement_id():
    repo_root = Path(__file__).resolve().parents[4]
    spec = importlib.util.spec_from_file_location(
        "incident_summary_registry",
        repo_root / "examples" / "incident_summary" / "registry.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    pre_spec = module.registry_spec("pre", DIGEST_A)
    post_spec = module.registry_spec("post", DIGEST_A)
    assert (
        pre_spec.input_schema.document["properties"]["requirement_id"]["const"]
        == "terminal.pre.incident_summary_layout"
    )
    assert (
        post_spec.input_schema.document["properties"]["requirement_id"]["const"]
        == "terminal.post.incident_summary_counts"
    )


@pytest.mark.asyncio
async def test_registry_service_rejects_uncached_and_unavailable_before_persist():
    actor_id = new_record_id()
    spec = ExternalCheckerRegistrySpec(
        capability_id="terminal.incident_summary",
        capability_version="v1",
        phase="pre_submit",
        image_digest=DIGEST_C,
        configuration_schema=_schema("checker.configuration", {"type": "object"}),
        input_schema=_schema("external_checker_pre_submit_input", {"type": "object"}),
        output_schema=_schema("external_checker_result", {"type": "object"}),
        resources=ExternalCheckerResourceLimits(
            cpu_millis=500,
            memory_bytes=128 * 1024 * 1024,
            deadline_ms=30_000,
            maximum_output_bytes=32_768,
        ),
    )
    command = ExternalCheckerRegistrationCommand(
        actor_profile_id=actor_id,
        operation_id=uuid4(),
        spec=spec,
    )

    class _FakeSession:
        def __init__(self):
            self.sync_session = SimpleNamespace(
                get_transaction=lambda: SimpleNamespace(is_active=True)
            )

        def in_nested_transaction(self):
            return False

    class _FakeAuthority:
        async def prepare_registration(self, preparation):
            return object()

        async def consume_registration(self, prepared, preparation, facts):
            return ExternalCheckerRegistrationAuthorityReceipt(
                actor_profile_id=actor_id,
                authorization_decision_event_id=new_record_id(),
            )

        def close_registration(self, prepared):
            return None

    service = ExternalCheckerRegistryService(_FakeSession(), _FakeAuthority())
    service._repository = SimpleNamespace(
        lock_registration_scopes=AsyncMock(),
        by_operation=AsyncMock(return_value=None),
        by_identity=AsyncMock(return_value=None),
        add=AsyncMock(),
    )

    with pytest.raises(ExternalCheckerImageNotCached):
        await service.register(command, cached_image_digests=frozenset({DIGEST_A}))
    service._repository.add.assert_not_awaited()

    with pytest.raises(ExternalCheckerRegistryUnavailable):
        await service.register(command, runner_unavailable=True)
    service._repository.add.assert_not_awaited()


def test_guide_activation_unmet_reasons_cover_runner_validation():
    for reason in ("checker_image_not_cached", "checker_runner_unavailable"):
        assert reason in _UNMET_MESSAGES
        cond = GuideActivationCondition(
            code="approval_blocked", reason=reason, message=_UNMET_MESSAGES[reason]
        )
        assert cond.reason == reason
        assert cond.code == "approval_blocked"


@pytest.mark.asyncio
async def test_guide_activation_readiness_checks_runner_cached_digests(monkeypatch):
    from app.modules.projects.guide_activation.service import _ActivationConditions
    from app.modules.projects.service import ProjectService

    pre = _entry(phase="pre_submit", image_digest=DIGEST_A)
    post = _entry(phase="post_submit", image_digest=DIGEST_B)
    registry = _StubRegistry(pre, post)
    compiled = await compile_external_checker_policy_bundle(
        ExternalCheckerPolicyCompileRequest(
            pre_submit_attachments=(
                ExternalCheckerImageAttachment(
                    requirement_id="pre.check",
                    registry_entry_id=pre.registry_entry_id,
                    registry_entry_digest=pre.entry_digest,
                    configuration={},
                ),
            ),
            post_submit_attachments=(
                ExternalCheckerImageAttachment(
                    requirement_id="post.check",
                    registry_entry_id=post.registry_entry_id,
                    registry_entry_digest=post.entry_digest,
                    configuration={},
                ),
            ),
        ),
        registry,
    )
    project_id = str(new_record_id())
    locked = SimpleNamespace(
        view=SimpleNamespace(
            guide=SimpleNamespace(project_id=project_id),
            snapshot=object(),
            report=object(),
            policy=object(),
            approval_custody=SimpleNamespace(
                operation=SimpleNamespace(
                    effective_pre_submit_plan=compiled.model_dump(mode="json")
                ),
                pre=SimpleNamespace(
                    compiled_bundle=compiled.pre_submit.model_dump(mode="json")
                ),
                effective=object(),
            ),
        )
    )
    monkeypatch.setattr(ProjectService, "validate_activation_ready", lambda *a, **kw: None)

    svc = GuideActivationService(
        session=SimpleNamespace(),
        contribution=SimpleNamespace(),
        registry=registry,
    )

    # 1. Missing POST digest -> checker_image_not_cached
    c1 = _ActivationConditions(collect=True)
    await svc._readiness(
        c1, locked, object(), object(), object(), object(),
        cached_image_digests=frozenset({DIGEST_A}),
        runner_unavailable=False,
    )
    assert [u.reason for u in c1.unmet] == ["checker_image_not_cached"]

    # 2. Runner unavailable -> checker_runner_unavailable
    c2 = _ActivationConditions(collect=True)
    await svc._readiness(
        c2, locked, object(), object(), object(), object(),
        cached_image_digests=None,
        runner_unavailable=True,
    )
    assert [u.reason for u in c2.unmet] == ["checker_runner_unavailable"]

    # 3. Both digests cached -> zero unmet conditions
    c3 = _ActivationConditions(collect=True)
    await svc._readiness(
        c3, locked, object(), object(), object(), object(),
        cached_image_digests=frozenset({DIGEST_A, DIGEST_B}),
        runner_unavailable=False,
    )
    assert c3.unmet == []

    # 4. activate path (collect=False) raises GuideProposalError("approval_blocked") immediately
    from app.modules.projects.api.guide_proposals import GuideProposalError

    with pytest.raises(GuideProposalError) as exc_not_cached:
        await svc._readiness(
            _ActivationConditions(collect=False),
            locked, object(), object(), object(), object(),
            cached_image_digests=frozenset({DIGEST_A}),
            runner_unavailable=False,
        )
    assert exc_not_cached.value.code == "approval_blocked"

    with pytest.raises(GuideProposalError) as exc_unavailable:
        await svc._readiness(
            _ActivationConditions(collect=False),
            locked, object(), object(), object(), object(),
            cached_image_digests=None,
            runner_unavailable=True,
        )
    assert exc_unavailable.value.code == "approval_blocked"


@pytest.mark.asyncio
async def test_runner_transport_probe_all_filters_draining_unreachable_and_fits_admission(monkeypatch):
    from app.adapters.runner import RunnerTransport

    ep_ok = ExternalRunnerEndpoint(
        host="127.0.0.1", port=9443, server_name="ok.internal", config_sha256="sha256:" + "d" * 64
    )
    ep_drain = ExternalRunnerEndpoint(
        host="127.0.0.1", port=9444, server_name="drain.internal", config_sha256="sha256:" + "d" * 64
    )
    ep_down = ExternalRunnerEndpoint(
        host="127.0.0.1", port=9445, server_name="down.internal", config_sha256="sha256:" + "d" * 64
    )
    ep_full = ExternalRunnerEndpoint(
        host="127.0.0.1", port=9446, server_name="full.internal", config_sha256="sha256:" + "d" * 64
    )

    p_ok = _make_placement("ok.internal", [(DIGEST_A, CONFIG_A)], draining=False)
    p_drain = _make_placement("drain.internal", [(DIGEST_B, CONFIG_B)], draining=True)
    p_full_readiness = p_ok.readiness.model_copy(update={"fits_admission": False})
    p_full = RunnerPlacement(endpoint=ep_full, readiness=p_full_readiness)
    p_ok_demand = RunnerPlacement(
        endpoint=ep_ok, readiness=p_ok.readiness.model_copy(update={"fits_admission": True})
    )

    transport = object.__new__(RunnerTransport)
    object.__setattr__(
        transport, "endpoints", SimpleNamespace(root=(ep_ok, ep_drain, ep_down, ep_full))
    )

    async def fake_probe(self, endpoint, *, demand=None):
        if endpoint.server_name == "down.internal":
            return None
        if endpoint.server_name == "drain.internal":
            return p_drain
        if endpoint.server_name == "full.internal":
            return p_full if demand is not None else p_ok
        return p_ok_demand if demand is not None else p_ok

    monkeypatch.setattr(RunnerTransport, "probe", fake_probe)

    # Without demand: skips unreachable and draining
    res_no_demand = await transport.probe_all(demand=None)
    assert len(res_no_demand) == 2
    assert all(not p.readiness.draining for p in res_no_demand)

    # With demand: also filters fits_admission=False
    res_demand = await transport.probe_all(demand={"slots": 1})
    assert len(res_demand) == 1
    assert res_demand[0].endpoint.server_name == "ok.internal"


@pytest.mark.asyncio
async def test_probe_runner_image_digests_configured_healthy_and_unavailable(monkeypatch):
    from app.adapters import checkers as checkers_adapter
    from app.interfaces.external_checker_execution import (
        RunnerCachedImage,
        RunnerInventorySnapshot,
    )

    snap = RunnerInventorySnapshot(
        operating_system="linux",
        architecture="amd64",
        runtime="smolvm",
        isolation_mode="smol-microvm",
        healthy_runners=1,
        images=(RunnerCachedImage(platform_manifest_digest=DIGEST_A, config_image_id=CONFIG_A),),
    )

    class _OkInv:
        async def runner_inventory(self):
            return snap

    class _DownInv:
        async def runner_inventory(self):
            raise ExternalServiceUnavailableError(SimpleNamespace())

    monkeypatch.setattr(checkers_adapter, "configured_runner_inventory", lambda _s: _OkInv())
    digests, unavailable = await probe_runner_image_digests(SimpleNamespace())
    assert digests == frozenset({DIGEST_A})
    assert unavailable is False

    monkeypatch.setattr(checkers_adapter, "configured_runner_inventory", lambda _s: _DownInv())
    digests, unavailable = await probe_runner_image_digests(SimpleNamespace())
    assert digests is None
    assert unavailable is True


@pytest.mark.asyncio
async def test_compile_policy_requirement_id_supports_local_ref_and_rejects_boolean_false():
    # 1. Valid local $ref to $defs resolves cleanly (no PointerToNowhere crash)
    pre_ref = _entry(
        phase="pre_submit",
        image_digest=DIGEST_A,
        input_document={
            "type": "object",
            "$defs": {"req_id": {"const": "terminal.pre.ref_check"}},
            "properties": {"requirement_id": {"$ref": "#/$defs/req_id"}},
            "required": ["requirement_id"],
        },
    )
    post_open = _entry(phase="post_submit", image_digest=DIGEST_B)
    registry = _StubRegistry(pre_ref, post_open)

    # Matching local $ref passes
    compiled = await compile_external_checker_policy_bundle(
        ExternalCheckerPolicyCompileRequest(
            pre_submit_attachments=(
                ExternalCheckerImageAttachment(
                    requirement_id="terminal.pre.ref_check",
                    registry_entry_id=pre_ref.registry_entry_id,
                    registry_entry_digest=pre_ref.entry_digest,
                    configuration={},
                ),
            ),
            post_submit_attachments=(
                ExternalCheckerImageAttachment(
                    requirement_id="post.any",
                    registry_entry_id=post_open.registry_entry_id,
                    registry_entry_digest=post_open.entry_digest,
                    configuration={},
                ),
            ),
        ),
        registry,
    )
    assert compiled.pre_submit.entries[0].requirement_id == "terminal.pre.ref_check"

    # Mismatched local $ref fails closed with ExternalCheckerPolicyError (not 500)
    with pytest.raises(ExternalCheckerPolicyError, match="requirement_id"):
        await compile_external_checker_policy_bundle(
            ExternalCheckerPolicyCompileRequest(
                pre_submit_attachments=(
                    ExternalCheckerImageAttachment(
                        requirement_id="terminal.pre.wrong",
                        registry_entry_id=pre_ref.registry_entry_id,
                        registry_entry_digest=pre_ref.entry_digest,
                        configuration={},
                    ),
                ),
                post_submit_attachments=(
                    ExternalCheckerImageAttachment(
                        requirement_id="post.any",
                        registry_entry_id=post_open.registry_entry_id,
                        registry_entry_digest=post_open.entry_digest,
                        configuration={},
                    ),
                ),
            ),
            registry,
        )

    # 2. Boolean `false` subschema for requirement_id fails closed
    pre_false = _entry(
        phase="pre_submit",
        image_digest=DIGEST_A,
        input_document={
            "type": "object",
            "properties": {"requirement_id": False},
        },
    )
    with pytest.raises(ExternalCheckerPolicyError, match="requirement_id"):
        await compile_external_checker_policy_bundle(
            ExternalCheckerPolicyCompileRequest(
                pre_submit_attachments=(
                    ExternalCheckerImageAttachment(
                        requirement_id="terminal.pre.any",
                        registry_entry_id=pre_false.registry_entry_id,
                        registry_entry_digest=pre_false.entry_digest,
                        configuration={},
                    ),
                ),
                post_submit_attachments=(
                    ExternalCheckerImageAttachment(
                        requirement_id="post.any",
                        registry_entry_id=post_open.registry_entry_id,
                        registry_entry_digest=post_open.entry_digest,
                        configuration={},
                    ),
                ),
            ),
            _StubRegistry(pre_false, post_open),
        )


@pytest.mark.asyncio
async def test_registry_service_allows_cached_new_entry_and_idempotent_replay_when_runner_down():
    from app.modules.checkers.api.external import external_checker_registration_request_digest

    actor_id = new_record_id()
    op_id = uuid4()
    spec = ExternalCheckerRegistrySpec(
        capability_id="terminal.incident_summary",
        capability_version="v1",
        phase="pre_submit",
        image_digest=DIGEST_A,
        configuration_schema=_schema("checker.configuration", {"type": "object"}),
        input_schema=_schema("external_checker_pre_submit_input", {"type": "object"}),
        output_schema=_schema("external_checker_result", {"type": "object"}),
        resources=ExternalCheckerResourceLimits(
            cpu_millis=500,
            memory_bytes=128 * 1024 * 1024,
            deadline_ms=30_000,
            maximum_output_bytes=32_768,
        ),
    )
    command = ExternalCheckerRegistrationCommand(
        actor_profile_id=actor_id, operation_id=op_id, spec=spec
    )

    class _FakeSession:
        def __init__(self):
            self.sync_session = SimpleNamespace(
                get_transaction=lambda: SimpleNamespace(is_active=True)
            )

        def in_nested_transaction(self):
            return False

    class _FakeAuthority:
        async def prepare_registration(self, preparation):
            return object()

        async def consume_registration(self, prepared, preparation, facts):
            return ExternalCheckerRegistrationAuthorityReceipt(
                actor_profile_id=actor_id,
                authorization_decision_event_id=new_record_id(),
            )

        def close_registration(self, prepared):
            return None

    # 1. New registration with cached digest succeeds and calls add()
    added_rows = []

    async def fake_add(row):
        row.created_at = datetime.now(UTC)
        added_rows.append(row)

    svc = ExternalCheckerRegistryService(_FakeSession(), _FakeAuthority())
    svc._repository = SimpleNamespace(
        lock_registration_scopes=AsyncMock(),
        by_operation=AsyncMock(return_value=None),
        by_identity=AsyncMock(return_value=None),
        add=AsyncMock(side_effect=fake_add),
    )
    entry = await svc.register(command, cached_image_digests=frozenset({DIGEST_A}))
    assert entry.image_digest == DIGEST_A
    svc._repository.add.assert_awaited_once()

    # 2. Exact idempotent replay succeeds even when runner_unavailable=True
    existing_row = added_rows[0]
    existing_row.request_digest = external_checker_registration_request_digest(
        command, existing_row.id
    )
    svc_replay = ExternalCheckerRegistryService(_FakeSession(), _FakeAuthority())
    svc_replay._repository = SimpleNamespace(
        lock_registration_scopes=AsyncMock(),
        by_operation=AsyncMock(return_value=existing_row),
        by_identity=AsyncMock(return_value=existing_row),
        add=AsyncMock(),
    )
    replayed = await svc_replay.register(
        command, cached_image_digests=None, runner_unavailable=True
    )
    assert replayed.registry_entry_id == entry.registry_entry_id
    svc_replay._repository.add.assert_not_awaited()


@pytest.mark.asyncio
async def test_registry_http_error_and_runner_images_endpoint_authorization(monkeypatch):
    from contextlib import asynccontextmanager
    from app.api.deps import checker_registry as dep
    from app.core.api_controls import StructuredHTTPException
    from app.interfaces.external_checker_execution import (
        RunnerCachedImage,
        RunnerInventorySnapshot,
    )
    from app.modules.checkers.api import ExternalCheckerRegistryAuthorizationDenied

    # Verify HTTP error envelope mapping for 422 and 503
    err_422 = dep.registry_http_error(422)
    assert err_422.status_code == 422
    assert err_422.error_code == "external_checker_image_not_cached"
    assert err_422.retryable is False

    err_503 = dep.registry_http_error(503)
    assert err_503.status_code == 503
    assert err_503.retryable is True

    actor_id = new_record_id()
    req_id = str(uuid4())
    corr_id = str(uuid4())
    req = SimpleNamespace(
        headers={},
        method="GET",
        scope={"state": {"request_id": req_id, "correlation_id": corr_id}},
        state=SimpleNamespace(request_id=req_id, correlation_id=corr_id),
        app=SimpleNamespace(state=SimpleNamespace(settings=SimpleNamespace(external_runner_endpoints=None))),
    )
    resolved = SimpleNamespace(actor_profile_id=actor_id)
    monkeypatch.setattr(
        dep,
        "_authorization_context",
        lambda _r, _req_id, _corr_id: SimpleNamespace(actor_profile_id=actor_id),
    )

    class _FakeSession:
        def __init__(self):
            self._in_tx = False
            self.committed = 0
            self.rolled_back = 0

        def in_transaction(self):
            return self._in_tx

        @asynccontextmanager
        async def begin(self):
            self._in_tx = True
            try:
                yield
            finally:
                self._in_tx = False

        async def commit(self):
            self.committed += 1
            self._in_tx = False

        async def rollback(self):
            self.rolled_back += 1
            self._in_tx = False

    # 1. Non-Operator gets concealed 404, denial is committed, and runner_inventory is NEVER called
    probe_called = False

    class _DenyAuth:
        async def prepare_read(self, _aid):
            return None

        async def authorize_read(self, _facts):
            raise ExternalCheckerRegistryAuthorizationDenied("denied")

    def _fail_if_probed(_settings):
        nonlocal probe_called
        probe_called = True
        raise AssertionError("runner must not be probed for unauthorized caller")

    monkeypatch.setattr(dep, "checker_registry_authorization", lambda _s, _c: _DenyAuth())
    monkeypatch.setattr(dep, "configured_runner_inventory", _fail_if_probed)
    deny_session = _FakeSession()
    with pytest.raises(StructuredHTTPException) as deny_exc:
        await dep.read_authorized_runner_images(req, resolved, deny_session)
    assert deny_exc.value.status_code == 404
    assert deny_session.committed == 1
    assert probe_called is False

    # 2. Authorized Operator with unconfigured runner -> configured=False
    class _AllowAuth:
        async def prepare_read(self, _aid):
            return None

        async def authorize_read(self, _facts):
            return None

    monkeypatch.setattr(dep, "checker_registry_authorization", lambda _s, _c: _AllowAuth())
    monkeypatch.setattr(dep, "configured_runner_inventory", lambda _s: None)
    unconf_session = _FakeSession()
    resp_unconf = await dep.read_authorized_runner_images(req, resolved, unconf_session)
    assert resp_unconf.configured is False
    assert resp_unconf.images == ()
    assert unconf_session.committed == 1
    assert unconf_session.in_transaction() is False

    # 3. Authorized Operator with healthy configured runner -> 200 with images (tx closed before probe!)
    snap = RunnerInventorySnapshot(
        operating_system="linux",
        architecture="amd64",
        runtime="smolvm",
        isolation_mode="smol-microvm",
        healthy_runners=1,
        images=(RunnerCachedImage(platform_manifest_digest=DIGEST_A, config_image_id=CONFIG_A),),
    )
    ok_session = _FakeSession()

    class _TxCheckingInv:
        async def runner_inventory(self):
            assert ok_session.in_transaction() is False
            return snap

    monkeypatch.setattr(dep, "configured_runner_inventory", lambda _s: _TxCheckingInv())
    resp_ok = await dep.read_authorized_runner_images(req, resolved, ok_session)
    assert resp_ok.configured is True
    assert resp_ok.healthy_runners == 1
    assert resp_ok.runtime == "smolvm"
    assert len(resp_ok.images) == 1
    assert resp_ok.images[0].platform_manifest_digest == DIGEST_A

    # 4. Authorized Operator with unavailable runner -> 503 retryable=True
    class _DownInv:
        async def runner_inventory(self):
            raise ExternalServiceUnavailableError(SimpleNamespace())

    monkeypatch.setattr(dep, "configured_runner_inventory", lambda _s: _DownInv())
    with pytest.raises(StructuredHTTPException) as down_exc:
        await dep.read_authorized_runner_images(req, resolved, _FakeSession())
    assert down_exc.value.status_code == 503
    assert down_exc.value.retryable is True


@pytest.mark.asyncio
async def test_project_guide_read_operation_rolls_back_and_forwards_runner_digests(monkeypatch):
    from app.adapters import checkers as checkers_adapter
    from app.api.deps.project_guide_reads import ProjectGuideReadOperation

    events: list[str] = []
    forwarded: dict = {}

    class _FakeRunner:
        async def rollback(self):
            events.append("rollback")

        def request(self, *a, **kw):
            return SimpleNamespace()

        async def run(self, _req, fn, faults=()):
            events.append("run")
            return await fn(SimpleNamespace())

    class _FakeGuides:
        async def guide_in_project(self, _pid, _gid):
            return True

    class _FakeActivation:
        async def readiness(
            self, project_id, guide_id, *, contribution, cached_image_digests=None, runner_unavailable=False
        ):
            forwarded["digests"] = cached_image_digests
            forwarded["unavailable"] = runner_unavailable
            return SimpleNamespace(ready=True)

    async def _fake_probe(_settings):
        events.append("probe")
        return frozenset({DIGEST_A}), False

    monkeypatch.setattr(checkers_adapter, "probe_runner_image_digests", _fake_probe)

    op = ProjectGuideReadOperation(
        _FakeRunner(),
        guides=_FakeGuides(),
        activation=_FakeActivation(),
        contribution=SimpleNamespace(),
        documents=SimpleNamespace(),
        settings=SimpleNamespace(),
    )
    await op.activation_readiness(new_record_id(), new_record_id())
    assert events == ["rollback", "probe", "run"]
    assert forwarded == {"digests": frozenset({DIGEST_A}), "unavailable": False}


@pytest.mark.asyncio
async def test_get_registry_registration_builds_auth_context_before_rollback_and_probe(monkeypatch):
    from contextlib import asynccontextmanager
    from app.api.deps import checker_registry as dep

    events: list[str] = []
    actor_id = new_record_id()
    op_id = uuid4()
    req_id = str(uuid4())
    corr_id = str(uuid4())
    req = SimpleNamespace(
        headers={},
        method="POST",
        scope={"state": {"request_id": req_id, "correlation_id": corr_id}},
        state=SimpleNamespace(request_id=req_id, correlation_id=corr_id),
        app=SimpleNamespace(state=SimpleNamespace(settings=SimpleNamespace())),
    )

    class _FakeSession:
        def __init__(self):
            self._in_tx = False

        def in_transaction(self):
            return self._in_tx

        @asynccontextmanager
        async def begin(self):
            events.append("begin")
            self._in_tx = True
            try:
                yield
            finally:
                self._in_tx = False

        async def rollback(self):
            events.append("rollback")
            self._in_tx = False

    def _fake_ctx(_resolved, _req_id, _op_id):
        events.append("auth_context")
        return SimpleNamespace(actor_profile_id=actor_id)

    async def _fake_probe(_settings):
        events.append("probe")
        return frozenset({DIGEST_A}), False

    monkeypatch.setattr(dep, "_authorization_context", _fake_ctx)
    monkeypatch.setattr(dep, "probe_runner_image_digests", _fake_probe)
    monkeypatch.setattr(dep, "checker_registry_authorization", lambda _s, _c: SimpleNamespace())
    monkeypatch.setattr(dep, "external_checker_registry_service", lambda _s, _a: SimpleNamespace())

    gen = dep.get_registry_registration(req, op_id, SimpleNamespace(), _FakeSession())
    operation = await anext(gen)
    assert operation.actor_profile_id == actor_id
    assert operation.cached_image_digests == frozenset({DIGEST_A})
    assert operation.runner_unavailable is False
    # Context MUST be captured before rollback/probe so ORM actor attrs are never expired.
    assert events[:3] == ["auth_context", "rollback", "probe"]
    assert events.count("auth_context") == 1
    with pytest.raises(StopAsyncIteration):
        await anext(gen)



