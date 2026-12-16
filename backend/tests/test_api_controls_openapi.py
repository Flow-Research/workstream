from __future__ import annotations

from hashlib import sha256
from fastapi.routing import APIRoute, iter_route_contexts

from app.api.deps.rate_controls import get_rate_control_service
from app.main import create_app


def _check_openapi_errors_and_setup(ns: dict) -> None:
    app, schema = ns['app'], ns['schema']
    def uses_limiter(dependency):
        return dependency.call is get_rate_control_service or any(uses_limiter(child) for child in dependency.dependencies)

    for route in iter_route_contexts(app.routes):
        if isinstance(route.original_route, APIRoute) and route.include_in_schema:
            for method in route.methods:
                operation = schema["paths"][route.path_format][method.lower()]
                assert operation.get("description"), (method, route.path_format)
                responses = operation["responses"]
                assert ("429" in responses) == uses_limiter(route.dependant)
                if "429" in responses:
                    assert responses["429"]["headers"]["Retry-After"]["schema"]["minimum"] == 1
    for path in ("/api/v1/actors/me/contributions", "/api/v1/projects/{project_id}/contributions/export"):
        cursor = next(p for p in schema["paths"][path]["get"]["parameters"] if p["name"] == "cursor")
        assert cursor["required"] is False and cursor["schema"]["minLength"] == 1 and cursor["schema"]["maxLength"] == 512
    error_schema = schema["components"]["schemas"]["ApiError"]
    assert "HTTPValidationError" not in schema["components"]["schemas"] and "ValidationError" not in schema["components"]["schemas"]
    assert set(error_schema["required"]) == {"code", "message", "details", "correlation_id", "retryable", "violations", "violations_truncated"}
    response_schema = schema["components"]["schemas"]["ApiErrorResponse"]
    assert response_schema["required"] == ["error"] and set(response_schema["properties"]) == {"error"} and response_schema["additionalProperties"] is False
    methods = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
    route_inventory = sorted(
        f"{method.upper()} {path}"
        for path, path_item in schema["paths"].items()
        for method in path_item
        if method in methods
    )
    protected_inventory = sorted(
        f"{method.upper()} {path}"
        for path, path_item in schema["paths"].items()
        for method, operation in path_item.items()
        if method in methods and operation.get("security")
    )
    proposal_prefix = (
        "/api/v1/projects/{project_id}/guides/{guide_id}/compilations/{compilation_id}"
    )
    proposal_routes = {
        f"GET {proposal_prefix}/proposal",
        f"POST {proposal_prefix}/pre-submission-approval",
        f"POST {proposal_prefix}/corrections",
        f"POST {proposal_prefix}/corrections/{{correction_operation_id}}/dispatch",
    }
    assert proposal_routes <= set(protected_inventory)
    initial_route = "POST /api/v1/projects/{project_id}/guides/{guide_id}/setup"
    assert initial_route in set(protected_inventory)
    assert "POST /api/v1/projects/{project_id}/guides/{guide_id}/requirements/compile" not in set(protected_inventory)
    setup_operation = schema["paths"]["/api/v1/projects/{project_id}/guides/{guide_id}/setup"]["post"]
    assert setup_operation["x-workstream-action-id"] == "project.guide_compilation.request"
    assert "requestBody" in setup_operation
    assert setup_operation["responses"]["202"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/GuideCompilationDispatchResponse"
    }
    assert [item for item in setup_operation["parameters"] if item["name"] == "Idempotency-Key"] == [
        {
            "name": "Idempotency-Key",
            "in": "header",
            "required": True,
            "schema": {"type": "string", "format": "uuid"},
        }
    ]
    post_policy_prefix = f"{proposal_prefix}/post-submission-policies/{{policy_id}}"
    post_policy_routes = {
        f"GET {post_policy_prefix}",
        f"POST {post_policy_prefix}/approval",
        f"POST {post_policy_prefix}/corrections",
    }
    assert post_policy_routes <= set(protected_inventory)
    queue_routes = {
        "GET /api/v1/projects/{project_id}/tasks",
        "GET /api/v1/projects/{project_id}/tasks/ready",
        "GET /api/v1/operations/projects/{project_id}/tasks",
    }
    assert queue_routes <= set(protected_inventory)
    task_read_routes = {
        "GET /api/v1/tasks/{task_id}",
        "GET /api/v1/tasks/{task_id}/submission-requirements",
        "GET /api/v1/projects/{project_id}/tasks/{task_id}",
        "GET /api/v1/projects/{project_id}/tasks/{task_id}/submission-requirements",
    }
    assert task_read_routes <= set(protected_inventory)
    ns['methods'] = methods
    ns['route_inventory'] = route_inventory
    ns['protected_inventory'] = protected_inventory
    ns['proposal_prefix'] = proposal_prefix
    ns['post_policy_prefix'] = post_policy_prefix
    ns['proposal_routes'] = proposal_routes
    ns['post_policy_routes'] = post_policy_routes
    ns['queue_routes'] = queue_routes
    ns['task_read_routes'] = task_read_routes
    ns['initial_route'] = initial_route


