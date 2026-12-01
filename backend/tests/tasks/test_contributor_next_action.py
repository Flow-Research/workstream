"""The server-computed contributor next action over every claim state combination."""

from itertools import product
from types import SimpleNamespace
from typing import get_args

import pytest

from app.modules.tasks.api.contributor_reads import AssignmentState, RevisionDisposition, TaskStatus
from app.modules.tasks.api.submission_history import SubmissionAttemptStatus
from app.api.deps.contributor_reads import ContributorReadOperation

TASK_STATUSES = get_args(TaskStatus)
STATES = get_args(AssignmentState)
LATEST = (None, *get_args(SubmissionAttemptStatus))
REVISIONS = (None, *get_args(RevisionDisposition))


def expected(state, task_status, latest, revision):
    """The issue's rule, written independently as a lookup."""
    if state == "closed":
        return "none"
    return {
        "in_progress": "submit",
        "submitted": "awaiting_evaluation", "evaluation_pending": "awaiting_evaluation",
        "review_pending": "awaiting_evaluation",
    }.get(task_status, "revise" if (
        task_status == "needs_revision" and latest == "needs_revision" and revision == "ready"
    ) else "none")


@pytest.mark.parametrize(
    ("state", "task_status", "latest", "revision"),
    list(product(STATES, TASK_STATUSES, LATEST, REVISIONS)),
)
def test_next_action_covers_every_combination(state, task_status, latest, revision):
    assignment = SimpleNamespace(
        state=state, assignment_status="completed" if state == "closed" else "active",
        task_status=task_status,
        latest_submission=None if latest is None else SimpleNamespace(status=latest, status_reason=None),
        revision=None if revision is None else SimpleNamespace(disposition=revision),
    )
    _, _, action = ContributorReadOperation._assignment_status(assignment, None, None)
    assert action == expected(state, task_status, latest, revision)


def test_stored_task_status_constraint_is_the_api_vocabulary():
    from app.modules.tasks.api.management_queue import TASK_STATUSES as QUEUE_STATUSES
    from app.modules.tasks.models import WorkstreamTask

    [constraint] = [item for item in WorkstreamTask.__table__.constraints if item.name == "ck_workstream_tasks_status"]
    stored = frozenset(value.strip("'") for value in str(constraint.sqltext).split("(", 1)[1].rstrip(")").split(","))
    assert stored == QUEUE_STATUSES == frozenset(TASK_STATUSES)
