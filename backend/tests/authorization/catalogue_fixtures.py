"""Explicit catalogue expectations, independent of production definitions."""

from app.modules.actors.api import ServiceIdentity
from app.modules.authorization.schemas import AdminRole, AdminScope

FIXED_SERVICE_ACTION_EXPECTATIONS = {
    ServiceIdentity.COMPENSATION_ADAPTER: {
        "compensation.fulfillment.report", "compensation.fulfillment.exception.report",
        "compensation.fulfillment.source.read",
    },
    ServiceIdentity.COMPENSATION_FULFILLMENT_EXECUTOR: {
        "compensation.fulfillment.dispatch",
        "compensation.fulfillment.reconcile.execute",
        "finance.obligation.admit",
        "finance.obligation.read",
        "finance.capability.read",
        "finance.equivalent.read",
    },
    ServiceIdentity.FINANCE_FULFILLMENT_EXECUTOR: {
        "finance.obligation.plan.execute",
        "finance.destination.verify",
        "finance.points.credit.execute",
        "finance.transfer.dispatch",
        "finance.transfer.observe",
        "finance.transfer.reconcile.execute",
        "finance.callback.dispatch",
        "finance.provider_event.admit",
    },
    ServiceIdentity.TASK_REVISION_EXPIRER: {"task.revision.expire", "task.revision.recover"},
    ServiceIdentity.TASK_POST_SUBMIT_ROUTER: {"task.post_submit.route"},
    ServiceIdentity.TASK_ASSIGNMENT_RECONCILER: {"task.assignment.authority_reconcile"},
    ServiceIdentity.OUTBOX_DISPATCHER: {"outbox.dispatch"},
    ServiceIdentity.ARTIFACT_VERIFIER: {"artifact.verification.execute"},
    ServiceIdentity.ARTIFACT_PUT_RESOLVER: {"artifact.put_attempt.resolve"},
    ServiceIdentity.ARTIFACT_SCHEDULER: {"artifact.pending_work.scan"},
    ServiceIdentity.ARTIFACT_SOURCE_CLEANUP: {"artifact.submission_source.cleanup"},
    ServiceIdentity.ARTIFACT_BINDING: {
        "artifact.submission.binding.create",
        "artifact.submission.finalize",
        "artifact.checker_output.binding.create",
        "artifact.review_evidence.binding.create",
    },
    ServiceIdentity.ARTIFACT_GUIDE_READER: {"artifact.guide_source.read"},
    ServiceIdentity.ARTIFACT_MATERIALIZER: {
        "artifact.pre_submit.checker_input.materialize",
        "artifact.post_submit.checker_input.materialize",
        "artifact.review_packet.materialize",
    },
    ServiceIdentity.CHECKER_PRE_SUBMIT: {
        "checker.pre_submit.execute",
        "checker.pre_submit.finalize",
    },
    ServiceIdentity.CHECKER_POST_SUBMIT: {
        "checker.post_submit.execute",
        "checker.post_submit.finalize",
        "checker.model_call.prepare",
        "checker.model_call.dispatch",
        "checker.model_call.recover",
        "checker.model_call.observe",
        "checker.model_call.complete",
        "checker.model_call.grant",
    },
    ServiceIdentity.ARTIFACT_CHECKER_OUTPUT: {"artifact.checker_output.write"},
    ServiceIdentity.PROJECT_SETUP: {
        "project.guide_compilation.request_automatic",
        "project.guide_compilation.execute",
        "project.guide_compilation.model.prepare",
        "project.guide_compilation.model.dispatch",
        "project.guide_compilation.model.observe",
        "project.guide_compilation.model.complete",
        "project.guide_sufficiency.run",
        "project.submission_artifact_policy.derive",
        "project.post_submit_checker_policy.derive",
        "project.setup_run.update",
    },
    ServiceIdentity.REVIEW_PREFERENCE_EXPIRY: {"review.preference_expiry.run"},
    ServiceIdentity.REVIEW_LEASE_EXPIRY: {"review.lease_expiry.run"},
    ServiceIdentity.REVIEW_AUTHORITY_INVALIDATION_RECONCILIATION: {"review.reconcile.run"},
    ServiceIdentity.REVIEW_RECONCILIATION: {"review.reconcile.run"},
    ServiceIdentity.REVIEW_ARTIFACT_REFERENCE_RECONCILIATION: {
        "review.artifact_reference.reconcile"
    },
    ServiceIdentity.REVIEW_PROJECTION: {"review.projection.rebuild"},
}


