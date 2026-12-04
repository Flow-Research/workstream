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

