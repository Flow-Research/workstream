"""Dependency-free read/locking currentness port for Finance source-custody verification (§8.5)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


class FulfillmentSourceCurrentnessError(RuntimeError):
    """Closed error raised when canonical Workstream source currentness fails."""

    def __init__(self, code: str, message: str | None = None) -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True, slots=True)
class CanonicalBindingFacts:
    """Immutable snapshot of a locked canonical compensation adapter binding."""

    binding_id: UUID
    project_id: UUID
    instrument_type: str
    route_key: str
    adapter_actor_id: UUID
    status: str
    binding_lifecycle_version: int


@dataclass(frozen=True, slots=True)
class FulfillmentSourceCurrentnessFacts:
    """Immutable locked facts for one canonical Workstream fulfillment root."""

    source_instance_id: UUID
    fulfillment_root_id: UUID
    award_id: UUID
    project_id: UUID
    admission_generation: int
    root_ordinal: int
    source_award_digest: str
    obligation_digest: str
    obligation_body: dict
    binding: CanonicalBindingFacts
    has_fulfilled_receipt: bool
    fulfilled_external_event_id: UUID | None
    has_fulfillment_exception: bool
    latest_exception_event_id: UUID | None


class FulfillmentSourceCurrentnessPort(Protocol):
    """Read/locking source-custody port; callers hold REV before calling and never get ORM rows."""

    async def lock_binding(self, binding_id: UUID) -> CanonicalBindingFacts:
        """Lock and return canonical binding facts for Finance configuration."""
        ...

    async def lock_source_for_admission(
        self,
        *,
        source_instance_id: UUID,
        award_id: UUID,
        current_generation: int,
        draining_cutoff_generation: int | None = None,
        draining_cutoff_ordinal: int | None = None,
    ) -> FulfillmentSourceCurrentnessFacts:
        """Verify first-admission predicate (§8.5 row 1) under caller-held REV custody."""
        ...

    async def lock_source_for_effect(
        self,
        *,
        source_instance_id: UUID,
        award_id: UUID,
        expected_binding_id: UUID,
        expected_source_award_digest: str,
        expected_obligation_digest: str,
    ) -> FulfillmentSourceCurrentnessFacts:
        """Verify effect-producing predicate (§8.5 row 2): active binding, no fulfilled/exception."""
        ...

    async def lock_source_for_observation(
        self,
        *,
        source_instance_id: UUID,
        award_id: UUID,
    ) -> FulfillmentSourceCurrentnessFacts:
        """Verify observation/replay predicate (§8.5 row 4); suspended binding/old generation ok."""
        ...
