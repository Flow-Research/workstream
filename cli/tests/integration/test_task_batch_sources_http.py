"""Shared task-batch source fixtures and source-status CLI HTTP contract."""

from hashlib import sha256
import json

from test_guide_proposal_http import OTHER
from test_http_boundary import PROJECT, TOKEN, http_fixture

SOURCE = OTHER
RAW = (
    b'{\n "schema_version":"workstream.task_import.v1", "tasks":['
    b'{"external_task_id":"brief-1","title":"Caption","description":"Brief"}]}\n'
)


def source(status="verified"):
    return {
        "source_id": SOURCE,
        "project_id": PROJECT,
        "sha256": "sha256:" + sha256(RAW).hexdigest(),
        "byte_count": len(RAW),
        "media_type": "application/json",
        "status": status,
        "created_at": "2026-10-11T12:00:00Z",
    }


def test_source_status_uses_exact_get_and_rejects_invalid_selector(cli):
    with http_fixture() as (origin, response, requests):
        response.update(status=200, body=json.dumps(source()).encode())
        result = cli(
            origin,
            TOKEN,
            "-o",
            "json",
            "project",
            "task-batch",
            "source-status",
            PROJECT,
            SOURCE,
        )
        assert result.returncode == 0 and result.stderr == "", result.stderr
        assert json.loads(result.stdout) == source()
        assert requests == [
            (
                "GET",
                f"/api/v1/projects/{PROJECT}/task-import-sources/{SOURCE}",
                "Bearer " + TOKEN,
            )
        ]
        bad = cli(
            origin,
            TOKEN,
            "-o",
            "json",
            "project",
            "task-batch",
            "source-status",
            PROJECT,
            "../private",
        )
        assert bad.returncode == 2
        assert len(requests) == 1