ART_CUSTODY_EXPECTATIONS = {
    "artifact.binding.read": (
        "artifact.binding.read",
        "WS-AUTH-001-ART-02D-OPERATOR",
        "active",
    ),
    "artifact.replica.read": (
        "artifact.replica.read",
        "WS-AUTH-001-ART-02D-OPERATOR",
        "active",
    ),
    "artifact.receipt.read": (
        "artifact.receipt.read",
        "WS-AUTH-001-ART-02D-OPERATOR",
        "active",
    ),
    "artifact.verification_job.read": (
        "artifact.verification_job.read",
        "WS-AUTH-001-ART-02D-OPERATOR",
        "active",
    ),
    "artifact.verification_job.retry": (
        "artifact.verification_job.retry",
        "WS-AUTH-001-ART-02D-OPERATOR",
        "active",
    ),
    "artifact.recovery_attempt.read": (
        "artifact.recovery_attempt.read",
        "WS-AUTH-001-ART-02D-OPERATOR",
        "active",
    ),
    "artifact.audit.read": (
        "artifact.audit.read",
        "WS-AUTH-001-ART-02D-OPERATOR",
        "active",
    ),
    "operations.artifact_storage_admission.read": (
        "operations.status.read",
        "WS-AUTH-001-ART-02D-OPERATOR",
        "active",
    ),
    "artifact.verification.execute": (
        "artifact.verification.execute",
        "WS-AUTH-001-ART-02D-INTERNAL",
        "active",
    ),
    "artifact.pending_work.scan": (
        "artifact.pending_work.scan",
        "WS-AUTH-001-ART-02D-INTERNAL",
        "active",
    ),
    "artifact.put_attempt.resolve": (
        "artifact.put_attempt.resolve",
        "WS-AUTH-001-ART-02D-INTERNAL",
        "active",
    ),
    "artifact.guide_source.ingest": (
        "artifact.guide_source.ingest",
        "WS-XINT-002-04A",
        "active",
    ),
    "artifact.guide_source.read": (
        "artifact.guide_source.read",
        "WS-XINT-002-04B",
        "active",
    ),
    "artifact.submission_bundle.prepare": (
        "submission.create",
        "WS-XINT-002-05A",
        "active",
    ),
    "artifact.pre_submit.checker_input.materialize": (
        "artifact.checker_input.materialize",
        "WS-XINT-002-06A",
        "active",
    ),
    "artifact.submission_source.cleanup": ("artifact.submission_source.cleanup", "WS-AUTH-001-ART-02D-INTERNAL", "active"),
    "artifact.submission.finalize": ("artifact.binding.create", "WS-AUTH-001-ART-05", "active"),
    "artifact.submission.binding.create": (
        "artifact.binding.create",
        "WS-AUTH-001-ART-05",
        "active",
    ),
    "artifact.post_submit.checker_input.materialize": (
        "artifact.checker_input.materialize",
        "WS-AUTH-001-ART-06A",
        "active",
    ),
    "artifact.checker_output.write": (
        "artifact.checker_output.write",
        "WS-AUTH-001-ART-06B",
        "active",
    ),
    "artifact.review_packet.materialize": (
        "artifact.review_packet.materialize",
        "WS-XINT-002-07",
        "planned",
    ),
    "artifact.review_evidence.binding.create": (
        "artifact.binding.create",
        "WS-XINT-002-07",
        "planned",
    ),
    "artifact.checker_output.binding.create": (
        "artifact.binding.create",
        "WS-AUTH-001-ART-06B",
        "active",
    ),
}

REV_CUSTODY_EXPECTATIONS = {
    "review.queue.read": ("review.queue.read", "WS-AUTH-001-REV-05", "planned"),
    "review.queue.inspect": ("review.queue.inspect", "WS-AUTH-001-REV-05", "planned"),
    "review.claim": ("review.claim", "WS-AUTH-001-REV-06", "planned"),
    "review.release": ("review.release", "WS-AUTH-001-REV-06", "planned"),
    "review.decline_preference": (
        "review.decline_preference",
        "WS-AUTH-001-REV-06",
        "planned",
    ),
    "review.preference_expiry.run": (
        "operations.timer.run",
        "WS-AUTH-001-REV-06",
        "planned",
    ),
    "review.lease_expiry.run": (
        "operations.timer.run",
        "WS-AUTH-001-REV-06",
        "planned",
    ),
    "review.context.read": (
        "submission.read_for_review",
        "WS-AUTH-001-REV-07",
        "planned",
    ),
    "review.chain.read": ("review.chain.read", "WS-AUTH-001-REV-07", "planned"),
    "review.finding_evidence.ingest": (
        "review.decision",
        "WS-AUTH-001-REV-07",
        "planned",
    ),
    "review.decision": ("review.decision", "WS-AUTH-001-REV-08", "planned"),
    "review.finding_response_evidence.ingest": (
        "submission.create",
        "WS-AUTH-001-REV-09A",
        "planned",
    ),
    "review.lease.force_release": (
        "review.lease.force_release",
        "WS-AUTH-001-REV-11",
        "planned",
    ),
    "review.queue.routing.override": (
        "review.queue.override",
        "WS-AUTH-001-REV-11",
        "planned",
    ),
    "review.queue.routing.correct": (
        "review.queue.override",
        "WS-AUTH-001-REV-11",
        "planned",
    ),
    "review.queue.close": ("review.queue.override", "WS-AUTH-001-REV-11", "planned"),
    "review.reconcile.run": (
        "operations.reconcile.run",
        "WS-AUTH-001-REV-11",
        "planned",
    ),
    "review.artifact_reference.reconcile": (
        "operations.reconcile.run",
        "WS-AUTH-001-REV-12",
        "planned",
    ),
    "review.projection.rebuild": (
        "operations.projection.rebuild",
        "WS-AUTH-001-REV-12",
        "planned",
    ),
    "review.revision_context.repair": (
        "project.task.manage",
        "WS-XINT-003-08A",
        "planned",
    ),
    "review.revision_context.legacy_close": (
        "operations.reconcile.run",
        "WS-XINT-003-08A",
        "planned",
    ),
    "review.lifecycle.activation.manage": (
        "operations.reconcile.run",
        "WS-XINT-003-08B",
        "active",
    ),
}

