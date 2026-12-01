"""Compact batch contracts reject partial and substituted ordered success facts."""

from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.tasks.api.task_input import TaskTransitionRequest
from app.modules.tasks.api.task_batch_transition import (
    TaskBatchTransitionResponse,
)
from app.modules.tasks.task_batch_transitions import TaskBatchTransitionCommands


def response_value(count=2):
    """Use different Task identities with the same legitimate locked guide version."""
    return {
        "project_id": str(uuid4()),
        "batch_id": str(uuid4()),
        "operation": "publish",
        "row_count": count,
        "tasks": [
            {
                "task_id": str(uuid4()),
                "row_index": index,
                "status": "ready",
                "locked_guide_version": "v1.0.0",
                "locked_contribution_policy_version_id": str(uuid4()),
                "locked_context_hash": "sha256:" + "a" * 64,
            }
            for index in range(count)
        ],
    }


def test_response_preserves_complete_500_row_order_and_string_guide_versions():
    value = response_value(500)
    response = TaskBatchTransitionResponse.model_validate(value)
    assert response.model_dump(mode="json") == value
    assert TaskBatchTransitionResponse.model_validate_json(response.model_dump_json()) == response


@pytest.mark.parametrize(
    "change",
    ["missing", "reordered", "duplicate", "foreign_status", "bad_hash", "unlocked", "extra"],
)
def test_incomplete_or_substituted_success_is_refused(change):
    value = response_value()
    if change == "missing":
        value["tasks"].pop()
    elif change == "reordered":
        value["tasks"].reverse()
    elif change == "duplicate":
        value["tasks"][1]["task_id"] = value["tasks"][0]["task_id"]
    elif change == "foreign_status":
        value["tasks"][1]["status"] = "draft"
    elif change == "bad_hash":
        value["tasks"][1]["locked_context_hash"] = "unverified"
    elif change == "unlocked":
        value["tasks"][1]["locked_guide_version"] = None
    else:
        value["tasks"][1]["instructions"] = "private DTO"
    with pytest.raises(ValidationError):
        TaskBatchTransitionResponse.model_validate(value)


@pytest.mark.parametrize("count", [0, 501])
def test_public_row_bounds_are_explicit(count):
    with pytest.raises(ValidationError):
        TaskBatchTransitionResponse.model_validate(response_value(count))


def test_publication_reason_and_membership_contract():
    assert TaskTransitionRequest().reason is None
    assert TaskTransitionRequest(reason="Decision\nwith Unicode café").reason.endswith("café")
    assert TaskTransitionRequest(reason="é" * 1000).reason == "é" * 1000
    for count in (1001, 4001):
        with pytest.raises(ValidationError):
            TaskTransitionRequest(reason="é" * count)
    with pytest.raises(ValidationError):
        TaskTransitionRequest.model_validate({"task_ids": [str(uuid4())]})


@pytest.mark.parametrize("reason", ["a\x00b", "\ud800", "x" * 1001])
async def test_invalid_publication_reason_is_rejected_before_opening_a_transaction(reason):
    owner = TaskBatchTransitionCommands(
        None, actor_profile_id=uuid4(), identity_link_id=uuid4(), tasks=None
    )
    with pytest.raises(ValidationError):
        await owner.publish(uuid4(), uuid4(), reason, idempotency_key=uuid4())


def test_canonical_model_graph_resolves_bulk_receipt_foreign_keys_in_fresh_process():
    """Runtime/Alembic registration must work without importing the bulk caller first."""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
assert not any(name.startswith('app.') for name in sys.modules)
import app.db.models
from app.db.base import Base
from sqlalchemy.dialects.postgresql import dialect
from sqlalchemy.schema import CreateTable

tables = Base.metadata.tables
receipt = tables['task_command_receipts']
root = tables['task_batch_transition_receipts']
member = tables['task_batch_transition_members']
assert next(iter(receipt.c.batch_transition_receipt_id.foreign_keys)).column is root.c.id
assert next(iter(member.c.transition_receipt_id.foreign_keys)).column is root.c.id
for table in tables.values():
    for foreign_key in table.foreign_keys:
        assert foreign_key.column.table.key in tables
for table in (receipt, root, member):
    ddl = str(CreateTable(table).compile(dialect=dialect()))
    assert 'CREATE TABLE ' + table.name in ddl
print('canonical graph and aggregate receipt FK compilation passed')
""",
        ],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "canonical graph and aggregate receipt FK compilation passed"
