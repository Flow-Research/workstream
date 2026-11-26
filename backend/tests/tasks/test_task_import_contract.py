"""Canonical input ambiguity, bounds and exact source-byte commitments."""

import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.modules.tasks.api.task_import import parse_task_import, task_import_json_schema


def document(count=1):
    return {"tasks": [{"external_task_id": f"source-{index}", "title": 'Review "café", Lagos',
                       "description": "First line\nSecond line", "task_type": "translation",
                       "skill_tags": ["French", "Python"], "estimated_time_minutes": 30}
                      for index in range(count)]}


def test_200_rows_preserve_exact_received_bytes_and_instructions():
    raw = (json.dumps(document(200), ensure_ascii=False, indent=2) + "\n").encode()
    parsed = parse_task_import(raw)
    assert parsed.byte_count == len(raw) and parsed.sha256 == "sha256:" + hashlib.sha256(raw).hexdigest()
    assert len(parsed.document.tasks) == 200
    assert parsed.document.tasks[0].title == 'Review "café", Lagos'
    compact = json.dumps(document(200), ensure_ascii=False, separators=(",", ":")).encode()
    assert parse_task_import(compact).document == parsed.document
    assert parse_task_import(compact).sha256 != parsed.sha256


@pytest.mark.parametrize("raw", [
    b'{"tasks":[],"tasks":[]}',
    b'{"tasks":[{"external_task_id":"x","external_task_id":"y","title":"x","description":"x"}]}',
    b'{"tasks":[NaN]}',
    b'{"tasks":[Infinity]}',
    b'\xff', b'', b'\xef\xbb\xbf{}', b'{}{}',
])
def test_ambiguous_or_malformed_json_is_rejected(raw):
    with pytest.raises((ValueError, UnicodeError)):
        parse_task_import(raw)


@pytest.mark.parametrize("count", [0, 501])
def test_row_count_is_bounded(count):
    with pytest.raises(ValidationError) as failure:
        parse_task_import(json.dumps(document(count)).encode())
    assert failure.value.errors()[0]["loc"] == ("tasks",)


def test_duplicate_ids_report_zero_based_row_index():
    value = document(3)
    value["tasks"][2]["external_task_id"] = value["tasks"][0]["external_task_id"]
    with pytest.raises(ValidationError) as failure:
        parse_task_import(json.dumps(value).encode())
    assert failure.value.errors()[0]["loc"] == ("tasks", 2, "external_task_id")
    assert failure.value.errors()[0]["type"] == "duplicate_external_task_id"


@pytest.mark.parametrize("field,value", [
    ("external_task_id", " leading"), ("external_task_id", "trailing "),
    ("external_task_id", "x\n"), ("external_task_id", "x\u0085y"), ("title", " "), ("description", "\n"),
    ("estimated_time_minutes", True), ("estimated_time_minutes", "30"), ("estimated_time_minutes", 0),
    ("skill_tags", [" "]), ("skill_tags", [True]), ("source_ref", "s3://bucket/path"),
    ("description", "nul\x00"), ("title", "\ud800"),
    ("acceptance_criteria", 42), ("acceptance_criteria", ["complete"]),
    pytest.param("acceptance_criteria", "x" * 50001, id="oversized-acceptance-criteria"),
    ("import_batch_id", "client-chosen-id"), ("status", "ready"),
])
def test_row_errors_are_indexed_and_server_custody_is_not_caller_input(field, value):
    data = document(3)
    data["tasks"][1][field] = value
    with pytest.raises(ValidationError) as failure:
        parse_task_import(json.dumps(data).encode())
    assert failure.value.errors()[0]["loc"][:2] == ("tasks", 1)


def test_published_schema_matches_the_live_upload_contract():
    path = Path(__file__).resolve().parents[3] / "contracts/task-import.schema.json"
    assert json.loads(path.read_text()) == task_import_json_schema()



def test_bulk_uses_single_task_fields_and_normalizes_optional_values():
    first = {"title": "First", "description": "Task one"}
    second = {"title": "Second", "description": "Task two", "external_task_id": None,
              "deadline_at": "2026-12-01T12:00:00+02:00"}
    parsed = parse_task_import(json.dumps({"tasks": [first, second]}).encode())
    tasks = parsed.document.model_dump(mode="json")["tasks"]
    assert [row["external_task_id"] for row in tasks] == [None, None]
    assert [row["deadline_at"] for row in tasks] == [None, "2026-12-01T10:00:00Z"]


@pytest.mark.parametrize("field", ["schema_version", "metadata", "sha256", "byte_count", "source_id"])
def test_bulk_rejects_undeclared_envelope_fields(field):
    with pytest.raises(ValidationError) as error:
        parse_task_import(json.dumps(document() | {field: "caller value"}).encode())
    assert error.value.errors()[0]["loc"] == (field,)
    assert error.value.errors()[0]["type"] == "extra_forbidden"


def test_draft_changes_reuse_create_fields_and_preserve_omissions():
    from pydantic import TypeAdapter
    from app.modules.tasks.api.task_input import TaskCreate, TaskDraftChanges

    adapter = TypeAdapter(TaskDraftChanges)
    fields = {"title": "Updated", "skill_tags": [], "acceptance_criteria": None,
              "deadline_at": "2026-11-25T10:30:00+02:00"}
    changes = adapter.validate_python(fields)
    created = TaskCreate.model_validate({"description": "Original", **fields})
    assert set(changes) == set(fields)
    for name, value in changes.items():
        assert value == getattr(created, name)
    for invalid in ({"title": None}, {"description": " "}, {"skill_tags": None},
                    {"external_task_id": "replacement"}, {"status": "ready"},
                    {"deadline_at": "2026-11-25T10:30:00"}):
        with pytest.raises(ValidationError):
            adapter.validate_python(invalid)