def _check_openapi_locked_and_reads(ns: dict) -> None:
    schema, protected_inventory, task_read_routes, initial_route = ns['schema'], ns['protected_inventory'], ns['task_read_routes'], ns['initial_route']
    locked_context_routes = {
        "GET /api/v1/projects/{project_id}/tasks/{task_id}/locked-context",
        "GET /api/v1/operations/projects/{project_id}/tasks/{task_id}/locked-context",
        "GET /api/v1/audit/projects/{project_id}/tasks/{task_id}/locked-context",
    }
    assert locked_context_routes <= set(protected_inventory)
    evidence_route = "GET /api/v1/audit/projects/{project_id}/tasks/{task_id}/evidence"
    assert evidence_route in protected_inventory
    assert "/api/v1/tasks/{task_id}/audit-events" not in schema["paths"]
    assert "/api/v1/tasks/{task_id}/locked-context" not in schema["paths"]
    new_manager_reads = (
        {route for route in task_read_routes if "/projects/" in route}
        | locked_context_routes
        | {evidence_route}
    )
    policy_prefix = "/api/v1/projects/{project_id}/contribution-policies"
    policy_actions = {
        f"GET {policy_prefix}/current": "contribution.policy.read",
        f"GET {policy_prefix}/{{policy_id}}": "contribution.policy.read",
        f"POST {policy_prefix}/drafts": "contribution.policy.create_draft",
        f"PUT {policy_prefix}/{{policy_id}}/versions/{{version_id}}": "contribution.policy.update_draft",
        f"POST {policy_prefix}/{{policy_id}}/versions/{{version_id}}/publication": "contribution.policy.publish",
        f"POST {policy_prefix}/{{policy_id}}/versions/{{version_id}}/retirement": "contribution.policy.retire",
    }
    new_manager_reads |= {initial_route}
    assert policy_actions.keys() <= set(protected_inventory)
    new_manager_reads |= policy_actions.keys()
    activation_path = "/api/v1/projects/{project_id}/guides/{guide_id}/activate"
    activation_route = f"POST {activation_path}"
    assert activation_route in protected_inventory
    new_manager_reads.add(activation_route)
    guide_read = {"GET /api/v1/tasks/{task_id}/guide/documents/{document_id}/content"}
    assert guide_read <= set(protected_inventory)
    contribution_reads = {
        "GET /api/v1/actors/me/contributions": "contribution.read_self",
        "GET /api/v1/projects/{project_id}/contributions/export": "contribution.read_project",
    }
    for route, action in contribution_reads.items():
        assert route in protected_inventory
        method, path = route.split(" ", 1)
        assert schema["paths"][path][method.lower()]["x-workstream-action-id"] == action
    contributor_reads = {
        "GET /api/v1/actors/me/projects": "actor.project.list",
        "GET /api/v1/actors/me/assignments": "actor.assignment.list",
        "GET /api/v1/actors/me/assignments/{assignment_id}": "task.assignment.read",
        "GET /api/v1/projects/{project_id}/contributor-guide": "project.contributor_guide.read",
        "GET /api/v1/projects/{project_id}/contributor-guide/{guide_id}/documents/{document_id}/content": "project.contributor_guide.read",
        "GET /api/v1/actors/me/submissions": "actor.submission.list",
        "GET /api/v1/actors/me/summary": "actor.work_summary.read",
    }
    for route, action in contributor_reads.items():
        assert route in protected_inventory
        method, path = route.split(" ", 1)
        operation = schema["paths"][path][method.lower()]
        assert operation["x-workstream-action-id"] == action
        assert operation["security"]
    new_manager_reads |= contributor_reads.keys()
    project = "/api/v1/projects/{project_id}"
    project_reads = {
        "GET /api/v1/projects": "project.catalogue.list",
        f"GET {project}/guides": "project.guide.list",
        f"GET {project}/guides/{{guide_id}}": "project.guide.read",
        f"GET {project}/guides/{{guide_id}}/activation-readiness": "project.guide.activation_readiness.read",
        f"GET {project}/guides/{{guide_id}}/documents/{{document_id}}/content": "project.guide.document.read",
        f"GET {project}/submissions": "project.submission.list",
        f"GET {project}/assignments": "project.assignment.list",
        f"GET {project}/summary": "project.summary.read",
        f"GET {project}/task-import-batches": "project.task.import_batch.list",
        f"GET {project}/contribution-policies": "contribution.policy.list",
    }
    for route, action in project_reads.items():
        assert route in protected_inventory
        method, path = route.split(" ", 1)
        operation = schema["paths"][path][method.lower()]
        assert operation["x-workstream-action-id"] == action
        assert operation["security"]
    new_manager_reads |= project_reads.keys()
    ns['new_manager_reads'] = new_manager_reads
    ns['locked_context_routes'] = locked_context_routes
    ns['evidence_route'] = evidence_route
    ns['contributor_reads'] = contributor_reads
    ns['policy_actions'] = policy_actions
    ns['contribution_reads'] = contribution_reads
    ns['project_reads'] = project_reads
    ns['activation_route'] = activation_route
    ns['activation_path'] = activation_path
    ns['guide_read'] = guide_read


