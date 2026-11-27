"""Exact HTTP command metadata for the single raw-ZIP submission mutation."""
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import NoReturn
from uuid import UUID

from starlette.datastructures import Headers
from starlette.requests import Request

from app.core.api_controls import StructuredHTTPException
from app.core.api_validation import ApiViolation
from app.modules.artifacts.api.submission_archive import MAXIMUM_SUBMISSION_ZIP_BYTES
from app.modules.artifacts.api.submission_intake import (
    MAXIMUM_INGRESS_CHUNK_BYTES, MAXIMUM_SUBMISSION_FEEDBACK_BYTES, SubmissionIntakeMetadata,
)


@dataclass(frozen=True, slots=True)
class SubmissionIntakeHeaders:
    metadata: SubmissionIntakeMetadata
    idempotency_key: UUID
    declared_raw_bytes: int | None


_PACKET_HEADERS = (
    "x-task-assignment-id", "idempotency-key", "x-submission-feedback",
    "content-type", "content-encoding", "content-length", "transfer-encoding",
)


def _reject(code: str, status_code: int, header: str, message: str) -> NoReturn:
    """Raise a structured public intake error without reading request bytes."""
    raise StructuredHTTPException(status_code=status_code, detail=message,
                                  error_code=code, error_message=message,
                                  violations=(ApiViolation(path=("header", header), code=code, message=message),))


def submission_intake_headers(request: Request, task_id: UUID) -> SubmissionIntakeHeaders:
    """Parse once without reading, trimming or otherwise rewriting packet bytes."""
    # Count and select from the same case-insensitive raw collection. ASGI
    # servers normally lowercase names, but an intermediary must not be able
    # to hide a second selector from the ambiguity check by preserving case.
    headers = Headers(raw=[(name.lower(), value) for name, value in request.scope["headers"]])
    for name in _PACKET_HEADERS:
        if len(headers.getlist(name)) > 1:
            _reject("submission_packet_invalid", 422, name, f"Send exactly one {name} header.")

    def required_uuid(name: str) -> UUID:
        value = headers.get(name)
        if value is None:
            _reject("submission_packet_invalid", 422, name, f"Supply the required {name} header.")
        try:
            return UUID(value)
        except ValueError:
            _reject("submission_packet_invalid", 422, name, f"Use a UUID for {name}.")

    assignment_id = required_uuid("x-task-assignment-id")
    key = required_uuid("idempotency-key")
    if headers.get("content-type", "").strip().lower() != "application/zip":
        _reject("submission_media_type_unsupported", 415, "content-type", "Send the ZIP as application/zip.")
    if headers.get("content-encoding", "identity").strip().lower() != "identity":
        _reject("submission_media_type_unsupported", 415, "content-encoding", "Send the original ZIP without content encoding.")
    length, transfer = headers.get("content-length"), headers.get("transfer-encoding")
    if transfer is not None and (length is not None or transfer.strip().lower() != "chunked"):
        _reject("submission_packet_invalid", 422, "transfer-encoding", "Use chunked transfer without Content-Length, or supply Content-Length alone.")
    declared = None
    if length is not None:
        if not length or len(length) > 20 or any(char not in "0123456789" for char in length):
            _reject("submission_packet_invalid", 422, "content-length", "Supply the ZIP byte count as a positive decimal integer.")
        declared = int(length)
        if declared > MAXIMUM_SUBMISSION_ZIP_BYTES:
            _reject("submission_archive_limit_exceeded", 413, "content-length", f"Upload a ZIP of at most {MAXIMUM_SUBMISSION_ZIP_BYTES} bytes.")
        if declared == 0:
            _reject("submission_packet_invalid", 422, "content-length", "Upload a nonempty ZIP.")
    try:
        metadata = SubmissionIntakeMetadata(
            task_id=task_id, assignment_id=assignment_id, feedback=headers.get("x-submission-feedback"),
        )
    except ValueError:
        _reject("submission_packet_invalid", 422, "x-submission-feedback",
                f"Feedback accepts up to {MAXIMUM_SUBMISSION_FEEDBACK_BYTES} printable ASCII bytes "
                "without leading or trailing whitespace")
    return SubmissionIntakeHeaders(metadata, key, declared)


async def submission_intake_body(request: Request) -> AsyncIterator[bytes]:
    """Adapt arbitrary ASGI frames to bounded owner chunks without reading ahead."""
    async for frame in request.stream():
        for start in range(0, len(frame), MAXIMUM_INGRESS_CHUNK_BYTES):
            yield frame[start:start + MAXIMUM_INGRESS_CHUNK_BYTES]