historical_permissions = frozenset(
    """actor.profile.read_self actor.profile.update_self actor.profile.read_any
    actor.profile.suspend actor.profile.reactivate actor.profile.deactivate
    actor.identity_link.read actor.identity_link.revoke actor.identity_link.reactivate
    actor.service.provision admin_role.read admin_role.grant admin_role.revoke
    project.create project.read project.update project.archive project.guide.manage
    project.effective_policy.manage project.task.manage project.review_policy.manage
    project.role_grant.read project.role_grant.manage task.queue.read task.claim
    submission.create submission.read_own submission.read_for_review review.queue.read
    review.queue.inspect review.claim review.release review.decline_preference
    review.decision review.lease.force_release review.chain.read contribution.read_self
    contribution.read_project compensation.policy.manage
    compensation.adapter_binding.manage compensation.award.read
    compensation.delivery.reconcile operations.status.read operations.timer.run
    operations.reconcile.run operations.outbox.retry operations.projection.rebuild
    audit.read audit.export""".split()
)

new_permissions = frozenset(
    """
    compensation.fulfillment.report compensation.fulfillment.exception.report
    compensation.fulfillment.source.read
    compensation.fulfillment.read compensation.fulfillment.reconcile
    compensation.fulfillment.dispatch compensation.fulfillment.reconcile.execute
    finance.source.read finance.source.configure finance.binding.manage
    finance.payee.manage finance.destination.manage finance.rule.manage
    finance.arrangement.manage finance.obligation.read finance.obligation.plan
    finance.fulfillment.authorize finance.transfer.otp.submit finance.reconciliation.request
    finance.obligation.admit finance.capability.read finance.equivalent.read
    finance.obligation.plan.execute finance.destination.verify finance.points.credit.execute
    finance.transfer.dispatch finance.transfer.observe finance.transfer.reconcile.execute
    finance.callback.dispatch finance.provider_event.admit
    task.revision.expire task.revision.recover task.post_submit.route checker.pre_submit.execute checker.pre_submit.finalize checker.post_submit.execute checker.post_submit.finalize task.assignment.authority_reconcile outbox.dispatch project.setup_diagnostic.read project.effective_policy.read
    operations.submission_gate.repair
    operations.checker.retry artifact.binding.read artifact.replica.read
    artifact.receipt.read artifact.verification_job.read
    artifact.verification_job.retry artifact.recovery_attempt.read artifact.audit.read
    artifact.guide_source.ingest artifact.binding.create artifact.submission_source.cleanup
    artifact.verification.execute artifact.pending_work.scan artifact.put_attempt.resolve
    artifact.guide_source.read artifact.checker_input.materialize
    artifact.checker_output.write artifact.review_packet.materialize
    review.queue.override project.guide_compilation.request project.guide_compilation.execute
    checker.model_call.prepare checker.model_call.dispatch checker.model_call.recover
    checker.model_call.observe checker.model_call.complete checker.model_call.grant
    project.guide_compilation.model.prepare
    project.guide_compilation.model.dispatch
    project.guide_compilation.model.observe
    project.guide_compilation.model.complete
    project.model_profile.manage project.model_budget.manage
    project.model_call.recovery_child.authorize""".split()
)