def _check_openapi_sources_and_ops(ns: dict) -> None:
    schema, route_inventory, protected_inventory, new_manager_reads = ns['schema'], ns['route_inventory'], ns['protected_inventory'], ns['new_manager_reads']
    source_prefix = "/api/v1/projects/{project_id}/task-import-sources"
    source_actions = {
        f"GET {source_prefix}/{{source_id}}": "artifact.task_import_source.read",
        f"GET {source_prefix}/{{source_id}}/content": "artifact.task_import_source.read",
    }
    assert f"POST {source_prefix}" not in route_inventory
    assert f"PUT {source_prefix}/{{source_id}}/content" not in route_inventory
    assert source_actions.keys() <= set(protected_inventory)
    for route, action in source_actions.items():
        method, path = route.split(" ", 1)
        assert schema["paths"][path][method.lower()]["x-workstream-action-id"] == action
    new_manager_reads |= source_actions.keys()
    registry_actions = {
        "POST /api/v1/operations/external-checker-registry": "checker.registry.register",
        "GET /api/v1/operations/external-checker-registry/runner-images": (
            "checker.registry.read"
        ),
        "GET /api/v1/operations/external-checker-registry/{registry_entry_id}": (
            "checker.registry.read"
        ),
    }
    assert registry_actions.keys() <= set(protected_inventory)
    for route, action in registry_actions.items():
        method, path = route.split(" ", 1)
        operation = schema["paths"][path][method.lower()]
        assert operation["x-workstream-action-id"] == action
        assert operation["security"]
    recovery_actions = {
        "GET /api/v1/operations/projects/{project_id}/checker-retry-sources": (
            "operations.checker_retry_source.list"
        ),
        "POST /api/v1/operations/projects/{project_id}/checker-runs/"
        "{source_run_id}/retry": "operations.checker.retry",
        "GET /api/v1/operations/projects/{project_id}/post-submit-deliveries": (
            "operations.post_submit_delivery.list"
        ),
        "POST /api/v1/operations/projects/{project_id}/post-submit-deliveries/"
        "{event_id}/reconcile": "operations.post_submit_delivery.reconcile",
    }
    assert recovery_actions.keys() <= set(protected_inventory)
    for route, action in recovery_actions.items():
        method, path = route.split(" ", 1)
        operation = schema["paths"][path][method.lower()]
        assert operation["x-workstream-action-id"] == action
        assert operation["security"]
    retry_operation = schema["paths"][
        "/api/v1/operations/projects/{project_id}/checker-runs/{source_run_id}/retry"
    ]["post"]
    assert retry_operation["responses"]["201"]["content"]["application/json"]["schema"][
        "$ref"
    ].endswith("/CheckerRetryPublicResult")
    retry_source = schema["components"]["schemas"]["CheckerRetryDiscoverySource"]
    assert "assignment_id" not in retry_source["properties"]
    delivery_path = "/api/v1/operations/projects/{project_id}/post-submit-deliveries"
    for path, method, response_code, response_name in (
        (delivery_path, "get", "200", "PostSubmitDeliveryPage"),
        (f"{delivery_path}/{{event_id}}/reconcile", "post", "201", "PostSubmitDeliveryResult"),
    ):
        operation = schema["paths"][path][method]
        assert operation["responses"][response_code]["content"]["application/json"]["schema"] == {
            "$ref": f"#/components/schemas/{response_name}"
        }
        assert schema["components"]["schemas"][response_name]["additionalProperties"] is False
    reconcile_operation = schema["paths"][f"{delivery_path}/{{event_id}}/reconcile"]["post"]
    assert [
        parameter
        for parameter in reconcile_operation["parameters"]
        if parameter["in"] == "header" and parameter["name"].lower() == "idempotency-key"
    ] == [
        {
            "name": "Idempotency-Key",
            "in": "header",
            "required": True,
            "schema": {"type": "string", "format": "uuid"},
        }
    ]
    public_entry_actions = {
        "GET /api/v1/tasks/{task_id}/submission-operations": "task.submission_operation.read",
        "POST /api/v1/tasks/{task_id}/submissions": "submission.create",
    }
    assert public_entry_actions.keys() <= set(protected_inventory)
    for route, action in public_entry_actions.items():
        method, path = route.split(" ", 1)
        operation = schema["paths"][path][method.lower()]
        assert operation["x-workstream-action-id"] == action
        assert operation["security"]
    ns['source_actions'] = source_actions
    ns['registry_actions'] = registry_actions
    ns['recovery_actions'] = recovery_actions
    ns['new_manager_reads'] = new_manager_reads
    ns['public_entry_actions'] = public_entry_actions


