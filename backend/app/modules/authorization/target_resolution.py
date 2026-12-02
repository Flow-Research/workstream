"""Resolve verified Flow Identity email targets for role-grant issuance."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.api_controls import StructuredHTTPException
from app.modules.authorization.api import authorization_resource_selector_id


async def resolve_grant_target_actor_id(
    find_by_verified_email: Callable[..., Awaitable[list[UUID]]],
    *,
    target_actor_profile_id: UUID | None,
    target_actor_email: str | None,
    caller_actor_profile_id: UUID,
    issuer: str | None = None,
) -> tuple[UUID, bool]:
    """Map an optional verified Flow Identity email to its unique active human actor ID."""
    if target_actor_profile_id is not None:
        return target_actor_profile_id, False
    assert target_actor_email is not None
    matches = await find_by_verified_email(target_actor_email, issuer=issuer)
    if len(matches) == 1:
        return matches[0], False
    if len(matches) > 1:
        probe_target = next(
            (actor_id for actor_id in matches if actor_id != caller_actor_profile_id),
            matches[0],
        )
        return probe_target, True
    return (
        authorization_resource_selector_id("actor_email", target_actor_email.strip().lower()),
        False,
    )


async def reject_ambiguous_target_email(session: AsyncSession, ambiguous: bool) -> None:
    """Fail closed with 409 after authorization succeeds if >1 active human shares the email."""
    if ambiguous:
        await session.rollback()
        raise StructuredHTTPException(
            status_code=409,
            detail="Multiple active actors match target_actor_email; supply target_actor_profile_id",
            error_code="target_actor_email_ambiguous",
            error_message="Multiple active actors match target_actor_email; supply target_actor_profile_id",
        )