expected = {
    "compensation.fulfillment.report": ("compensation.fulfillment.report", "compensation-fulfillment"),
    "compensation.fulfillment.exception.report": ("compensation.fulfillment.exception.report", "compensation-fulfillment"),
    "compensation.fulfillment.source.read": ("compensation.fulfillment.source.read", "compensation-fulfillment"),
    "compensation.fulfillment.read": ("compensation.fulfillment.read", "finance-fulfillment"),
    "compensation.fulfillment.reconcile.request": ("compensation.fulfillment.reconcile", "finance-fulfillment"),
    "compensation.fulfillment.reconcile.read": ("compensation.fulfillment.reconcile", "finance-fulfillment"),
    "compensation.fulfillment.dispatch": ("compensation.fulfillment.dispatch", "finance-fulfillment"),
    "compensation.fulfillment.reconcile.execute": ("compensation.fulfillment.reconcile.execute", "finance-fulfillment"),
    "finance.source.read": ("finance.source.read", "finance-fulfillment"),
    "finance.source.configure": ("finance.source.configure", "finance-fulfillment"),
    "finance.binding.read": ("finance.binding.manage", "finance-fulfillment"),
    "finance.binding.configure": ("finance.binding.manage", "finance-fulfillment"),
    "finance.project.execution.configure": ("finance.binding.manage", "finance-fulfillment"),
    "finance.payee.create": ("finance.payee.manage", "finance-fulfillment"),
    "finance.payee.read": ("finance.payee.manage", "finance-fulfillment"),
    "finance.payee.suspension.configure": ("finance.payee.manage", "finance-fulfillment"),
    "finance.destination.create": ("finance.destination.manage", "finance-fulfillment"),
    "finance.destination.activate": ("finance.destination.manage", "finance-fulfillment"),
    "finance.destination.revoke": ("finance.destination.manage", "finance-fulfillment"),
    "finance.rule.create_draft": ("finance.rule.manage", "finance-fulfillment"),
    "finance.rule.update_draft": ("finance.rule.manage", "finance-fulfillment"),
    "finance.rule.publish": ("finance.rule.manage", "finance-fulfillment"),
    "finance.rule.read": ("finance.rule.manage", "finance-fulfillment"),
    "finance.rule.list": ("finance.rule.manage", "finance-fulfillment"),
    "finance.arrangement.create": ("finance.arrangement.manage", "finance-fulfillment"),
    "finance.obligation.list": ("finance.obligation.read", "finance-fulfillment"),
    "finance.obligation.read": ("finance.obligation.read", "finance-fulfillment"),
    "finance.obligation.plan.request": ("finance.obligation.plan", "finance-fulfillment"),
    "finance.plan.replace": ("finance.obligation.plan", "finance-fulfillment"),
    "finance.fulfillment.authorize": ("finance.fulfillment.authorize", "finance-fulfillment"),
    "finance.reconciliation.request": ("finance.reconciliation.request", "finance-fulfillment"),
    "finance.transfer.otp.submit": ("finance.transfer.otp.submit", "finance-fulfillment"),
    "finance.obligation.admit": ("finance.obligation.admit", "finance-fulfillment"),
    "finance.capability.read": ("finance.capability.read", "finance-fulfillment"),
    "finance.equivalent.read": ("finance.equivalent.read", "finance-fulfillment"),
    "finance.obligation.plan.execute": ("finance.obligation.plan.execute", "finance-fulfillment"),
    "finance.destination.verify": ("finance.destination.verify", "finance-fulfillment"),
    "finance.points.credit.execute": ("finance.points.credit.execute", "finance-fulfillment"),
    "finance.transfer.dispatch": ("finance.transfer.dispatch", "finance-fulfillment"),
    "finance.transfer.observe": ("finance.transfer.observe", "finance-fulfillment"),
    "finance.transfer.reconcile.execute": ("finance.transfer.reconcile.execute", "finance-fulfillment"),
    "finance.callback.dispatch": ("finance.callback.dispatch", "finance-fulfillment"),
    "finance.provider_event.admit": ("finance.provider_event.admit", "finance-fulfillment"),
    "submission.upload_authorize": ("submission.create", "WS-SUBMIT-001"),
    "submission.intake.reserve": ("submission.create", "WS-SUBMIT-001"),
    "task.submission_operation.read": ("submission.read_own", "WS-SUBMIT-001"),
    "project.task.submission_operation.read": ("project.task.manage", "WS-SUBMIT-001"),
    "actor.project.list": ("actor.profile.read_self", "PILOT-READ-2"),
    "project.catalogue.list": ("project.read", "WS-CLI-001-46"),
    **dict.fromkeys(
        (
            "actor.assignment.list",
            "task.assignment.read",
            "project.contributor_guide.read",
            "actor.submission.list",
            "actor.work_summary.read",
        ),
        ("submission.read_own", "PILOT-READ-2"),
    ),
    **dict.fromkeys(
        (
            "project.guide.list",
            "project.guide.read",
            "project.guide.activation_readiness.read",
            "project.guide.document.read",
        ),
        ("project.guide.manage", "PILOT-READ-3"),
    ),
    **dict.fromkeys(
        (
            "project.submission.list",
            "project.assignment.list",
            "project.summary.read",
            "project.task.import_batch.list",
        ),
        ("project.task.manage", "PILOT-READ-3"),
    ),
    "contribution.policy.list": ("compensation.policy.manage", "PILOT-READ-3"),
    "contribution.read_self": ("contribution.read_self", "PILOT-10"),
    "contribution.read_project": ("contribution.read_project", "PILOT-10"),
    "task.post_submit.route": ("task.post_submit.route", "WS-ARCH-001-04E2"),
    "task.revision.expire": ("task.revision.expire", "PILOT-08"),
    "task.revision.recover": ("task.revision.recover", "PILOT-08"),
    "checker.pre_submit.execute": ("checker.pre_submit.execute", "PILOT-04"),
    "checker.pre_submit.finalize": ("checker.pre_submit.finalize", "PILOT-04"),
    "checker.post_submit.execute": ("checker.post_submit.execute", "WS-ARCH-001-04D2"),
    "checker.post_submit.finalize": ("checker.post_submit.finalize", "WS-ARCH-001-04D2"),
    "checker.model_call.prepare": ("checker.model_call.prepare", "PILOT-05"),
    "checker.model_call.dispatch": ("checker.model_call.dispatch", "PILOT-05"),
    "checker.model_call.recover": ("checker.model_call.recover", "PILOT-05"),
    "checker.model_call.observe": ("checker.model_call.observe", "PILOT-05"),
    "checker.model_call.complete": ("checker.model_call.complete", "PILOT-05"),
    "checker.model_call.grant": ("checker.model_call.grant", "PILOT-05"),
    "project.guide_compilation.model.prepare": (
        "project.guide_compilation.model.prepare",
        "PILOT-05",
    ),
    "project.guide_compilation.model.dispatch": (
        "project.guide_compilation.model.dispatch",
        "PILOT-05",
    ),
    "project.guide_compilation.model.observe": (
        "project.guide_compilation.model.observe",
        "PILOT-05",
    ),
    "project.guide_compilation.model.complete": (
        "project.guide_compilation.model.complete",
        "PILOT-05",
    ),
    "project.model_profile.provision": ("project.model_profile.manage", "PILOT-05"),
    "project.model_budget.configure": ("project.model_budget.manage", "PILOT-05"),
    "project.model_usage.read": ("project.model_budget.manage", "PILOT-05"),
    "project.model_call.recovery_child.authorize": (
        "project.model_call.recovery_child.authorize",
        "PILOT-05",
    ),
    "checker.registry.register": ("operations.reconcile.run", "PILOT-04"),
    "checker.registry.read": ("operations.status.read", "PILOT-04"),
    "task.submission.list": ("submission.read_own", "task-checker-auth-cleanup"),
    "submission.read": ("submission.read_own", "task-checker-auth-cleanup"),
    "submission.checker_run.list": ("submission.read_own", "task-checker-auth-cleanup"),
    "checker_run.read": ("submission.read_own", "task-checker-auth-cleanup"),
    "project.task.submission.list": ("project.task.manage", "task-checker-auth-cleanup"),
    "project.submission.read": ("project.task.manage", "task-checker-auth-cleanup"),
    "project.submission.checker_run.list": ("project.task.manage", "task-checker-auth-cleanup"),
    "project.checker_run.read": ("project.task.manage", "task-checker-auth-cleanup"),
    "task.assignment.authority_reconcile": (
        "task.assignment.authority_reconcile",
        "WS-ARCH-001-03C1",
    ),
    "outbox.dispatch": ("outbox.dispatch", "WS-AUTH-001-OUTBOX-01"),
    "actor.profile.read_self": ("actor.profile.read_self", "WS-AUTH-001-07B"),
    "actor.profile.update_self": ("actor.profile.update_self", "WS-AUTH-001-07B"),
    "task.claim": ("task.claim", "task-project-grant-authorization"),
    "task.skip": ("task.claim", "task-project-grant-authorization"),
    "task.work_context.read": ("task.queue.read", "task-project-grant-authorization"),
    "task.guide.read": ("task.queue.read", "PILOT-13"),
    "task.read": ("task.queue.read", "WS-ARCH-001-03C5"),
    "task.submission_requirements.read": ("task.queue.read", "WS-ARCH-001-03C5"),
    "project.task.read": ("project.task.manage", "WS-ARCH-001-03C5"),
    "project.task.submission_requirements.read": ("project.task.manage", "WS-ARCH-001-03C5"),
    "project.task.locked_context.read": ("project.task.manage", "WS-ARCH-001-03C6"),
    "operations.task.locked_context.read": ("operations.status.read", "WS-ARCH-001-03C6"),
    "audit.task.locked_context.read": ("audit.read", "WS-ARCH-001-03C6"),
    "audit.task.evidence.read": ("audit.read", "WS-ARCH-001-03C7"),
    "task.queue.read": ("task.queue.read", "WS-ARCH-001-03C4"),
    "project.task.queue.read": ("project.task.manage", "WS-ARCH-001-03C4"),
    "operations.task.queue.read": ("operations.status.read", "WS-ARCH-001-03C4"),
    "project.task.edit_draft": ("project.task.manage", "WS-ARCH-001-03C3"),
    "project.task.create": ("project.task.manage", "WS-ARCH-001-03C3"),
    "project.task.import": ("project.task.manage", "PILOT-02B"),
    "project.task.import_batch.read": ("project.task.manage", "PILOT-02B"),
    "artifact.task_import_source.declare": ("project.task.manage", "PILOT-02A"),
    "artifact.task_import_source.upload": ("project.task.manage", "PILOT-02A"),
    "artifact.task_import_source.read": ("project.task.manage", "PILOT-02A"),
    "project.task.publish": ("project.task.manage", "WS-ARCH-001-03C3"),
    "project.task.revision.repair": ("project.task.manage", "PILOT-08"),
    "project.task.work_context.read": ("project.task.manage", "task-project-grant-authorization"),
    "operations.submission_gate.repair": (
        "operations.submission_gate.repair",
        "WS-AUTH-001-14",
    ),
    "operations.checker.retry": ("operations.checker.retry", "WS-AUTH-001-14"),
    "operations.checker_retry_source.list": (
        "operations.status.read",
        "WS-AUTH-001-14",
    ),
    "operations.post_submit_delivery.list": (
        "operations.status.read",
        "WS-AUTH-001-14",
    ),
    "operations.post_submit_delivery.reconcile": (
        "operations.reconcile.run",
        "WS-AUTH-001-14",
    ),
    "submission.create": ("submission.create", "WS-AUTH-001-14"),
    **{
        action: (permission, owner)
        for action, (permission, owner, _availability) in REV_CUSTODY_EXPECTATIONS.items()
    },
    **{
        action: (permission, owner)
        for action, (permission, owner, _availability) in ART_CUSTODY_EXPECTATIONS.items()
    },
    "authorization.permission_catalogue.read": ("admin_role.read", "WS-AUTH-001-08"),
    "authorization.admin_role_definitions.read": ("admin_role.read", "WS-AUTH-001-08"),
    "admin_role_grant.list": ("admin_role.read", "WS-AUTH-001-08"),
    "actor.admin_role_grant_history.read": ("admin_role.read", "WS-AUTH-001-08"),
    "admin_role_grant.issue": ("admin_role.grant", "WS-AUTH-001-08"),
    "admin_role_grant.revoke": ("admin_role.revoke", "WS-AUTH-001-08"),
    "admin_role_grant.bootstrap": ("admin_role.grant", "WS-AUTH-001-08"),
    "actor.profile.read": ("actor.profile.read_any", "WS-AUTH-001-09C"),
    "actor.profile.suspend": ("actor.profile.suspend", "WS-AUTH-001-09D-A"),
    "actor.profile.reactivate": ("actor.profile.reactivate", "WS-AUTH-001-09D-A"),
    "actor.profile.deactivate": ("actor.profile.deactivate", "WS-AUTH-001-09D-A"),
    "actor.identity_link.read": ("actor.identity_link.read", "WS-AUTH-001-09C"),
    "actor.identity_link.revoke": ("actor.identity_link.revoke", "WS-AUTH-001-09D-B"),
    "actor.identity_link.reactivate": (
        "actor.identity_link.reactivate",
        "WS-AUTH-001-09D-B",
    ),
    "actor.service.provision": ("actor.service.provision", "WS-AUTH-001-09B"),
    "project.contributor_candidate.list": (
        "project.role_grant.manage",
        "WS-AUTH-001-10B",
    ),
    "project_role_grant.list": ("project.role_grant.read", "WS-AUTH-001-10B"),
    "project_role_grant.read": ("project.role_grant.read", "WS-AUTH-001-10B"),
    "project_role_grant.issue": ("project.role_grant.manage", "WS-AUTH-001-10C"),
    "project_role_grant.revoke": ("project.role_grant.manage", "WS-AUTH-001-10C"),
    "project.read": ("project.read", "WS-AUTH-001-11B"),
    "actor.authorization_context.read": (
        "actor.profile.read_self",
        "WS-AUTH-001-11B",
    ),
    "project.setup_run.read": (
        "project.setup_diagnostic.read",
        "WS-AUTH-001-11C1",
    ),
    "project.guide_sufficiency_report.list": (
        "project.setup_diagnostic.read",
        "WS-AUTH-001-11C1",
    ),
    "project.guide_sufficiency_report.read": (
        "project.setup_diagnostic.read",
        "WS-AUTH-001-11C1",
    ),
    "project.submission_artifact_policy.list": (
        "project.effective_policy.read",
        "WS-AUTH-001-11C1",
    ),
    "project.submission_artifact_policy.read": (
        "project.effective_policy.read",
        "WS-AUTH-001-11C1",
    ),
    "project.effective_submission_artifact_policy.read": (
        "project.effective_policy.read",
        "WS-AUTH-001-11C2",
    ),
    "project.pre_submit_checker_policy.read": (
        "project.effective_policy.read",
        "WS-AUTH-001-11C2",
    ),
    "project.active_guide.read": ("project.read", "WS-AUTH-001-11C2"),
    "project.create": ("project.create", "WS-AUTH-001-12C"),
    "project.guide.create": ("project.guide.manage", "WS-AUTH-001-12D"),
    "project.guide.update": ("project.guide.manage", "WS-AUTH-001-12D"),
    "project.guide_source_snapshot.create": ("project.guide.manage", "WS-AUTH-001-12D"),
    "project.guide_compilation.request_automatic": (
        "project.guide_compilation.execute",
        "WS-AUTH-001-12I",
    ),
    "project.guide_compilation.request": ("project.guide_compilation.request", "WS-AUTH-001-12I"),
    "project.guide_compilation.review_package.read": ("project.guide.manage", "WS-AUTH-001-12F4"),
    "project.guide_compilation.correction.request": (
        "project.guide_compilation.request",
        "WS-AUTH-001-12F4",
    ),
    "project.guide_compilation.execute": ("project.guide_compilation.execute", "WS-AUTH-001-12I"),
    "project.review_policy.update": (
        "project.review_policy.manage",
        "WS-XINT-003-02B",
    ),
    "project.revision_policy.update": (
        "project.review_policy.manage",
        "WS-XINT-003-02B",
    ),
    "project.guide_sufficiency.run": (
        "project.guide.manage",
        "WS-AUTH-001-12E",
    ),
    "project.submission_artifact_policy.derive": (
        "project.effective_policy.manage",
        "WS-AUTH-001-12F3",
    ),
    "project.submission_artifact_policy.approve": (
        "project.effective_policy.manage",
        "WS-AUTH-001-12F4",
    ),
    "project.post_submit_checker_policy.approve": (
        "project.effective_policy.manage",
        "WS-AUTH-001-12G",
    ),
    "project.post_submit_checker_policy.correction.request": (
        "project.effective_policy.manage",
        "WS-AUTH-001-12G",
    ),
    "project.post_submit_checker_policy.derive": (
        "project.effective_policy.manage",
        "WS-AUTH-001-12G",
    ),
    "project.setup_run.update": ("project.guide.manage", "WS-AUTH-001-12B2"),
    "project.guide.activate": ("project.guide.manage", "WS-AUTH-001-12H"),  # noqa: E501
    **dict.fromkeys(
        (f"compensation.adapter_binding.{op}" for op in ("read", "create", "suspend", "resume")),
        ("compensation.adapter_binding.manage", "WS-ARCH-001-CP01A"),
    ),  # noqa: E501
    **dict.fromkeys(
        (
            f"contribution.policy.{op}"
            for op in ("read", "create_draft", "update_draft", "publish", "retire")
        ),
        ("compensation.policy.manage", "WS-ARCH-001-CP01B"),
    ),  # noqa: E501
    "contribution.compensation_unit.create": (
        "compensation.policy.manage",
        "project-points-unit-creation",
    ),
}


