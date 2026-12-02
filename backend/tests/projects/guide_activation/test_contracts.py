"""Reject incomplete or substituted activation commitments before owner access."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id
from app.adapters.projects.contribution_validation import GuideContributionPolicyValidation
from app.modules.contributions.api.validation import ContributionPolicyValidationPurpose
from app.modules.projects.api.guide_activation import (
    GuideActivationCommand,
    GuideActivationReceipt,
    GuideContributionPolicyFacts,
)
from app.modules.projects.api.guide_proposals import (
    GuideProposalTarget,
    GuideProposalApprovalReceipt,
    GuideProposalError,
    MissingCheckerCapability,
)
from app.modules.projects.api.post_policy import PostPolicyTarget
from tests.projects.guide_compilation.proposals.contract_support import HASH, target_values


@pytest.mark.parametrize("field,value", [
    ("requirement_id", "../private"),
    ("stage", "review"),
    ("title", ""),
    ("title", "x" * 1001),
    ("provider_coordinates", "private"),
])
def test_missing_capability_feedback_is_closed_and_bounded(field, value):
    values = dict(requirement_id="required.tests", stage="pre_submit", title="Required tests")
    values[field] = value
    with pytest.raises(ValidationError):
        MissingCheckerCapability(**values)


def test_missing_capabilities_cannot_be_attached_to_concealed_errors_or_exceed_bound():
    item = MissingCheckerCapability(
        requirement_id="required.tests", stage="pre_submit", title="Required tests"
    )
    for code, capabilities in (
        ("proposal_unavailable", (item,)),
        ("authority_unavailable", (item,)),
        ("approval_blocked", (item,) * 201),
    ):
        with pytest.raises(ValueError, match="invalid missing capability refusal"):
            GuideProposalError(code, missing_capabilities=capabilities)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", (
    "approval_blocked", "authority_unavailable", "proposal_unavailable", "foreign_project",
))
async def test_public_activation_refusal_projects_only_authorized_missing_capabilities(failure):
    from httpx import ASGITransport, AsyncClient
    from app.api.deps.authorization import enforce_human_authorization_read
    from app.api.deps.guide_activation import ActivationRequest, get_activation_request
    from app.main import create_app
    from app.modules.authorization.api import ActorIdentityFacts, ActorKind

    items = tuple(MissingCheckerCapability(
        requirement_id=f"required.{stage}", stage=stage, title=f"Required {stage} checker",
    ) for stage in ("pre_submit", "post_submit"))
    error = GuideProposalError(
        "proposal_unavailable" if failure == "foreign_project" else failure,
        missing_capabilities=items if failure == "approval_blocked" else (),
    )
    session = SimpleNamespace(commit=AsyncMock())
    service = SimpleNamespace(activate=AsyncMock(side_effect=error))
    actor = ActorIdentityFacts(
        actor_profile_id=uuid4(), identity_link_id=uuid4(), actor_kind=ActorKind.HUMAN,
    )
    async def dependency():
        return ActivationRequest(session, service, actor, uuid4())

    app = create_app()
    app.dependency_overrides[enforce_human_authorization_read] = lambda: None
    app.dependency_overrides[get_activation_request] = dependency
    command = GuideActivationCommand(**command_values())
    target = command.target.proposal
    project_id = uuid4() if failure == "foreign_project" else target.project_id
    path = f"/api/v1/projects/{project_id}/guides/{target.guide_id}/activate"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            path, json=command.model_dump(mode="json", exclude={"idempotency_key"}),
            headers={"Idempotency-Key": str(command.idempotency_key)},
        )
    expected_details = {
        "missing_capabilities": [item.model_dump(mode="json") for item in items]
    } if failure == "approval_blocked" else {}
    assert response.status_code == (409 if failure == "approval_blocked" else 404)
    assert response.json()["error"]["details"] == expected_details
    session.commit.assert_not_awaited()
    if failure == "foreign_project":
        service.activate.assert_not_awaited()
    else:
        service.activate.assert_awaited_once()


def command_values():
    proposal = GuideProposalTarget(**target_values())
    upstream = GuideProposalApprovalReceipt(
        operation_id=new_record_id(),
        target_digest=proposal.digest,
        artifact_policy_id=proposal.artifact_policy_id,
        effective_policy_id=new_record_id(),
        effective_policy_hash=HASH,
        pre_submit_policy_id=new_record_id(),
        pre_submit_bundle_hash=HASH,
        effective_pre_submit_plan_hash=HASH,
        acknowledged_warning_hashes=(),
    )
    target = PostPolicyTarget(
        proposal=proposal,
        upstream=upstream,
        upstream_output_digest=canonical_json_hash(upstream.model_dump(mode="json")),
        policy_id=new_record_id(),
        projection_operation_id=new_record_id(),
        policy_hash=HASH,
    )
    return dict(
        target=target,
        post_approval_operation_id=uuid4(),
        post_approval_output_digest=HASH,
        guide_mutation_generation=1,
        review=dict(policy_id=uuid4(), generation=1, policy_hash=HASH),
        revision=dict(policy_id=uuid4(), generation=1, policy_hash=HASH),
        contribution_policy_id=uuid4(),
        contribution_policy_version_id=uuid4(),
        expected_previous_active_guide_id=None,
        expected_previous_active_guide_generation=None,
        idempotency_key=uuid4(),
    )


@pytest.mark.parametrize("field", list(GuideActivationCommand.model_fields))
def test_every_activation_selector_must_be_explicit(field):
    values = command_values()
    del values[field]
    with pytest.raises(ValidationError):
        GuideActivationCommand(**values)


@pytest.mark.parametrize(
    "field,value",
    [
        ("guide_mutation_generation", 0),
        ("guide_mutation_generation", True),
        ("post_approval_output_digest", "bad"),
        ("expected_previous_active_guide_generation", 1),
        ("extra_field", "unsupported"),
    ],
)
def test_invalid_activation_values_reject(field, value):
    values = command_values()
    values[field] = value
    with pytest.raises(ValidationError):
        GuideActivationCommand(**values)


def test_cannot_supersede_self_but_can_name_retained_null_generation():
    values = command_values()
    values["expected_previous_active_guide_id"] = values["target"].proposal.guide_id
    with pytest.raises(ValidationError, match="own guide"):
        GuideActivationCommand(**values)
    values["expected_previous_active_guide_id"] = uuid4()
    assert GuideActivationCommand(**values).expected_previous_active_guide_generation is None


def receipt_values():
    command = GuideActivationCommand(**command_values())
    return dict(
        operation_id=new_record_id(),
        command=command,
        activation_generation=2,
        effective_at=datetime.now(UTC),
        prior_project_status="draft",
        contribution=GuideContributionPolicyFacts(
            project_id=command.target.proposal.project_id,
            contribution_policy_id=command.contribution_policy_id,
            contribution_policy_version_id=command.contribution_policy_version_id,
            purpose="guide_activation",
            version_number=1,
            rules_and_definitions_digest=HASH,
            adapter_binding_ids=(),
        ),
    )


@pytest.mark.parametrize(
    "field", ["project_id", "contribution_policy_id", "contribution_policy_version_id"]
)
def test_receipt_rejects_foreign_contribution_binding(field):
    values = receipt_values()
    values["contribution"] = values["contribution"].model_copy(update={field: uuid4()})
    with pytest.raises(ValidationError, match="binding mismatch"):
        GuideActivationReceipt(**values)


@pytest.mark.parametrize(
    "field,value", [("activation_generation", 3), ("effective_at", datetime(2026, 1, 1))]
)
def test_receipt_rejects_wrong_generation_or_naive_timestamp(field, value):
    values = receipt_values()
    values[field] = value
    with pytest.raises(ValidationError, match="binding mismatch"):
        GuideActivationReceipt(**values)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mismatch",
    [None, "project_id", "contribution_policy_id", "contribution_policy_version_id", "purpose"],
)
async def test_con_bridge_requires_exact_new_binding_purpose(mismatch):
    values = receipt_values()["contribution"]
    facts = SimpleNamespace(**values.model_dump(), purpose_unused=None)
    facts.purpose = ContributionPolicyValidationPurpose.GUIDE_ACTIVATION
    if mismatch:
        setattr(
            facts,
            mismatch,
            ContributionPolicyValidationPurpose.REVISION_ADOPTION
            if mismatch == "purpose"
            else uuid4(),
        )
    port = SimpleNamespace(validate_contribution_policy=AsyncMock(return_value=facts))
    bridge = GuideContributionPolicyValidation(port)
    if mismatch:
        with pytest.raises(ValueError, match="identity mismatch"):
            await bridge.validate_for_activation(
                values.project_id,
                values.contribution_policy_id,
                values.contribution_policy_version_id,
            )
    else:
        assert (
            await bridge.validate_for_activation(
                values.project_id,
                values.contribution_policy_id,
                values.contribution_policy_version_id,
            )
            == values
        )
    request = port.validate_contribution_policy.await_args.args[0]
    assert request.purpose is ContributionPolicyValidationPurpose.GUIDE_ACTIVATION
    assert request.project_id == values.project_id


async def test_manager_discovery_rejects_terms_from_another_published_version():
    from app.adapters.projects.contribution_validation import GuideContributionPolicyDiscovery
    from app.modules.contributions.api.published_selection import (
        PublishedContributionPolicySelection,
        PublishedContributionPolicyTerms,
    )

    project = uuid4()
    selection = PublishedContributionPolicySelection(
        project, uuid4(), uuid4(), PublishedContributionPolicyTerms(uuid4(), "unpaid", "unpaid")
    )
    discovery = GuideContributionPolicyDiscovery(SimpleNamespace(published_selection=AsyncMock(return_value=selection)))
    with pytest.raises(ValueError, match="terms version mismatch"):
        await discovery.published_selection(project)
