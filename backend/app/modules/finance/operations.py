"""Idempotent Finance admin operation ledger helper (zero secret/OTP persistence)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.hashing import canonical_json_hash
from app.core.identifiers import new_record_id
from app.modules.finance.errors import FinanceConflictError
from app.modules.finance.models import FinanceAdminOperation


@dataclass(frozen=True, slots=True)
class OperationReplayResult:
    """Stored immutable response returned on exact actor/action/operation_key/digest replay."""

    http_status: int
    response_body: dict[str, Any]


def compute_operation_digest(payload: dict[str, Any]) -> str:
    """Compute canonical SHA-256 digest of a non-secret Finance admin request payload."""
    return canonical_json_hash(payload)


async def find_operation_replay(
    session: AsyncSession,
    *,
    actor_id: UUID,
    action_id: str,
    operation_key: str,
    request_digest: str,
) -> OperationReplayResult | None:
    """Return stored result on exact replay, raise 409 on digest conflict, or None if new."""
    existing = await session.scalar(
        select(FinanceAdminOperation)
        .where(
            FinanceAdminOperation.operation_key == operation_key,
            FinanceAdminOperation.action_id == action_id,
            FinanceAdminOperation.actor_id == actor_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if existing is None:
        return None
    if existing.request_digest != request_digest:
        raise FinanceConflictError(
            "IDEMPOTENCY_KEY_CONFLICT",
            "Idempotency-Key was already used with a different request payload.",
        )
    return OperationReplayResult(
        http_status=existing.http_status,
        response_body=dict(existing.response_body),
    )


async def record_operation_result(
    session: AsyncSession,
    *,
    operation_key: str,
    action_id: str,
    actor_id: UUID,
    project_id: UUID | None,
    request_digest: str,
    http_status: int,
    response_body: dict[str, Any],
    authorization_decision_id: UUID,
    audit_event_id: UUID,
) -> FinanceAdminOperation:
    """Persist the immutable non-secret operation outcome inside the caller's transaction."""
    row = FinanceAdminOperation(
        id=new_record_id(),
        operation_key=operation_key,
        action_id=action_id,
        actor_id=actor_id,
        project_id=project_id,
        request_digest=request_digest,
        result_digest=canonical_json_hash(response_body),
        http_status=http_status,
        response_body=dict(response_body),
        authorization_decision_id=authorization_decision_id,
        audit_event_id=audit_event_id,
    )
    session.add(row)
    await session.flush()
    return row
