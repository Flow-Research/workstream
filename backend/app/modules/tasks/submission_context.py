"""TASK's exact contributor Submission context through the existing owner port."""

from __future__ import annotations

from uuid import UUID
from dataclasses import replace

from sqlalchemy import text, select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.checkers.api.execution import (
    CheckerExecutionUnavailable,
    EvaluationCoordinationPort,
)
from app.modules.tasks.api.submission_context import (
    TaskSubmissionContextFacts,
    TaskSubmissionContextRequest,
    TaskSubmissionContextUnavailable,
    TaskRetainedSubmissionParentsRequest,
)
from app.modules.tasks.repository import TaskRepository
from app.modules.tasks.revision.service import head_for_human_submission, head_for_source, project_revision


class TaskSubmissionContextService:
    """Join TASK's locked source to CHECKERS currentness without a second port."""

    def __init__(self, session: AsyncSession, evaluations: EvaluationCoordinationPort) -> None:
        self._session = session
        self._tasks = TaskRepository(session)
        self._evaluations = evaluations

    async def lock_retained_submission_parents(
        self,
        request: TaskRetainedSubmissionParentsRequest,
    ) -> None:
        """Lock immutable TASK parents without applying current submission policy."""
        if not self._session.in_transaction() or self._session.in_nested_transaction():
            raise TaskSubmissionContextUnavailable("task_submission_context_invalid")
        task = await self._tasks.lock_project_task(request.project_id, request.task_id)
        assignment = await self._tasks.lock_accepted_assignment(
            project_id=request.project_id,
            task_id=request.task_id,
            assignment_id=request.assignment_id,
        )
        if (
            task is None
            or assignment is None
            or assignment.contributor_id != str(request.contributor_id)
        ):
            raise TaskSubmissionContextUnavailable("task_submission_context_invalid")

    async def lock_submission_context(
        self, request: TaskSubmissionContextRequest,
    ) -> TaskSubmissionContextFacts:
        """Return initial or exact current checker-remediation facts under one transaction."""
        if not self._session.in_transaction() or self._session.in_nested_transaction():
            raise TaskSubmissionContextUnavailable("task_submission_context_invalid")
        facts, source = await self._tasks.select_submission_context(request)
        if source is None:
            return facts
        if facts.predecessor is None:
            raise TaskSubmissionContextUnavailable("task_submission_context_invalid")
        try:
            retained = await self._evaluations.read_reserved_evaluation(
                project_id=facts.locked_project_context.project_id,
                task_id=facts.task_id,
                submission_id=facts.predecessor.submission_id,
                request_id=source.evaluation_request_id,
            )
            stored_request, reservation = retained.request, retained.reservation
            current = await self._evaluations.read_current_result(stored_request)
            reference = current.reference
            if not (
                stored_request.project_id == facts.locked_project_context.project_id
                and stored_request.task_id == facts.task_id
                and stored_request.assignment_id == facts.assignment_id
                and stored_request.submission_id == facts.predecessor.submission_id
                and stored_request.submission_version == facts.predecessor.version
                and stored_request.evaluation_request_id == source.evaluation_request_id
                and stored_request.request_sha256 == source.request_digest
                and stored_request.evaluation_generation == source.evaluation_generation
                and reservation.attempt_id == reference.attempt_id
                and reservation.result_id == reference.result_id
                and reference.request_id == source.evaluation_request_id
                and reference.request_digest == source.request_digest
                and reference.attempt_id == UUID(source.checker_run_id)
                and reference.evaluation_generation == source.evaluation_generation
                and reference.result_id == source.result_id
                and reference.result_digest == source.result_digest
                and current.routing_recommendation == source.routing_recommendation
                and (
                    source.routing_recommendation == "needs_revision"
                    or (source.routing_recommendation == "allow_review" and source.human_review_required)
                )
            ):
                raise TaskSubmissionContextUnavailable("task_submission_context_invalid")
            if source.routing_recommendation == "allow_review" and source.human_review_required:
                complete = await self._session.scalar(text(
                    "SELECT public.task_routing_context_valid(m) "
                    "FROM public.task_post_submit_routing_manifests m WHERE m.id=:id"
                ), {"id": source.id})
            else:
                complete = await self._session.scalar(text(
                    "SELECT public.task_routing_outcome_complete(m) "
                    "FROM public.task_post_submit_routing_manifests m WHERE m.id=:id"
                ), {"id": source.id})
            if complete is not True:
                raise TaskSubmissionContextUnavailable("task_submission_context_invalid")
        except (CheckerExecutionUnavailable, ValueError, TypeError) as exc:
            raise TaskSubmissionContextUnavailable("task_submission_context_invalid") from exc
        if source.routing_recommendation == "allow_review" and source.human_review_required:
            preparation = await head_for_human_submission(
                self._session, facts.predecessor.submission_id
            )
        else:
            preparation = await head_for_source(self._session, source.id)
        if preparation is None:
            return replace(facts, revision_context_required=True)
        if not isinstance(preparation.packet, dict) or "candidate" not in preparation.packet:
            raise TaskSubmissionContextUnavailable("task_submission_context_invalid")
        now = await self._session.scalar(select(func.clock_timestamp()))
        view = project_revision(preparation, now, source_routing_manifest_id=source.id)
        return replace(facts, revision_context=view, revision_context_required=True)
