"""Hidden caller-transaction service for immutable external-checker registration."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.identifiers import new_record_id
from app.modules.checkers.api.external import (
    ExternalCheckerImageNotCached,
    ExternalCheckerRegistrationAuthorityFacts,
    ExternalCheckerRegistrationAuthorityPort,
    ExternalCheckerRegistrationCommand,
    ExternalCheckerRegistrationPreparation,
    ExternalCheckerRegistryConflict,
    ExternalCheckerRegistryEntry,
    ExternalCheckerRegistryNotFound,
    ExternalCheckerRegistryUnavailable,
    ExternalCheckerResourceLimits,
    ExternalCheckerSchema,
    external_checker_registration_request_digest,
)
from app.modules.checkers.models import ExternalCheckerRegistryEntryRecord


def _schema_values(prefix: str, schema: ExternalCheckerSchema) -> dict[str, object]:
    """Flatten one validated schema into its closed persistence columns."""
    return {
        f"{prefix}_schema_id": schema.schema_id,
        f"{prefix}_schema_version": schema.schema_version,
        f"{prefix}_schema_sha256": schema.schema_sha256,
        f"{prefix}_schema_document": schema.document,
    }


def _row_entry(row: ExternalCheckerRegistryEntryRecord) -> ExternalCheckerRegistryEntry:
    """Revalidate a stored row through the immutable public registry value."""
    return ExternalCheckerRegistryEntry(
        registry_entry_id=UUID(str(row.id)),
        registration_operation_id=row.registration_operation_id,
        registered_by_actor_profile_id=UUID(row.registered_by_actor_profile_id),
        authorization_decision_event_id=UUID(row.authorization_decision_event_id),
        created_at=row.created_at,
        capability_id=row.capability_id,
        capability_version=row.capability_version,
        phase=row.phase,
        image_digest=row.image_digest,
        configuration_schema=ExternalCheckerSchema(
            schema_id=row.configuration_schema_id,
            schema_version=row.configuration_schema_version,
            schema_sha256=row.configuration_schema_sha256,
            document=row.configuration_schema_document,
        ),
        input_schema=ExternalCheckerSchema(
            schema_id=row.input_schema_id,
            schema_version=row.input_schema_version,
            schema_sha256=row.input_schema_sha256,
            document=row.input_schema_document,
        ),
        output_schema=ExternalCheckerSchema(
            schema_id=row.output_schema_id,
            schema_version=row.output_schema_version,
            schema_sha256=row.output_schema_sha256,
            document=row.output_schema_document,
        ),
        resources=ExternalCheckerResourceLimits(
            cpu_millis=row.cpu_millis,
            memory_bytes=row.memory_bytes,
            deadline_ms=row.deadline_ms,
            maximum_output_bytes=row.maximum_output_bytes,
        ),
        entry_digest=row.entry_digest,
    )


class ExternalCheckerRegistryRepository:
    """Flush-only persistence for one caller-owned registration transaction."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind flush-only registry persistence to the caller's session."""
        self._session = session

    async def lock_registration_scopes(
        self, operation_id: UUID, *, capability_id: str, capability_version: str, phase: str
    ) -> None:
        """Serialize operation replay and immutable logical identity publication."""
        for value in (
            f"external-checker-operation:{operation_id}",
            f"external-checker-identity:{phase}:{capability_id}:{capability_version}",
        ):
            await self._session.execute(
                text("select pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
                {"scope": value},
            )

    async def by_operation(self, operation_id: UUID) -> ExternalCheckerRegistryEntryRecord | None:
        """Read the row reserved by one idempotent registration operation."""
        return await self._session.scalar(
            select(ExternalCheckerRegistryEntryRecord).where(
                ExternalCheckerRegistryEntryRecord.registration_operation_id == operation_id
            )
        )

    async def by_identity(
        self, *, capability_id: str, capability_version: str, phase: str
    ) -> ExternalCheckerRegistryEntryRecord | None:
        """Read the immutable row for one capability, version and phase."""
        return await self._session.scalar(
            select(ExternalCheckerRegistryEntryRecord).where(
                ExternalCheckerRegistryEntryRecord.capability_id == capability_id,
                ExternalCheckerRegistryEntryRecord.capability_version == capability_version,
                ExternalCheckerRegistryEntryRecord.phase == phase,
            )
        )

    async def by_exact_id(
        self, registry_entry_id: UUID
    ) -> ExternalCheckerRegistryEntryRecord | None:
        """Read one exact durable registry identity without latest selection."""
        return await self._session.get(
            ExternalCheckerRegistryEntryRecord,
            registry_entry_id,
            populate_existing=True,
        )

    async def all_entries(self) -> tuple[ExternalCheckerRegistryEntryRecord, ...]:
        """Read the complete immutable inventory in one deterministic order."""
        return tuple(
            await self._session.scalars(
                select(ExternalCheckerRegistryEntryRecord).order_by(
                    ExternalCheckerRegistryEntryRecord.phase,
                    ExternalCheckerRegistryEntryRecord.capability_id,
                    ExternalCheckerRegistryEntryRecord.capability_version,
                )
            )
        )

    async def add(self, row: ExternalCheckerRegistryEntryRecord) -> None:
        """Flush and refresh one row without committing the caller transaction."""
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)


