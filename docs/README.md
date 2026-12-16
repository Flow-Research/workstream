# Workstream Documentation

This index lists the main Workstream documents. Start with the
[README](../README.md) if you are new to Workstream.

## Start Here

- [README](../README.md)
- [Self-Service Demo & Evaluation Guide](engineering/demo-and-evaluation.md)
- [v0.1 Roadmap And Capability Status](roadmap_status.md)
- [Protocol And Implementation](protocol-and-implementation.md)
- [Workstream Technical Reference](workstream_reference.md)
- [Developer Setup](engineering/developer-setup.md)
- [Contribution Guide](../CONTRIBUTING.md)
- [Glossary](glossary.md)

## Product

- [Product Principles](product_principles.md)
- [Product Brief](product_brief.md)
- [First User Flows](product_first_user_flows.md)
- [Process Pattern Baseline](process_pattern_baseline.md)
- [Risk Register](risk_register.md)

## Architecture & Specifications

- [Architecture Lockdown](architecture_lockdown.md)
- [System Architecture](architecture_system_architecture.md)
- [Architecture Diagrams](diagrams/README.md)
- [Data Model](architecture_data_model.md)
- [Lifecycle State Machine](architecture_lifecycle_state_machine.md)
- [Checker Framework](architecture_checker_framework.md)
- [Project Guides And Policy Approval](spec_project_guides.md)
- [Tasks And Assignments](spec_task_assignment.md)
- [Single-Request Submission Execution](spec_submission_execution.md)
- [MCP Submission Upload Authorization](spec_mcp_submission_upload.md)
- [Review And Revision Lifecycle](spec_review_lifecycle.md)
- [Authorization Service](spec_authorization_service.md)
- [Immutable Artifact Storage](spec_artifact_storage_service.md)
- [Contribution And Compensation](spec_contribution_compensation.md)
- [Finance Fulfillment Specification](spec_finance_fulfillment.md)

## Operations & Runbooks

- [Project Operating Manual](operations_project_operating_manual.md)
- [Checker Setup Guide](operations_checker_setup_guide.md)
- [Checker Model Operations](operations_checker_models.md)
- [Operator Workflow](operations_operator_workflow.md)
- [Reviewer Workflow](operations_reviewer_workflow.md)
- [Revision Replay](operations_revision_replay.md)
- [Queue Policy](operations_queue_policy.md)
- [Workspace And Packet Convention](operations_workspace_packet_convention.md)
- [Roles And Permissions](operations_roles_permissions.md)
- [Authorization Operations](operations_authorization_service.md)
- [Compensation And Reputation](operations_payment_reputation.md)
- [Artifact Storage Operations](operations_artifact_storage.md)
- [AWS S3 Credentials](operations_aws_s3_credentials.md)
- [Backend Testing Operations](operations_backend_testing.md)

## CLI, MCP & Deployment

- [CLI Command Reference](cli_command_reference.md) (`164` commands)
- [CLI Guide](../cli/README.md) and [CLI Terminal Experience Design](design/cli-terminal-experience.md)
- [MCP Server Guide](../mcp_server/README.md) (`164` flattened tools)
- [External Checkers & Smol Runner](../external_checkers/README.md)
- [Hosted Deployment Runbook](../deploy/hosted/README.md)
- [Hosted Operations Runbook](../deploy/hosted/OPERATIONS_RUNBOOK.md)
- [Hosted Public Access Guide](../deploy/hosted/PUBLIC_ACCESS.md)
- [Flow Identity Accounts, API Login & OAuth (external repo)](https://github.com/Flow-Research/flow-identity/blob/main/keycloak/README.md)

## Engineering

- [Architecture Boundary Enforcement](engineering/repository_architecture_boundaries.md)
- [Authorization Activation Custody](engineering/authorization_activation_custody.md)
- [Review Authorization Action Custody](engineering/review_authorization_action_custody.md)
- [Guide Checker Specifications](engineering/guide-checker-specification.md)
- [Checker Image Development](engineering/checker-images.md)
- [Observability](engineering/observability.md)
- [External API Qualification](engineering/external-api-drill.md) and [Findings](engineering/external-api-drill-findings.md)
- [CLI Release Qualification](engineering/cli-release.md)
- [Local Environment](engineering/local-pilot.md) and [Local Agent Loop](engineering/local-agent-loop.md)
- [Engineering Records (Commitrail)](engineering/commitrail.md)
- [Reviewer Selection Matrix](../.ci/reviewer-evidence/REVIEWER_MATRIX.md)

## Templates

- [Project Guide Template](template_project_guide.md)
- [Submission Artifact Policy Template](template_submission_artifact_policy.md)
- [Checker Policy Template](template_checker_policy.md)
- [Task Template](template_task.md)
- [Review Readiness Evidence Template](template_preflight_evidence.md)
- [Submission Packet Template](template_submission_packet.md)
- [Review Packet Template](template_review_packet.md)
- [Revision Replay Template](template_revision_replay.md)
- [Task Status Template](template_task_status.md)
- [Prior Feedback Checklist Template](template_prior_feedback_checklist.md)

## Decisions

- [ADR 0001: Core Scope](decision_0001_core_scope.md)
- [ADR 0002: Database Ledger Before Blockchain Settlement](decision_0002_db_first_not_blockchain_first.md)
- [ADR 0003: Project Guides Are First-Class](decision_0003_project_guides_are_first_class.md)
- [ADR 0004: v0.1 Implementation Stack Is Locked](decision_0004_v0_1_stack_is_locked.md)
- [ADR 0005: Postgres Is The Record Database](decision_0005_postgres_is_the_record_database.md)
- [ADR 0006: Workstream Verifies External Flow Auth](decision_0006_external_flow_auth_boundary.md)
- [ADR 0007: Execution Is Async-First](decision_0007_async_first_execution.md)
- [ADR 0008: Files Use An Object-Storage Abstraction](decision_0008_object_storage_abstraction.md)
- [ADR 0009: Review Decisions Are Canonical](decision_0009_review_decisions_are_canonical.md)
- [ADR 0010: Revision Rebase Uses The Complete Active Project Context](decision_0010_revision_context_rebase.md)
- [ADR 0011: Submission Artifact Policy Drives Pre-Submit Intake](decision_0011_submission_artifact_policy_drives_pre_submit.md)
- [ADR 0012: Workstream Owns Product Authorization](decision_0012_workstream_authorization_service.md)
- [ADR 0013: Immutable Artifact Storage Boundary](decision_0013_immutable_artifact_storage_boundary.md)
- [ADR 0014: External Services Use One Adapter Convention](decision_0014_external_service_adapter_convention.md)
- [ADR 0015: Project Contributor Roles Are Independent](decision_0015_project_contributor_roles_are_independent.md)
- [ADR 0016: Contribution Recognition Precedes External Fulfillment](decision_0016_contribution_compensation_boundary.md)

## Historical Sources

Superseded implementation plans and drill reports are available through
[Git history](historical_planning.md), not maintained as parallel specifications.
Imported source specifications remain under `reference_specs/` because preserved
Commitrail records bind those exact inputs; they do not override current contracts.
