"""Artifact-store composition and shared scratch construction."""

from __future__ import annotations

from app.db.session import get_session_factory

from datetime import timedelta
import logging

from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from app.adapters.auth import (
    selected_pre_submit_authority,
    submission_intake_authority,
    submission_upload_authorization_service,
    upload_credential_auth_context,
)
from app.adapters.checkers import selected_pre_submit_checker_execution, selected_pre_submit_coordinator, evaluation_coordinator
from app.adapters.outbox import outbox_append, finalized_unknown_deliveries
from app.adapters.tasks import intake_task_custody_port, submission_history_repository
from app.interfaces.artifacts import ArtifactInputMismatchError, ArtifactLimitExceededError, ArtifactStoreError
from workstream_external_services import ExternalServiceAdapterError
from app.modules.artifacts.api.submission_archive import MAXIMUM_SUBMISSION_ZIP_BYTES
from app.modules.artifacts.api.submission_command import SubmissionExecutionProfile, SubmissionIntakeCommand, SubmissionOperationReader
from app.modules.artifacts.api.submission_intake import SubmissionIntakeFailure
from app.modules.artifacts.authorization import PreparedPreSubmitMaterializationAuthorization
from app.modules.artifacts.intake.capacity import SubmissionSourceCapacityConflict
from app.modules.artifacts.intake.foreground_admission import ForegroundIntakeAdmission, IntakeCommitUnknown
from app.modules.artifacts.intake.foreground_command import ForegroundSubmissionCommand, SubmissionForegroundLimits
from app.modules.artifacts.intake.foreground_lease import ForegroundIntakeLease
from app.modules.artifacts.intake.foreground_upload import ForegroundSourceUpload
from app.modules.artifacts.intake.repository import IntakeCustodyConflict
from app.modules.artifacts.intake.progress import SubmissionOperationReadService
from app.modules.artifacts.selected_pre_submit_execution import SelectedPreSubmitExecutionService, SelectedPreSubmitSourceReads
from app.modules.artifacts.service import artifact_storage_namespace_spec
from app.modules.authorization.api.submission_intake import IntakeAuthorityDenied
from app.modules.projects.api.locked_policy import ProjectLockedPolicyContextUnavailable
from app.modules.checkers.api.source_contracts import source_contracts_context
from app.modules.checkers.api.selected_pre_submit import (
    SelectedPreSubmitAuthorityUnavailable, SelectedPreSubmitInfrastructureUnavailable,
    SelectedPreSubmitRequestConflict, SelectedPreSubmitUnavailable,
)
from app.modules.tasks.api.submission_context import TaskSubmissionContextUnavailable


from contextlib import asynccontextmanager
from collections.abc import Callable
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.api_controls import request_ids
from app.adapters.projects import project_locked_policy_context_port
from app.adapters.tasks import task_submission_context_port
from app.db.session import get_db_session
from app.interfaces.artifact_operations import GuideArtifactIngestCommand
from app.modules.projects.api.guide_documents import GuideDocumentUploadTargetPort
from app.modules.model_usage.api import (
    SetupModelArtifactOutputPort,
    SetupModelOutputBindingPort,
    SetupModelUsageOwnerPort,
)
from app.modules.artifacts.api.task_import_source import TaskImportSourceReadPort
from app.modules.checkers.api.materialization import PostSubmissionMaterializationPort
from app.modules.checkers.api.materialization import (
    PostSubmissionMaterialConsumer,
    PostSubmissionMaterializationResult,
)
from app.modules.checkers.api.execution import ExecuteFacts
from app.modules.checkers.api.output_custody import (
    CheckerArtifactOutputPort,
    CheckerOutputBindingPort,
)
from app.interfaces.artifacts import (
    ARTIFACT_STORE_CAPABILITY_KEY,
    ArtifactConfigurationError,
    ArtifactStoreBootstrap,
    ArtifactStoreNamespaceClaim,
)
from workstream_external_services import ExternalServiceAdapterFactory, ExternalServiceConfigurationError
from app.interfaces.trusted_submission_intake import TrustedSubmissionIntakeAdapter
from app.adapters.artifacts.trusted_intake import CAPABILITY, PROVIDER, RemoteTlsTrustedIntakeAdapter
from app.modules.artifacts.preparation import (
    ArtifactPreparationLimits,
    ArtifactPreparationService,
    ArtifactScratchManager,
)
from app.modules.artifacts.api.submission_archive import (
    SubmissionArchiveLimits,
)
from app.modules.artifacts.schemas import ArtifactInternalAuthority as ArtifactInternalAuthority
from app.modules.artifacts.authorization import (
    GuideArtifactPreparedAuthorization,
    PreparedArtifactInternalAuthority,
    get_artifact_authorization_context,
    get_guide_artifact_prepared_authorization,
)
from app.modules.actors.api import ServiceIdentity
from app.modules.tasks.api.guide_documents import TaskGuideDocumentsPort
from app.modules.projects.api.guide_reads import ProjectGuideDocumentContentPort


def trusted_submission_intake(settings: Settings) -> TrustedSubmissionIntakeAdapter:
    """Register the sole ART capability provider with explicit pinned identity."""
    if any(value is None for value in (
        settings.external_runner_endpoints,
        settings.external_runner_ca_path,
        settings.external_runner_certificate_path,
        settings.external_runner_private_key_path,
        settings.artifact_intake_image_digest,
        settings.artifact_intake_config_digest,
    )):
        raise ExternalServiceConfigurationError()
    factory = ExternalServiceAdapterFactory[TrustedSubmissionIntakeAdapter](CAPABILITY)
    factory.register(PROVIDER, lambda: RemoteTlsTrustedIntakeAdapter(
        endpoints=settings.external_runner_endpoints,
        ca_path=settings.external_runner_ca_path,
        certificate_path=settings.external_runner_certificate_path,
        private_key_path=settings.external_runner_private_key_path,
        image_digest=settings.artifact_intake_image_digest,
        config_digest=settings.artifact_intake_config_digest,
    ))
    return factory.create(PROVIDER)


def create_artifact_store_bootstrap(settings: Settings) -> ArtifactStoreBootstrap:
    """Construct the selected store bootstrap through one typed factory.

    Args:
        settings: Validated application settings.

    Returns:
        Non-mutating configured artifact store bootstrap.

    Raises:
        ExternalServiceConfigurationError: If the provider is not registered.
    """
    from app.adapters.artifacts.local import LocalStorageAdapter, LocalStorageBootstrap
    from app.adapters.artifacts.s3_compatible import (
        create_s3_compatible_artifact_store_bootstrap,
    )

    factory = ExternalServiceAdapterFactory[ArtifactStoreBootstrap](ARTIFACT_STORE_CAPABILITY_KEY)

    def create_local_store() -> ArtifactStoreBootstrap:
        """Pin the configured development-only LocalStorage provider root."""
        if settings.artifact_local_root is None:
            raise ArtifactConfigurationError("local artifact root is not configured")
        return LocalStorageBootstrap(
            LocalStorageAdapter(
                root=settings.artifact_local_root,
                buffer_bytes=settings.artifact_stream_buffer_bytes,
                lock_timeout_seconds=settings.artifact_operation_lock_timeout_seconds,
            )
        )

    factory.register("local", create_local_store)
    factory.register(
        "s3_compatible",
        lambda: create_s3_compatible_artifact_store_bootstrap(settings),
    )
    return factory.create(settings.artifact_store_backend)


async def verify_artifact_provider_startup(settings: Settings) -> None:
    """Verify explicit native AWS credentials for provider processes."""
    from app.adapters.artifacts.s3_compatible import verify_direct_user_startup

    await verify_direct_user_startup(settings)


