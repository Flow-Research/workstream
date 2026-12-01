"""Public ART projection of pre-submission intake findings."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.modules.checkers.api.selected_pre_submit import SelectedPreSubmitExecutionFacts


def public_pre_submission_results(
    facts: SelectedPreSubmitExecutionFacts,
) -> list[dict[str, object]]:
    """Project one bounded PRE outcome for its authorized contributor.

    Rejected and admitted ZIP intake share this projection, so nonblocking
    findings (warnings, info, coverage gaps) stay visible when intake passes.
    It exposes intake feedback. Post-submission evaluation supplies evidence
    for policy-governed routing.
    """
    default = facts.workstream_default
    results: list[dict[str, object]] = [
        {
            "source": "workstream_default",
            "check_id": item.check_id,
            "status": item.status,
            "failure_code": item.failure_code,
            "finding_count": item.finding_count,
        }
        for item in default.checks
    ]
    results.extend(
        {
            "source": "workstream_default",
            "status": "warning",
            "warning_code": item.code,
        }
        for item in default.warnings
    )
    results.extend(
        {
            "source": "project_external_checker",
            "requirement_id": member.requirement_id,
            "registry_entry_id": str(member.registry_entry_id),
            "registry_entry_digest": member.registry_entry_digest,
            "status": member.result.verdict,
            "findings": [
                finding.model_dump(mode="json")
                for finding in member.result.findings
            ],
        }
        for member in facts.external_members
    )
    return results