class ExternalCheckerRegistryReader:
    """Authority-neutral exact metadata reads for trusted policy compilation."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repository = ExternalCheckerRegistryRepository(session)

    def _require_root_transaction(self) -> None:
        transaction = self._session.sync_session.get_transaction()
        if (
            transaction is None
            or not transaction.is_active
            or self._session.in_nested_transaction()
        ):
            raise ExternalCheckerRegistryUnavailable("external_checker_registry_unavailable")

    async def read_exact(
        self, registry_entry_id: UUID, entry_digest: str
    ) -> ExternalCheckerRegistryEntry:
        self._require_root_transaction()
        if type(registry_entry_id) is not UUID or type(entry_digest) is not str:
            raise ExternalCheckerRegistryUnavailable("external_checker_registry_unavailable")
        row = await self._repository.by_exact_id(registry_entry_id)
        if row is None or row.entry_digest != entry_digest:
            raise ExternalCheckerRegistryUnavailable("external_checker_registry_unavailable")
        return _row_entry(row)

    async def read_identity(
        self, *, capability_id: str, capability_version: str, phase: str
    ) -> ExternalCheckerRegistryEntry:
        self._require_root_transaction()
        if (
            type(capability_id) is not str
            or type(capability_version) is not str
            or phase not in {"pre_submit", "post_submit"}
        ):
            raise ExternalCheckerRegistryUnavailable("external_checker_registry_unavailable")
        row = await self._repository.by_identity(
            capability_id=capability_id,
            capability_version=capability_version,
            phase=phase,
        )
        if row is None:
            raise ExternalCheckerRegistryUnavailable("external_checker_registry_unavailable")
        return _row_entry(row)

    async def list_entries(self) -> tuple[ExternalCheckerRegistryEntry, ...]:
        """Expose every immutable capability to a new compilation attempt."""
        self._require_root_transaction()
        return tuple(_row_entry(row) for row in await self._repository.all_entries())


class ExternalCheckerRegistryService:
    """Publish immutable registry metadata without granting execution authority."""

    def __init__(
        self,
        session: AsyncSession,
        authority: ExternalCheckerRegistrationAuthorityPort,
    ) -> None:
        """Compose caller-owned persistence with fresh registration authority."""
        self._session = session
        self._authority = authority
        self._repository = ExternalCheckerRegistryRepository(session)

    def _require_root_transaction(self) -> None:
        """Reject absent, inactive or nested caller transaction ownership."""
        transaction = self._session.sync_session.get_transaction()
        if (
            transaction is None
            or not transaction.is_active
            or self._session.in_nested_transaction()
        ):
            raise ExternalCheckerRegistryUnavailable("external_checker_registry_unavailable")

    async def register(
        self,
        command: ExternalCheckerRegistrationCommand,
        *,
        cached_image_digests: frozenset[str] | None = None,
        runner_unavailable: bool = False,
    ) -> ExternalCheckerRegistryEntry:
        """Authorize, publish or exactly replay one immutable registry entry."""
        self._require_root_transaction()
        command = ExternalCheckerRegistrationCommand.model_validate(command)
        preparation = ExternalCheckerRegistrationPreparation(
            actor_profile_id=command.actor_profile_id,
            operation_id=command.operation_id,
            entry_digest=command.spec.spec_digest,
        )
        try:
            prepared = await self._authority.prepare_registration(preparation)
        except ExternalCheckerRegistryUnavailable:
            raise
        except Exception as exc:
            raise ExternalCheckerRegistryUnavailable(
                "external_checker_registry_unavailable"
            ) from exc
        try:
            await self._repository.lock_registration_scopes(
                command.operation_id,
                capability_id=command.spec.capability_id,
                capability_version=command.spec.capability_version,
                phase=command.spec.phase,
            )
            replay = await self._repository.by_operation(command.operation_id)
            registry_entry_id = (
                UUID(str(replay.id)) if replay is not None else new_record_id()
            )
            request_digest = external_checker_registration_request_digest(
                command, registry_entry_id
            )
            if replay is not None and not self._matches_command(
                replay, command, request_digest
            ):
                raise ExternalCheckerRegistryConflict(
                    "external_checker_registry_conflict"
                )
            if replay is None and (
                await self._repository.by_identity(
                    capability_id=command.spec.capability_id,
                    capability_version=command.spec.capability_version,
                    phase=command.spec.phase,
                )
                is not None
            ):
                raise ExternalCheckerRegistryConflict(
                    "external_checker_registry_conflict"
                )
            facts = ExternalCheckerRegistrationAuthorityFacts(
                actor_profile_id=command.actor_profile_id,
                operation_id=command.operation_id,
                registry_entry_id=registry_entry_id,
                request_digest=request_digest,
                entry_digest=command.spec.spec_digest,
            )
            authority = await self._authority.consume_registration(
                prepared, preparation, facts
            )
            if authority.actor_profile_id != command.actor_profile_id:
                raise ExternalCheckerRegistryUnavailable(
                    "external_checker_registry_unavailable"
                )
            if replay is not None:
                return _row_entry(replay)
            if runner_unavailable:
                raise ExternalCheckerRegistryUnavailable(
                    "external_checker_registry_unavailable"
                )
            if (
                cached_image_digests is not None
                and command.spec.image_digest not in cached_image_digests
            ):
                raise ExternalCheckerImageNotCached(
                    "external_checker_image_not_cached"
                )
            spec = command.spec
            row = ExternalCheckerRegistryEntryRecord(
                id=registry_entry_id,
                registration_operation_id=command.operation_id,
                request_digest=request_digest,
                capability_id=spec.capability_id,
                capability_version=spec.capability_version,
                phase=spec.phase,
                image_digest=spec.image_digest,
                **_schema_values("configuration", spec.configuration_schema),
                **_schema_values("input", spec.input_schema),
                **_schema_values("output", spec.output_schema),
                **spec.resources.model_dump(),
                entry_digest=spec.spec_digest,
                registered_by_actor_profile_id=str(command.actor_profile_id),
                authorization_decision_event_id=str(
                    authority.authorization_decision_event_id
                ),
            )
            await self._repository.add(row)
            return _row_entry(row)
        finally:
            self._authority.close_registration(prepared)

    async def read_authorized(
        self, actor_profile_id: UUID, registry_entry_id: UUID,
    ) -> ExternalCheckerRegistryEntry:
        """Return one exact row only after current system Operator authority."""
        self._require_root_transaction()
        await self._authority.prepare_read(actor_profile_id)
        row = await self._repository.by_exact_id(registry_entry_id)
        if row is None:
            raise ExternalCheckerRegistryNotFound("external_checker_registry_not_found")
        entry = _row_entry(row)
        await self._authority.authorize_read(
            ExternalCheckerRegistrationAuthorityFacts(
                actor_profile_id=actor_profile_id,
                operation_id=entry.registration_operation_id,
                registry_entry_id=entry.registry_entry_id,
                request_digest=row.request_digest,
                entry_digest=entry.entry_digest,
            )
        )
        return entry

    async def read_exact(
        self, registry_entry_id: UUID, entry_digest: str
    ) -> ExternalCheckerRegistryEntry:
        """Read one exact row; never select a current/latest version."""
        return await ExternalCheckerRegistryReader(self._session).read_exact(
            registry_entry_id, entry_digest
        )

    async def read_identity(
        self, *, capability_id: str, capability_version: str, phase: str
    ) -> ExternalCheckerRegistryEntry:
        """Resolve the immutable identity during trusted approval compilation."""
        return await ExternalCheckerRegistryReader(self._session).read_identity(
            capability_id=capability_id,
            capability_version=capability_version,
            phase=phase,
        )

    async def list_entries(self) -> tuple[ExternalCheckerRegistryEntry, ...]:
        """Expose the complete immutable capability inventory."""
        return await ExternalCheckerRegistryReader(self._session).list_entries()

    @staticmethod
    def _matches_command(
        row: ExternalCheckerRegistryEntryRecord,
        command: ExternalCheckerRegistrationCommand,
        request_digest: str,
    ) -> bool:
        """Compare replay against every stored request and specification fact."""
        try:
            entry = _row_entry(row)
        except (TypeError, ValueError):
            return False
        return (
            row.request_digest == request_digest
            and UUID(row.registered_by_actor_profile_id) == command.actor_profile_id
            and entry.entry_digest == command.spec.spec_digest
            and ExternalCheckerRegistryEntry.model_validate(entry).model_dump(
                mode="json",
                exclude={
                    "registry_entry_id",
                    "entry_digest",
                    "registration_operation_id",
                    "registered_by_actor_profile_id",
                    "authorization_decision_event_id",
                    "created_at",
                },
            )
            == command.spec.model_dump(mode="json")
        )
