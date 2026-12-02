"""Persistence for canonical actors and bounded legacy workflow metadata."""

from __future__ import annotations

import hashlib
from datetime import datetime
from uuid import UUID

from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.actors.models import (
    ActorIdentityLink,
    ActorProfile,
)


class ActorRepository:
    """Wrap canonical actor persistence in the caller-owned transaction."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def verified_notification_email(self, actor_id: UUID, issuer: str) -> str | None:
        """Read the active human's exact issuer-observed, verified mailbox."""
        return await self._session.scalar(
            select(ActorProfile.contact_email).join(
                ActorIdentityLink, ActorIdentityLink.actor_profile_id == ActorProfile.id,
            ).where(
                ActorProfile.id == str(actor_id), ActorProfile.actor_kind == "human",
                ActorProfile.status == "active", ActorIdentityLink.subject_kind == "human",
                ActorIdentityLink.status == "active", ActorIdentityLink.issuer == issuer,
                ActorIdentityLink.email_verified.is_(True),
            )
        )

    async def find_active_human_ids_by_verified_email(
        self,
        email: str,
        *,
        issuer: str | None = None,
        limit: int = 2,
    ) -> list[UUID]:
        """Find active human actor IDs owning one verified issuer email."""
        normalized = email.strip().lower()
        predicates = [
            ActorProfile.actor_kind == "human",
            ActorProfile.status == "active",
            ActorProfile.contact_email.is_not(None),
            func.lower(ActorProfile.contact_email) == normalized,
            ActorIdentityLink.subject_kind == "human",
            ActorIdentityLink.status == "active",
            ActorIdentityLink.email_verified.is_(True),
        ]
        if issuer is not None:
            predicates.append(ActorIdentityLink.issuer == issuer)
        rows = await self._session.scalars(
            select(ActorProfile.id)
            .join(
                ActorIdentityLink,
                ActorIdentityLink.actor_profile_id == ActorProfile.id,
            )
            .where(*predicates)
            .distinct()
            .order_by(ActorProfile.id)
            .limit(limit)
        )
        return [UUID(str(actor_id)) for actor_id in rows.all()]

    async def lock_external_identity(self, issuer: str, subject: str) -> None:
        """Serialize first access for one exact external identity."""
        key = self._advisory_key(issuer, subject)
        await self._session.execute(select(func.pg_advisory_xact_lock(key)))

    async def lock_service_identity(self, service_identity: str) -> None:
        """Serialize provisioning for one fixed local service identity."""
        key = self._advisory_key(service_identity, domain=b"\x01")
        await self._session.execute(select(func.pg_advisory_xact_lock(key)))

    @staticmethod
    def _advisory_key(*values: str, domain: bytes = b"") -> int:
        framed = bytearray(domain)
        for value in values:
            encoded = value.encode()
            framed.extend(len(encoded).to_bytes(4, "big"))
            framed.extend(encoded)
        digest = hashlib.sha256(framed).digest()
        return int.from_bytes(digest[:8], "big", signed=True)

    async def list_contributor_candidates(
        self,
        *,
        caller_actor_profile_id: UUID,
        cursor: tuple[datetime, UUID] | None,
        limit: int,
    ) -> list[ActorProfile]:
        """List unique eligible humans using a strict timestamp/UUID keyset."""
        active_link = exists(
            select(ActorIdentityLink.id).where(
                ActorIdentityLink.actor_profile_id == ActorProfile.id,
                ActorIdentityLink.status == "active",
            )
        )
        query = select(ActorProfile).where(
            ActorProfile.actor_kind == "human",
            ActorProfile.status == "active",
            ActorProfile.id != str(caller_actor_profile_id),
            active_link,
        )
        if cursor is not None:
            created_at, actor_profile_id = cursor
            query = query.where(
                or_(
                    ActorProfile.created_at > created_at,
                    (
                        (ActorProfile.created_at == created_at)
                        & (ActorProfile.id > str(actor_profile_id))
                    ),
                )
            )
        rows = await self._session.scalars(
            query.order_by(ActorProfile.created_at, ActorProfile.id).limit(limit + 1)
        )
        return list(rows.all())

    async def get_identity_link(
        self,
        issuer: str,
        subject: str,
        *,
        for_update: bool = False,
    ) -> ActorIdentityLink | None:
        """Load the immutable link for one issuer and opaque subject."""
        query = select(ActorIdentityLink).where(
            ActorIdentityLink.issuer == issuer,
            ActorIdentityLink.subject == subject,
        )
        if for_update:
            query = query.with_for_update()
        return await self._session.scalar(query.execution_options(populate_existing=True))

    async def get_identity_link_by_id(
        self,
        identity_link_id: str,
        *,
        for_update: bool = False,
    ) -> ActorIdentityLink | None:
        """Load one canonical identity link by its internal identifier."""
        query = select(ActorIdentityLink).where(ActorIdentityLink.id == identity_link_id)
        if for_update:
            query = query.with_for_update()
        return await self._session.scalar(query.execution_options(populate_existing=True))

    async def get_identity_link_for_actor(
        self,
        actor_profile_id: str,
    ) -> ActorIdentityLink | None:
        """Load the single identity link owned by one canonical actor."""
        query = select(ActorIdentityLink).where(
            ActorIdentityLink.actor_profile_id == actor_profile_id
        )
        return await self._session.scalar(query.execution_options(populate_existing=True))

    async def get_actor_profile(
        self,
        actor_profile_id: str,
        *,
        for_update: bool = False,
    ) -> ActorProfile | None:
        """Load one canonical actor profile."""
        query = select(ActorProfile).where(ActorProfile.id == actor_profile_id)
        if for_update:
            query = query.with_for_update()
        return await self._session.scalar(query.execution_options(populate_existing=True))

    async def lock_exact_actor_identity(
        self,
        actor_profile_id: str,
        identity_link_id: str,
    ) -> tuple[ActorProfile, ActorIdentityLink] | None:
        """Lock an exact canonical profile then its requested identity link."""
        profile = await self.get_actor_profile(actor_profile_id, for_update=True)
        if profile is None:
            return None
        link = await self.get_identity_link_by_id(identity_link_id, for_update=True)
        if link is None or link.actor_profile_id != actor_profile_id:
            return None
        return profile, link

    async def get_service_actor(
        self,
        service_identity: str,
    ) -> ActorProfile | None:
        """Load one fixed service ActorProfile by its immutable local identity."""
        query = select(ActorProfile).where(
            ActorProfile.actor_kind == "service",
            ActorProfile.service_identity == service_identity,
        )
        return await self._session.scalar(query.execution_options(populate_existing=True))

    async def add_actor_profile(self, profile: ActorProfile) -> ActorProfile:
        """Stage one canonical actor profile."""
        self._session.add(profile)
        await self._session.flush()
        return profile

    async def add_identity_link(self, link: ActorIdentityLink) -> ActorIdentityLink:
        """Stage one canonical identity link."""
        self._session.add(link)
        await self._session.flush()
        return link

    async def touch_verified_actor(
        self,
        profile: ActorProfile,
        link: ActorIdentityLink,
    ) -> None:
        """Record monotonic execution-time verification under canonical locks."""
        locked_profile = await self.get_actor_profile(profile.id, for_update=True)
        if locked_profile is None:
            raise RuntimeError("resolved actor profile disappeared")
        locked_link = await self.get_identity_link_by_id(link.id, for_update=True)
        if locked_link is None or locked_link.actor_profile_id != profile.id:
            raise RuntimeError("resolved identity link disappeared")
        await self._session.execute(
            update(ActorIdentityLink)
            .where(ActorIdentityLink.id == locked_link.id)
            .values(
                last_verified_at=func.greatest(
                    ActorIdentityLink.last_verified_at,
                    func.clock_timestamp(),
                )
            )
        )
        await self._session.execute(
            update(ActorProfile)
            .where(ActorProfile.id == locked_profile.id)
            .values(
                last_seen_at=func.greatest(
                    func.coalesce(ActorProfile.last_seen_at, func.clock_timestamp()),
                    func.clock_timestamp(),
                ),
                updated_at=func.greatest(
                    ActorProfile.updated_at,
                    func.clock_timestamp(),
                ),
            )
        )
        await self._session.flush()
