"""Built batch CLI uses separate typed calls and preserves uncertain-write recovery."""

from copy import deepcopy
from hashlib import sha256
import json
import time
from uuid import UUID

import pytest
from app.modules.tasks.schemas import TaskResponse
from http2_fixture import goaway_fixture
from test_contributor_task_mutations import KEY, canonical_error
from test_http_boundary import ACTOR, PROJECT, TOKEN, http_fixture
from test_task_batch_sources_http import SOURCE

BATCH = "018f0ebc-7966-7e8d-bc4d-1cae1e000006"


def raw_for(count=2):
    return (
        json.dumps(
            {
                "tasks": [
                    {
                        "external_task_id": f"brief-{index}",
                        "title": "Caption",
                        "description": "Brief",
                    }
                    for index in range(count)
                ]
            },
            separators=(",", ":"),
        ).encode()
        + b"\n"
    )


RAW = raw_for(2)


def creation(count=2):
    """Construct public DTO-shaped HTTP fixtures; these are not native custody proof."""
    raw = raw_for(count)
    tasks = []
    for index in range(count):
        row = dict.fromkeys(TaskResponse.model_fields)
        row.update(
            id=str(UUID(int=UUID(ACTOR).int + 1000 + index)),
            project_id=PROJECT,
            task_size="small",
            external_task_id=f"brief-{index}",
            title="Caption café",
            description="Quoted\nbrief",
            skill_tags=["French"],
            source_type="json_import",
            source_ref=f"task-import-source:{SOURCE}",
            source_payload_hash="sha256:" + sha256(raw).hexdigest(),
            import_batch_id=BATCH,
            status="draft",
            created_by=ACTOR,
            created_at="2026-10-11T12:00:00Z",
            updated_at="2026-10-11T12:00:00Z",
        )
        tasks.append(TaskResponse.model_validate(row).model_dump(mode="json"))
    return {
        "batch_id": BATCH,
        "project_id": PROJECT,
        "source_id": SOURCE,
        "sha256": "sha256:" + sha256(raw).hexdigest(),
        "byte_count": len(raw),
        "schema_version": "workstream.task_import.v1",
        "mapping_version": "workstream.task_import.draft_mapping.v1",
        "label": None,
        "row_count": count,
        "created_at": "2026-10-11T12:00:00Z",
        "tasks": tasks,
    }


def status(count=2):
    original = creation(count)
    return {
        "creation": original,
        "current_tasks": [
            {"task_id": row["id"], "row_index": index, "status": "ready"}
            for index, row in enumerate(original["tasks"])
        ],
    }


def transition(operation="publish", count=2):
    return {
        "project_id": PROJECT,
        "batch_id": BATCH,
        "operation": operation,
        "row_count": count,
        "tasks": [
            {
                "task_id": row["id"],
                "row_index": index,
                "status": "ready",
                "locked_guide_version": "v1.0.0",
                "locked_contribution_policy_version_id": ACTOR,
                "locked_context_hash": "sha256:" + "b" * 64,
            }
            for index, row in enumerate(creation(count)["tasks"])
        ],
    }


def invoke(
    cli,
    origin,
    operation,
    *,
    project=PROJECT,
    target=None,
    input_file=None,
    key=KEY,
    reason="Decision",
    **kwargs,
):
    args = ["-o", "json", "project", "task-batch", operation, project]
    if operation == "import":
        assert input_file is not None
        args.extend(("--input", str(input_file), "--idempotency-key", key))
    else:
        args.append(target or BATCH)
        if operation != "status":
            args.extend(("--idempotency-key", key))
        if operation == "publish" and reason is not None:
            args.extend(("--reason", reason))
    return cli(origin, TOKEN, *args, **kwargs)


