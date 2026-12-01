"""PROJECT sufficiency and submission-policy test prerequisites."""

from __future__ import annotations

from httpx import AsyncClient
from sqlalchemy import select

from app.db import session as db_session
from app.modules.projects.models import PreSubmitCheckerPolicy


def project_submission_artifact_policy_body(
    *,
    artifact_path: str = "outputs/answer.md",
    manifest_required: bool = True,
    artifact_hash_required: bool = True,
    rule_hash_required: bool = True,
    packaging: dict | None = None,
) -> dict:
    return {
        "required_artifacts": [
            {
                "key": "answer",
                "path": artifact_path,
                "hash_required": rule_hash_required,
                "required": True,
                "description": "Final answer artifact.",
            }
        ],
        "required_evidence": [
            {
                "key": "reasoning_trace",
                "label": "Reasoning trace",
                "hash_required": rule_hash_required,
                "required": True,
                "description": "Evidence that supports the answer.",
            }
        ],
        "forbidden_artifacts": [
            {
                "pattern": "*.tmp",
                "reason": "Temporary files are not reviewable.",
                "worker_facing_fix": "Remove temporary files before submission.",
            }
        ],
        "attestation_terms": ["project_specific_originality"],
        "manifest_required": manifest_required,
        "artifact_hash_required": artifact_hash_required,
        "artifact_hash_algorithm": "sha256",
        "allowed_storage_schemes": ["local", "s3", "r2"],
        "maximum_file_size_bytes": 1_000_000,
        "maximum_package_size_bytes": 5_000_000,
        "packaging": packaging if packaging is not None else {"package_required": False},
    }


async def approve_submission_artifact_policy(
    client: AsyncClient,
    project_id: str,
    guide_id: str,
    policy_id: str | None,
    *,
    pre_submit_attachments=None,
    post_submit_attachments=None,
) -> dict:
    """Approve explicit choices, or register the controlled fixture images when omitted."""
    from projects.guide_fixtures import read_guide_source_snapshot
    from projects.unified_policy_fixtures import (
        approve_unified_submission_policy, create_unified_submission_policy,
    )

    if pre_submit_attachments is None or post_submit_attachments is None:
        from tests.checkers.external.support import pre_registry_spec, post_registry_spec
        from tests.projects.guide_activation.source_fixtures import _prepare_human_attachments
        choices = await _prepare_human_attachments(
            db_session.get_session_factory(), project_id,
            pre_registry_spec() if pre_submit_attachments is None else None,
            post_registry_spec() if post_submit_attachments is None else None,
            None, None,
        )
        if pre_submit_attachments is None:
            pre_submit_attachments = choices["pre_submit_attachments"]
        if post_submit_attachments is None:
            post_submit_attachments = choices["post_submit_attachments"]

    if policy_id is None:
        snapshot = await read_guide_source_snapshot(project_id, guide_id)
        policy = await create_unified_submission_policy(snapshot["id"])
        policy_id = policy["id"]
    return await approve_unified_submission_policy(
        project_id, guide_id, policy_id,
        pre_submit_attachments=pre_submit_attachments,
        post_submit_attachments=post_submit_attachments,
    )


async def load_pre_submit_checker_policy(effective_policy: dict) -> dict:
    """Load the compiled project pre-submit checker policy for an effective policy."""
    async with db_session.get_session_factory()() as session:
        pre_submit_checker_policy = await session.scalar(
            select(PreSubmitCheckerPolicy).where(
                PreSubmitCheckerPolicy.effective_policy_id == effective_policy["id"]
            )
        )
        assert pre_submit_checker_policy is not None
        return {
            "id": pre_submit_checker_policy.id,
            "effective_policy_id": pre_submit_checker_policy.effective_policy_id,
            "effective_policy_hash": pre_submit_checker_policy.effective_policy_hash,
            "lifecycle_status": pre_submit_checker_policy.lifecycle_status,
            "compiler_version": pre_submit_checker_policy.compiler_version,
            "compiled_bundle": pre_submit_checker_policy.compiled_bundle,
            "compiled_bundle_hash": pre_submit_checker_policy.compiled_bundle_hash,
            "checker_names": pre_submit_checker_policy.checker_names,
            "checker_configs": pre_submit_checker_policy.checker_configs,
        }
