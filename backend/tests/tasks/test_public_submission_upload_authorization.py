"""End-to-end public API tests for single-use submission upload authorizations."""

from __future__ import annotations

import hashlib

from sqlalchemy import func, select, text

from app.core.identifiers import new_record_id
from app.modules.artifacts.intake.models import SubmissionIntakeOperation
from app.modules.authorization.models import SubmissionUploadAuthorization
from tests.artifacts.test_submission_intake_admission import (
    admin_access as admin_access,
    admission_intake as admission_intake,
    auth_database_env as auth_database_env,
    clear_settings_cache as clear_settings_cache,
    rsa_signing_material as rsa_signing_material,
    signed_access as signed_access,
)


def _sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


async def test_issue_and_single_use_upload_consumption(
    admission_intake, tmp_path, monkeypatch,
):
    """Issuing creates no intake operation; presenting token consumes it once and blocks reuse."""
    from tests.artifacts.test_submission_foreground_command import configure_source_http
    from tests.test_trusted_intake import _archive

    f = admission_intake
    zip_bytes = _archive()
    digest = _sha256(zip_bytes)
    client, _settings, errors, calls = await configure_source_http(
        f.factory, f.access.signed.client, tmp_path, monkeypatch, zip_bytes, "completed",
    )

    key = str(new_record_id())
    auth_route = f"/api/v1/tasks/{f.task}/submission-upload-authorizations"
    issue_resp = await client.post(
        auth_route,
        headers=f.access.target.headers | {"Idempotency-Key": key},
        json={
            "assignment_id": str(f.assignment),
            "byte_count": len(zip_bytes),
            "sha256": digest,
            "feedback": "ready for review",
        },
    )
    assert issue_resp.status_code == 200, issue_resp.text
    assert issue_resp.headers.get("cache-control") == "no-store"
    body = issue_resp.json()
    assert body["generation"] == 1
    assert body["task_id"] == str(f.task)
    assert body["assignment_id"] == str(f.assignment)
    assert body["idempotency_key"] == key
    assert body["byte_count"] == len(zip_bytes)
    assert body["sha256"] == digest
    assert body["feedback"] == "ready for review"
    assert body["token_type"] == "SubmissionUpload"
    assert body["upload_path"] == f"/api/v1/tasks/{f.task}/submissions"
    raw_token = body["upload_token"]
    assert raw_token.startswith(f"wsu1.{body['authorization_id']}.")

    # Hash-only custody and zero intake side effects before upload.
    async with f.factory() as session:
        stored = await session.get(SubmissionUploadAuthorization, body["authorization_id"])
        assert stored is not None
        assert stored.token_hash.startswith("sha256:")
        assert stored.token_hash != raw_token
        assert raw_token not in stored.token_hash
        assert stored.consumed_at is None
        assert stored.consumed_operation_id is None
        assert await session.scalar(select(func.count()).select_from(SubmissionIntakeOperation)) == 0

    # Upload directly using SubmissionUpload token (NO Flow Bearer).
    upload_headers = {
        "Authorization": f"SubmissionUpload {raw_token}",
        "Content-Type": "application/zip",
        "Content-Length": str(len(zip_bytes)),
        "Idempotency-Key": key,
        "X-Task-Assignment-Id": str(f.assignment),
        "X-Submission-Feedback": "ready for review",
    }
    upload_resp = await client.post(body["upload_path"], headers=upload_headers, content=zip_bytes)
    assert upload_resp.status_code == 202, upload_resp.text
    accepted = upload_resp.json()
    assert accepted["status"] == "accepted"
    assert accepted["task_id"] == str(f.task)
    assert accepted["assignment_id"] == str(f.assignment)
    assert len(calls) == 1 and not errors

    # Token is permanently consumed and linked to the intake operation.
    async with f.factory() as session:
        stored = await session.get(SubmissionUploadAuthorization, body["authorization_id"])
        assert stored is not None
        assert stored.consumed_at is not None
        assert stored.consumed_operation_id == accepted["operation_id"]
        op = await session.get(SubmissionIntakeOperation, accepted["operation_id"])
        assert op is not None
        assert op.upload_authorization_id == body["authorization_id"]
        assert op.expected_raw_byte_count == len(zip_bytes)
        assert op.expected_raw_sha256 == digest

    # Reusing the spent token is rejected with 401.
    reuse_resp = await client.post(body["upload_path"], headers=upload_headers, content=zip_bytes)
    assert reuse_resp.status_code == 401, reuse_resp.text
    assert reuse_resp.json()["error"]["code"] == "submission_upload_unauthorized"
    assert reuse_resp.headers.get("www-authenticate") == "SubmissionUpload"

    # Re-issuing for an already-admitted key returns 409 submission_operation_exists.
    reissue_resp = await client.post(
        auth_route,
        headers=f.access.target.headers | {"Idempotency-Key": key},
        json={
            "assignment_id": str(f.assignment),
            "byte_count": len(zip_bytes),
            "sha256": digest,
            "feedback": "ready for review",
        },
    )
    assert reissue_resp.status_code == 409, reissue_resp.text
    assert reissue_resp.json()["error"]["code"] == "submission_operation_exists"
    assert reissue_resp.json()["error"]["details"]["next_action"] == "read_submission_operation"


