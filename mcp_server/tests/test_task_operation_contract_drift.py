from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
from pathlib import Path
from typing import Any

import pytest

from workstream_mcp.http_gateway import TASK_OPERATIONS
from workstream_mcp.schemas import TASK_OPERATION_CONTRACT_NAMES

ROOT = Path(__file__).resolve().parents[2]
CONTRACTS = ROOT / "mcp_server" / "contracts"
BACKEND = ROOT / "backend"


def _canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _selected(openapi: dict[str, Any], path: str, method: str) -> dict[str, Any]:
    operation = openapi["paths"][path][method.lower()]
    names: set[str] = set()
    pending: list[Any] = [operation]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            reference = value.get("$ref")
            if isinstance(reference, str) and reference.startswith("#/components/schemas/"):
                name = reference.rsplit("/", 1)[-1]
                if name not in names:
                    names.add(name)
                    pending.append(openapi["components"]["schemas"][name])
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return {
        "operation": operation,
        "components": {
            "schemas": {
                name: openapi["components"]["schemas"][name] for name in sorted(names)
            }
        },
    }


@pytest.mark.parametrize("name", TASK_OPERATION_CONTRACT_NAMES)
def test_task_operation_contract_is_tamper_evident_and_matches_fixed_route(
    name: str,
) -> None:
    snapshot = json.loads((CONTRACTS / f"{name}.json").read_text(encoding="utf-8"))
    captured = {"operation": snapshot["operation"], "components": snapshot["components"]}
    method, path, status = TASK_OPERATIONS[name]
    success_codes = {
        int(code) for code in snapshot["operation"]["responses"] if code.startswith("2")
    }
    assert snapshot["schema_version"] == 1
    assert snapshot["source"]["method"] == method
    assert snapshot["source"]["path"] == path
    assert status in success_codes
    assert hashlib.sha256(_canonical(captured)).hexdigest() == snapshot["canonical_sha256"]


def test_exact_task_operation_contract_set_is_reviewed() -> None:
    assert len(TASK_OPERATION_CONTRACT_NAMES) == 22
    assert set(TASK_OPERATION_CONTRACT_NAMES) == set(TASK_OPERATIONS)


def test_task_operation_contracts_match_backend_openapi_when_configured() -> None:
    command = os.environ.get("WORKSTREAM_MCP_OPENAPI_COMMAND")
    if command is None:
        pytest.skip("backend OpenAPI comparison is run in the isolated backend environment")
    completed = subprocess.run(  # noqa: S603 - configured local contract probe
        shlex.split(command),
        cwd=BACKEND,
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    openapi = json.loads(completed.stdout)
    methods = {"get", "post", "put", "patch", "delete"}
    all_operations = {
        (method.upper(), path)
        for path, path_item in openapi["paths"].items()
        for method in path_item
        if method in methods
    }
    health_operations = {
        operation
        for operation in all_operations
        if operation[1] in {"/health", "/api/v1/health"}
    }
    assert health_operations == {("GET", "/api/v1/health")}
    # This explicit guide setup command shares existing PM authority and is exposed
    # through the guide lifecycle tools, separately from task operations.
    explicit_setup_operations = {
        ("POST", "/api/v1/projects/{project_id}/guides/{guide_id}/setup"),
    }
    assert explicit_setup_operations <= all_operations - health_operations
    for method, path in explicit_setup_operations:
        operation = openapi["paths"][path][method.lower()]
        assert operation["security"]
        assert operation["x-workstream-action-id"] == "project.guide_compilation.request"
    # Original-bound Finance callbacks are service APIs, not task tools.
    prefix = "/api/v1/compensation/awards/{award_id}"
    fulfillment_operations = {
        ("POST", f"{prefix}/fulfillment-reports"): "compensation.fulfillment.report",
        ("GET", f"{prefix}/fulfillment-reports/{{external_event_id}}"): (
            "compensation.fulfillment.source.read"
        ),
        ("GET", f"{prefix}/finance-evidence"): "compensation.fulfillment.source.read",
        ("POST", f"{prefix}/fulfillment-exceptions"): "compensation.fulfillment.exception.report",
    }
    assert fulfillment_operations.keys() <= all_operations - health_operations
    assert fulfillment_operations.keys().isdisjoint(
        (method, path) for method, path, _ in TASK_OPERATIONS.values()
    )
    for (method, path), action in fulfillment_operations.items():
        operation = openapi["paths"][path][method.lower()]
        assert operation["security"]
        assert operation["x-workstream-action-id"] == action
    progress_path = "/api/v1/tasks/{task_id}/submission-operations"
    assert ("GET", progress_path) in all_operations - health_operations
    progress = openapi["paths"][progress_path]["get"]
    assert progress["security"]
    assert progress["x-workstream-action-id"] == "task.submission_operation.read"
    assert progress["x-workstream-management-action-id"] == "project.task.submission_operation.read"
    assert len(all_operations - health_operations) == 177
    for name, (method, path, _) in TASK_OPERATIONS.items():
        snapshot = json.loads((CONTRACTS / f"{name}.json").read_text(encoding="utf-8"))
        assert snapshot["source"]["openapi_version"] == openapi["openapi"]
        assert {
            "operation": snapshot["operation"],
            "components": snapshot["components"],
        } == _selected(openapi, path, method)