AUDIT_ALLOWED_ACTION_VALUES = {
    "compensation.fulfillment.report",
    "compensation.fulfillment.exception.report",
    "compensation.fulfillment.source.read",
    "submission.intake.reserve", "submission.upload_authorize", "task.submission_operation.read",
    "project.task.submission_operation.read",
    "project.catalogue.list",
    "checker.model_call.prepare",
    "checker.model_call.dispatch",
    "checker.model_call.recover",
    "checker.model_call.observe",
    "checker.model_call.complete",
    "checker.model_call.grant",
    "project.guide_compilation.model.prepare",
    "project.guide_compilation.model.dispatch",
    "project.guide_compilation.model.observe",
    "project.guide_compilation.model.complete",
    "project.model_profile.provision",
    "project.model_budget.configure",
    "project.model_usage.read",
    "project.model_call.recovery_child.authorize",
    "artifact.checker_output.write",
    "artifact.checker_output.binding.create",

    "task.revision.expire",
    "task.revision.recover",
    "checker.pre_submit.execute",
    "checker.pre_submit.finalize",
    "operations.checker.retry",
    "operations.submission_gate.repair",
    "operations.checker_retry_source.list",
    "operations.artifact_storage_admission.read",
    "operations.post_submit_delivery.list",
    "operations.post_submit_delivery.reconcile",
    "contribution.read_self",
    "contribution.read_project",
    "actor.project.list",
    "actor.assignment.list",
    "task.assignment.read",
    "project.contributor_guide.read",
    "actor.submission.list",
    "actor.work_summary.read",
    "project.guide.list",
    "project.guide.read",
    "project.guide.activation_readiness.read",
    "project.guide.document.read",
    "project.submission.list",
    "project.assignment.list",
    "project.summary.read",
    "project.task.import_batch.list",
    "contribution.policy.list",
    "task.post_submit.route",
    "checker.registry.register",
    "checker.registry.read",
    "review.lifecycle.activation.manage",
    "checker.post_submit.execute",
    "checker.post_submit.finalize",
    "artifact.post_submit.checker_input.materialize",
    "task.submission.list",
    "submission.read",
    "submission.checker_run.list",
    "checker_run.read",
    "project.task.submission.list",
    "project.submission.read",
    "project.submission.checker_run.list",
    "project.checker_run.read",
    "task.assignment.authority_reconcile",
    "outbox.dispatch",
    "project.guide.activate",
    "project.post_submit_checker_policy.derive",
    "project.post_submit_checker_policy.approve",
    "project.post_submit_checker_policy.correction.request",
    "project.guide_compilation.review_package.read",
    "project.guide_compilation.correction.request",
    "project.submission_artifact_policy.approve",
    "task.claim",
    "task.skip",
    "task.work_context.read",
    "task.guide.read",
    "task.read",
    "task.submission_requirements.read",
    "project.task.read",
    "project.task.submission_requirements.read",
    "project.task.locked_context.read",
    "operations.task.locked_context.read",
    "audit.task.locked_context.read",
    "audit.task.evidence.read",
    "task.queue.read",
    "project.task.queue.read",
    "operations.task.queue.read",
    "project.task.create",
    "project.task.edit_draft",
    "project.task.import",
    "project.task.import_batch.read",
    "artifact.task_import_source.declare",
    "artifact.task_import_source.upload",
    "artifact.task_import_source.read",
    "project.task.publish",
    "project.task.revision.repair",
    "project.task.work_context.read",
    "actor.admin_role_grant_history.read",
    "actor.authorization_context.read",
    "actor.identity_link.reactivate",
    "actor.identity_link.read",
    "actor.identity_link.revoke",
    "actor.profile.deactivate",
    "actor.profile.reactivate",
    "actor.profile.read",
    "actor.profile.read_self",
    "actor.profile.suspend",
    "actor.profile.update_self",
    "actor.service.provision",
    "admin_role_grant.bootstrap",
    "admin_role_grant.issue",
    "admin_role_grant.list",
    "admin_role_grant.revoke",
    "artifact.audit.read",
    "artifact.binding.read",
    "artifact.guide_source.ingest",
    "artifact.guide_source.read",
    "artifact.pending_work.scan",
    "artifact.pre_submit.checker_input.materialize",
    "artifact.put_attempt.resolve",
    "artifact.receipt.read",
    "artifact.recovery_attempt.read",
    "artifact.replica.read",
    "artifact.submission.binding.create",
    "artifact.submission.finalize",
    "artifact.submission_source.cleanup",
    "artifact.submission_bundle.prepare",
    "artifact.verification.execute",
    "artifact.verification_job.read",
    "artifact.verification_job.retry",
    "authorization.admin_role_definitions.read",
    "authorization.permission_catalogue.read",
    "compensation.adapter_binding.create",
    "compensation.adapter_binding.read",
    "compensation.adapter_binding.resume",
    "compensation.adapter_binding.suspend",
    "contribution.policy.create_draft",
    "contribution.policy.publish",
    "contribution.policy.read",
    "contribution.policy.retire",
    "contribution.policy.update_draft",
    "contribution.compensation_unit.create",
    "project.active_guide.read",
    "project.contributor_candidate.list",
    "project.create",
    "project.effective_submission_artifact_policy.read",
    "project.guide.create",
    "project.guide.update",
    "project.guide_compilation.execute",
    "project.guide_compilation.request",
    "project.guide_source_snapshot.create",
    "project.guide_sufficiency.run",
    "project.guide_sufficiency_report.list",
    "project.guide_sufficiency_report.read",
    "project.pre_submit_checker_policy.read",
    "project.read",
    "project.review_policy.update",
    "project.revision_policy.update",
    "project.setup_run.read",
    "project.setup_run.update",
    "project.submission_artifact_policy.derive",
    "project.submission_artifact_policy.list",
    "project.submission_artifact_policy.read",
    "project_role_grant.issue",
    "project_role_grant.list",
    "project_role_grant.read",
    "project_role_grant.revoke",
    "submission.create",
}


