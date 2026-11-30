"""Celery application configuration for Workstream workers."""

from __future__ import annotations

from celery import Celery
from kombu import Queue
from app.workers.finance_topology import (
    FINANCE_DELIVERY_TASK,
    FINANCE_QUEUE,
    FINANCE_RECOVER_TASK,
    FINANCE_SCAN_TASK,
    verify_worker_schema_readiness,
)
from app.workers.outbox_topology import OUTBOX_DELIVERY_TASK, OUTBOX_QUEUE
from app.workers.project_setup_topology import (
    CELERY_VISIBILITY_TIMEOUT_SECONDS,
    PROJECT_GUIDE_CONSUMER_MARKER,
)
from celery.signals import beat_init, worker_process_init, worker_process_shutdown, worker_shutdown

from app.adapters.artifacts.internal_workers import (
    initialize_artifact_internal_runtime,
    shutdown_artifact_internal_runtime,
    validate_artifact_internal_runtime_startup,
)
from app.adapters.observability import create_observability_export_adapter
from app.core.config import ARTIFACT_DIRECT_USER_IDENTITY_TIMEOUT_SECONDS, get_settings
from app.core.celery_observability import (
    configure_celery_observability,
    initialize_worker_observability,
    shutdown_celery_parent_observability,
    shutdown_worker_observability,
)
from app.workers.async_runner import run_async_task
from app.workers.errors import CeleryConfigurationError

ARTIFACT_SCRATCH_CLEANUP_TASK = "workstream.artifacts.cleanup_stale_scratch"
ARTIFACT_SCRATCH_CLEANUP_SCHEDULE = "artifact-scratch-cleanup"
ARTIFACT_PUT_RESOLUTION_TASK = "workstream.artifacts.resolve_put_attempt"
ARTIFACT_VERIFICATION_TASK = "workstream.artifacts.verify_object"
ARTIFACT_PENDING_WORK_SCAN_TASK = "workstream.artifacts.scan_pending_work"
ARTIFACT_PENDING_WORK_SCAN_SCHEDULE = "artifact-pending-work-scan"
GUIDE_SETUP_CONTINUATION_TASK = "workstream.artifacts.continue_guide_setup"
GUIDE_SETUP_CONTINUATION_SCAN_TASK = "workstream.artifacts.scan_guide_setup_continuations"
GUIDE_SETUP_CONTINUATION_SCAN_SCHEDULE = "guide-setup-continuation-scan"
OBSERVED_TASK_NAMES = frozenset(
    {
        OUTBOX_DELIVERY_TASK,
        "workstream.outbox.scan_pending",
        "workstream.tasks.scan_retained_revisions",
        "workstream.project_setup.derive_post_policy",
        "workstream.project_setup.scan_post_policy_approvals",
        "workstream.project_setup.compile_project_guide",
        "workstream.project_setup.cleanup_runtime_resources",
        ARTIFACT_SCRATCH_CLEANUP_TASK,
        ARTIFACT_PUT_RESOLUTION_TASK,
        ARTIFACT_VERIFICATION_TASK,
        ARTIFACT_PENDING_WORK_SCAN_TASK,
        GUIDE_SETUP_CONTINUATION_TASK,
        GUIDE_SETUP_CONTINUATION_SCAN_TASK,
        FINANCE_DELIVERY_TASK,
        FINANCE_SCAN_TASK,
        FINANCE_RECOVER_TASK,
    }
)


@worker_process_init.connect
def initialize_artifact_runtime_for_process(**_kwargs: object) -> None:
    """Claim and initialize the artifact provider once per general Celery child."""
    if get_settings().worker_profile == "finance":
        return
    run_async_task(initialize_artifact_internal_runtime)


@beat_init.connect
def validate_artifact_runtime_for_beat(**_kwargs: object) -> None:
    """Validate schema readiness and the selected provider namespace before Beat schedules work."""
    verify_worker_schema_readiness()
    run_async_task(validate_artifact_internal_runtime_startup)


@worker_process_init.connect
def initialize_observability_for_process(**_kwargs: object) -> None:
    """Create diagnostic providers only in the prefork child."""
    initialize_worker_observability()


@worker_process_shutdown.connect
@worker_shutdown.connect
def shutdown_artifact_runtime_for_process(**_kwargs: object) -> None:
    """Close the artifact provider after any general Celery execution pool drains."""
    if get_settings().worker_profile == "finance":
        return
    shutdown_artifact_internal_runtime()


@worker_process_shutdown.connect
def shutdown_observability_for_process(**_kwargs: object) -> None:
    """Bound flushing and close child-owned diagnostic providers."""
    shutdown_worker_observability()


