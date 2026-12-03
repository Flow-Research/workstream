"""Database access methods for tasks, assignments, submissions, and audit events."""

from __future__ import annotations

import json
from collections.abc import Sequence

from app.modules.tasks.submission_attempts import COVERAGE_RETURN_REASON
from app.modules.tasks.api.transition_audit import TaskPolicyLineage
from app.modules.checkers.api.external_policy import validate_stored_external_post_policy
from uuid import UUID

from sqlalchemy import Row, Select, and_, func, or_, select, text, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.contributions.api import LockedCompensationTermsPort, LockedCompensationSelection

from app.modules.audit.repository import AuditRepository
from app.modules.tasks.api import (
    AuditTaskEvidence,
    AuditTaskEvidencePage,
    AuditTaskEvidenceRequest,
    TaskEvidenceCursor,
    TaskEvidenceInvalid,
    ContributorTaskDetail,
    ContributorTaskDetailRequest,
    ManagementTaskDetail,
    ManagementTaskDetailRequest,
    ManagementTaskPage,
    ManagementTaskSummary,
    OperationalTaskPage,
    OperationalTaskSummary,
    TaskQueueCursor,
    TaskQueueFilters,
    ReadyTaskPage,
    TaskQueueRequest,
    ReadyTaskSummary,
    LockedTaskCompensationUnavailable,
    TaskCompensationAward,
    TaskCompensationTerms,
    TaskContributionTerms,
    SubmissionPredecessorFacts,
    TaskLockedProjectContextReferences,
    TaskSubmissionContextFacts,
    TaskSubmissionContextRequest,
    TaskSubmissionContextUnavailable,
)
from app.modules.tasks.api.assignment_invalidation import (
    AssignmentInvalidationTarget,
    AssignmentInvalidationTargetsRequest,
    AssignmentInvalidationTargetsPage,
)
from app.modules.tasks.models import (
    LOCKED_CONTEXT_REQUIRED_FIELDS,
    AuditEvent,
    Submission,
    TaskAssignment,
    TaskImportBatchMember,
    WorkstreamTask,
)
from app.modules.tasks.post_submit_routing.models import TaskPostSubmitRoutingManifest


def _unassigned_ready_task():
    """Shared ready visibility for queue discovery and contributor detail."""
    task = WorkstreamTask
    active_assignment = (
        select(TaskAssignment.id)
        .where(
            TaskAssignment.task_id == task.id,
            TaskAssignment.status == "active",
        )
        .exists()
    )
    return and_(task.status == "ready", task.assigned_to.is_(None), ~active_assignment)


def _task_detail_columns():
    """Fixed common detail projection; never select a task ORM entity."""
    task = WorkstreamTask
    return (
        task.id.label("task_id"),
        task.project_id,
        task.task_size,
        task.title,
        task.description,
        task.task_type,
        task.difficulty,
        task.skill_tags,
        task.estimated_time_minutes,
        task.status,
        task.acceptance_criteria,
        task.rejection_criteria,
        task.deadline_at,
        task.created_at,
        task.updated_at,
    )