def artifact_preparation_limits(settings: Settings) -> ArtifactPreparationLimits:
    """Map validated settings to the one process-independent scratch contract."""
    return ArtifactPreparationLimits(
        aggregate_reserved_bytes=settings.artifact_scratch_aggregate_reserved_bytes,
        maximum_files=settings.artifact_scratch_maximum_files,
        maximum_concurrency=settings.artifact_scratch_maximum_concurrency,
        minimum_free_bytes=settings.artifact_scratch_minimum_free_bytes,
        reservation_ttl_seconds=settings.artifact_scratch_reservation_ttl_seconds,
        total_deadline_seconds=settings.artifact_preparation_total_deadline_seconds,
        cleanup_margin_seconds=settings.artifact_scratch_cleanup_margin_seconds,
        stream_buffer_bytes=settings.artifact_stream_buffer_bytes,
        maximum_source_bytes=settings.artifact_maximum_bytes,
        maximum_workspace_entries=settings.artifact_scratch_maximum_workspace_entries,
    )


def submission_archive_limits(settings: Settings) -> SubmissionArchiveLimits:
    """Map validated settings to the fixed outer-ZIP safety contract."""
    return SubmissionArchiveLimits(
        maximum_entries=settings.artifact_submission_zip_maximum_entries,
        maximum_path_bytes=settings.artifact_submission_zip_maximum_path_bytes,
        maximum_path_depth=settings.artifact_submission_zip_maximum_path_depth,
        maximum_central_directory_bytes=(
            settings.artifact_submission_zip_maximum_central_directory_bytes
        ),
        maximum_entry_bytes=settings.artifact_submission_zip_maximum_entry_bytes,
        maximum_expanded_bytes=settings.artifact_submission_zip_maximum_expanded_bytes,
        maximum_compression_ratio=(settings.artifact_submission_zip_maximum_compression_ratio),
        maximum_inspection_seconds=(settings.artifact_submission_zip_maximum_inspection_seconds),
    )


def create_artifact_scratch_manager(settings: Settings) -> ArtifactScratchManager:
    """Construct a scratch manager from the canonical settings mapping."""
    if settings.artifact_scratch_root is None:
        raise ArtifactConfigurationError("artifact scratch root is not configured")
    return ArtifactScratchManager(
        root=settings.artifact_scratch_root,
        limits=artifact_preparation_limits(settings),
    )


def artifact_preparation_service(manager: ArtifactScratchManager) -> ArtifactPreparationService:
    """Construct the public composition root's canonical stream preparation owner."""
    return ArtifactPreparationService(manager)


def configured_artifact_storage_namespace(settings: Settings, bootstrap):
    """Derive the immutable namespace through the existing ART composition root."""
    from app.modules.artifacts.service import artifact_storage_namespace_spec

    return artifact_storage_namespace_spec(settings, bootstrap)


async def validate_configured_artifact_storage_namespace(bootstrap, settings, sessions):
    """Validate startup namespace custody without exposing the private ART service."""
    from app.modules.artifacts.service import validate_artifact_storage_namespace_at_startup

    return await validate_artifact_storage_namespace_at_startup(bootstrap, settings, sessions)


def _guide_original_runtime(settings: Settings):
    """Open the provider, namespace and scratch only when a verified original read begins."""
    from app.modules.artifacts.service import artifact_storage_namespace_spec

    @asynccontextmanager
    async def runtime():
        bootstrap = create_artifact_store_bootstrap(settings)
        manager = None
        try:
            manager = create_artifact_scratch_manager(settings)
            namespace = artifact_storage_namespace_spec(settings, bootstrap)
            store = bootstrap.initialize_after_namespace_claim(
                ArtifactStoreNamespaceClaim(
                    adapter_identity=bootstrap.identity,
                    namespace_identity=bootstrap.namespace_identity,
                    namespace_fingerprint=namespace.namespace_fingerprint,
                )
            )
            yield store, namespace, ArtifactPreparationService(manager)
        finally:
            if manager is not None:
                manager.close()
            bootstrap.close()

    return runtime


def task_guide_documents_port(session: AsyncSession, settings: Settings) -> TaskGuideDocumentsPort:
    """Compose exact contributor originals without opening a provider for metadata."""
    from app.adapters.projects import project_guide_document_scope_port
    from app.modules.artifacts.guide_documents import SqlAlchemyGuideDocumentManifest
    from app.modules.artifacts.task_guide_documents import ArtifactTaskGuideDocuments

    scope = project_guide_document_scope_port(session)
    return ArtifactTaskGuideDocuments(
        session,
        scope=scope,
        manifest=SqlAlchemyGuideDocumentManifest(session, scope),
        runtime=_guide_original_runtime(settings),
    )


def project_guide_documents_port(
    session: AsyncSession, settings: Settings
) -> ProjectGuideDocumentContentPort:
    """Compose a Project Manager's verified original read; the provider opens only on ``open``."""
    from app.adapters.projects import project_guide_document_scope_port
    from app.modules.artifacts.guide_documents import SqlAlchemyGuideDocumentManifest
    from app.modules.artifacts.task_guide_documents import ArtifactProjectGuideDocuments

    return ArtifactProjectGuideDocuments(
        session,
        manifest=SqlAlchemyGuideDocumentManifest(
            session, project_guide_document_scope_port(session)
        ),
        runtime=_guide_original_runtime(settings),
    )


