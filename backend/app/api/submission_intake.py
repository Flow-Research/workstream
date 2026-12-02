"""Exact HTTP command metadata for the single raw-ZIP submission mutation."""
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal, NoReturn
from uuid import UUID

from starlette.datastructures import Headers
from starlette.requests import Request

from app.core.api_controls import StructuredHTTPException
from app.core.api_validation import ApiViolation
from app.modules.artifacts.api.submission_archive import MAXIMUM_SUBMISSION_ZIP_BYTES
from app.modules.artifacts.api.submission_intake import (
    MAXIMUM_INGRESS_CHUNK_BYTES, MAXIMUM_SUBMISSION_FEEDBACK_BYTES, SubmissionIntakeMetadata,
)
from app.modules.authorization.api.submission_upload_authorization import (
    ParsedUploadToken,
    UPLOAD_TOKEN_SCHEME,
    parse_upload_token,
)


@dataclass(frozen=True, slots=True)
class SubmissionIntakeHeaders:
    metadata: SubmissionIntakeMetadata
    idempotency_key: UUID
    declared_raw_bytes: int | None
    is_multipart: bool = False


_PACKET_HEADERS = (
    "x-task-assignment-id", "idempotency-key", "x-submission-feedback",
    "content-type", "content-encoding", "content-length", "transfer-encoding",
)


def parse_submission_authorization_header(
    request: Request,
) -> tuple[Literal["bearer"], str] | tuple[Literal["submission_upload"], ParsedUploadToken]:
    """Select exactly one authentication mode without fallback between schemes."""
    headers = Headers(raw=[(name.lower(), value) for name, value in request.scope["headers"]])
    values = headers.getlist("authorization")
    if len(values) == 0:
        raise StructuredHTTPException(
            status_code=401,
            detail="Missing bearer token",
            error_code="missing_token",
            error_message="Missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if len(values) > 1:
        raise StructuredHTTPException(
            status_code=401,
            detail="Send exactly one Authorization header",
            error_code="invalid_token",
            error_message="Send exactly one Authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )
    parts = values[0].strip().split(None, 1)
    if len(parts) != 2 or not parts[1].strip():
        raise StructuredHTTPException(
            status_code=401,
            detail="Invalid authorization header",
            error_code="invalid_token",
            error_message="Invalid authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )
    scheme, credentials = parts[0].lower(), parts[1].strip()
    if scheme == "bearer":
        return "bearer", credentials
    if scheme == UPLOAD_TOKEN_SCHEME.lower():
        parsed = parse_upload_token(credentials)
        if parsed is None:
            raise StructuredHTTPException(
                status_code=401,
                detail="Submission upload authorization is invalid",
                error_code="submission_upload_unauthorized",
                error_message="Submission upload authorization is invalid",
                headers={
                    "WWW-Authenticate": UPLOAD_TOKEN_SCHEME,
                    "Cache-Control": "no-store",
                },
            )
        return "submission_upload", parsed
    raise StructuredHTTPException(
        status_code=401,
        detail="Unsupported authorization scheme",
        error_code="invalid_token",
        error_message="Unsupported authorization scheme",
        headers={"WWW-Authenticate": "Bearer"},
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
    content_type = headers.get("content-type", "").strip().lower()
    is_multipart = content_type.startswith("multipart/form-data")
    if content_type != "application/zip" and not is_multipart:
        _reject(
            "submission_media_type_unsupported",
            415,
            "content-type",
            "Send the ZIP as application/zip or multipart/form-data.",
        )
    if headers.get("content-encoding", "identity").strip().lower() != "identity":
        _reject("submission_media_type_unsupported", 415, "content-encoding", "Send the original ZIP without content encoding.")
    auth_parts = headers.get("authorization", "").strip().split(None, 1)
    is_upload_credential = (
        len(auth_parts) == 2 and auth_parts[0].lower() == UPLOAD_TOKEN_SCHEME.lower()
    )
    if is_upload_credential and is_multipart:
        _reject(
            "submission_media_type_unsupported",
            415,
            "content-type",
            "SubmissionUpload requests must send application/zip; pass finding_responses during upload authorization.",
        )
    length, transfer = headers.get("content-length"), headers.get("transfer-encoding")
    if is_upload_credential and (transfer is not None or length is None):
        _reject(
            "submission_packet_invalid",
            422,
            "transfer-encoding" if transfer is not None else "content-length",
            "SubmissionUpload requests require an exact Content-Length header without Transfer-Encoding.",
        )
    if transfer is not None and (length is not None or transfer.strip().lower() != "chunked"):
        _reject("submission_packet_invalid", 422, "transfer-encoding", "Use chunked transfer without Content-Length, or supply Content-Length alone.")
    if is_multipart and length is None:
        _reject("submission_packet_invalid", 422, "content-length", "Multipart submissions require an exact Content-Length header.")
    declared = None
    if length is not None:
        if not length or len(length) > 20 or any(char not in "0123456789" for char in length):
            _reject("submission_packet_invalid", 422, "content-length", "Supply the ZIP byte count as a positive decimal integer.")
        raw_len = int(length)
        max_allowed = (
            MAXIMUM_SUBMISSION_ZIP_BYTES + 1_048_576
            if is_multipart
            else MAXIMUM_SUBMISSION_ZIP_BYTES
        )
        if raw_len > max_allowed:
            _reject("submission_archive_limit_exceeded", 413, "content-length", f"Upload a ZIP of at most {MAXIMUM_SUBMISSION_ZIP_BYTES} bytes.")
        if raw_len == 0:
            _reject("submission_packet_invalid", 422, "content-length", "Upload a nonempty ZIP.")
        if not is_multipart:
            declared = raw_len
    try:
        metadata = SubmissionIntakeMetadata(
            task_id=task_id, assignment_id=assignment_id, feedback=headers.get("x-submission-feedback"),
        )
    except ValueError:
        _reject("submission_packet_invalid", 422, "x-submission-feedback",
                f"Feedback accepts up to {MAXIMUM_SUBMISSION_FEEDBACK_BYTES} printable ASCII bytes "
                "without leading or trailing whitespace")
    return SubmissionIntakeHeaders(metadata, key, declared, is_multipart=is_multipart)


async def submission_intake_body(request: Request) -> AsyncIterator[bytes]:
    """Adapt arbitrary ASGI frames to bounded owner chunks without reading ahead."""
    async for frame in request.stream():
        for start in range(0, len(frame), MAXIMUM_INGRESS_CHUNK_BYTES):
            yield frame[start:start + MAXIMUM_INGRESS_CHUNK_BYTES]