def _check_openapi_batches_and_models(ns: dict) -> None:
    schema, route_inventory, protected_inventory, proposal_routes, post_policy_routes, queue_routes, new_manager_reads, guide_read, contribution_reads, public_entry_actions, registry_actions, recovery_actions = ns['schema'], ns['route_inventory'], ns['protected_inventory'], ns['proposal_routes'], ns['post_policy_routes'], ns['queue_routes'], ns['new_manager_reads'], ns['guide_read'], ns['contribution_reads'], ns['public_entry_actions'], ns['registry_actions'], ns['recovery_actions']
    batch_prefix = "/api/v1/projects/{project_id}/task-import-batches"
    batch_actions = {
        f"POST {batch_prefix}": "project.task.import",
        f"GET {batch_prefix}/{{batch_id}}": "project.task.import_batch.read",
        f"POST {batch_prefix}/{{batch_id}}/publish": "project.task.publish",
    }
    for route, action in batch_actions.items():
        assert route in protected_inventory
        method, path = route.split(" ", 1)
        assert schema["paths"][path][method.lower()]["x-workstream-action-id"] == action
    upload = schema["paths"][batch_prefix]["post"]
    assert {"413", "415"} <= upload["responses"].keys()
    example = upload["requestBody"]["content"]["application/json"]["schema"]["example"]
    from app.modules.tasks.api.task_import import TaskImportDocument

    TaskImportDocument.model_validate(example)
    grant_body = schema["paths"]["/api/v1/admin-role-grants"]["post"]["requestBody"]
    grant_ref = grant_body["content"]["application/json"]["schema"]["$ref"]
    grant_schema = schema["components"]["schemas"][grant_ref.rsplit("/", 1)[1]]
    assert grant_schema["additionalProperties"] is False
    assert set(grant_schema["required"]) == {"role", "scope_type", "reason"}
    assert {"target_actor_profile_id", "target_actor_email"} <= set(grant_schema["properties"])
    from app.modules.authorization.admin_schemas import AdminRoleGrantIssueBody
    from app.modules.authorization.router import _issue_request

    grant = _issue_request(AdminRoleGrantIssueBody.model_validate(grant_schema["examples"][0]))
    assert grant.role.value == "project_manager" and grant.scope_project_id is not None
    manager_task = schema["paths"]["/api/v1/projects/{project_id}/tasks/{task_id}"]
    for method in ("get", "patch"):
        assert manager_task[method]["responses"]["200"]["headers"]["ETag"]["schema"]["type"] == "string"
    assert manager_task["patch"]["responses"]["412"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ApiErrorResponse",
    }
    assert any(p["name"] == "If-Match" and p["in"] == "header" and p["required"]
               for p in manager_task["patch"]["parameters"])
    new_manager_reads |= batch_actions.keys()
    revision_repair = "POST /api/v1/projects/{project_id}/tasks/{task_id}/revision-context/repair"
    assert revision_repair in protected_inventory
    repair_operation = schema["paths"][revision_repair.split(" ", 1)[1]]["post"]
    assert repair_operation["x-workstream-action-id"] == "project.task.revision.repair"
    assert repair_operation["security"]
    new_manager_reads.add(revision_repair)
    model_actions = {
        "POST /api/v1/operations/projects/{project_id}/model-profiles": "project.model_profile.provision",
        "POST /api/v1/operations/projects/{project_id}/model-budget-configurations": "project.model_budget.configure",
        "GET /api/v1/operations/projects/{project_id}/model-usage/effects/{effect_id}": "project.model_usage.read",
        "POST /api/v1/operations/projects/{project_id}/model-call-attempts/{parent_attempt_id}/recovery-children": "project.model_call.recovery_child.authorize",
    }
    for route, action in model_actions.items():
        assert route in protected_inventory
        method, path = route.split(" ", 1)
        operation = schema["paths"][path][method.lower()]
        assert operation["x-workstream-action-id"] == action
        assert operation["security"]
    review_lifecycle_routes = {
        "GET /api/v1/operations/review-lifecycle",
        "POST /api/v1/operations/review-lifecycle/transition",
    }
    for route in review_lifecycle_routes:
        assert route in protected_inventory
        method, path = route.split(" ", 1)
        operation = schema["paths"][path][method.lower()]
        assert operation["x-workstream-action-id"] == "review.lifecycle.activation.manage"
        assert operation["security"]
    assert len(route_inventory) == 181
    contributor_journey_routes = {
        "GET /api/v1/actors/me/assignments/{assignment_id}",
        "GET /api/v1/projects/{project_id}/contributor-guide",
        "GET /api/v1/projects/{project_id}/contributor-guide/{guide_id}/documents/{document_id}/content",
        "POST /api/v1/tasks/{task_id}/skip",
        "POST /api/v1/tasks/{task_id}/submission-upload-authorizations",
        "POST /api/v1/projects/{project_id}/guides/{guide_id}/documents/{document_id}/upload-authorizations",
    }
    skip_op = schema["paths"]["/api/v1/tasks/{task_id}/skip"]["post"]
    assert skip_op["x-workstream-action-id"] == "task.skip"
    assert skip_op["security"]
    upload_auth_op = schema["paths"]["/api/v1/tasks/{task_id}/submission-upload-authorizations"]["post"]
    assert upload_auth_op["x-workstream-action-id"] == "submission.upload_authorize"
    assert upload_auth_op["security"]
    guide_upload_auth_op = schema["paths"][
        "/api/v1/projects/{project_id}/guides/{guide_id}/documents/{document_id}/upload-authorizations"
    ]["post"]
    assert guide_upload_auth_op["x-workstream-action-id"] == "artifact.guide_source.ingest"
    assert guide_upload_auth_op["security"]
    excluded = (
        proposal_routes | post_policy_routes | queue_routes | new_manager_reads | guide_read
        | set(contribution_reads) | set(public_entry_actions) | set(registry_actions)
        | set(recovery_actions) | set(model_actions) | review_lifecycle_routes
        | contributor_journey_routes
    )
    retained_routes = sorted(set(route_inventory) - excluded)
    retained_protected = sorted(set(protected_inventory) - excluded)
    assert sha256("\n".join(retained_routes).encode()).hexdigest() == (
        "accb5b5b91805552861c5316ab9be81515cef8c892a9e8a5a49d5f223bd69b6a"
    )
    assert len(protected_inventory) == 178
    ns.update(batch_actions=batch_actions, model_actions=model_actions, revision_repair=revision_repair, retained_protected=retained_protected)


