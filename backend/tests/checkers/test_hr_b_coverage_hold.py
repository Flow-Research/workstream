"""Unit tests for HR-B coverage-only hold message and Operator retry source contracts."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id
from app.modules.checkers.api.execution import (
    CheckerRetryDiscoverySource,
    CheckerRetrySource,
)
from app.modules.checkers.execution_results import RESULT_STATUS_MESSAGES


def test_coverage_incomplete_status_message_reports_operator_hold():
    assert RESULT_STATUS_MESSAGES["coverage_incomplete"] == (
        "Project checks could not complete evaluation. Operator recovery is pending.",
        None,
    )


def test_checker_retry_source_enforces_closed_retry_source_kind():
    common = dict(
        project_id=new_record_id(),
        task_id=new_record_id(),
        assignment_id=new_record_id(),
        submission_id=new_record_id(),
        submission_version=1,
        source_run_id=new_record_id(),
        source_request_id=new_record_id(),
        source_request_digest=canonical_json_hash({"req": 1}),
        source_result_id=new_record_id(),
        source_result_digest=canonical_json_hash({"res": 1}),
        source_finalize_evidence_id=new_record_id(),
        source_generation=1,
    )
    infra = CheckerRetrySource(
        **common, retry_source_kind="infrastructure_failure", failure_code="deadline_exceeded"
    )
    assert infra.failure_code == "deadline_exceeded"
    cov = CheckerRetrySource(
        **common, retry_source_kind="coverage_incomplete", failure_code=None
    )
    assert cov.failure_code is None
    with pytest.raises(ValidationError):
        CheckerRetrySource(
            **common, retry_source_kind="coverage_incomplete", failure_code="invalid_output"
        )
    with pytest.raises(ValidationError):
        CheckerRetrySource(
            **common, retry_source_kind="infrastructure_failure", failure_code=None
        )
    disc_common = {k: v for k, v in common.items() if k != "assignment_id"}
    assert (
        CheckerRetryDiscoverySource(
            **disc_common, retry_source_kind="coverage_incomplete", failure_code=None
        ).retry_source_kind
        == "coverage_incomplete"
    )