@worker_shutdown.connect
def shutdown_observability_for_parent(**_kwargs: object) -> None:
    """Close any non-prefork runtime and release the broker-parent log lease."""
    shutdown_worker_observability()
    shutdown_celery_parent_observability()


def create_celery_app() -> Celery:
    """Create the Celery application from Workstream settings.

    Returns:
        Configured Celery application for durable background jobs.
    """
    settings = get_settings()
    broker_url = settings.celery_broker_url
    if broker_url is None:
        if settings.celery_task_always_eager:
            broker_url = "memory://"
        else:
            raise CeleryConfigurationError(
                "WORKSTREAM_CELERY_BROKER_URL must be set for Celery workers"
            )
    celery_app = Celery(
        "workstream",
        broker=broker_url,
        backend=settings.celery_result_backend_url,
        include=[
            "app.workers.artifacts",
            "app.workers.project_setup",
            "app.workers.post_policy",
            "app.workers.outbox",
            "app.workers.finance",
            "app.workers.revision_recovery",
        ],
    )
    celery_app.conf.update(
        task_queues=(Queue("celery"), Queue(OUTBOX_QUEUE), Queue(FINANCE_QUEUE)),
        task_routes={
            OUTBOX_DELIVERY_TASK: {"queue": OUTBOX_QUEUE},
            FINANCE_DELIVERY_TASK: {"queue": FINANCE_QUEUE},
            FINANCE_SCAN_TASK: {"queue": FINANCE_QUEUE},
            FINANCE_RECOVER_TASK: {"queue": FINANCE_QUEUE},
        },
        accept_content=["json"],
        result_serializer="json",
        task_always_eager=settings.celery_task_always_eager,
        task_eager_propagates=True,
        task_ignore_result=True,
        task_serializer="json",
        timezone="UTC",
        broker_transport_options={
            "visibility_timeout": CELERY_VISIBILITY_TIMEOUT_SECONDS,
        },
        result_backend_transport_options={
            "visibility_timeout": CELERY_VISIBILITY_TIMEOUT_SECONDS,
        },
        visibility_timeout=CELERY_VISIBILITY_TIMEOUT_SECONDS,
        worker_disable_prefetch=True,
        **(
            {}
            if settings.worker_profile == "finance"
            else {PROJECT_GUIDE_CONSUMER_MARKER: True}
        ),
        beat_schedule={
            "outbox-delivery-recovery": {
                "task": "workstream.outbox.scan_pending", "schedule": 60.0,
            },
            "finance-outbox-scan": {
                "task": FINANCE_SCAN_TASK,
                "schedule": 60.0,
                "options": {"queue": FINANCE_QUEUE},
            },
            "finance-obligation-recovery": {
                "task": FINANCE_RECOVER_TASK,
                "schedule": 60.0,
                "options": {"queue": FINANCE_QUEUE},
            },
            "retained-revision-recovery": {
                "task": "workstream.tasks.scan_retained_revisions", "schedule": 60.0,
            },
            "post-policy-approval-recovery": {
                "task": "workstream.project_setup.scan_post_policy_approvals",
                "schedule": 60.0,
            },
            "guide-runtime-resource-cleanup": {
                "task": "workstream.project_setup.cleanup_runtime_resources",
                "schedule": settings.artifact_pending_work_scan_interval_seconds,
            },
            ARTIFACT_SCRATCH_CLEANUP_SCHEDULE: {
                "task": ARTIFACT_SCRATCH_CLEANUP_TASK,
                "schedule": settings.artifact_scratch_cleanup_interval_seconds,
            },
            ARTIFACT_PENDING_WORK_SCAN_SCHEDULE: {
                "task": ARTIFACT_PENDING_WORK_SCAN_TASK,
                "schedule": settings.artifact_pending_work_scan_interval_seconds,
            },
            GUIDE_SETUP_CONTINUATION_SCAN_SCHEDULE: {
                "task": GUIDE_SETUP_CONTINUATION_SCAN_TASK,
                "schedule": settings.artifact_pending_work_scan_interval_seconds,
            },
        },
    )
    if settings.artifact_s3_credential_mode == "aws_access_key":
        # Keep the existing allowance for the DB namespace claim and child handshake.
        celery_app.conf.update(
            worker_proc_alive_timeout=(
                celery_app.conf.worker_proc_alive_timeout
                + ARTIFACT_DIRECT_USER_IDENTITY_TIMEOUT_SECONDS
            ),
        )
    configure_celery_observability(
        settings,
        OBSERVED_TASK_NAMES,
        lambda: create_observability_export_adapter(
            settings, service_name="workstream-celery"
        ),
    )
    return celery_app


celery_app = create_celery_app()