def _check_openapi_hardening(ns: dict) -> None:
    schema, protected_inventory, public_entry_actions, retained_protected = ns['schema'], ns['protected_inventory'], ns['public_entry_actions'], ns['retained_protected']
    # API contract hardening regressions:
    project_create_params = schema["paths"]["/api/v1/projects"]["post"]["parameters"]
    assert any(p["name"] == "Idempotency-Key" and p["in"] == "header" and p["required"] for p in project_create_params)
    task_create_params = schema["paths"]["/api/v1/projects/{project_id}/tasks"]["post"]["parameters"]
    project_id_param = next(p for p in task_create_params if p["name"] == "project_id")
    assert project_id_param["schema"]["format"] == "uuid"
    for policy_path in (
        "/api/v1/projects/{project_id}/guides/{guide_id}/review-policy",
        "/api/v1/projects/{project_id}/guides/{guide_id}/revision-policy",
    ):
        if_match_param = next(p for p in schema["paths"][policy_path]["put"]["parameters"] if p["name"] == "If-Match")
        assert if_match_param["required"] is True and if_match_param["schema"]["minLength"] == 1
    from app.core.api_validation import declared_path
    from app.modules.tasks.api.task_input import TaskDraftChanges
    from app.modules.contributions.api.policy_http import PolicyUpdateInput
    assert declared_path(TaskDraftChanges, ("title",)) == ("title",)
    assert declared_path(PolicyUpdateInput, ("unit_code",)) == ("unit_code",)
    assert sha256("\n".join(retained_protected).encode()).hexdigest() == (
        "54830f2bdd0b50bd7e4c6d49b9479fe28c78763bc1fe47eb0ef80337ed526a90"
    )
    assert "/api/v1/tasks/{task_id}/submission-precheck" not in schema["paths"]
    assignment_route = schema["paths"]["/api/v1/actors/me/assignments/{assignment_id}"]["get"]
    assert [p["name"] for p in assignment_route["parameters"] if p["in"] == "path"] == [
        "assignment_id"
    ]
    assert "/api/v1/tasks/{task_id}/assignments/{assignment_id}" not in schema["paths"]
    assert "/api/v1/workers/me/profile" not in schema["paths"]
    assert "post" in schema["paths"]["/api/v1/tasks/{task_id}/submissions"]
    assert "GET /api/v1/tasks/{task_id}/submissions" in protected_inventory
    assert public_entry_actions.keys() <= set(protected_inventory)
    assert "POST /api/v1/operations/tasks/{task_id}/start" not in protected_inventory
    assert "POST /api/v1/tasks/{task_id}/start" not in protected_inventory
    assert "GET /api/v1/projects/{project_id}/tasks/{task_id}/work-context" in protected_inventory
    assert set(schema["paths"]["/api/v1/health"]["get"]["responses"]) == {"200", "400", "500"}
    assert {"401", "403", "503"} <= set(schema["paths"]["/api/v1/actors/me"]["get"]["responses"])
    service_actor_responses = schema["paths"]["/api/v1/service-actors"]["post"]["responses"]
    assert "409" in service_actor_responses
    assert service_actor_responses["409"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ApiErrorResponse"
    }
    assert {"404"} <= set(schema["paths"]["/api/v1/tasks/{task_id}"]["get"]["responses"])
    assert {"404", "409"} <= set(
        schema["paths"]["/api/v1/tasks/{task_id}/claim"]["post"]["responses"]
    )


