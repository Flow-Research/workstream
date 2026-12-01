"""Durable outbox consumer for HumanReviewAdmissionRequested."""

from __future__ import annotations

import json
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.outbox.api import HandlerOutcome, OutboxEventEnvelope
from app.modules.reviews.service import HumanReviewService


class HumanReviewAdmissionHandler:
    """Consume HumanReviewAdmissionRequested and idempotently admit into REV queue."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def __call__(self, envelope: OutboxEventEnvelope) -> HandlerOutcome:
        if envelope.event_type != "HumanReviewAdmissionRequested":
            return HandlerOutcome.REJECT
        try:
            payload = json.loads(envelope.payload_json)
            manifest_id = UUID(str(payload["routing_manifest_id"]))
        except (KeyError, TypeError, ValueError):
            return HandlerOutcome.REJECT
        async with self._sessions() as session, session.begin():
            await HumanReviewService(session).admit_from_routing_manifest(manifest_id)
        return HandlerOutcome.ACKNOWLEDGE