class TaskRepository:
    """Wraps SQLAlchemy persistence for task queue operations."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        compensation_terms: LockedCompensationTermsPort | None = None,
    ) -> None:
        """Create a repository bound to one database session.

        Args:
            session: Async SQLAlchemy session for the current unit of work.
        """
        self._session = session
        self._audit_repository = AuditRepository(session)
        self._compensation_terms = compensation_terms

    async def list_current_revision_sources(
        self, *, after: UUID | None, limit: int,
    ) -> tuple[UUID, ...]:
        """Page current TASK sources; recovery checks exact custody under locks."""
        if not 1 <= limit <= 100:
            raise ValueError("revision source page limit is invalid")
        manifest = TaskPostSubmitRoutingManifest
        statement = select(manifest.id).join(
            WorkstreamTask, WorkstreamTask.id == manifest.task_id,
        ).join(
            TaskAssignment, TaskAssignment.id == manifest.assignment_id,
        ).where(
            manifest.routing_recommendation == "needs_revision",
            WorkstreamTask.status == "needs_revision",
            WorkstreamTask.assigned_to == manifest.contributor_id,
            TaskAssignment.status == "active",
            TaskAssignment.released_at.is_(None),
            TaskAssignment.accepted_at.is_not(None),
            TaskAssignment.contributor_id == manifest.contributor_id,
            func.revision_routing_source_current(manifest.id).is_(True),
        )
        if after is not None:
            statement = statement.where(manifest.id > after)
        identifiers = (await self._session.scalars(
            statement.order_by(manifest.id).limit(limit),
        )).all()
        return tuple(UUID(str(identifier)) for identifier in identifiers)

    async def locked_compensation(
        self, project_id: UUID, selections: tuple[LockedCompensationSelection, ...]
    ) -> dict[LockedCompensationSelection, TaskCompensationTerms]:
        """Resolve every TASK-owned lock through CON's contributor-safe public port."""
        unique = tuple(dict.fromkeys(selections))
        if not unique:
            return {}
        if self._compensation_terms is None:
            raise LockedTaskCompensationUnavailable("locked task compensation unavailable")
        try:
            with self._session.no_autoflush:
                terms = await self._compensation_terms.read_locked_compensation_terms(
                    project_id, unique
                )
        except (TypeError, ValueError) as exc:
            raise LockedTaskCompensationUnavailable("locked task compensation unavailable") from exc

        def response_terms(value) -> TaskContributionTerms:
            if value == "unpaid":
                return "unpaid"
            return tuple(
                TaskCompensationAward(item.instrument.value, item.unit, item.quantity)
                for item in value
            )

        mapped = {
            item.selection: TaskCompensationTerms(
                item.selection.contribution_policy_version_id, item.selection.task_size,
                response_terms(item.accepted_submission),
                response_terms(item.completed_review),
            )
            for item in terms
        }
        if len(mapped) != len(unique) or set(mapped) != set(unique):
            raise LockedTaskCompensationUnavailable("locked task compensation unavailable")
        return mapped

    async def read_assignment_invalidation_targets_page(
        self,
        request: AssignmentInvalidationTargetsRequest,
    ) -> AssignmentInvalidationTargetsPage:
        """Nonlocking fixed projection; AUTH owns serialization and the root transaction."""
        request = AssignmentInvalidationTargetsRequest.model_validate(request.model_dump())
        assignment, task = TaskAssignment, WorkstreamTask
        statement = (
            select(
                assignment.id,
                assignment.task_id,
                assignment.project_id,
                assignment.contributor_id,
            )
            .join(
                task, and_(task.id == assignment.task_id, task.project_id == assignment.project_id)
            )
            .where(
                assignment.contributor_id == str(request.contributor_id),
                assignment.status == "active",
                assignment.released_at.is_(None),
                assignment.assigned_at <= request.invalidated_at,
                task.status == "in_progress",
                task.assigned_to == assignment.contributor_id,
                assignment.submitter_contribution_policy_version_id
                == task.locked_contribution_policy_version_id,
                ~select(Submission.id).where(Submission.task_id == task.id).exists(),
            )
        )
        if request.project_id is not None:
            statement = statement.where(assignment.project_id == str(request.project_id))
        if request.after is not None:
            statement = statement.where(assignment.id > request.after)
        with self._session.no_autoflush:
            rows = (await self._session.execute(statement.order_by(assignment.id).limit(101))).all()
        return AssignmentInvalidationTargetsPage(
            items=tuple(
                AssignmentInvalidationTarget(
                    project_id=UUID(row.project_id),
                    task_id=UUID(row.task_id),
                    assignment_id=UUID(row.id),
                    contributor_id=UUID(row.contributor_id),
                    authority_invalidation_event_id=request.invalidation_event_id,
                )
                for row in rows[:100]
            ),
            next_after=UUID(rows[99].id) if len(rows) > 100 else None,
        )

    async def read_ready_tasks(self, request: TaskQueueRequest) -> ReadyTaskPage:
        """Read only eligible project rows before keyset pagination.

        This hidden owner read performs no authorization or reservation. It
        neither flushes pending writes nor commits/locks the caller's session.
        """
        task = WorkstreamTask
        statement = select(
            task.id,
            task.project_id,
            task.title,
            task.task_type,
            task.difficulty,
            task.skill_tags,
            task.estimated_time_minutes,
            task.created_at,
            task.locked_contribution_policy_version_id, task.task_size, task.locked_submission_award_definition_id,
        ).where(_unassigned_ready_task())
        rows, continuation = await self._read_task_queue_rows(request, statement)
        compensation = await self.locked_compensation(
            request.project_id,
            tuple(LockedCompensationSelection(row.locked_contribution_policy_version_id, row.task_size,
                                              row.locked_submission_award_definition_id) for row in rows),
        )
        items = tuple(
            ReadyTaskSummary(
                task_id=UUID(row.id),
                project_id=UUID(row.project_id),
                title=row.title,
                task_type=row.task_type,
                difficulty=row.difficulty,
                skill_tags=tuple(row.skill_tags),
                estimated_time_minutes=row.estimated_time_minutes,
                created_at=row.created_at,
                compensation=compensation[LockedCompensationSelection(
                    row.locked_contribution_policy_version_id,row.task_size,row.locked_submission_award_definition_id
                )],
            )
            for row in rows
        )
        return ReadyTaskPage(request.project_id, items, continuation)

    async def read_management_tasks(
        self, request: TaskQueueRequest, filters: TaskQueueFilters = TaskQueueFilters(),
    ) -> ManagementTaskPage:
        """Return project tasks with fixed planning fields and no work content."""
        task = WorkstreamTask
        statement = select(
            task.id,
            task.project_id,
            task.title,
            task.task_type,
            task.difficulty,
            task.skill_tags,
            task.estimated_time_minutes,
            task.status,
            task.deadline_at,
            task.created_at,
            task.updated_at,
        )
        if filters.status is not None:
            statement = statement.where(task.status == filters.status)
        if filters.assignee_actor_id is not None:
            statement = statement.where(task.assigned_to == str(filters.assignee_actor_id))
        if filters.import_batch_id is not None:
            statement = statement.where(task.id.in_(select(TaskImportBatchMember.task_id).where(
                TaskImportBatchMember.batch_id == str(filters.import_batch_id),
                TaskImportBatchMember.project_id == str(request.project_id),
            )))
        if filters.updated_since is not None:
            statement = statement.where(task.updated_at >= filters.updated_since)
        rows, cursor = await self._read_task_queue_rows(request, statement)
        items = tuple(
            ManagementTaskSummary(
                task_id=UUID(row.id),
                project_id=UUID(row.project_id),
                title=row.title,
                task_type=row.task_type,
                difficulty=row.difficulty,
                skill_tags=tuple(row.skill_tags),
                estimated_time_minutes=row.estimated_time_minutes,
                status=row.status,
                deadline_at=row.deadline_at,
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
            for row in rows
        )
        return ManagementTaskPage(request.project_id, items, cursor)

    async def read_operational_tasks(self, request: TaskQueueRequest) -> OperationalTaskPage:
        """Select status-only columns, without loading private task content."""
        task = WorkstreamTask
        rows, cursor = await self._read_task_queue_rows(
            request,
            select(
                task.id,
                task.project_id,
                task.status,
                task.created_at,
                task.updated_at,
            ),
        )
        items = tuple(
            OperationalTaskSummary(
                task_id=UUID(row.id),
                project_id=UUID(row.project_id),
                status=row.status,
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
            for row in rows
        )
        return OperationalTaskPage(request.project_id, items, cursor)

    async def _read_task_queue_rows(
        self,
        request: TaskQueueRequest,
        statement: Select,
    ) -> tuple[Sequence[Row], TaskQueueCursor | None]:
        """Apply one exact project and live position before the bounded query.

        Only TASK's fixed projection methods supply statements. This helper
        never authorizes, flushes, commits, rolls back or acquires row locks.
        """
        if not isinstance(request, TaskQueueRequest):
            raise ValueError("task queue request is invalid")
        task = WorkstreamTask
        statement = statement.where(task.project_id == str(request.project_id))
        if request.after is not None:
            statement = statement.where(
                tuple_(task.created_at, task.id)
                > tuple_(
                    request.after.created_at,
                    request.after.task_id,
                ),
            )
        statement = statement.order_by(task.created_at, task.id).limit(request.limit + 1)
        with self._session.no_autoflush:
            rows = (await self._session.execute(statement)).all()
        continuation = (
            TaskQueueCursor(
                request.project_id,
                rows[request.limit - 1].created_at,
                UUID(rows[request.limit - 1].id),
            )
            if len(rows) > request.limit
            else None
        )
        return rows[: request.limit], continuation

    async def read_contributor_task_detail(
        self, request: ContributorTaskDetailRequest
    ) -> ContributorTaskDetail | None:
        """Read visible work through bounded scoped projections; caller supplies authority."""
        if type(request) is not ContributorTaskDetailRequest:
            raise ValueError("task detail request is invalid")
        task, assignment = WorkstreamTask, TaskAssignment
        own_assignment = (
            select(assignment.id)
            .where(
                assignment.task_id == task.id,
                assignment.project_id == task.project_id,
                assignment.status == "active",
                assignment.contributor_id == str(request.contributor_id),
            )
            .exists()
        )
        statement = select(*_task_detail_columns()).where(
            or_(
                _unassigned_ready_task(),
                and_(task.assigned_to == str(request.contributor_id), own_assignment),
            )
        )
        statement = statement.add_columns(task.locked_contribution_policy_version_id,
                                          task.locked_submission_award_definition_id)
        values = await self._read_task_detail_values(request, statement)
        if values is None:
            return None
        version_id = values.pop("locked_contribution_policy_version_id")
        selection = LockedCompensationSelection(
            version_id, values["task_size"], values.pop("locked_submission_award_definition_id")
        )
        compensation = await self.locked_compensation(request.project_id, (selection,))
        from app.modules.tasks.revision.terminal_read import latest_assignment_outcome
        return ContributorTaskDetail(
            **values, compensation=compensation[selection],
            last_assignment_outcome=await latest_assignment_outcome(
                self._session, project_id=request.project_id, task_id=request.task_id,
                contributor_id=request.contributor_id,
            ),
        )

    async def contributor_task_visible(self, request: ContributorTaskDetailRequest) -> bool:
        """Check existing contributor visibility without projecting compensation."""
        if type(request) is not ContributorTaskDetailRequest:
            raise ValueError("task detail request is invalid")
        task, assignment = WorkstreamTask, TaskAssignment
        own_assignment = (
            select(assignment.id)
            .where(
                assignment.task_id == task.id,
                assignment.project_id == task.project_id,
                assignment.status == "active",
                assignment.contributor_id == str(request.contributor_id),
            )
            .exists()
        )
        statement = select(task.id).where(
            or_(
                _unassigned_ready_task(),
                and_(task.assigned_to == str(request.contributor_id), own_assignment),
            )
        )
        statement = statement.where(
            task.project_id == str(request.project_id),
            task.id == str(request.task_id),
        )
        with self._session.no_autoflush:
            return await self._session.scalar(statement) is not None

    async def read_management_task_detail(
        self, request: ManagementTaskDetailRequest
    ) -> ManagementTaskDetail | None:
        """Read exact-project management facts without broad ORM loading."""
        if type(request) is not ManagementTaskDetailRequest:
            raise ValueError("task detail request is invalid")
        task = WorkstreamTask
        statement = select(
            *_task_detail_columns(),
            task.source_type,
            task.source_ref,
            task.source_payload_hash,
            task.import_batch_id,
            task.external_task_id,
            task.created_by,
            task.assigned_to,
            and_(
                task.status == "draft", task.assigned_to.is_(None),
                *(getattr(task, field).is_(None) for field in LOCKED_CONTEXT_REQUIRED_FIELDS
                  if field != "locked_post_submit_checker_policy_body"),
                func.coalesce(func.json_typeof(task.locked_post_submit_checker_policy_body), "null") == "null",
            ).label("can_edit"),
        )
        values = await self._read_task_detail_values(request, statement)
        if values is None:
            return None
        from app.modules.tasks.revision.terminal_read import latest_assignment_outcome
        from app.modules.tasks.revision.service import read_task_revision
        with self._session.no_autoflush:
            assignment_id = await self._session.scalar(select(TaskAssignment.id).where(
                TaskAssignment.task_id == str(request.task_id),
                TaskAssignment.status == "active",
            ))
            values["can_edit"] = values["can_edit"] and assignment_id is None
            return ManagementTaskDetail(
                **values, revision_context=await read_task_revision(
                    self._session, task_id=str(request.task_id), status=values["status"],
                    assignment_id=assignment_id,
                ), last_assignment_outcome=await latest_assignment_outcome(
                    self._session, project_id=request.project_id, task_id=request.task_id,
                ),
            )

    async def _read_task_detail_values(
        self,
        request: ContributorTaskDetailRequest | ManagementTaskDetailRequest,
        statement: Select,
    ) -> dict | None:
        """Keep exact scope, one query and transaction behavior common to both reads."""
        statement = statement.where(
            WorkstreamTask.project_id == str(request.project_id),
            WorkstreamTask.id == str(request.task_id),
        )
        with self._session.no_autoflush:
            row = (await self._session.execute(statement)).mappings().one_or_none()
        if row is None:
            return None
        return dict(row) | {
            "task_id": UUID(row["task_id"]),
            "project_id": UUID(row["project_id"]),
            "skill_tags": tuple(row["skill_tags"]),
        }

    async def read_audit_task_evidence(
        self, request: AuditTaskEvidenceRequest
    ) -> AuditTaskEvidencePage | None:
        """Map one AUDIT-owned scoped statement into immutable TASK evidence."""
        if type(request) is not AuditTaskEvidenceRequest:
            raise ValueError("task evidence request is invalid")
        rows = await self._audit_repository.read_task_evidence_rows(
            request.project_id,
            request.task_id,
            request.limit,
            request.after.created_at if request.after else None,
            request.after.event_id if request.after else None,
        )
        if not rows:
            return None
        if rows[0].event_id is None:
            return AuditTaskEvidencePage(request.project_id, request.task_id, (), None)
        items = tuple(self._task_evidence_item(row, request) for row in rows[: request.limit])
        cursor = (
            TaskEvidenceCursor(
                request.project_id,
                request.task_id,
                items[-1].created_at,
                items[-1].event_id,
            )
            if len(rows) > request.limit
            else None
        )
        return AuditTaskEvidencePage(request.project_id, request.task_id, items, cursor)

    @staticmethod
    def _task_evidence_item(row: Row, request: AuditTaskEvidenceRequest) -> AuditTaskEvidence:
        """Require exact transition references without exposing stored diagnostics."""
        assignment_id = decision_id = None
        try:
            if row.event_type in {
                "TaskPublished", "TaskDraftEdited", "TaskCreated",
                "TaskScreened",
                "TaskReleased",
                "TaskClaimed",
                "TaskStarted",
                "TaskStartOverridden",
                "TaskAssignmentAuthorityRevoked",
            }:
                if (
                    UUID(row.reference_project_id) != request.project_id
                    or UUID(row.reference_task_id) != request.task_id
                ):
                    raise ValueError("scope")
                if row.event_type in {"TaskPublished", "TaskDraftEdited", "TaskCreated", "TaskScreened", "TaskReleased"}:
                    if row.assignment_id is not None:
                        raise ValueError("manager assignment")
                else:
                    assignment_id = UUID(row.assignment_id)
                decision_id = UUID(row.authorization_decision_id)
            return AuditTaskEvidence(
                UUID(row.event_id),
                row.event_type,
                row.from_status,
                row.to_status,
                row.actor_id,
                row.created_at,
                assignment_id,
                decision_id,
            )
        except (TypeError, ValueError, AttributeError):
            raise TaskEvidenceInvalid("task audit evidence is invalid") from None

    async def add_task(self, task: WorkstreamTask) -> WorkstreamTask:
        """Persist a new task and refresh generated database fields.

        Args:
            task: Task model to persist.

        Returns:
            Persisted task model.
        """
        self._session.add(task)
        await self._session.flush()
        await self._session.refresh(task)
        return task

    async def get_task(
        self,
        task_id: str,
        *,
        for_update: bool = False,
    ) -> WorkstreamTask | None:
        """Load one task by primary key.

        Args:
            task_id: Task id to load.
            for_update: Whether to lock and refresh the selected row.

        Returns:
            Task model when found; otherwise ``None``.
        """
        statement = select(WorkstreamTask).where(WorkstreamTask.id == task_id)
        if for_update:
            statement = statement.with_for_update()
        return await self._session.scalar(statement.execution_options(populate_existing=True))

    async def lock_project_task(self, project_id: UUID, task_id: UUID) -> WorkstreamTask | None:
        """Conceal foreign tasks before taking their lock or resolving policy custody."""
        with self._session.no_autoflush:
            return await self._session.scalar(
                select(WorkstreamTask)
                .where(
                    WorkstreamTask.project_id == str(project_id),
                    WorkstreamTask.id == str(task_id),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )

    async def lock_accepted_assignment(
        self,
        *,
        project_id: UUID,
        task_id: UUID,
        assignment_id: UUID,
    ) -> TaskAssignment | None:
        """Lock only the requested project/task assignment after its Task lock."""
        with self._session.no_autoflush:
            return await self._session.scalar(
                select(TaskAssignment)
                .where(
                    TaskAssignment.id == str(assignment_id),
                    TaskAssignment.task_id == str(task_id),
                    TaskAssignment.project_id == str(project_id),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )

    async def read_routing_manifest(
        self,
        *,
        manifest_id: UUID,
        project_id: UUID,
        task_id: UUID,
        submission_id: UUID,
    ) -> TaskPostSubmitRoutingManifest | None:
        """Reload one immutable TASK routing source through exact owner scope."""
        with self._session.no_autoflush:
            return await self._session.scalar(
                select(TaskPostSubmitRoutingManifest)
                .where(
                    TaskPostSubmitRoutingManifest.id == manifest_id,
                    TaskPostSubmitRoutingManifest.project_id == str(project_id),
                    TaskPostSubmitRoutingManifest.task_id == str(task_id),
                    TaskPostSubmitRoutingManifest.submission_id == str(submission_id),
                )
                .execution_options(populate_existing=True)
            )

    async def add_assignment(self, assignment: TaskAssignment) -> TaskAssignment:
        """Persist an assignment and refresh generated database fields.

        Args:
            assignment: Assignment model to persist.

        Returns:
            Persisted assignment model.
        """
        self._session.add(assignment)
        await self._session.flush()
        await self._session.refresh(assignment)
        return assignment

    async def get_active_assignment(
        self,
        task_id: str,
        *,
        for_update: bool = False,
    ) -> TaskAssignment | None:
        """Load the active assignment for a task.

        Args:
            task_id: Task id whose active assignment should be loaded.
            for_update: Whether to lock and refresh the selected row.

        Returns:
            Active assignment when present; otherwise ``None``.
        """
        statement = select(TaskAssignment).where(
            TaskAssignment.task_id == task_id,
            TaskAssignment.status == "active",
        )
        if for_update:
            statement = statement.with_for_update()
        result = await self._session.execute(statement.execution_options(populate_existing=True))
        return result.scalar_one_or_none()

    async def lock_invalidation_assignment(self, target) -> TaskAssignment | None:
        """Lock the event's original assignment, never a replacement active claim."""
        return await self._session.scalar(
            select(TaskAssignment)
            .where(
                TaskAssignment.id == str(target.assignment_id),
                TaskAssignment.task_id == str(target.task_id),
                TaskAssignment.project_id == str(target.project_id),
                TaskAssignment.contributor_id == str(target.contributor_id),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def has_submission(self, task_id: UUID) -> bool:
        """Any retained Submission excludes ordinary pre-submit release."""
        return bool(
            await self._session.scalar(
                select(
                    select(Submission.id).where(Submission.task_id == str(task_id)).exists(),
                )
            )
        )

    async def select_submission_context(
        self,
        request: TaskSubmissionContextRequest,
    ) -> tuple[TaskSubmissionContextFacts, TaskPostSubmitRoutingManifest | None]:
        """Lock TASK rows and select one owner-qualified remediation source.

        Args:
            request: Exact task, assignment and contributor. Internal callers may verify a retained predecessor.

        Returns:
            Provisional TASK facts and selected immutable routing source. The
            caller must verify current CHECKERS custody before exposing facts.

        Raises:
            TaskSubmissionContextUnavailable: When the context is invalid or the
                requested predecessor is no longer the latest Submission.
        """
        task = await self.get_task(str(request.task_id), for_update=True)
        assignment = await self._session.scalar(
            select(TaskAssignment)
            .where(TaskAssignment.id == str(request.assignment_id))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        latest_submission = await self.get_latest_submission_for_task(
            str(request.task_id),
            for_update=True,
            populate_existing=True,
        )
        if latest_submission is None:
            latest_assignment_submission = None
        elif latest_submission.task_assignment_id == str(request.assignment_id):
            latest_assignment_submission = latest_submission
        else:
            latest_assignment_submission = await self._session.scalar(
                select(Submission).where(
                    Submission.task_id == str(request.task_id),
                    Submission.task_assignment_id == str(request.assignment_id),
                ).order_by(Submission.version.desc()).limit(1)
            )
        contributor_id = str(request.contributor_id)
        if (
            task is None
            or assignment is None
            or assignment.project_id != task.project_id
            or assignment.submitter_contribution_policy_version_id is None
            or assignment.submitter_contribution_policy_version_id != task.locked_contribution_policy_version_id
            or assignment.task_id != str(request.task_id)
            or assignment.contributor_id != contributor_id
            or assignment.status != "active"
            or task.assigned_to != contributor_id
            or task.status not in {"in_progress", "needs_revision"}
        ):
            raise TaskSubmissionContextUnavailable("task_submission_context_invalid")

        latest_id = (
            latest_assignment_submission.id
            if latest_assignment_submission is not None else None
        )
        requested_predecessor_id = (
            str(request.predecessor_submission_id)
            if request.predecessor_submission_id is not None
            else None
        )
        if not request.select_predecessor and latest_id != requested_predecessor_id:
            raise TaskSubmissionContextUnavailable("task_submission_predecessor_changed")
        if (
            (task.status == "in_progress" and latest_assignment_submission is not None)
            or (task.status == "needs_revision" and latest_assignment_submission is None)
            or (
                latest_assignment_submission is not None
                and (
                    latest_assignment_submission.contributor_id != contributor_id
                    or latest_assignment_submission.id != (
                        latest_submission.id if latest_submission is not None else None
                    )
                )
            )
        ):
            raise TaskSubmissionContextUnavailable("task_submission_context_invalid")

        if latest_submission is not None and latest_assignment_submission is None:
            prior_assignment = await self._session.get(
                TaskAssignment, latest_submission.task_assignment_id
            )
            if (
                prior_assignment is None
                or prior_assignment.status not in {"revision_expired", "revision_exhausted", "review_rejected"}
                or prior_assignment.released_at is None
            ):
                raise TaskSubmissionContextUnavailable("task_submission_context_invalid")
            if prior_assignment.status == "review_rejected":
                has_reject = await self._session.scalar(
                    text(
                        "SELECT 1 FROM public.reviews "
                        "WHERE task_assignment_id = :aid AND submission_id = :sid "
                        "AND decision = 'reject' AND completed_at = :at"
                    ),
                    {
                        "aid": str(prior_assignment.id),
                        "sid": str(latest_submission.id),
                        "at": prior_assignment.released_at,
                    },
                )
                if has_reject is None:
                    raise TaskSubmissionContextUnavailable("task_submission_context_invalid")
            elif await self._session.scalar(select(func.task_revision_released_assignment_current(
                UUID(str(prior_assignment.id)), UUID(str(latest_submission.id)),
            ))) is not True:
                raise TaskSubmissionContextUnavailable("task_submission_context_invalid")

        remediation = None
        if latest_assignment_submission is not None:
            candidates = (await self._session.scalars(
                select(TaskPostSubmitRoutingManifest).where(
                    TaskPostSubmitRoutingManifest.project_id == task.project_id,
                    TaskPostSubmitRoutingManifest.task_id == task.id,
                    TaskPostSubmitRoutingManifest.assignment_id == assignment.id,
                    TaskPostSubmitRoutingManifest.contributor_id == contributor_id,
                    TaskPostSubmitRoutingManifest.submission_id == latest_assignment_submission.id,
                    TaskPostSubmitRoutingManifest.submission_version == latest_assignment_submission.version,
                    TaskPostSubmitRoutingManifest.routing_recommendation == "needs_revision",
                ).order_by(TaskPostSubmitRoutingManifest.evaluation_generation.desc()).limit(2)
            )).all()
            if not candidates:
                human_prep_exists = await self._session.scalar(
                    text(
                        "SELECT 1 FROM public.task_revision_preparations p "
                        "WHERE p.source_kind = 'human_review' "
                        "AND p.submission_id = :sid AND p.assignment_id = :aid "
                        "AND p.outcome IN ('kept', 'rebased') AND p.blocked_reason IS NULL "
                        "AND NOT EXISTS (SELECT 1 FROM public.task_revision_preparations child "
                        "WHERE child.predecessor_id = p.id) "
                        "LIMIT 1"
                    ),
                    {"sid": str(latest_assignment_submission.id), "aid": str(assignment.id)},
                )
                if human_prep_exists is not None:
                    candidates = (await self._session.scalars(
                        select(TaskPostSubmitRoutingManifest).where(
                            TaskPostSubmitRoutingManifest.project_id == task.project_id,
                            TaskPostSubmitRoutingManifest.task_id == task.id,
                            TaskPostSubmitRoutingManifest.assignment_id == assignment.id,
                            TaskPostSubmitRoutingManifest.contributor_id == contributor_id,
                            TaskPostSubmitRoutingManifest.submission_id == latest_assignment_submission.id,
                            TaskPostSubmitRoutingManifest.submission_version == latest_assignment_submission.version,
                            TaskPostSubmitRoutingManifest.routing_recommendation == "allow_review",
                            TaskPostSubmitRoutingManifest.human_review_required.is_(True),
                        ).order_by(TaskPostSubmitRoutingManifest.evaluation_generation.desc()).limit(2)
                    )).all()
            if (not candidates or len(candidates) == 2 and
                    candidates[0].evaluation_generation == candidates[1].evaluation_generation):
                raise TaskSubmissionContextUnavailable("task_submission_context_invalid")
            remediation = candidates[0]

        locked_values = (
            task.project_id,
            task.locked_guide_version,
            task.locked_guide_source_snapshot_id,
            task.locked_guide_source_snapshot_hash,
            task.locked_effective_project_submission_artifact_policy_id,
            task.locked_effective_project_submission_artifact_policy_hash,
            task.locked_pre_submit_checker_policy_id,
            task.locked_pre_submit_checker_bundle_hash,
        )
        if any(value is None for value in locked_values):
            raise TaskSubmissionContextUnavailable("task_submission_context_invalid")
        try:
            locked_policy = TaskPolicyLineage.model_validate_json(json.dumps({
                key: str(value) if isinstance(value, UUID) else value
                for key in TaskPolicyLineage.model_fields
                for value in (getattr(task, key),)
            }))
            post_body = task.locked_post_submit_checker_policy_body
            selected_post = validate_stored_external_post_policy(post_body)
            if (
                selected_post.policy_sha256
                != locked_policy.locked_post_submit_checker_policy_hash
            ):
                raise ValueError("task post-submit policy body differs from locked identity")
            locked_project_context = TaskLockedProjectContextReferences(
                project_id=UUID(task.project_id),
                locked_contribution_policy_version_id=task.locked_contribution_policy_version_id,
                guide_version=task.locked_guide_version,
                source_snapshot_id=UUID(task.locked_guide_source_snapshot_id),
                source_snapshot_hash=task.locked_guide_source_snapshot_hash,
                effective_policy_id=UUID(
                    task.locked_effective_project_submission_artifact_policy_id
                ),
                effective_policy_hash=(
                    task.locked_effective_project_submission_artifact_policy_hash
                ),
                pre_submit_policy_id=UUID(task.locked_pre_submit_checker_policy_id),
                pre_submit_policy_bundle_hash=task.locked_pre_submit_checker_bundle_hash,
            )
            assignment_round = (
                await self._session.scalar(select(func.count(Submission.id)).where(
                    Submission.task_assignment_id == str(request.assignment_id),
                    Submission.version <= latest_assignment_submission.version,
                    Submission.status_reason.is_distinct_from(COVERAGE_RETURN_REASON),
                )) if latest_assignment_submission is not None else None
            )
            predecessor = (
                SubmissionPredecessorFacts(
                    submission_id=UUID(latest_assignment_submission.id),
                    version=latest_assignment_submission.version,
                    revision_round=assignment_round,
                )
                if latest_assignment_submission is not None
                else None
            )
            if (assignment.submitter_task_size != task.task_size
                    or assignment.submitter_award_definition_id != task.locked_submission_award_definition_id):
                raise ValueError("assignment reward selection differs from task")
            facts = TaskSubmissionContextFacts(
                task_id=request.task_id,
                assignment_id=request.assignment_id,
                contributor_id=request.contributor_id,
                status=task.status,
                kind="checker_remediation" if predecessor is not None else "initial",
                predecessor=predecessor,
                locked_project_context=locked_project_context,
                locked_policy=locked_policy,
                acceptance_criteria=task.acceptance_criteria,
                submitter_contribution_policy_version_id=assignment.submitter_contribution_policy_version_id,
                task_size=assignment.submitter_task_size,
                contribution_award_definition_id=assignment.submitter_award_definition_id,
                checker_remediation_manifest_id=(
                    UUID(str(remediation.id)) if remediation is not None else None
                ),
            )
            return facts, remediation
        except (TypeError, ValueError) as exc:
            raise TaskSubmissionContextUnavailable(
                "task_submission_context_invalid"
            ) from exc


    async def add_submission(self, submission: Submission) -> Submission:
        """Persist a submission packet and its evidence items.

        Args:
            submission: Submission model to persist.

        Returns:
            Persisted submission with generated database fields refreshed.
        """
        self._session.add(submission)
        await self._session.flush()
        await self._session.refresh(submission)
        return submission

    async def get_latest_submission_for_task(
        self,
        task_id: str,
        *,
        for_update: bool = False,
        populate_existing: bool = False,
    ) -> Submission | None:
        """Load the latest submission version for a task.

        Args:
            task_id: Task whose latest submission should be loaded.
            for_update: Whether to lock the selected Submission row.
            populate_existing: Whether to refresh an identity-mapped row from
                PostgreSQL.

        Returns:
            Latest submission by version when present; otherwise ``None``.
        """
        statement = (
            select(Submission)
            .where(Submission.task_id == task_id)
            .order_by(Submission.version.desc(), Submission.submitted_at.desc())
            .limit(1)
        )
        if for_update:
            statement = statement.with_for_update()
        if populate_existing:
            statement = statement.execution_options(populate_existing=True)
        result = await self._session.execute(statement)
        return result.scalar_one_or_none()

    async def lock_exact_submission_for_task(
        self, *, project_id: UUID, task_id: UUID, submission_id: UUID,
    ) -> Submission | None:
        """Lock one retained Submission after its TASK and Assignment owners."""
        with self._session.no_autoflush:
            return await self._session.scalar(
                select(Submission)
                .join(WorkstreamTask, WorkstreamTask.id == Submission.task_id)
                .where(
                    WorkstreamTask.project_id == str(project_id),
                    Submission.task_id == str(task_id),
                    Submission.id == str(submission_id),
                )
                .with_for_update(of=Submission)
                .execution_options(populate_existing=True)
            )

    async def add_audit_event(self, event: AuditEvent) -> AuditEvent:
        """Persist an audit event.

        Args:
            event: Audit event model to persist.

        Returns:
            Persisted audit event model.
        """
        return await self._audit_repository.add_audit_event(event)

    async def list_audit_events(self, entity_type: str, entity_id: str) -> Sequence[AuditEvent]:
        """List audit events for one entity in creation order.

        Args:
            entity_type: Entity type recorded in audit events.
            entity_id: Entity id recorded in audit events.

        Returns:
            Matching audit events ordered by creation time.
        """
        return await self._audit_repository.list_audit_events(entity_type, entity_id)