def _expected_actions_part1(ns: dict) -> dict:
    source_actions, public_entry_actions = ns["source_actions"], ns["public_entry_actions"]
    registry_actions, recovery_actions = ns["registry_actions"], ns["recovery_actions"]
    model_actions, batch_actions = ns["model_actions"], ns["batch_actions"]
    policy_actions, activation_route = ns["policy_actions"], ns["activation_route"]
    post_policy_prefix, proposal_prefix = ns["post_policy_prefix"], ns["proposal_prefix"]
    revision_repair, contributor_reads = ns["revision_repair"], ns["contributor_reads"]
    contribution_reads, project_reads = ns["contribution_reads"], ns["project_reads"]
    return {
        revision_repair: "project.task.revision.repair",
        **contribution_reads,
        **contributor_reads,
        **project_reads,
        **source_actions,
        **public_entry_actions,
        **registry_actions,
        **recovery_actions,
        **model_actions,
        **batch_actions,
        "GET /api/v1/tasks/{task_id}/submissions": "task.submission.list",
        "GET /api/v1/submissions/{submission_id}": "submission.read",
        "GET /api/v1/submissions/{submission_id}/checker-runs": "submission.checker_run.list",
        "GET /api/v1/submissions/{submission_id}/checker-runs/{checker_run_id}": "checker_run.read",
        "GET /api/v1/projects/{project_id}/tasks/{task_id}/submissions": "project.task.submission.list",
        "GET /api/v1/projects/{project_id}/submissions/{submission_id}": "project.submission.read",
        "GET /api/v1/projects/{project_id}/submissions/{submission_id}/checker-runs": "project.submission.checker_run.list",
        "GET /api/v1/projects/{project_id}/submissions/{submission_id}/checker-runs/{checker_run_id}": "project.checker_run.read",
        **policy_actions,
        activation_route: "project.guide.activate",
        "GET /api/v1/projects/{project_id}/tasks/{task_id}/locked-context": "project.task.locked_context.read",
        "GET /api/v1/operations/projects/{project_id}/tasks/{task_id}/locked-context": "operations.task.locked_context.read",
        "GET /api/v1/audit/projects/{project_id}/tasks/{task_id}/locked-context": "audit.task.locked_context.read",
        "GET /api/v1/audit/projects/{project_id}/tasks/{task_id}/evidence": "audit.task.evidence.read",
        "GET /api/v1/tasks/{task_id}": "task.read",
        "GET /api/v1/tasks/{task_id}/submission-requirements": "task.submission_requirements.read",
        "GET /api/v1/tasks/{task_id}/guide/documents/{document_id}/content": "task.guide.read",
        "GET /api/v1/projects/{project_id}/tasks/{task_id}": "project.task.read",
        "GET /api/v1/projects/{project_id}/tasks/{task_id}/submission-requirements": "project.task.submission_requirements.read",
        f"GET {post_policy_prefix}": "project.guide_compilation.review_package.read",
        f"POST {post_policy_prefix}/approval": "project.post_submit_checker_policy.approve",
        f"POST {post_policy_prefix}/corrections": "project.post_submit_checker_policy.correction.request",
        f"GET {proposal_prefix}/proposal": "project.guide_compilation.review_package.read",
        f"POST {proposal_prefix}/pre-submission-approval": "project.submission_artifact_policy.approve",
        f"POST {proposal_prefix}/corrections": "project.guide_compilation.correction.request",
        f"POST {proposal_prefix}/corrections/{{correction_operation_id}}/dispatch": "project.guide_compilation.request",
        "POST /api/v1/projects/{project_id}/tasks": "project.task.create",
        "GET /api/v1/projects/{project_id}/tasks": "project.task.queue.read",
        "GET /api/v1/projects/{project_id}/tasks/ready": "task.queue.read",
        "GET /api/v1/operations/projects/{project_id}/tasks": "operations.task.queue.read",
        "POST /api/v1/projects/{project_id}/tasks/{task_id}/publish": "project.task.publish",
        "PATCH /api/v1/projects/{project_id}/tasks/{task_id}": "project.task.edit_draft",
        "POST /api/v1/tasks/{task_id}/claim": "task.claim",
        "POST /api/v1/tasks/{task_id}/skip": "task.skip",
        "GET /api/v1/tasks/{task_id}/work-context": "task.work_context.read",
        "GET /api/v1/projects/{project_id}/tasks/{task_id}/work-context": (
            "project.task.work_context.read"
        ),
        "GET /api/v1/actors/me": "actor.profile.read_self",
        "PATCH /api/v1/actors/me": "actor.profile.update_self",
        "GET /api/v1/actors/me/authorization-context": ("actor.authorization_context.read"),
        "GET /api/v1/actors/{actor_profile_id}": "actor.profile.read",
        "GET /api/v1/actors/{actor_profile_id}/identity-links": "actor.identity_link.read",
        "POST /api/v1/actors/{actor_profile_id}/suspend": "actor.profile.suspend",
        "POST /api/v1/actors/{actor_profile_id}/reactivate": "actor.profile.reactivate",
        "POST /api/v1/actors/{actor_profile_id}/deactivate": "actor.profile.deactivate",
        "POST /api/v1/actor-identity-links/{identity_link_id}/revoke": (
            "actor.identity_link.revoke"
        ),
    }


