"""Private ART persistence primitives; no storage, acceptance or AUTH capability.

The future foreground composition must authorize and reserve physical capacity
before allowing storage writes. These flush-only operations leave root commits
and replay authorization to that composition. Expired foreground work is never
resumed by another request or by a background PRE worker.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import re
from uuid import UUID

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id
from app.modules.artifacts.api.submission_intake import (
    SealedSubmissionSource, SubmissionIntakeFailure, SubmissionIntakeMetadata, SubmissionSourceLocation,
    SubmissionIntakePreSourceFacts,
    SubmissionSourceCapacityLimits,
    SubmissionSourceCompletion, SubmissionSourceUpload, SubmissionSourceUploadIntent,
)
from app.modules.artifacts.intake.models import (
    SubmissionIntakeOperation, SubmissionSourceCharge, SubmissionSourceUploadReceipt,
)
from app.modules.artifacts.intake.capacity import SubmissionSourceCapacity
from app.modules.artifacts.models import ArtifactStorageNamespace
from app.modules.tasks.api.intake_custody import IntakeTaskCustodyPort
from app.modules.tasks.api.revision_expiry import TaskRevisionExpiryTarget
from app.modules.tasks.api.assignment_invalidation import AssignmentInvalidationTarget
from app.modules.tasks.api.submission_context import TaskSubmissionContextRequest


class IntakeCustodyConflict(RuntimeError):
    """A private owner conflict, never a quality verdict or permission grant."""


@dataclass(frozen=True, slots=True)
class ForegroundDeadline:
    """A fixed stage deadline observed on its clamped foreground lease."""

    expires_at: datetime
    failure_code: str


def clamped_foreground_deadline(row: SubmissionIntakeOperation) -> ForegroundDeadline | None:
    """Identify a hard stage deadline independently of an earlier rolling expiry."""
    if row.state == "receiving" and row.lease_expires_at == row.upload_deadline_at:
        return ForegroundDeadline(row.upload_deadline_at, "submission_upload_timeout")
    if row.state == "pre_checking" and row.lease_expires_at == row.pre_deadline_at:
        return ForegroundDeadline(row.lease_expires_at, "submission_pre_timeout")
    return None


class SubmissionIntakeRepository:
    """Persist exact source facts under TASK-first locks and a live owner fence."""

    def __init__(self, session: AsyncSession, tasks: IntakeTaskCustodyPort) -> None:
        self._session = session
        self._tasks = tasks
        self._capacity = SubmissionSourceCapacity(session)

    def _require_transaction(self) -> None:
        if not self._session.in_transaction() or self._session.in_nested_transaction():
            raise IntakeCustodyConflict("intake_requires_root_transaction")

    async def reserve(
        self, *, operation_id: UUID, metadata: SubmissionIntakeMetadata, actor_id: UUID, identity_link_id: UUID,
        idempotency_key: UUID, maximum_raw_bytes: int,
        upload_deadline_at: datetime, lease_expires_at: datetime,
        capacity_limits: SubmissionSourceCapacityLimits, declared_raw_bytes: int | None,
        upload_authorization_id: UUID | None = None,
        expected_raw_byte_count: int | None = None,
        expected_raw_sha256: str | None = None,
    ) -> SubmissionIntakeOperation:
        """Reserve command and physical bytes; callers still own AUTH and full T1 admission."""
        self._require_transaction()
        metadata = SubmissionIntakeMetadata.model_validate(metadata)
        if not isinstance(operation_id, UUID) or operation_id.version != 7:
            raise ValueError("intake operation requires a generated UUIDv7")
        snapshot = await self._tasks.claim(TaskSubmissionContextRequest(
            metadata.task_id, metadata.assignment_id, actor_id, select_predecessor=True,
        ), operation_id)
        namespace = await self._session.get(ArtifactStorageNamespace, "primary")
        if namespace is None:
            raise IntakeCustodyConflict("intake_namespace_unavailable")
        location = SubmissionSourceLocation(
            operation_id=operation_id, namespace_id=namespace.id,
            namespace_fingerprint=namespace.namespace_fingerprint,
            provider_profile=namespace.provider_profile,
        )
        context = json.loads(snapshot.context_json)
        command_metadata = metadata.model_dump(mode="json", exclude={"finding_responses"})
        command_metadata.update(
            predecessor_submission_id=str(snapshot.predecessor_submission_id) if snapshot.predecessor_submission_id else None,
            revision_preparation_id=str(snapshot.revision_preparation_id) if snapshot.revision_preparation_id else None,
            revision_preparation_sha256=snapshot.revision_preparation_sha256,
        )
        finding_responses_json = (
            [item.model_dump(mode="json") for item in metadata.finding_responses]
            if metadata.finding_responses
            else None
        )
        finding_responses_sha256 = (
            canonical_json_hash(finding_responses_json)
            if finding_responses_json is not None
            else None
        )
        row = SubmissionIntakeOperation(
            id=str(operation_id), project_id=str(snapshot.project_id),
            task_id=str(metadata.task_id), assignment_id=str(metadata.assignment_id),
            actor_profile_id=str(actor_id), identity_link_id=str(identity_link_id),
            idempotency_key=str(idempotency_key), command_metadata=command_metadata,
            metadata_sha256=metadata.metadata_sha256(), locked_task_context=context,
            locked_context_sha256=canonical_json_hash(context), eligible_task_status=snapshot.eligible_status,
            namespace_id=location.namespace_id, namespace_fingerprint=location.namespace_fingerprint,
            provider_profile=location.provider_profile, object_ref=location.object_ref,
            maximum_raw_bytes=maximum_raw_bytes, state="receiving",
            lease_id=str(new_record_id()), lease_generation=1,
            lease_expires_at=lease_expires_at, upload_deadline_at=upload_deadline_at,
            upload_authorization_id=str(upload_authorization_id) if upload_authorization_id is not None else None,
            expected_raw_byte_count=expected_raw_byte_count,
            expected_raw_sha256=expected_raw_sha256,
            finding_responses_json=finding_responses_json,
            finding_responses_sha256=finding_responses_sha256,
        )
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        await self._capacity.reserve(row, limits=capacity_limits, declared_raw_bytes=declared_raw_bytes)
        return row

    async def find_actor_key(self, actor_id: UUID, key: UUID) -> SubmissionIntakeOperation | None:
        """Resolve immutable caller identity before current TASK eligibility; not AUTH."""
        self._require_transaction()
        return await self._session.scalar(select(SubmissionIntakeOperation).where(
            SubmissionIntakeOperation.actor_profile_id == str(actor_id),
            SubmissionIntakeOperation.idempotency_key == str(key),
        ).execution_options(populate_existing=True))

    async def _lock(self, operation_id: UUID) -> SubmissionIntakeOperation:
        self._require_transaction()
        task_id = await self._session.scalar(select(SubmissionIntakeOperation.task_id).where(
            SubmissionIntakeOperation.id == str(operation_id),
        ))
        if task_id is None:
            raise IntakeCustodyConflict("intake_unavailable")
        await self._tasks.lock(UUID(task_id))
        row = await self._session.scalar(select(SubmissionIntakeOperation).where(
            SubmissionIntakeOperation.id == str(operation_id),
        ).with_for_update().execution_options(populate_existing=True))
        if row is None:
            raise IntakeCustodyConflict("intake_unavailable")
        return row

    async def _owned(self, operation_id: UUID, lease_id: UUID, generation: int) -> SubmissionIntakeOperation:
        row = await self._lock(operation_id)
        now = await self._session.scalar(select(func.clock_timestamp()))
        if (row.state not in {"receiving", "pre_checking"} or row.lease_id != str(lease_id)
                or row.lease_generation != generation or row.lease_expires_at <= now):
            raise IntakeCustodyConflict("intake_owner_stale")
        return row

    async def lock_pre_source(
        self, *, source: SealedSubmissionSource, lease_id: UUID, generation: int,
    ) -> SubmissionIntakePreSourceFacts:
        """Hold TASK/ART custody for an exact, live sealed source; never grant I/O."""
        source = SealedSubmissionSource.model_validate(source)
        if type(lease_id) is not UUID or type(generation) is not int or generation < 1:
            raise IntakeCustodyConflict("intake_owner_stale")
        row = await self._owned(source.location.operation_id, lease_id, generation)
        project_id = await self._tasks.require_active(UUID(row.task_id), UUID(row.id))
        if (row.state != "pre_checking" or project_id != UUID(row.project_id)
                or row.provider_generation is None or self._sealed_source(row) != source):
            raise IntakeCustodyConflict("intake_pre_source_changed")
        return SubmissionIntakePreSourceFacts(
            source=source, project_id=project_id, task_id=UUID(row.task_id),
            assignment_id=UUID(row.assignment_id), actor_profile_id=UUID(row.actor_profile_id),
            identity_link_id=UUID(row.identity_link_id), metadata_sha256=row.metadata_sha256,
            locked_context_sha256=row.locked_context_sha256, lease_id=UUID(row.lease_id),
            lease_generation=row.lease_generation, lease_expires_at=row.lease_expires_at,
            pre_deadline_at=row.pre_deadline_at,
        )

    @staticmethod
    def _sealed_source(row: SubmissionIntakeOperation) -> SealedSubmissionSource:
        """Recover the exact source from durable columns after sealing."""
        return SealedSubmissionSource(
            location=SubmissionSourceLocation(
                operation_id=UUID(row.id), namespace_id=row.namespace_id,
                namespace_fingerprint=row.namespace_fingerprint, provider_profile=row.provider_profile,
            ), provider_generation=row.provider_generation, raw_sha256=row.raw_sha256,
            raw_byte_count=row.raw_byte_count, sealed_upload_fence=row.sealed_upload_fence,
        )

    async def _upload_intent(
        self, row: SubmissionIntakeOperation, receipt: SubmissionSourceUploadReceipt,
    ) -> SubmissionSourceUploadIntent:
        """Reconstruct provider bounds only from immutable operation-owned facts."""
        charge = await self._session.get(SubmissionSourceCharge, row.id)
        if charge is None:
            raise IntakeCustodyConflict("intake_source_charge_missing")
        return SubmissionSourceUploadIntent(
            location=SubmissionSourceLocation(
                operation_id=UUID(row.id), namespace_id=row.namespace_id,
                namespace_fingerprint=row.namespace_fingerprint, provider_profile=row.provider_profile,
            ),
            upload_fence=receipt.upload_fence, maximum_raw_bytes=row.maximum_raw_bytes,
            declared_raw_bytes=charge.declared_raw_bytes, part_bytes=receipt.part_bytes,
            idle_timeout_seconds=receipt.idle_timeout_seconds, upload_deadline_at=row.upload_deadline_at,
        )

    async def prepare_upload(
        self, operation_id: UUID, lease_id: UUID, generation: int, *,
        part_bytes: int, idle_timeout_seconds: float,
    ) -> SubmissionSourceUploadIntent:
        """Record initiation intent once; caller commits it before provider begin."""
        row = await self._owned(operation_id, lease_id, generation)
        if row.state != "receiving" or row.raw_sha256 is not None:
            raise IntakeCustodyConflict("intake_upload_not_receiving")
        if await self._session.get(SubmissionSourceUploadReceipt, row.id) is not None:
            raise IntakeCustodyConflict("intake_upload_already_initiated")
        receipt = SubmissionSourceUploadReceipt(
            operation_id=row.id, upload_fence=generation, part_bytes=part_bytes,
            idle_timeout_seconds=idle_timeout_seconds,
        )
        intent = await self._upload_intent(row, receipt)
        self._session.add(receipt)
        await self._session.flush()
        return intent

    async def record_upload(
        self, operation_id: UUID, lease_id: UUID, generation: int, *, upload: SubmissionSourceUpload,
    ) -> None:
        """Persist the exact begun handle before the first part may be sent."""
        row = await self._owned(operation_id, lease_id, generation)
        upload = SubmissionSourceUpload.model_validate(upload)
        receipt = await self._session.get(SubmissionSourceUploadReceipt, row.id)
        if (row.state != "receiving" or receipt is None
                or upload.intent != await self._upload_intent(row, receipt)):
            raise IntakeCustodyConflict("intake_upload_receipt_mismatch")
        if receipt.provider_upload_id is not None:
            if receipt.provider_upload_id != upload.provider_upload_id:
                raise IntakeCustodyConflict("intake_upload_handle_immutable")
            return
        receipt.provider_upload_id = upload.provider_upload_id
        receipt.handle_recorded_at = func.clock_timestamp()
        await self._session.flush()

    async def record_eof(self, operation_id: UUID, lease_id: UUID, generation: int,
                         *, completion: SubmissionSourceCompletion) -> None:
        """Persist raw identity and exact receipts before external completion."""
        row = await self._owned(operation_id, lease_id, generation)
        completion = SubmissionSourceCompletion.model_validate(completion)
        if row.state != "receiving" or row.raw_sha256 is not None:
            raise IntakeCustodyConflict("intake_eof_already_recorded")
        receipt = await self._session.get(SubmissionSourceUploadReceipt, row.id)
        if (receipt is None or receipt.provider_upload_id is None
                or completion.upload.intent != await self._upload_intent(row, receipt)
                or completion.upload.provider_upload_id != receipt.provider_upload_id):
            raise IntakeCustodyConflict("intake_completion_receipt_mismatch")
        if row.expected_raw_sha256 is not None and (
            completion.raw_sha256 != row.expected_raw_sha256
            or completion.raw_byte_count != row.expected_raw_byte_count
        ):
            raise SubmissionIntakeFailure("submission_upload_content_mismatch")
        row.raw_sha256, row.raw_byte_count = completion.raw_sha256, completion.raw_byte_count
        row.eof_at = func.clock_timestamp()
        await self._session.flush()
        receipt.completion_parts = [part.model_dump(mode="json") for part in completion.parts]
        receipt.completion_recorded_at = func.clock_timestamp()
        await self._session.flush()

    async def seal(self, operation_id: UUID, lease_id: UUID, generation: int,
                   *, provider_generation: str, pre_deadline_at: datetime,
                   lease_expires_at: datetime) -> SealedSubmissionSource:
        """Bind the known completed generation; this does not prove provider I/O."""
        row = await self._owned(operation_id, lease_id, generation)
        if row.state != "receiving" or row.raw_sha256 is None or row.provider_generation is not None:
            raise IntakeCustodyConflict("intake_source_not_sealable")
        row.provider_generation, row.pre_deadline_at = provider_generation, pre_deadline_at
        row.sealed_at, row.sealed_upload_fence = func.clock_timestamp(), generation
        row.state, row.lease_expires_at = "pre_checking", lease_expires_at
        await self._session.flush()
        await self._session.refresh(row)
        await self._capacity.seal(row)
        return self._sealed_source(row)

    async def heartbeat(self, operation_id: UUID, lease_id: UUID, generation: int,
                        *, lease_duration: timedelta) -> tuple[float, ForegroundDeadline | None]:
        """Renew custody and report remaining time and any binding stage deadline."""
        if not isinstance(lease_duration, timedelta) or lease_duration <= timedelta(0):
            raise ValueError("foreground lease duration must be positive")
        row = await self._owned(operation_id, lease_id, generation)
        now = await self._session.scalar(select(func.clock_timestamp()))
        deadline = row.upload_deadline_at if row.state == "receiving" else row.pre_deadline_at
        extension = min(lease_duration, deadline - now)
        row.lease_expires_at = max(row.lease_expires_at, now + extension)
        await self._session.flush()
        now = await self._session.scalar(select(func.clock_timestamp()))
        return (row.lease_expires_at - now).total_seconds(), clamped_foreground_deadline(row)

    async def terminalize(
        self, operation_id: UUID, lease_id: UUID, generation: int, *,
        state: str, failure_code: str, deadline: ForegroundDeadline | None = None,
    ) -> str:
        """Fence conclusively ended foreground work and clear only its task guard."""
        if state not in {"failed", "rejected", "cancelled"}:
            raise IntakeCustodyConflict("intake_terminal_state_invalid")
        row = await self._owned(operation_id, lease_id, generation)
        if deadline is not None and deadline == clamped_foreground_deadline(row):
            failure_code = deadline.failure_code
        await self._terminal(row, state, failure_code)
        return failure_code

    async def expire_revision(self, operation_id: UUID, target: TaskRevisionExpiryTarget) -> None:
        """Participate only after TASK consumed expiry authority and fenced its event.

        This primitive grants no authority. The composition root shares the
        authorized TASK transaction; any mismatch rolls back the entire expiry.
        """
        target = TaskRevisionExpiryTarget.model_validate(target)
        row = await self._lock(operation_id)
        if (row.state not in {"receiving", "pre_checking"}
                or row.eligible_task_status != "needs_revision"
                or (row.project_id, row.task_id, row.assignment_id, row.actor_profile_id) != (
                    str(target.project_id), str(target.task_id), str(target.assignment_id), str(target.contributor_id))
                or row.command_metadata["predecessor_submission_id"] != str(target.source_submission_id)):
            raise IntakeCustodyConflict("revision_intake_expiry_mismatch")
        await self._tasks.require_active(target.task_id, operation_id)
        now = await self._session.scalar(select(func.clock_timestamp()))
        state = "abandoned" if row.lease_expires_at <= now else "cancelled"
        await self._terminal(row, state, "revision_deadline_expired")

    async def cancel_assignment(self, operation_id: UUID, target: AssignmentInvalidationTarget) -> None:
        """End exact initial intake inside the authorized TASK invalidation root."""
        target = AssignmentInvalidationTarget.model_validate(target)
        row = await self._lock(operation_id)
        if (row.state not in {"receiving", "pre_checking"}
                or row.eligible_task_status != "in_progress"
                or (row.project_id, row.task_id, row.assignment_id, row.actor_profile_id) != (
                    str(target.project_id), str(target.task_id), str(target.assignment_id), str(target.contributor_id))
                or row.command_metadata["predecessor_submission_id"] is not None):
            raise IntakeCustodyConflict("assignment_intake_cancellation_mismatch")
        await self._tasks.require_active(target.task_id, operation_id)
        now = await self._session.scalar(select(func.clock_timestamp()))
        state = "abandoned" if row.lease_expires_at <= now else "cancelled"
        await self._terminal(row, state, "submission_unavailable")

    async def abandon_expired(
        self, operation_id: UUID, *, deadline_owner: tuple[UUID, int] | None = None,
    ) -> bool:
        """Recovery can end expired foreground custody, never resume or accept it."""
        row = await self._lock(operation_id)
        now = await self._session.scalar(select(func.clock_timestamp()))
        if row.state not in {"receiving", "pre_checking"} or row.lease_expires_at > now:
            return False
        code = "submission_foreground_expired"
        if deadline_owner is not None:
            lease_id, generation = deadline_owner
            deadline = clamped_foreground_deadline(row)
            if (deadline is None
                    or row.lease_id != str(lease_id) or row.lease_generation != generation):
                return False
            code = deadline.failure_code
        await self._terminal(row, "abandoned", code)
        return True

    async def _terminal(self, row: SubmissionIntakeOperation, state: str, code: str) -> None:
        if re.fullmatch(r"[a-z][a-z0-9_]{0,99}", code) is None:
            raise IntakeCustodyConflict("intake_failure_code_invalid")
        row.state, row.failure_code = state, code
        row.lease_generation += 1
        row.terminal_at = func.clock_timestamp()
        await self._session.flush()
        await self._tasks.release(UUID(row.task_id), UUID(row.id))