def test_explicit_commands_preserve_original_and_current_facts_and_exact_requests(
    cli, tmp_path
):
    payload_file = tmp_path / "briefs.json"
    payload_file.write_bytes(RAW)
    with http_fixture() as (origin, response, requests):
        response.update(status=201, body=json.dumps(creation()).encode())
        result = invoke(cli, origin, "import", input_file=payload_file)
        assert result.returncode == 0 and json.loads(result.stdout) == creation(), (
            result.stderr
        )
        response.update(status=200, body=json.dumps(status()).encode())
        result = invoke(cli, origin, "status")
        assert result.returncode == 0 and json.loads(result.stdout) == status(), (
            result.stderr
        )
        response.update(body=json.dumps(transition("publish")).encode())
        for _ in range(2):
            result = invoke(cli, origin, "publish")
            assert result.returncode == 0 and json.loads(result.stdout) == transition(
                "publish"
            ), result.stderr
        prefix = f"/api/v1/projects/{PROJECT}/task-import-batches"
        assert requests == [
            ("POST", prefix, "Bearer " + TOKEN),
            ("GET", f"{prefix}/{BATCH}", "Bearer " + TOKEN),
            ("POST", f"{prefix}/{BATCH}/publish", "Bearer " + TOKEN),
            ("POST", f"{prefix}/{BATCH}/publish", "Bearer " + TOKEN),
        ]
        assert response["raw_commands"][0] == RAW
        assert response["commands"][1:] == [
            ("application/json", [KEY], {"reason": "Decision"}),
            ("application/json", [KEY], {"reason": "Decision"}),
        ]


@pytest.mark.parametrize("operation", ["import", "publish"])
def test_batch_write_waits_past_ordinary_deadline_without_retry(
    cli, tmp_path, operation
):
    """Actual delayed headers use the scoped write budget through each public command."""
    payload_file = tmp_path / "briefs.json"
    payload_file.write_bytes(RAW)
    expected = creation() if operation == "import" else transition(operation)
    with http_fixture() as (origin, response, requests):
        response.update(
            status=201 if operation == "import" else 200,
            body=json.dumps(expected).encode(),
            delay=13,
        )
        result = invoke(
            cli,
            origin,
            operation,
            input_file=payload_file if operation == "import" else None,
        )
        assert result.returncode == 0 and json.loads(result.stdout) == expected, (
            result.stderr
        )
        assert len(requests) == len(response["commands"]) == 1
        assert response["commands"][0][1] == [KEY]


def test_batch_status_keeps_ordinary_deadline(cli):
    """A delayed observation remains bounded by the normal read transport."""
    with http_fixture() as (origin, response, requests):
        response.update(body=json.dumps(status()).encode(), delay=13)
        started = time.monotonic()
        result = invoke(cli, origin, "status")
        assert time.monotonic() - started < 15
        assert result.returncode == 1 and result.stdout == ""
        error = json.loads(result.stderr)["error"]
        assert error["code"] == "service_unavailable" and not error.get(
            "outcome_unknown", False
        )
        assert len(requests) == 1


def test_complete_500_row_original_status_and_compact_results_are_not_truncated(
    cli, tmp_path
):
    payload_file = tmp_path / "briefs.json"
    payload_file.write_bytes(raw_for(500))
    expected_creation = creation(500)
    expected_status = status(500)
    with http_fixture() as (origin, response, _requests):
        response.update(status=201, body=json.dumps(expected_creation).encode())
        result = invoke(cli, origin, "import", input_file=payload_file)
        assert result.returncode == 0 and len(json.loads(result.stdout)["tasks"]) == 500
        response.update(status=200, body=json.dumps(expected_status).encode())
        result = invoke(cli, origin, "status")
        assert (
            result.returncode == 0
            and len(json.loads(result.stdout)["current_tasks"]) == 500
        )


def test_malformed_or_crossed_original_receipts_are_uncertain_imports(cli, tmp_path):
    payload_file = tmp_path / "briefs.json"
    payload_file.write_bytes(RAW)
    wrong_project = creation() | {"project_id": ACTOR}
    wrong_count = creation() | {"row_count": 3}
    wrong_status = deepcopy(creation())
    wrong_status["tasks"][0]["status"] = "ready"
    with http_fixture() as (origin, response, requests):
        for body in (wrong_project, wrong_count, wrong_status):
            response.update(status=201, body=json.dumps(body).encode())
            result = invoke(cli, origin, "import", input_file=payload_file)
            assert result.returncode == 1 and result.stdout == ""
            error = json.loads(result.stderr)["error"]
            assert error["code"] == "invalid_api_response" and error["outcome_unknown"]
        assert len(requests) == 3