ADMIN_ROLE_PERMISSION_EXPECTATIONS = {
    AdminRole.ACCESS_ADMINISTRATOR: """actor.profile.read_any actor.profile.suspend
        actor.profile.reactivate actor.profile.deactivate actor.identity_link.read
        actor.identity_link.revoke actor.identity_link.reactivate actor.service.provision
        admin_role.read admin_role.grant admin_role.revoke audit.read audit.export""".split(),
    AdminRole.OPERATOR: """project.read project.setup_diagnostic.read
        project.effective_policy.read review.queue.inspect review.lease.force_release
        contribution.read_project operations.status.read operations.timer.run operations.reconcile.run operations.outbox.retry
        operations.projection.rebuild
        operations.submission_gate.repair operations.checker.retry
        project.model_profile.manage project.model_budget.manage
        project.model_call.recovery_child.authorize artifact.binding.read
        artifact.replica.read artifact.receipt.read artifact.verification_job.read
        artifact.verification_job.retry artifact.recovery_attempt.read artifact.audit.read
        compensation.fulfillment.reconcile audit.read""".split(),
    AdminRole.PROJECT_MANAGER: """project.create project.read project.setup_diagnostic.read
        project.effective_policy.read project.update project.archive project.guide.manage
        project.guide_compilation.request project.effective_policy.manage project.task.manage
        project.review_policy.manage project.role_grant.read project.role_grant.manage
        artifact.guide_source.ingest
        review.queue.inspect contribution.read_project compensation.award.read
        compensation.policy.manage compensation.fulfillment.read audit.read""".split(),
    AdminRole.FINANCE_AUTHORITY: """project.read contribution.read_project
        compensation.policy.manage compensation.adapter_binding.manage
        compensation.award.read compensation.delivery.reconcile
        compensation.fulfillment.read compensation.fulfillment.reconcile
        finance.source.read finance.source.configure finance.binding.manage
        finance.payee.manage finance.destination.manage finance.rule.manage
        finance.arrangement.manage finance.obligation.read finance.obligation.plan
        finance.fulfillment.authorize finance.transfer.otp.submit finance.reconciliation.request
        audit.read""".split(),
    AdminRole.AUDIT_AUTHORITY: """actor.profile.read_any actor.identity_link.read
        admin_role.read project.read project.setup_diagnostic.read
        project.effective_policy.read project.role_grant.read review.queue.inspect
        review.chain.read contribution.read_project compensation.award.read audit.read
        audit.export""".split(),
}


ADMIN_ROLE_SCOPE_EXPECTATIONS = {
    AdminRole.ACCESS_ADMINISTRATOR: [AdminScope.SYSTEM],
    AdminRole.OPERATOR: [AdminScope.SYSTEM],
    AdminRole.PROJECT_MANAGER: [AdminScope.SYSTEM, AdminScope.PROJECT],
    AdminRole.FINANCE_AUTHORITY: [AdminScope.SYSTEM, AdminScope.PROJECT],
    AdminRole.AUDIT_AUTHORITY: [AdminScope.SYSTEM, AdminScope.PROJECT],
}
