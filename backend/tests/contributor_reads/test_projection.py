"""A Submitter reads their own claim, attempt, intake operation and totals through public routes."""


from datetime import datetime, timedelta
from decimal import Decimal


from sqlalchemy import select

from app.db import session as db_session
from app.modules.checkers.models import SelectedPreSubmitRun
from app.modules.compensation.api.award_reads import ContributorAwardTotal
from app.modules.compensation.awards.read_repository import ContributionAwardReadRepository
from tests.submission_fixtures import route_retained_checker_remediation, seed_retained_checker_run
from tests.test_tasks import auth_headers, set_dev_actor
from .support import ME, OWNER, as_actor, get_ok, submitted_case


def _present(view):
    return {name: value for name, value in view.items() if value is not None}


async def test_projects_list_exact_grant_roles_and_active_guide(task_client, monkeypatch):
    project, _task, _submission = await submitted_case(task_client, monkeypatch)
    await as_actor(task_client, monkeypatch, OWNER)
    page = await get_ok(task_client, f"{ME}/projects")
    assert page["next_cursor"] is None
    [item] = page["items"]
    assert item["project_id"] == project and item["status"] == "active"
    assert item["project_roles"] == ["submitter"] and item["admin_roles"] == []
    assert item["active_guide"]["version"] == "v1"


async def test_assignment_projects_claim_submission_and_next_action(task_client, monkeypatch):
    project, task, submission = await submitted_case(task_client, monkeypatch)
    await as_actor(task_client, monkeypatch, OWNER)
    [item] = (await get_ok(task_client, f"{ME}/assignments"))["items"]
    assert (item["project_id"], item["task_id"], item["state"]) == (project, task, "active")
    assert item["assignment_status"] == "active" and item["task_status"] == "evaluation_pending"
    assert item["started_at"] is not None and item["locked_guide_version"] == "v1"
    assert item["latest_submission"]["submission_id"] == submission
    assert item["latest_submission"]["status"] == "evaluation_pending"
    detail = await get_ok(task_client, f"{ME}/assignments/{item['assignment_id']}")
    assert detail["assignment"] == item and "next_action" not in item
    assert detail["next_action"] == "awaiting_evaluation" and item["revision"] is None
    assert item["compensation"]["contribution_policy_version_id"]


async def test_assignment_revision_fields_equal_work_context(task_client, monkeypatch):
    _project, task, _submission = await submitted_case(task_client, monkeypatch, needs_revision=True)
    await as_actor(task_client, monkeypatch, OWNER)
    context = (await get_ok(task_client, f"/api/v1/tasks/{task}/work-context"))["revision_context"]
    [item] = (await get_ok(task_client, f"{ME}/assignments"))["items"]
    # The work-context route omits null fields; the values are the same projection.
    assert _present(item["revision"]) == _present(context)
    assert item["task_status"] == "needs_revision"
    detail = await get_ok(task_client, f"{ME}/assignments/{item['assignment_id']}")
    assert detail["assignment"] == item and "next_action" not in item
    assert context["disposition"] == "ready" and detail["next_action"] == "revise"


async def test_submission_list_carries_stored_outcome_and_finding_counts(task_client, monkeypatch):
    project, task, submission = await submitted_case(task_client, monkeypatch)
    await route_retained_checker_remediation(submission, generation=2)
    await as_actor(task_client, monkeypatch, OWNER)
    [item] = (await get_ok(task_client, f"{ME}/submissions"))["items"]
    assert (item["submission_id"], item["project_id"], item["task_id"]) == (submission, project, task)
    assert item["status"] == "needs_revision" and item["decided_at"] is not None
    assert item["finding_counts"]["blocking"] >= 1
    history = await get_ok(task_client, f"/api/v1/submissions/{submission}")
    assert item["finding_counts"] == history["finding_counts"]


async def test_incremental_submission_read_sees_findings_committed_before_routing(task_client, monkeypatch):
    _project, _task, submission = await submitted_case(task_client, monkeypatch)
    await as_actor(task_client, monkeypatch, OWNER)
    [before] = (await get_ok(task_client, f"{ME}/submissions"))["items"]
    since = (datetime.fromisoformat(before["updated_at"]) + timedelta(microseconds=1)).isoformat()
    assert (await get_ok(task_client, f"{ME}/submissions", updated_since=since))["items"] == []
    # A retry's failed run commits its findings; TASK routing has not restamped the submission.
    await seed_retained_checker_run(submission, verdict="failed", generation=2)
    [after] = (await get_ok(task_client, f"{ME}/submissions", updated_since=since))["items"]
    assert after["submission_id"] == submission and after["status"] == "evaluation_pending"
    assert after["finding_counts"]["blocking"] >= 1 > before["finding_counts"]["blocking"]
    assert after["updated_at"] >= since
    # This storage-only successor has no retry receipt. Findings remain visible
    # in history, but the actionable detail cannot attest its current progress.
    [assignment] = (await get_ok(task_client, f"{ME}/assignments"))["items"]

    detail = await task_client.get(f"{ME}/assignments/{assignment['assignment_id']}", headers=auth_headers())
    assert detail.status_code == 503
    assert detail.json()["error"]["code"] == "contributor_read_unavailable"


async def test_current_source_run_uses_operation_progress_not_historical_preparation(task_client, monkeypatch):
    _project, task, submission = await submitted_case(task_client, monkeypatch)
    async with db_session.get_session_factory()() as session:
        run = await session.scalar(select(SelectedPreSubmitRun).where(SelectedPreSubmitRun.task_id == task))
    assert run is not None and run.source_operation_id is not None
    await as_actor(task_client, monkeypatch, OWNER)
    current = await get_ok(task_client, f"/api/v1/tasks/{task}/submission-operations",
                           operation_id=run.source_operation_id)
    assert current["operation_state"] == "finalized"
    assert current["submission_id"] == submission


async def test_summary_counts_own_work(task_client, monkeypatch):
    project, _task, _submission = await submitted_case(task_client, monkeypatch)
    set_dev_actor(monkeypatch, roles="", subject=OWNER)
    summary = await get_ok(task_client, f"{ME}/summary", project_id=project)
    assert summary["project_id"] == project
    assert summary["assignments"] == {"active": 1, "closed": 0}
    assert summary["submissions"]["evaluation_pending"] == 1
    assert sum(summary["submissions"].values()) == 1 and summary["award_totals"] == []


async def test_summary_reports_nonempty_award_totals_as_exact_decimal_strings(task_client, monkeypatch):
    project, _task, _submission = await submitted_case(task_client, monkeypatch)
    selected = []

    async def totals(repository, contributor_id, project_ids):
        selected.append(project_ids)
        return (ContributorAwardTotal("money", "USD", Decimal("12.50")),
                ContributorAwardTotal("project_points", "points", Decimal("1E+3")))

    monkeypatch.setattr(ContributionAwardReadRepository, "read_award_totals", totals)
    set_dev_actor(monkeypatch, roles="", subject=OWNER)
    summary = await get_ok(task_client, f"{ME}/summary", project_id=project)
    assert [str(item) for item in selected[0]] == [project]
    assert summary["award_totals"] == [
        {"instrument": "money", "unit": "USD", "quantity": "12.50"},
        {"instrument": "project_points", "unit": "points", "quantity": "1000"},
    ]