def _expected_actions_part2(_ns: dict) -> dict:
    return {
        "POST /api/v1/actor-identity-links/{identity_link_id}/reactivate": (
            "actor.identity_link.reactivate"
        ),
        "POST /api/v1/service-actors": "actor.service.provision",
        "GET /api/v1/authorization/permissions": "authorization.permission_catalogue.read",
        "GET /api/v1/authorization/admin-role-definitions": (
            "authorization.admin_role_definitions.read"
        ),
        "GET /api/v1/admin-role-grants": "admin_role_grant.list",
        "POST /api/v1/admin-role-grants": "admin_role_grant.issue",
        "GET /api/v1/actors/{actor_profile_id}/admin-role-grants": (
            "actor.admin_role_grant_history.read"
        ),
        "POST /api/v1/admin-role-grants/{grant_id}/revoke": "admin_role_grant.revoke",
        "GET /api/v1/projects/{project_id}/contributor-candidates": (
            "project.contributor_candidate.list"
        ),
        "GET /api/v1/projects/{project_id}/role-grants": "project_role_grant.list",
        "GET /api/v1/projects/{project_id}/role-grants/{grant_id}": ("project_role_grant.read"),
        "POST /api/v1/projects/{project_id}/role-grants": "project_role_grant.issue",
        "POST /api/v1/projects/{project_id}/role-grants/{grant_id}/revoke": (
            "project_role_grant.revoke"
        ),
        "GET /api/v1/projects/{project_id}": "project.read",
        "POST /api/v1/projects": "project.create",
        "POST /api/v1/projects/{project_id}/guides": "project.guide.create",
        "POST /api/v1/projects/{project_id}/guides/{guide_id}/setup": "project.guide_compilation.request",
        "PATCH /api/v1/projects/{project_id}/guides/{guide_id}": "project.guide.update",
        "PUT /api/v1/projects/{project_id}/guides/{guide_id}/review-policy": (
            "project.review_policy.update"
        ),
        "PUT /api/v1/projects/{project_id}/guides/{guide_id}/revision-policy": (
            "project.revision_policy.update"
        ),
        "POST /api/v1/projects/{project_id}/guides/{guide_id}/documents/{document_id}/content": (
            "artifact.guide_source.ingest"
        ),
        "GET /api/v1/projects/{project_id}/guides/{guide_id}/setup-runs/latest": (
            "project.setup_run.read"
        ),
        "GET /api/v1/projects/{project_id}/guides/{guide_id}/sufficiency-reports": (
            "project.guide_sufficiency_report.list"
        ),
        "GET /api/v1/projects/{project_id}/guides/{guide_id}/sufficiency-reports/{report_id}": (
            "project.guide_sufficiency_report.read"
        ),
        "GET /api/v1/projects/{project_id}/guides/{guide_id}/submission-artifact-policies": (
            "project.submission_artifact_policy.list"
        ),
        "GET /api/v1/projects/{project_id}/guides/{guide_id}/submission-artifact-policies/{policy_id}": (
            "project.submission_artifact_policy.read"
        ),
        "GET /api/v1/projects/{project_id}/guides/{guide_id}/effective-submission-artifact-policy": (
            "project.effective_submission_artifact_policy.read"
        ),
        "GET /api/v1/projects/{project_id}/guides/{guide_id}/pre-submit-checker-policy": (
            "project.pre_submit_checker_policy.read"
        ),
        "GET /api/v1/projects/{project_id}/active-guide": "project.active_guide.read",
        "POST /api/v1/tasks/{task_id}/submission-upload-authorizations": "submission.upload_authorize",
        "POST /api/v1/projects/{project_id}/guides/{guide_id}/documents/{document_id}/upload-authorizations": (
            "artifact.guide_source.ingest"
        ),
        "GET /api/v1/reviews/current": "review.queue.read",
        "POST /api/v1/reviews/claim": "review.claim",
        "GET /api/v1/reviews/leases/{lease_id}/context": "review.context.read",
        "GET /api/v1/reviews/leases/{lease_id}/packet/submission": "review.context.read",
        "GET /api/v1/reviews/leases/{lease_id}/packet/guide-items/{ingest_id}": "review.context.read",
        "POST /api/v1/reviews/leases/{lease_id}/release": "review.release",
        "POST /api/v1/reviews/queues/{queue_entry_id}/decline-preference": "review.decline_preference",
        "POST /api/v1/reviews/leases/{lease_id}/decision": "review.decision",
        "GET /api/v1/tasks/{task_id}/review-chain": "review.chain.read",
        "GET /api/v1/admin/projects/{project_id}/reviews/queue": "review.queue.inspect",
        "POST /api/v1/admin/reviews/leases/{lease_id}/force-release": "review.lease.force_release",
        "GET /api/v1/operations/review-lifecycle": "review.lifecycle.activation.manage",
        "POST /api/v1/operations/review-lifecycle/transition": "review.lifecycle.activation.manage",
        "GET /api/v1/compensation/awards/{award_id}/finance-evidence": "compensation.fulfillment.source.read",
        "GET /api/v1/compensation/awards/{award_id}/fulfillment-reports/{external_event_id}": "compensation.fulfillment.source.read",
        "POST /api/v1/compensation/awards/{award_id}/fulfillment-exceptions": "compensation.fulfillment.exception.report",
        "POST /api/v1/compensation/awards/{award_id}/fulfillment-reports": "compensation.fulfillment.report",
    }