async def test_rotation_invalidates_prior_token_and_binding_conflict_rejected(
    admission_intake, tmp_path, monkeypatch,
):
    """Rotating an unused key advances generation, invalidates the old token, and guards bindings."""
    from tests.artifacts.test_submission_foreground_command import configure_source_http
    from tests.test_trusted_intake import _archive

    f = admission_intake
    zip_bytes = _archive()
    digest = _sha256(zip_bytes)
    client, _settings, errors, calls = await configure_source_http(
        f.factory, f.access.signed.client, tmp_path, monkeypatch, zip_bytes, "completed",
    )

    key = str(new_record_id())
    auth_route = f"/api/v1/tasks/{f.task}/submission-upload-authorizations"
    payload = {
        "assignment_id": str(f.assignment),
        "byte_count": len(zip_bytes),
        "sha256": digest,
        "feedback": None,
    }
    first = await client.post(auth_route, headers=f.access.target.headers | {"Idempotency-Key": key}, json=payload)
    assert first.status_code == 200, first.text
    first_body = first.json()

    # Conflicting metadata on the same key returns 409 submission_upload_binding_conflict.
    conflict = await client.post(
        auth_route,
        headers=f.access.target.headers | {"Idempotency-Key": key},
        json=payload | {"byte_count": len(zip_bytes) + 1},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"]["code"] == "submission_upload_binding_conflict"

    # Identical repeat rotates generation 1 -> 2.
    second = await client.post(auth_route, headers=f.access.target.headers | {"Idempotency-Key": key}, json=payload)
    assert second.status_code == 200, second.text
    second_body = second.json()
    assert second_body["authorization_id"] == first_body["authorization_id"]
    assert second_body["generation"] == 2
    assert second_body["upload_token"] != first_body["upload_token"]

    # Old token fails with 401.
    base_headers = {
        "Content-Type": "application/zip",
        "Content-Length": str(len(zip_bytes)),
        "Idempotency-Key": key,
        "X-Task-Assignment-Id": str(f.assignment),
    }
    stale_resp = await client.post(
        first_body["upload_path"],
        headers=base_headers | {"Authorization": f"SubmissionUpload {first_body['upload_token']}"},
        content=zip_bytes,
    )
    assert stale_resp.status_code == 401, stale_resp.text
    assert stale_resp.json()["error"]["code"] == "submission_upload_unauthorized"

    # New rotated token succeeds.
    fresh_resp = await client.post(
        second_body["upload_path"],
        headers=base_headers | {"Authorization": f"SubmissionUpload {second_body['upload_token']}"},
        content=zip_bytes,
    )
    assert fresh_resp.status_code == 202, fresh_resp.text
    assert len(calls) == 1 and not errors


async def test_expired_token_rejected_and_rotatable(
    admission_intake, tmp_path, monkeypatch,
):
    """Expired unused tokens fail with 401 without intake effects, and can be rotated."""
    from tests.artifacts.test_submission_foreground_command import configure_source_http
    from tests.test_trusted_intake import _archive

    f = admission_intake
    zip_bytes = _archive()
    digest = _sha256(zip_bytes)
    client, _settings, _errors, calls = await configure_source_http(
        f.factory, f.access.signed.client, tmp_path, monkeypatch, zip_bytes, "completed",
    )

    key = str(new_record_id())
    auth_route = f"/api/v1/tasks/{f.task}/submission-upload-authorizations"
    payload = {
        "assignment_id": str(f.assignment),
        "byte_count": len(zip_bytes),
        "sha256": digest,
    }
    issued = await client.post(auth_route, headers=f.access.target.headers | {"Idempotency-Key": key}, json=payload)
    assert issued.status_code == 200, issued.text
    body = issued.json()

    # Backdate issued_at and expires_at by 11 minutes in PostgreSQL.
    async with f.factory() as session:
        async with session.begin():
            await session.execute(
                text(
                    "UPDATE submission_upload_authorizations "
                    "SET issued_at = issued_at - interval '11 minutes', "
                    "expires_at = expires_at - interval '11 minutes' "
                    "WHERE id = :id"
                ),
                {"id": body["authorization_id"]},
            )

    expired_resp = await client.post(
        body["upload_path"],
        headers={
            "Authorization": f"SubmissionUpload {body['upload_token']}",
            "Content-Type": "application/zip",
            "Content-Length": str(len(zip_bytes)),
            "Idempotency-Key": key,
            "X-Task-Assignment-Id": str(f.assignment),
        },
        content=zip_bytes,
    )
    assert expired_resp.status_code == 401, expired_resp.text
    assert expired_resp.json()["error"]["code"] == "submission_upload_unauthorized"
    assert calls == []
    async with f.factory() as session:
        assert await session.scalar(select(func.count()).select_from(SubmissionIntakeOperation)) == 0

    # Rotating the expired unused token issues generation 2 which succeeds.
    rotated = await client.post(auth_route, headers=f.access.target.headers | {"Idempotency-Key": key}, json=payload)
    assert rotated.status_code == 200, rotated.text
    rot_body = rotated.json()
    assert rot_body["generation"] == 2
    ok_resp = await client.post(
        rot_body["upload_path"],
        headers={
            "Authorization": f"SubmissionUpload {rot_body['upload_token']}",
            "Content-Type": "application/zip",
            "Content-Length": str(len(zip_bytes)),
            "Idempotency-Key": key,
            "X-Task-Assignment-Id": str(f.assignment),
        },
        content=zip_bytes,
    )
    assert ok_resp.status_code == 202, ok_resp.text


async def test_byte_count_and_sha256_mismatch_rejected(
    admission_intake, tmp_path, monkeypatch,
):
    """Wrong Content-Length rejects pre-T1; same-length wrong SHA-256 fails with 422 and keeps token spent."""
    from tests.artifacts.test_submission_foreground_command import configure_source_http
    from tests.test_trusted_intake import _archive

    f = admission_intake
    zip_bytes = _archive()
    wrong_same_len = bytearray(zip_bytes)
    wrong_same_len[-1] ^= 0xFF
    wrong_bytes = bytes(wrong_same_len)
    assert len(wrong_bytes) == len(zip_bytes) and _sha256(wrong_bytes) != _sha256(zip_bytes)

    client, _settings, _errors, calls = await configure_source_http(
        f.factory, f.access.signed.client, tmp_path, monkeypatch, zip_bytes, "completed",
    )

    key = str(new_record_id())
    auth_route = f"/api/v1/tasks/{f.task}/submission-upload-authorizations"
    issued = await client.post(
        auth_route,
        headers=f.access.target.headers | {"Idempotency-Key": key},
        json={
            "assignment_id": str(f.assignment),
            "byte_count": len(zip_bytes),
            "sha256": _sha256(zip_bytes),
        },
    )
    assert issued.status_code == 200, issued.text
    body = issued.json()

    # Mismatched Content-Length rejected with 401 before consumption.
    bad_len = await client.post(
        body["upload_path"],
        headers={
            "Authorization": f"SubmissionUpload {body['upload_token']}",
            "Content-Type": "application/zip",
            "Content-Length": str(len(zip_bytes) - 1),
            "Idempotency-Key": key,
            "X-Task-Assignment-Id": str(f.assignment),
        },
        content=zip_bytes[:-1],
    )
    assert bad_len.status_code == 401, bad_len.text
    assert bad_len.json()["error"]["code"] == "submission_upload_unauthorized"

    # Same-length body with wrong SHA-256 consumes token in T1, fails at EOF with 422, no PRE runs.
    bad_hash = await client.post(
        body["upload_path"],
        headers={
            "Authorization": f"SubmissionUpload {body['upload_token']}",
            "Content-Type": "application/zip",
            "Content-Length": str(len(wrong_bytes)),
            "Idempotency-Key": key,
            "X-Task-Assignment-Id": str(f.assignment),
        },
        content=wrong_bytes,
    )
    assert bad_hash.status_code == 422, bad_hash.text
    assert bad_hash.json()["error"]["code"] == "submission_upload_content_mismatch"
    assert calls == []

    # Token remains permanently spent.
    async with f.factory() as session:
        stored = await session.get(SubmissionUploadAuthorization, body["authorization_id"])
        assert stored is not None and stored.consumed_at is not None
        op = await session.get(SubmissionIntakeOperation, stored.consumed_operation_id)
        assert op is not None and op.state == "failed" and op.failure_code == "submission_upload_content_mismatch"


def test_submission_upload_authorization_request_rejects_duplicate_finding_ids() -> None:
    """Duplicate finding_id values fail cleanly at the request schema boundary (422, not 500)."""
    import pytest
    from pydantic import ValidationError

    from app.modules.artifacts.api.submission_upload_authorization import (
        SubmissionUploadAuthorizationRequest,
    )

    finding_id = new_record_id()
    with pytest.raises(ValidationError, match="duplicate finding_id"):
        SubmissionUploadAuthorizationRequest(
            assignment_id=new_record_id(),
            byte_count=128,
            sha256="sha256:" + ("a" * 64),
            finding_responses=(
                {"finding_id": finding_id, "response_text": "first"},
                {"finding_id": finding_id, "response_text": "duplicate"},
            ),
        )