def test_malformed_complete_membership_and_current_projection_are_refused(cli):
    bad_status = deepcopy(status())
    bad_status["current_tasks"].pop()
    bad_transition = deepcopy(transition("publish"))
    bad_transition["operation"] = "release"
    with http_fixture() as (origin, response, _requests):
        response.update(status=200, body=json.dumps(bad_status).encode())
        result = invoke(cli, origin, "status")
        assert result.returncode == 1 and result.stdout == ""
        assert json.loads(result.stderr)["error"]["code"] == "invalid_api_response"
        response.update(status=200, body=json.dumps(bad_transition).encode())
        result = invoke(cli, origin, "publish")
        assert result.returncode == 1 and result.stdout == ""
        error = json.loads(result.stderr)["error"]
        assert error["code"] == "invalid_api_response" and error["outcome_unknown"]


def test_invalid_selectors_keys_and_publish_reasons_make_zero_requests(cli, tmp_path):
    payload_file = tmp_path / "briefs.json"
    payload_file.write_bytes(RAW)
    with http_fixture() as (origin, _response, requests):
        for result in (
            invoke(cli, origin, "import", input_file=payload_file, key="not-a-uuid"),
            invoke(cli, origin, "publish", target="../private"),
            invoke(cli, origin, "status", target="../private"),
            invoke(cli, origin, "publish", key="not-a-uuid"),
        ):
            assert result.returncode == 2
            assert json.loads(result.stderr)["error"]["code"] == "invalid_arguments"
        assert requests == []


def test_uncertain_batch_writes_are_once_only_and_preserve_manual_recovery(
    cli, tmp_path
):
    payload_file = tmp_path / "briefs.json"
    payload_file.write_bytes(RAW)
    with http_fixture() as (origin, response, requests):
        response.update(
            status=503,
            body=json.dumps(canonical_error("service_unavailable")).encode(),
        )
        result = invoke(cli, origin, "import", input_file=payload_file)
        assert result.returncode == 1 and result.stdout == ""
        assert json.loads(result.stderr)["error"]["code"] == "service_unavailable"
        assert len(requests) == 1
    with goaway_fixture(tmp_path) as (origin, env, bodies, connections):
        result = invoke(
            cli,
            origin,
            "import",
            input_file=payload_file,
            extra_env=env,
        )
        assert result.returncode == 1 and result.stdout == ""
        error = json.loads(result.stderr)["error"]
        assert error["code"] == "service_unavailable" and error["outcome_unknown"]
        assert connections == ["h2"] and len(bodies) == 1


def test_current_import_receipts_reject_size_omissions_and_partial_rows(cli, tmp_path):
    payload_file = tmp_path / "briefs.json"
    payload_file.write_bytes(RAW)
    with http_fixture() as (origin, response, requests):
        for operation in ("import", "status"):
            for change in ("valid", "null", "missing_size", "unknown", "partial"):
                original = creation()
                original["tasks"][1]["task_size"] = "large"
                if change == "null":
                    original["tasks"][0]["task_size"] = None
                elif change == "missing_size":
                    original["tasks"][0].pop("task_size")
                elif change == "unknown":
                    original["tasks"][0]["task_size"] = "Small"
                elif change == "partial":
                    original["tasks"][0].pop("difficulty")
                value = original
                if operation == "status":
                    value = status() | {"creation": original}
                response.update(
                    status=201 if operation == "import" else 200,
                    body=json.dumps(value).encode(),
                )
                result = invoke(
                    cli,
                    origin,
                    operation,
                    input_file=payload_file if operation == "import" else None,
                )
                if change == "valid":
                    assert result.returncode == 0, result.stderr
                    assert json.loads(result.stdout) == value
                else:
                    assert result.returncode == 1 and result.stdout == "", result.stderr
                    error = json.loads(result.stderr)["error"]
                    assert error["code"] == "invalid_api_response"
                    assert error.get("outcome_unknown", False) == (
                        operation == "import"
                    )
        assert len(requests) == 10