def _check_openapi_action_declarations(ns: dict) -> None:
    schema, methods = ns["schema"], ns["methods"]
    action_declarations = {
        f"{method.upper()} {path}": operation["x-workstream-action-id"]
        for path, path_item in schema["paths"].items()
        for method, operation in path_item.items()
        if method in methods and "x-workstream-action-id" in operation
    }
    assert action_declarations == (_expected_actions_part1(ns) | _expected_actions_part2(ns))


def _check_openapi_shapes_and_context(ns: dict) -> None:
    schema, activation_path = ns['schema'], ns['activation_path']
    project_read_shapes = {
        "/api/v1/projects/{project_id}/contributor-candidates": (
            "ContributorCandidateListResponse"
        ),
        "/api/v1/projects/{project_id}/role-grants": "ProjectRoleGrantListResponse",
        "/api/v1/projects/{project_id}/role-grants/{grant_id}": "ProjectRoleGrantRead",
        "/api/v1/projects/{project_id}/active-guide": "ActiveGuideReadResponse",
        "/api/v1/projects/{project_id}/guides/{guide_id}/effective-submission-artifact-policy": (
            "EffectiveProjectSubmissionArtifactPolicyResponse"
        ),
        "/api/v1/projects/{project_id}/guides/{guide_id}/pre-submit-checker-policy": (
            "PreSubmitCheckerPolicySummaryResponse"
        ),
    }
    for path, schema_name in project_read_shapes.items():
        operation = schema["paths"][path]["get"]
        assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
            "$ref": f"#/components/schemas/{schema_name}"
        }
        assert schema["components"]["schemas"][schema_name]["additionalProperties"] is False
    context_operation = schema["paths"]["/api/v1/actors/me/authorization-context"]["get"]
    assert context_operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ActorAuthorizationContextResponse"
    }
    assert (
        schema["components"]["schemas"]["ActorAuthorizationContextResponse"]["additionalProperties"]
        is False
    )
    for path in (
        "/api/v1/projects/{project_id}/role-grants",
        "/api/v1/projects/{project_id}/role-grants/{grant_id}/revoke",
    ):
        operation = schema["paths"][path]["post"]
        assert operation["responses"]["201" if path.endswith("role-grants") else "200"]["content"][
            "application/json"
        ]["schema"] == {"$ref": "#/components/schemas/ProjectRoleGrantMutationResponse"}
    for path, schema_name in (
        ("/api/v1/actors/{actor_profile_id}", "ActorProfileAdminResponse"),
        (
            "/api/v1/actors/{actor_profile_id}/identity-links",
            "ActorIdentityLinkAdminResponse",
        ),
    ):
        operation = schema["paths"][path]["get"]
        assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
            "$ref": f"#/components/schemas/{schema_name}"
        }
        assert operation["responses"]["404"]["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/ApiErrorResponse"
        }
        assert schema["components"]["schemas"][schema_name]["additionalProperties"] is False
    assert not any("bootstrap" in path for path in schema["paths"])
    for path, method in (
        (activation_path, "post"),
        ("/api/v1/projects/{project_id}/guides", "post"),
        ("/api/v1/projects/{project_id}/guides/{guide_id}", "patch"),
        (
            "/api/v1/projects/{project_id}/guides/{guide_id}/documents/{document_id}/content",
            "post",
        ),
    ):
        idempotency_parameters = [
            parameter
            for parameter in schema["paths"][path][method]["parameters"]
            if parameter["name"] == "Idempotency-Key"
        ]
        assert len(idempotency_parameters) == 1
        assert idempotency_parameters[0]["required"] is True
    for path_item in schema["paths"].values():
        for method, operation in path_item.items():
            if method not in {"get", "put", "post", "delete", "options", "head", "patch"}:
                continue
            request_headers = {parameter["name"] for parameter in operation["parameters"]}
            assert {"X-Request-ID", "X-Correlation-ID"} <= request_headers
            for response in operation["responses"].values():
                assert {"X-Request-ID", "X-Correlation-ID"} <= set(response["headers"])
                assert response["headers"]["X-Request-ID"]["required"] is True
                assert response["headers"]["X-Correlation-ID"]["required"] is True




def test_openapi_documents_request_error_and_response_context() -> None:
    app = create_app()
    ns: dict = {"app": app, "schema": app.openapi()}
    _check_openapi_errors_and_setup(ns)
    _check_openapi_locked_and_reads(ns)
    _check_openapi_sources_and_ops(ns)
    _check_openapi_batches_and_models(ns)
    _check_openapi_hardening(ns)
    _check_openapi_action_declarations(ns)
    _check_openapi_shapes_and_context(ns)