def get_artifact_internal_authority(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PreparedArtifactInternalAuthority:
    """Use the activated fixed-service resolver for post-commit provider work."""
    request_id, correlation_id = (UUID(value) for value in request_ids(request))
    return PreparedArtifactInternalAuthority(
        session,
        service_identity=ServiceIdentity.ARTIFACT_PUT_RESOLVER,
        request_id=request_id,
        correlation_id=correlation_id,
    )


def get_guide_artifact_ingest_command(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    authority: Annotated[
        GuideArtifactPreparedAuthorization,
        Depends(get_guide_artifact_prepared_authorization),
    ],
    internal_authority: Annotated[
        PreparedArtifactInternalAuthority,
        Depends(get_artifact_internal_authority),
    ],
    targets: GuideDocumentUploadTargetPort,
) -> GuideArtifactIngestCommand:
    """Compose real guide ingest lazily so denial performs no provider I/O."""
    from app.modules.artifacts.service import (
        ArtifactAdmissionService,
        ArtifactStorageOrchestrator,
        GuideArtifactIngestService,
        PreparedGuideArtifactIngestCommand,
        artifact_storage_namespace_spec,
    )

    settings = request.app.state.settings

    @asynccontextmanager
    async def runtime():
        bootstrap = create_artifact_store_bootstrap(settings)
        try:
            manager = create_artifact_scratch_manager(settings)
        except BaseException:
            bootstrap.close()
            raise
        try:
            namespace = artifact_storage_namespace_spec(settings, bootstrap)
            store = bootstrap.initialize_after_namespace_claim(
                ArtifactStoreNamespaceClaim(
                    adapter_identity=bootstrap.identity,
                    namespace_identity=bootstrap.namespace_identity,
                    namespace_fingerprint=namespace.namespace_fingerprint,
                )
            )
            async with internal_authority.denial_boundary():
                yield (
                    ArtifactPreparationService(manager),
                    ArtifactAdmissionService(session, settings, namespace),
                    ArtifactStorageOrchestrator(
                        session,
                        store,
                        namespace,
                        settings,
                        internal_authority,
                    ),
                )
        finally:
            manager.close()
            bootstrap.close()

    service = GuideArtifactIngestService(
        runtime, authority
    )
    return PreparedGuideArtifactIngestCommand(
        service,
        authority,
        targets,
        maximum_document_bytes=min(
            settings.artifact_maximum_bytes, settings.project_agent_max_document_bytes
        ),
        maximum_total_bytes=settings.project_agent_max_total_document_bytes,
    )


def submission_admission_consumption_port(
    session: AsyncSession,
    *,
    request_id: UUID,
    correlation_id: UUID,
):
    """Compose the active fixed-service ART participant for the hidden transaction."""
    from app.modules.artifacts.authorization import PreparedSubmissionBindingAuthorization
    from app.modules.artifacts.submission_bindings import SubmissionAdmissionConsumptionService

    return SubmissionAdmissionConsumptionService(
        session,
        PreparedSubmissionBindingAuthorization(
            session,
            request_id=request_id,
            correlation_id=correlation_id,
        ),
    )


async def cleanup_stale_artifact_scratch(settings: Settings) -> int:
    """Run one database-independent stale cleanup with shared construction."""
    manager = create_artifact_scratch_manager(settings)
    try:
        return await manager.cleanup_stale()
    finally:
        manager.close()


def guide_document_manifest_port(session: AsyncSession):
    """Compose ART's metadata-only current document manifest capability."""
    from app.modules.artifacts.guide_documents import SqlAlchemyGuideDocumentManifest
    from app.adapters.projects import project_guide_document_scope_port

    return SqlAlchemyGuideDocumentManifest(session, project_guide_document_scope_port(session))


@asynccontextmanager
async def guide_document_access_runtime(session_factory, attempt_id, manifest, configuration):
    """Own ART provider/scratch composition for the already-fenced setup attempt."""
    from uuid import uuid4
    from app.core.config import get_settings
    from app.adapters.artifacts.internal_workers import (
        _artifact_internal_runtime,
        _artifact_worker_database,
        initialize_artifact_internal_runtime,
    )
    from app.adapters.projects import project_guide_document_scope_port
    from app.modules.artifacts.guide_document_access import ScopedGuideDocumentGrant
    from app.modules.artifacts.authorization import PreparedGuideSourceReadAuthorization

    async with _artifact_worker_database():
        await initialize_artifact_internal_runtime()
        manager = create_artifact_scratch_manager(get_settings())
        try:
            with _artifact_internal_runtime() as (store, namespace):

                def authority(session):
                    request_id = uuid4()
                    return PreparedGuideSourceReadAuthorization(
                        session,
                        request_id=request_id,
                        correlation_id=request_id,
                    )

                grant = ScopedGuideDocumentGrant(
                    session_factory,
                    store,
                    namespace,
                    ArtifactPreparationService(manager),
                    authority,
                    scope_factory=project_guide_document_scope_port,
                    manifest_factory=guide_document_manifest_port,
                    attempt_id=attempt_id,
                    manifest=manifest,
                    lifetime_seconds=configuration.timeout_seconds,
                    maximum_document_bytes=configuration.maximum_document_bytes,
                )
                try:
                    yield grant
                finally:
                    await grant.close()
        finally:
            manager.close()


def post_submission_materialization(*, sessions, store, namespace, preparation, intake, archive_limits, artifact_deadline_ms) -> PostSubmissionMaterializationPort:
    """Compose exact input with fresh materializer authority and CHECKERS lease custody."""
    from app.adapters.tasks import submitted_bundle_port, task_evaluation_revision_port
    from app.modules.artifacts.post_submit_materialization import PostSubmissionMaterializer
    from app.adapters.auth import post_submit_materialization_authority
    from app.adapters.checkers import current_post_submit_execution, revision_feedback_port

    return PostSubmissionMaterializer(
        sessions=sessions, tasks=submitted_bundle_port, store=store, namespace=namespace,
        preparation=preparation, intake=intake, archive_limits=archive_limits, artifact_deadline_ms=artifact_deadline_ms,
        authority=post_submit_materialization_authority,
        current_execution=current_post_submit_execution,
        revision_tasks=task_evaluation_revision_port,
        revision_feedback=revision_feedback_port,
    )


class _WorkerPostSubmissionMaterialization:
    """Lease the Celery ART provider only while one exact materialization runs."""

    def __init__(self, sessions) -> None:
        self._sessions = sessions

    async def materialize(
        self,
        facts: ExecuteFacts,
        consumer: PostSubmissionMaterialConsumer,
    ) -> PostSubmissionMaterializationResult:
        from app.core.config import get_settings
        from app.adapters.artifacts.internal_workers import (
            _artifact_internal_runtime,
            _artifact_worker_database,
            initialize_artifact_internal_runtime,
        )
        settings = get_settings()
        async with _artifact_worker_database():
            await initialize_artifact_internal_runtime()
            with _artifact_internal_runtime() as (store, namespace):
                manager = create_artifact_scratch_manager(settings)
                try:
                    return await post_submission_materialization(
                        sessions=self._sessions,
                        store=store,
                        namespace=namespace,
                        preparation=ArtifactPreparationService(manager),
                        intake=trusted_submission_intake(settings),
                        archive_limits=submission_archive_limits(settings),
                        artifact_deadline_ms=int(settings.artifact_preparation_total_deadline_seconds * 1000),
                    ).materialize(facts, consumer)
                finally:
                    manager.close()


def worker_post_submission_materialization(*, sessions) -> PostSubmissionMaterializationPort:
    """Build the hidden request handler's lazy worker-owned ART input port."""
    return _WorkerPostSubmissionMaterialization(sessions)


def checker_output_storage(
    *, sessions, store, namespace, preparation, settings, reservations
) -> CheckerArtifactOutputPort:
    """Compose private call evidence through canonical admission and verification."""
    from app.adapters.auth import checker_output_write_authorization
    from app.modules.artifacts.checker_outputs import CheckerArtifactOutputService
    from uuid import uuid4

    def authority(session, identity):
        request_id = uuid4()
        return PreparedArtifactInternalAuthority(
            session,
            service_identity=identity,
            request_id=request_id,
            correlation_id=request_id,
        )

    return CheckerArtifactOutputService(
        sessions=sessions,
        store=store,
        namespace=namespace,
        preparation=preparation,
        settings=settings,
        reservations=reservations,
        authority=checker_output_write_authorization,
        internal_authority=lambda session: authority(
            session, ServiceIdentity.ARTIFACT_PUT_RESOLVER
        ),
        verification_authority=lambda session: authority(
            session, ServiceIdentity.ARTIFACT_VERIFIER
        ),
    )


def checker_output_binding(session, *, namespace, reservations) -> CheckerOutputBindingPort:
    """Bind one exact private call effect to independently verified ART bytes."""
    from app.adapters.auth import checker_output_binding_authorization
    from app.modules.artifacts.checker_output_bindings import CheckerOutputBindingService

    return CheckerOutputBindingService(
        session,
        namespace_fingerprint=namespace.namespace_fingerprint,
        reservations=reservations,
        authority=checker_output_binding_authorization(session),
    )


def setup_model_output_storage(
    *,
    sessions,
    store,
    namespace,
    preparation,
    settings,
    owner: Callable[[AsyncSession], SetupModelUsageOwnerPort],
) -> SetupModelArtifactOutputPort:
    """Compose setup request/response custody without importing PROJECTS into MODEL-USAGE."""
    from app.adapters.model_usage import setup_model_output_reservations

    return cast(
        SetupModelArtifactOutputPort,
        checker_output_storage(
            sessions=sessions,
            store=store,
            namespace=namespace,
            preparation=preparation,
            settings=settings,
            reservations=lambda session: setup_model_output_reservations(
                session, owner=owner(session)
            ),
        ),
    )


def setup_model_output_binding(
    session,
    *,
    namespace,
    owner: SetupModelUsageOwnerPort,
) -> SetupModelOutputBindingPort:
    """Compose exact setup-effect publication through the shared ART binding path."""
    from app.adapters.model_usage import setup_model_output_reservations

    return cast(
        SetupModelOutputBindingPort,
        checker_output_binding(
            session,
            namespace=namespace,
            reservations=setup_model_output_reservations(session, owner=owner),
        ),
    )


def checker_model_evidence(session):
    """Expose verified call binding facts to CHECKERS without transcript bytes."""
    from app.modules.artifacts.checker_model_evidence import CheckerModelEvidence

    return CheckerModelEvidence(session)


def setup_model_evidence(session):
    """Expose verified setup-effect bindings to MODEL-USAGE without transcript bytes."""
    from app.modules.artifacts.checker_model_evidence import SetupModelEvidence

    return SetupModelEvidence(session)


async def get_task_import_source_reads(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    context: Annotated[object, Depends(get_artifact_authorization_context)],
) -> TaskImportSourceReadPort:
    """Capture actor facts and compose the source owner for authorized public reads."""
    await session.rollback()
    return task_import_source_commands(
        session, settings=request.app.state.settings, context=context
    )


def task_import_source_commands(session: AsyncSession, *, settings, context):
    """Compose source reads/bindings and lazy provider runtime through one owner path."""
    from app.adapters.auth import task_import_source_authorization
    from app.modules.artifacts.service import (
        ArtifactAdmissionService,
        ArtifactStorageOrchestrator,
        artifact_storage_namespace_spec,
    )
    from app.modules.artifacts.task_import_sources import (
        ArtifactTaskImportSourceCommands,
        TaskImportSourceRuntime,
    )

    request_id, correlation_id = context.request_id, context.correlation_id

    @asynccontextmanager
    async def runtime():
        bootstrap = create_artifact_store_bootstrap(settings)
        manager = None
        authorities = []
        try:
            manager = create_artifact_scratch_manager(settings)
            namespace = artifact_storage_namespace_spec(settings, bootstrap)
            store = bootstrap.initialize_after_namespace_claim(
                ArtifactStoreNamespaceClaim(
                    adapter_identity=bootstrap.identity,
                    namespace_identity=bootstrap.namespace_identity,
                    namespace_fingerprint=namespace.namespace_fingerprint,
                )
            )
            for identity in (
                ServiceIdentity.ARTIFACT_PUT_RESOLVER,
                ServiceIdentity.ARTIFACT_VERIFIER,
            ):
                authorities.append(
                    PreparedArtifactInternalAuthority(
                        session,
                        service_identity=identity,
                        request_id=request_id,
                        correlation_id=correlation_id,
                    )
                )
            yield TaskImportSourceRuntime(
                store,
                namespace,
                ArtifactPreparationService(manager),
                ArtifactAdmissionService(session, settings, namespace),
                ArtifactStorageOrchestrator(session, store, namespace, settings, authorities[0]),
                ArtifactStorageOrchestrator(session, store, namespace, settings, authorities[1]),
                authorities[0].denial_boundary,
                authorities[1].denial_boundary,
            )
        finally:
            for authority in authorities:
                authority.discard()
            if manager is not None:
                manager.close()
            bootstrap.close()

    return ArtifactTaskImportSourceCommands(
        session,
        actor_profile_id=context.actor_profile_id,
        identity_link_id=context.identity_link_id,
        authorization=task_import_source_authorization(session, context),
        runtime=runtime,
    )


def submission_intake_assignment_release_port(session):
    """Bind ART cancellation to the authorized TASK release transaction."""
    from app.adapters.tasks import intake_task_custody_port
    from app.modules.artifacts.intake.repository import SubmissionIntakeRepository
    return SubmissionIntakeRepository(session, intake_task_custody_port(session))


def submission_intake_pre_source_port(session):
    """Compose ART's locked source participation in the caller-owned T3 root."""
    from app.adapters.tasks import intake_task_custody_port
    from app.modules.artifacts.intake.repository import SubmissionIntakeRepository

    return SubmissionIntakeRepository(session, intake_task_custody_port(session))


def selected_pre_submit_source_contracts():
    """Construct ART's pure validator for CHECKERS without storage authority."""
    from app.modules.artifacts.selected_pre_submit_source_contracts import ArtifactPreSubmitSourceContracts

    return ArtifactPreSubmitSourceContracts()


def selected_pre_submit_source_guard(session):
    """Compose CHECKERS' consumer guard using ART's current custody owner."""
    from app.modules.artifacts.selected_pre_submit_source_custody import SelectedPreSubmitSourceCustody

    return SelectedPreSubmitSourceCustody(submission_intake_pre_source_port(session))


def accepted_submission_finalizer(*, sessions, settings, store, lease_duration, invocation):
    """One T5 composition for original delivery and authorized recovery."""
    from app.core.identifiers import new_record_id
    from app.modules.artifacts.authorization import PreparedSubmissionFinalizationAuthorization
    from app.modules.artifacts.intake.finalization import AcceptedSubmissionFinalization
    from app.adapters.checkers import selected_pre_submit_coordinator
    from app.adapters.tasks import accepted_submission_creation_service, intake_task_custody_port

    operation_id = invocation.envelope.aggregate_id
    def submissions(session):
        return accepted_submission_creation_service(session, settings=settings,
            admissions=submission_admission_consumption_port(session,
                request_id=new_record_id(), correlation_id=operation_id))
    return AcceptedSubmissionFinalization(
        sessions, tasks=intake_task_custody_port, submissions=submissions,
        checkers=selected_pre_submit_coordinator, store=store, lease_duration=lease_duration,
        authorization=lambda session: PreparedSubmissionFinalizationAuthorization(
            session, request_id=new_record_id(), correlation_id=operation_id),
        delivery=invocation,
    )


def submission_finalization_handler(*, sessions, settings, store, lease_duration):
    from app.modules.artifacts.intake.finalization_delivery import (
        FinalizationInvocation, SubmissionFinalizationHandler,
    )
    from app.adapters.outbox import committed_invocation_reader, outbox_invocation_fence
    return SubmissionFinalizationHandler(
        observer=committed_invocation_reader(sessions),
        finalizer=lambda envelope: accepted_submission_finalizer(
            sessions=sessions, settings=settings, store=store, lease_duration=lease_duration,
            invocation=FinalizationInvocation(envelope, outbox_invocation_fence)),
    )


def submission_finalization_recovery_handler(*, sessions, settings, store, lease_duration):
    from app.adapters.auth import submission_recovery_cause_authorization
    from app.adapters.outbox import finalized_unknown_deliveries
    from app.modules.artifacts.intake.recovery_delivery import SubmissionFinalizationRecoveryHandler
    return SubmissionFinalizationRecoveryHandler(
        sessions=sessions, deliveries=finalized_unknown_deliveries,
        authorization=submission_recovery_cause_authorization,
        finalizer=lambda invocation: accepted_submission_finalizer(
            sessions=sessions, settings=settings, store=store, lease_duration=lease_duration,
            invocation=invocation),
    )


class _WorkerSourceObservation:
    """Initialize the provider only when an unfinalized operation needs metadata."""

    async def observe_sealed_source(self, source):
        from app.adapters.artifacts.internal_workers import (
            _artifact_internal_runtime, _artifact_worker_database,
            initialize_artifact_internal_runtime,
        )
        async with _artifact_worker_database():
            await initialize_artifact_internal_runtime()
            with _artifact_internal_runtime() as (store, _namespace):
                return await store.observe_sealed_source(source)


def worker_submission_finalization_handler(*, sessions, delivery_options):
    from datetime import timedelta
    from app.core.config import get_settings
    return submission_finalization_handler(
        sessions=sessions, settings=get_settings(), store=_WorkerSourceObservation(),
        lease_duration=timedelta(seconds=delivery_options.lease_seconds),
    )


def worker_submission_finalization_recovery_handler(*, sessions, delivery_options):
    from datetime import timedelta
    from app.core.config import get_settings
    return submission_finalization_recovery_handler(
        sessions=sessions, settings=get_settings(), store=_WorkerSourceObservation(),
        lease_duration=timedelta(seconds=delivery_options.lease_seconds),
    )


async def submission_source_cleanup_candidates(sessions, namespace, limit):
    """Discover candidates under the fixed service through ART ownership."""
    from app.adapters.tasks import intake_task_custody_port
    from app.modules.artifacts.authorization import PreparedSubmissionSourceCleanupAuthorization
    from app.modules.artifacts.intake.cleanup import SubmissionSourceCleanupOwner
    from app.core.identifiers import new_record_id
    async with sessions.begin() as session:
        authority = PreparedSubmissionSourceCleanupAuthorization(
            session, request_id=new_record_id(), correlation_id=new_record_id())
        try:
            return await SubmissionSourceCleanupOwner(session, intake_task_custody_port(session), authority).candidates(
                namespace, limit=limit)
        finally:
            authority.close()


async def abandon_expired_submission_foregrounds(sessions, namespace, limit, *, operation_timeout_seconds):
    """Recover one bounded page with an independent custody root per operation."""
    import asyncio
    from app.adapters.tasks import intake_task_custody_port
    from app.modules.artifacts.authorization import PreparedSubmissionSourceCleanupAuthorization
    from app.modules.artifacts.intake.cleanup import SubmissionSourceCleanupOwner
    from app.core.identifiers import new_record_id
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def root():
        async with sessions.begin() as session:
            authority = PreparedSubmissionSourceCleanupAuthorization(
                session, request_id=new_record_id(), correlation_id=new_record_id())
            try:
                yield SubmissionSourceCleanupOwner(session, intake_task_custody_port(session), authority)
            finally:
                authority.close()

    async with root() as owner:
        candidates = await owner.expired_foreground(namespace, limit=limit)
    abandoned = 0
    for operation in candidates:
        try:
            async with asyncio.timeout(operation_timeout_seconds):
                async with root() as owner:
                    changed = await owner.abandon_expired(operation, namespace)
            abandoned += changed
        except TimeoutError:
            # A busy task cannot consume every operation's recovery opportunity.
            # Any uncertain commit is resolved from durable state on the next pass.
            continue
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == "57014":
                continue
            raise
    return abandoned


def submission_source_cleanup_execution(*, sessions, provider, lease_duration):
    """Compose deletion with the fixed cleanup service and TASK custody owner."""
    from app.adapters.tasks import intake_task_custody_port
    from app.core.identifiers import new_record_id
    from app.modules.artifacts.authorization import PreparedSubmissionSourceCleanupAuthorization
    from app.modules.artifacts.intake.cleanup_execution import SubmissionSourceCleanupExecution

    return SubmissionSourceCleanupExecution(
        sessions, tasks=intake_task_custody_port, provider=provider, lease_duration=lease_duration,
        authorization=lambda session: PreparedSubmissionSourceCleanupAuthorization(
            session, request_id=new_record_id(), correlation_id=new_record_id()),
    )


def create_submission_source_cleanup_provider(*, settings, namespace_claim, upload_principal):
    """Build a cleanup-only capability from its worker's dedicated configuration.

    upload_principal identifies the upload credential/role, never its secret.
    Credentials use the existing redacted Settings loader in the cleanup worker;
    no deletion credentials are added to the foreground ArtifactStore instance.
    """
    from app.adapters.artifacts.source_cleanup import LocalSubmissionSourceCleanup, S3SubmissionSourceCleanup
    from app.modules.artifacts.api.submission_cleanup import (
        SUBMISSION_SOURCE_CLEANUP_CAPABILITY, SubmissionSourceCleanupProvider,
    )

    if settings.artifact_store_backend == "s3_compatible":
        if settings.artifact_s3_provider_profile == "aws_s3":
            principal = (settings.artifact_s3_runtime_user_arn
                         if settings.artifact_s3_credential_mode == "aws_access_key" else None)
        else:
            principal = (settings.artifact_s3_access_key_id.get_secret_value()
                         if settings.artifact_s3_access_key_id is not None else None)
        if (type(upload_principal) is not str or not upload_principal
                or not principal or principal == upload_principal):
            raise ArtifactConfigurationError("source cleanup requires a separate provider principal")
    factory = ExternalServiceAdapterFactory[SubmissionSourceCleanupProvider](SUBMISSION_SOURCE_CLEANUP_CAPABILITY)

    def construct(adapter):
        bootstrap = create_artifact_store_bootstrap(settings)
        try:
            store = bootstrap.initialize_after_namespace_claim(namespace_claim)
            return adapter(store)
        except BaseException:
            bootstrap.close()
            raise

    factory.register("local", lambda: construct(LocalSubmissionSourceCleanup))
    factory.register("s3_compatible", lambda: construct(S3SubmissionSourceCleanup))
    return factory.create(settings.artifact_store_backend)


logger = logging.getLogger(__name__)


def _submission_public_failure(exc: Exception, *, credential_mode: bool = False) -> SubmissionIntakeFailure:
    """Keep private custody/provider diagnostics out of the public error envelope."""
    from app.modules.authorization.api.submission_upload_authorization import (
        UploadAuthorizationAuthorityDenied,
        UploadAuthorizationBindingConflict,
        UploadAuthorizationBudgetExhausted,
        UploadAuthorizationOperationExists,
        UploadAuthorizationUnauthorized,
    )

    code = "submission_infrastructure_unavailable"
    if isinstance(exc, UploadAuthorizationUnauthorized):
        code = "submission_upload_unauthorized"
    elif isinstance(exc, UploadAuthorizationBindingConflict):
        code = "submission_upload_binding_conflict"
    elif isinstance(exc, UploadAuthorizationOperationExists):
        code = "submission_operation_exists"
    elif isinstance(exc, UploadAuthorizationBudgetExhausted):
        code = "submission_upload_authorization_limit"
    elif isinstance(exc, UploadAuthorizationAuthorityDenied):
        code = "submission_unavailable"
    elif isinstance(exc, IntakeCommitUnknown):
        code = "submission_outcome_unknown"
    elif isinstance(exc, IntakeAuthorityDenied):
        code = "submission_unavailable"
    elif isinstance(exc, ArtifactLimitExceededError):
        code = "submission_archive_limit_exceeded"
    elif isinstance(exc, ArtifactInputMismatchError):
        code = "submission_upload_content_mismatch" if credential_mode else "submission_packet_invalid"
    elif isinstance(exc, SubmissionSourceCapacityConflict) and str(exc) == "source_capacity_exhausted":
        code = "submission_capacity_exceeded"
    elif isinstance(exc, IntakeCustodyConflict) and str(exc) in {
        "submission_idempotency_conflict", "submission_operation_in_progress", "submission_operation_terminal",
    }:
        code = str(exc)
    elif isinstance(exc, TaskSubmissionContextUnavailable):
        if exc.code == "task_submission_operation_in_progress":
            code = "submission_operation_in_progress"
        elif exc.code in {
            "task_submission_predecessor_changed", "revision_limit_reached", "revision_deadline_expired",
            "revision_context_blocked", "revision_context_changed",
        }:
            code = exc.code
        else:
            code = "submission_unavailable"
    return SubmissionIntakeFailure(code)


class ConfiguredSubmissionCommand:
    def __init__(self, *, settings, sessions, context):
        self._settings, self._sessions, self._context = settings, sessions, context

    async def submit(self, metadata, chunks, *, actor_id, identity_link_id, idempotency_key, declared_raw_bytes):
        if (actor_id, identity_link_id) != (self._context.actor_profile_id, self._context.identity_link_id):
            raise SubmissionIntakeFailure("submission_unavailable")
        try:
            return await self._submit(metadata, chunks, actor_id=actor_id, identity_link_id=identity_link_id,
                                      idempotency_key=idempotency_key, declared_raw_bytes=declared_raw_bytes)
        except SubmissionIntakeFailure:
            raise
        except (IntakeCommitUnknown, IntakeAuthorityDenied, IntakeCustodyConflict,
                SubmissionSourceCapacityConflict, TaskSubmissionContextUnavailable,
                ProjectLockedPolicyContextUnavailable, ArtifactStoreError, ExternalServiceAdapterError, SQLAlchemyError, ValidationError,
                SelectedPreSubmitAuthorityUnavailable, SelectedPreSubmitInfrastructureUnavailable,
                SelectedPreSubmitRequestConflict, SelectedPreSubmitUnavailable) as exc:
            failure = _submission_public_failure(exc)
            if failure.code in {"submission_infrastructure_unavailable", "submission_outcome_unknown"}:
                logger.exception("Submission command unavailable")
            raise failure from None

    async def _submit(self, metadata, chunks, **arguments):
        settings, sessions, context = self._settings, self._sessions, self._context
        profile = SubmissionExecutionProfile.model_validate(
            settings.submission_execution_profile,
            context=source_contracts_context(selected_pre_submit_source_contracts()),
        )
        bootstrap = create_artifact_store_bootstrap(
            settings)
        try:
            namespace = artifact_storage_namespace_spec(settings, bootstrap)
            store = bootstrap.initialize_after_namespace_claim(ArtifactStoreNamespaceClaim(
                adapter_identity=bootstrap.identity, namespace_identity=bootstrap.namespace_identity,
                namespace_fingerprint=namespace.namespace_fingerprint,
            ))
            admission = ForegroundIntakeAdmission(
                sessions, tasks=intake_task_custody_port, task_contexts=task_submission_context_port,
                projects=project_locked_policy_context_port,
                authorization=lambda session: submission_intake_authority(session, context),
                events=outbox_append, deliveries=finalized_unknown_deliveries,
                namespace=namespace, capacity_limits=profile.capacity,
                maximum_raw_bytes=MAXIMUM_SUBMISSION_ZIP_BYTES,
                upload_duration=timedelta(seconds=profile.upload_total_seconds),
                lease_duration=timedelta(seconds=profile.foreground_lease_seconds),
                upload_credentials=submission_upload_authorization_service,
            )

            async def execute(reservation):
                async with sessions() as session:
                    service = SelectedPreSubmitExecutionService(
                        session=session, coordinator=selected_pre_submit_coordinator(session),
                        authority=selected_pre_submit_authority(session),
                        source_reads=SelectedPreSubmitSourceReads(
                            session=session, sources=submission_intake_pre_source_port(session), store=store,
                            authority=PreparedPreSubmitMaterializationAuthorization(
                                session, request_id=context.request_id, correlation_id=context.correlation_id)),
                        execution=selected_pre_submit_checker_execution(settings=settings),
                    )
                    return await service.execute(reservation=reservation)

            command = ForegroundSubmissionCommand(
                admission=admission, upload=ForegroundSourceUpload(sessions, intake_task_custody_port, store),
                lease=ForegroundIntakeLease(sessions, intake_task_custody_port,
                    lease_duration=timedelta(seconds=profile.foreground_lease_seconds),
                    heartbeat_interval=timedelta(seconds=profile.heartbeat_seconds)),
                limits=SubmissionForegroundLimits(part_bytes=profile.part_bytes,
                    idle_timeout_seconds=profile.upload_idle_seconds,
                    pre_lease_seconds=profile.foreground_lease_seconds,
                    replay_duration=timedelta(seconds=profile.replay_total_seconds)),
                runtime_profile=profile.runtime, execute=execute,
                checkers=selected_pre_submit_coordinator, outbox=outbox_append,
            )
            return await command.submit(metadata, chunks, **arguments)
        finally:
            bootstrap.close()


class ConfiguredUploadCredentialSubmissionCommand:
    """Execute one direct raw-ZIP submission authenticated by a single-use upload credential."""

    def __init__(self, *, settings, sessions, parsed_token, request_id: UUID, correlation_id: UUID):
        self._settings = settings
        self._sessions = sessions
        self._parsed_token = parsed_token
        self._request_id = request_id
        self._correlation_id = correlation_id

    async def submit(self, metadata, chunks, *, idempotency_key: UUID, declared_raw_bytes: int):
        from app.modules.authorization.api.submission_upload_authorization import (
            UploadAuthorizationError,
        )

        try:
            async with self._sessions() as session:
                locator = await submission_upload_authorization_service(session).locate(self._parsed_token)
            if locator is None or locator.task_id != metadata.task_id:
                raise SubmissionIntakeFailure("submission_upload_unauthorized")

            cred_context = upload_credential_auth_context(
                actor_profile_id=locator.actor_profile_id,
                identity_link_id=locator.identity_link_id,
                request_id=self._request_id,
                correlation_id=self._correlation_id,
            )
            if locator.finding_responses_json:
                from app.modules.artifacts.api.submission_intake import (
                    SubmissionFindingResponseInput,
                    SubmissionIntakeMetadata,
                )

                metadata = SubmissionIntakeMetadata(
                    task_id=metadata.task_id,
                    assignment_id=metadata.assignment_id,
                    feedback=metadata.feedback,
                    finding_responses=tuple(
                        SubmissionFindingResponseInput(
                            finding_id=UUID(str(item["finding_id"])),
                            response_text=str(item["response_text"]),
                        )
                        for item in locator.finding_responses_json
                    ),
                )
            return await self._submit_credential(
                metadata,
                chunks,
                cred_context=cred_context,
                locator=locator,
                idempotency_key=idempotency_key,
                declared_raw_bytes=declared_raw_bytes,
            )
        except SubmissionIntakeFailure:
            raise
        except (
            UploadAuthorizationError, IntakeCommitUnknown, IntakeAuthorityDenied, IntakeCustodyConflict,
            SubmissionSourceCapacityConflict, TaskSubmissionContextUnavailable,
            ProjectLockedPolicyContextUnavailable, ArtifactStoreError, ExternalServiceAdapterError,
            SQLAlchemyError, ValidationError,
            SelectedPreSubmitAuthorityUnavailable, SelectedPreSubmitInfrastructureUnavailable,
            SelectedPreSubmitRequestConflict, SelectedPreSubmitUnavailable,
        ) as exc:
            failure = _submission_public_failure(exc, credential_mode=True)
            if failure.code in {"submission_infrastructure_unavailable", "submission_outcome_unknown"}:
                logger.exception("Credential submission command unavailable")
            raise failure from None

    async def _submit_credential(
        self, metadata, chunks, *, cred_context, locator, idempotency_key: UUID, declared_raw_bytes: int,
    ):
        settings, sessions = self._settings, self._sessions
        profile = SubmissionExecutionProfile.model_validate(
            settings.submission_execution_profile,
            context=source_contracts_context(selected_pre_submit_source_contracts()),
        )
        bootstrap = create_artifact_store_bootstrap(settings)
        try:
            namespace = artifact_storage_namespace_spec(settings, bootstrap)
            store = bootstrap.initialize_after_namespace_claim(ArtifactStoreNamespaceClaim(
                adapter_identity=bootstrap.identity, namespace_identity=bootstrap.namespace_identity,
                namespace_fingerprint=namespace.namespace_fingerprint,
            ))
            admission = ForegroundIntakeAdmission(
                sessions, tasks=intake_task_custody_port, task_contexts=task_submission_context_port,
                projects=project_locked_policy_context_port,
                authorization=lambda session: submission_intake_authority(
                    session,
                    cred_context,
                    required_grant_id=locator.issuing_grant_id,
                    allow_public_read=False,
                ),
                events=outbox_append, deliveries=finalized_unknown_deliveries,
                namespace=namespace, capacity_limits=profile.capacity,
                maximum_raw_bytes=MAXIMUM_SUBMISSION_ZIP_BYTES,
                upload_duration=timedelta(seconds=profile.upload_total_seconds),
                lease_duration=timedelta(seconds=profile.foreground_lease_seconds),
                upload_credentials=submission_upload_authorization_service,
                allow_public_read=False,
            )

            async def execute(reservation):
                async with sessions() as session:
                    service = SelectedPreSubmitExecutionService(
                        session=session, coordinator=selected_pre_submit_coordinator(session),
                        authority=selected_pre_submit_authority(session),
                        source_reads=SelectedPreSubmitSourceReads(
                            session=session, sources=submission_intake_pre_source_port(session), store=store,
                            authority=PreparedPreSubmitMaterializationAuthorization(
                                session, request_id=cred_context.request_id, correlation_id=cred_context.correlation_id)),
                        execution=selected_pre_submit_checker_execution(settings=settings),
                    )
                    return await service.execute(reservation=reservation)

            command = ForegroundSubmissionCommand(
                admission=admission, upload=ForegroundSourceUpload(sessions, intake_task_custody_port, store),
                lease=ForegroundIntakeLease(sessions, intake_task_custody_port,
                    lease_duration=timedelta(seconds=profile.foreground_lease_seconds),
                    heartbeat_interval=timedelta(seconds=profile.heartbeat_seconds)),
                limits=SubmissionForegroundLimits(part_bytes=profile.part_bytes,
                    idle_timeout_seconds=profile.upload_idle_seconds,
                    pre_lease_seconds=profile.foreground_lease_seconds,
                    replay_duration=timedelta(seconds=profile.replay_total_seconds)),
                runtime_profile=profile.runtime, execute=execute,
                checkers=selected_pre_submit_coordinator, outbox=outbox_append,
            )
            return await command.submit(
                metadata,
                chunks,
                actor_id=locator.actor_profile_id,
                identity_link_id=locator.identity_link_id,
                idempotency_key=idempotency_key,
                declared_raw_bytes=declared_raw_bytes,
                parsed_upload_token=self._parsed_token,
                upload_locator=locator,
            )
        finally:
            bootstrap.close()


class ConfiguredSubmissionUploadAuthorizationCommand:
    """Issue or rotate a single-use upload credential under Flow-backed Submitter authority."""

    def __init__(self, *, sessions, context):
        self._sessions = sessions
        self._context = context

    async def authorize(self, *, task_id: UUID, idempotency_key: UUID, payload):
        from dataclasses import asdict
        from app.core.identifiers import new_record_id
        from app.modules.artifacts.api.submission_intake import SubmissionIntakeMetadata
        from app.modules.artifacts.api.submission_upload_authorization import SubmissionUploadAuthorizationResponse
        from app.modules.artifacts.intake.repository import SubmissionIntakeRepository
        from app.modules.artifacts.selected_pre_submit_admission import project_submission_archive_limits
        from app.modules.authorization.api.errors import AuthorizationUnavailable
        from app.modules.authorization.api.submission_intake import IntakeReservationPreflightFacts
        from app.modules.authorization.api.submission_upload_authorization import (
            UploadAuthorizationAuthorityDenied,
            UploadAuthorizationError,
        )
        from app.modules.checkers.api.external_policy import LockedExternalCheckerPolicies
        from app.modules.projects.api.locked_policy import ProjectLockedPolicyContextRequest
        from app.modules.projects.api.policy_lineage import RevisionPolicySemantics
        from app.modules.tasks.api.submission_context import (
            TaskSubmissionContextRequest,
            require_revision_capacity,
        )

        metadata = SubmissionIntakeMetadata(
            task_id=task_id,
            assignment_id=payload.assignment_id,
            feedback=payload.feedback,
            finding_responses=payload.finding_responses,
        )
        actor_id = self._context.actor_profile_id
        identity_link_id = self._context.identity_link_id

        async with self._sessions() as session:
            authority = submission_intake_authority(session, self._context)
            cred_service = submission_upload_authorization_service(session, self._context)
            try:
                async with session.begin():
                    tasks = intake_task_custody_port(session)
                    repository = SubmissionIntakeRepository(session, tasks)
                    project_id = await tasks.lock(task_id)
                    await authority.lock_actor(actor_id, identity_link_id)
                    selectors = IntakeReservationPreflightFacts(
                        new_record_id(), project_id, task_id, payload.assignment_id,
                        actor_id, identity_link_id, idempotency_key, metadata.metadata_sha256(),
                    )
                    await authority.preflight(selectors)
                    if await repository.find_actor_key(actor_id, idempotency_key) is not None:
                        raise SubmissionIntakeFailure("submission_operation_exists")
                    task = await task_submission_context_port(session).lock_submission_context(
                        TaskSubmissionContextRequest(task_id, payload.assignment_id, actor_id, select_predecessor=True)
                    )
                    references = asdict(task.locked_project_context)
                    references.pop("locked_contribution_policy_version_id")
                    project = await project_locked_policy_context_port(session).lock_locked_policy_context(
                        ProjectLockedPolicyContextRequest(**references)
                    )
                    if task.predecessor is not None:
                        revision = project.activation_receipt.command.revision
                        require_revision_capacity(
                            task, project_id=project.project_id, policy_id=revision.policy_id,
                            policy_generation=revision.generation, policy_hash=revision.policy_hash,
                            max_revision_rounds=RevisionPolicySemantics.model_validate_json(
                                project.revision_policy.value
                            ).max_revision_rounds,
                        )
                    policies = LockedExternalCheckerPolicies.model_validate_json(
                        project.external_checker_policies.value
                    )
                    if len(policies.pre_submit.entries) != 1 or len(policies.post_submit.entries) != 1:
                        raise IntakeCustodyConflict("intake_requires_one_pre_and_post_checker")
                    caps = project_submission_archive_limits(project)
                    maximum = MAXIMUM_SUBMISSION_ZIP_BYTES
                    if caps is not None and caps.maximum_archive_size_bytes is not None:
                        maximum = min(maximum, caps.maximum_archive_size_bytes)
                    if payload.byte_count > maximum:
                        raise ArtifactLimitExceededError("submission exceeds the locked project raw ZIP limit")
                    from app.core.hashing import canonical_json_hash

                    finding_responses_json = (
                        [item.model_dump(mode="json") for item in payload.finding_responses]
                        if payload.finding_responses
                        else None
                    )
                    finding_responses_sha256 = (
                        canonical_json_hash(finding_responses_json)
                        if finding_responses_json is not None
                        else None
                    )
                    issued = await cred_service.issue_or_rotate(
                        project_id=project_id,
                        task_id=task_id,
                        assignment_id=payload.assignment_id,
                        actor_id=actor_id,
                        identity_link_id=identity_link_id,
                        idempotency_key=idempotency_key,
                        byte_count=payload.byte_count,
                        sha256=payload.sha256,
                        feedback=payload.feedback,
                        metadata_sha256=metadata.metadata_sha256(),
                        finding_responses_json=finding_responses_json,
                        finding_responses_sha256=finding_responses_sha256,
                    )
                return SubmissionUploadAuthorizationResponse(
                    authorization_id=issued.authorization_id,
                    generation=issued.generation,
                    task_id=issued.task_id,
                    assignment_id=issued.assignment_id,
                    idempotency_key=issued.idempotency_key,
                    byte_count=issued.byte_count,
                    sha256=issued.sha256,
                    feedback=issued.feedback,
                    expires_at=issued.expires_at,
                    token_type=issued.token_type,
                    upload_token=issued.upload_token,
                    upload_path=issued.upload_path,
                )
            except SubmissionIntakeFailure:
                raise
            except IntakeAuthorityDenied as exc:
                if await authority.restage_denial(exc):
                    await session.commit()
                raise SubmissionIntakeFailure("submission_unavailable") from None
            except UploadAuthorizationAuthorityDenied as exc:
                if await cred_service.restage_denial(exc):
                    await session.commit()
                raise SubmissionIntakeFailure("submission_unavailable") from None
            except (
                UploadAuthorizationError, AuthorizationUnavailable,
                IntakeCustodyConflict, TaskSubmissionContextUnavailable,
                ProjectLockedPolicyContextUnavailable, ArtifactLimitExceededError,
                SQLAlchemyError, ValidationError,
            ) as exc:
                failure = _submission_public_failure(exc)
                if failure.code == "submission_infrastructure_unavailable":
                    logger.exception("Submission upload authorization unavailable")
                raise failure from None
            finally:
                cred_service.close()
                authority.close()


def get_submission_upload_authorization_command(
    context: Annotated[object, Depends(get_artifact_authorization_context)],
):
    return ConfiguredSubmissionUploadAuthorizationCommand(
        sessions=get_session_factory(),
        context=context,
    )


def get_submission_intake_command(
    request: Request, context: Annotated[object, Depends(get_artifact_authorization_context)],
) -> SubmissionIntakeCommand:
    return ConfiguredSubmissionCommand(
        settings=request.app.state.settings, sessions=get_session_factory(), context=context)


def submission_operation_read_service(session, authority):
    """Compose operation progress inside its caller's existing transaction."""
    return SubmissionOperationReadService(
        session, tasks=intake_task_custody_port(session), authority=authority,
        history=submission_history_repository(session), evaluations=evaluation_coordinator(session),
        prechecks=selected_pre_submit_coordinator(session), projects=project_locked_policy_context_port(session),
        events=outbox_append(session), deliveries=finalized_unknown_deliveries(session),
    )


class PendingSubmissionReader:
    """TASK progress through the existing ART read in the caller transaction."""

    def __init__(self, session, context):
        self._session, self._context = session, context

    async def read(self, task_id, operation_id):
        from app.modules.artifacts.api.submission_command import SubmissionOperationSelector
        from app.modules.authorization.api.submission_intake import IntakeOperationReadDenied
        from app.modules.tasks.api.pending_submission import PendingSubmissionOperation, PendingSubmissionOperationUnavailable
        from app.modules.checkers.api.execution import CheckerExecutionUnavailable
        from app.modules.checkers.api.selected_pre_submit import SelectedPreSubmitUnavailable
        from app.modules.projects.api.locked_policy import ProjectLockedPolicyContextUnavailable
        from app.modules.tasks.api import TaskSubmissionContextUnavailable
        from app.modules.tasks.api.submission_history import SubmissionOperationAssociationUnavailable

        if not self._session.in_transaction():
            raise PendingSubmissionOperationUnavailable("pending submission requires the caller transaction")
        authority = submission_intake_authority(self._session, self._context)
        try:
            response = await submission_operation_read_service(self._session, authority).read(
                task_id, SubmissionOperationSelector(operation_id=operation_id),
                actor_id=self._context.actor_profile_id,
            )
            if (response.task_id != task_id or response.operation_id != operation_id
                    or response.operation_state not in {"receiving", "pre_checking", "finalization_pending"}):
                raise PendingSubmissionOperationUnavailable("pending submission association is inconsistent")
            return PendingSubmissionOperation(response.operation_id, response.processing_stage)
        except IntakeOperationReadDenied:
            # AUTH has staged this denial in the same still-owned transaction.
            return None
        except IntakeAuthorityDenied as exc:
            raise PendingSubmissionOperationUnavailable("pending submission association is unavailable") from exc
        except (IntakeCustodyConflict, TaskSubmissionContextUnavailable, SubmissionOperationAssociationUnavailable,
                CheckerExecutionUnavailable, SelectedPreSubmitUnavailable, ProjectLockedPolicyContextUnavailable,
                SQLAlchemyError, ValidationError, ValueError) as exc:
            raise PendingSubmissionOperationUnavailable("pending submission progress is unavailable") from exc
        finally:
            authority.close()


class ConfiguredSubmissionOperationReader:
    """Read stored progress without provider credentials or an execution profile."""

    def __init__(self, *, sessions, context):
        self._sessions, self._context = sessions, context

    async def read(self, task_id, selector):
        from app.modules.checkers.api.execution import CheckerExecutionUnavailable
        from app.modules.projects.api.locked_policy import ProjectLockedPolicyContextUnavailable
        from app.modules.tasks.api.submission_history import SubmissionOperationAssociationUnavailable

        async with self._sessions() as session:
            authority = submission_intake_authority(session, self._context)
            try:
                async with session.begin():
                    service = submission_operation_read_service(session, authority)
                    return await service.read(task_id, selector, actor_id=self._context.actor_profile_id)
            except IntakeAuthorityDenied as exc:
                if await authority.restage_denial(exc):
                    await session.commit()
                raise SubmissionIntakeFailure("submission_unavailable") from None
            except (IntakeCustodyConflict, TaskSubmissionContextUnavailable, SubmissionOperationAssociationUnavailable,
                    CheckerExecutionUnavailable, SelectedPreSubmitUnavailable, ProjectLockedPolicyContextUnavailable,
                    SQLAlchemyError, ValidationError) as exc:
                logger.exception("Submission operation progress unavailable")
                raise SubmissionIntakeFailure("submission_infrastructure_unavailable") from exc
            finally:
                authority.close()


def get_submission_operation_reader(
    context: Annotated[object, Depends(get_artifact_authorization_context)],
) -> SubmissionOperationReader:
    return ConfiguredSubmissionOperationReader(sessions=get_session_factory(), context=context)


def review_packet_membership_service(session):
    """Compose ART's review packet membership port."""
    from app.modules.artifacts.review_packet_service import ReviewPacketMembershipService

    return ReviewPacketMembershipService(session)


async def open_review_packet_member_stream(
    session,
    settings,
    *,
    project_id,
    binding_id,
    expected_logical_role: str,
    range_header: str | None = None,
):
    """Open an immutable review packet member stream via ART."""
    from app.modules.artifacts.review_packet_service import open_packet_member_stream

    bootstrap = create_artifact_store_bootstrap(settings)
    namespace = artifact_storage_namespace_spec(settings, bootstrap)
    store = bootstrap.initialize_after_namespace_claim(
        ArtifactStoreNamespaceClaim(
            adapter_identity=bootstrap.identity,
            namespace_identity=bootstrap.namespace_identity,
            namespace_fingerprint=namespace.namespace_fingerprint,
        )
    )
    try:
        stream = await open_packet_member_stream(
            session,
            store,
            project_id=project_id,
            binding_id=binding_id,
            expected_logical_role=expected_logical_role,
            range_header=range_header,
        )
    except Exception:
        bootstrap.close()
        raise
    orig_chunks = stream.chunks

    async def _closing_chunks():
        try:
            async for chunk in orig_chunks:
                yield chunk
        finally:
            bootstrap.close()

    return type(stream)(
        chunks=_closing_chunks(),
        total_bytes=stream.total_bytes,
        start=stream.start,
        end=stream.end,
        is_partial=stream.is_partial,
        media_type=stream.media_type,
    )


def review_packet_stream_errors():
    """Return ART review packet streaming exception types."""
    from app.modules.artifacts.review_packet_service import (
        ReviewPacketBytesUnavailable,
        ReviewPacketRangeInvalid,
    )

    return ReviewPacketRangeInvalid, ReviewPacketBytesUnavailable
