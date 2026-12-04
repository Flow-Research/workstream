"""Raw-ZIP contributor submission and single-use upload authorization routes."""
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials

from app.adapters.artifacts import (
    ConfiguredSubmissionCommand,
    ConfiguredUploadCredentialSubmissionCommand,
    get_submission_operation_reader,
    get_submission_upload_authorization_command,
)
from sqlalchemy import text
from app.api.deps.api_controls import (
    enforce_admin_mutation_rate_limit,
    enforce_submission_upload_authorization_rate_limit,
)
from app.api.deps.auth import (
    bearer_scheme,
    get_application_auth_verifier,
    unauthorized,
)
from app.api.deps.authorization import _authorization_context, resolve_authorization_actor
from app.api.deps.rate_controls import get_rate_control_service
from app.api.submission_intake import (
    SubmissionIntakeHeaders,
    parse_submission_authorization_header,
    submission_intake_body,
    submission_intake_headers,
)
from app.core.api_controls import StructuredHTTPException, error_response, request_ids
from app.db.session import get_session_factory
from app.interfaces.auth import (
    AuthVerificationError,
    AuthVerificationUnavailableError,
    AuthVerifier,
)
from app.modules.artifacts.api.submission_command import (
    SubmissionAcceptedResponse,
    SubmissionOperationReader,
    SubmissionOperationResponse,
    SubmissionOperationSelector,
)
from app.modules.artifacts.api.submission_intake import SubmissionIntakeFailure
from app.modules.artifacts.api.submission_upload_authorization import (
    SubmissionUploadAuthorizationCommand,
    SubmissionUploadAuthorizationRequest,
    SubmissionUploadAuthorizationResponse,
)
from app.modules.authorization.api.submission_upload_authorization import UPLOAD_TOKEN_SCHEME

router = APIRouter(tags=["tasks"])

_HEADER_PARAMETERS = [
    {"name": name, "in": "header", "required": required, "schema": schema}
    for name, required, schema in (
        ("Idempotency-Key", True, {"type": "string", "format": "uuid"}),
        ("X-Task-Assignment-Id", True, {"type": "string", "format": "uuid"}),
        ("X-Submission-Feedback", False, {"type": "string", "maxLength": 4096,
         "description": "Optional project feedback. Printable ASCII without leading or trailing whitespace."}),
    )
]


_FAILURE_MESSAGES = {
    "submission_unavailable": "Submission unavailable",
    "submission_packet_invalid": "The submitted ZIP or request was invalid",
    "submission_archive_limit_exceeded": "The ZIP exceeds the permitted archive limits",
    "submission_upload_timeout": "The ZIP upload timed out",
    "submission_pre_timeout": "The ZIP uploaded, but pre-submission checks timed out. No Submission was created. Retry this assignment with a new idempotency key.",
    "submission_capacity_exceeded": "Submission processing is at capacity. Try again later.",
    "submission_infrastructure_unavailable": "Submission processing is temporarily unavailable",
    "submission_outcome_unknown": "Check the original submission operation or retry with the same idempotency key",
    "submission_operation_in_progress": "This assignment already has a submission in progress",
    "submission_idempotency_conflict": "This idempotency key was used with different submission inputs",
    "submission_upload_unauthorized": "Submission upload authorization is invalid",
    "submission_upload_content_mismatch": "The uploaded ZIP does not match the authorized byte count and SHA-256",
    "submission_upload_binding_conflict": "This idempotency key is already bound to different submission upload metadata",
    "submission_operation_exists": "A submission operation already exists for this idempotency key",
    "submission_upload_authorization_limit": "This assignment has reached its submission upload authorization limit",
    "pre_submission_checker_failed": "The ZIP did not pass the pre-submission checks",
    "revision_deadline_expired": "Your assignment expired. Reclaim the task if it is still available.",
    "revision_limit_reached": "Your assignment has reached its revision limit",
    "revision_context_blocked": "This assignment is waiting for its revision requirements",
    "revision_context_changed": "The revision requirements or terms changed. Read your assignment before submitting again.",
    "task_submission_predecessor_changed": "The assignment's current revision changed. Read your assignment before submitting again.",
}


def _failure_status(code: str) -> int:
    """Map a closed submission failure code to its public HTTP status."""
    if code == "submission_upload_unauthorized":
        return 401
    if code == "submission_unavailable":
        return 404
    if code == "submission_archive_limit_exceeded":
        return 413
    if code == "submission_upload_timeout":
        return 408
    if code == "submission_pre_timeout":
        return 504
    if code in {"submission_capacity_exceeded", "submission_upload_authorization_limit"}:
        return 429
    if code in {
        "submission_packet_invalid",
        "pre_submission_checker_failed",
        "submission_upload_content_mismatch",
    }:
        return 422
    if code in {"submission_infrastructure_unavailable", "submission_outcome_unknown"}:
        return 503
    return 409


@dataclass(frozen=True, slots=True)
class _SubmissionDispatch:
    """Resolved discriminated dispatch for Flow Bearer or single-use SubmissionUpload."""

    credential_mode: bool
    command: ConfiguredSubmissionCommand | ConfiguredUploadCredentialSubmissionCommand
    actor_profile_id: UUID | None = None
    identity_link_id: UUID | None = None


async def _get_submission_dispatch(
    request: Request,
    _bearer_openapi: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    verifier: Annotated[AuthVerifier, Depends(get_application_auth_verifier)],
    rate_control: Annotated[object, Depends(get_rate_control_service)],
) -> _SubmissionDispatch:
    """Select exactly one authentication mode without fabricating Flow identity."""
    mode, credential = parse_submission_authorization_header(request)
    request_id, correlation_id = (UUID(value) for value in request_ids(request))
    if mode == "submission_upload":
        return _SubmissionDispatch(
            credential_mode=True,
            command=ConfiguredUploadCredentialSubmissionCommand(
                settings=request.app.state.settings,
                sessions=get_session_factory(),
                parsed_token=credential,
                request_id=request_id,
                correlation_id=correlation_id,
            ),
        )
    try:
        verified = await verifier.verify(credential)
    except AuthVerificationUnavailableError as exc:
        raise StructuredHTTPException(
            status_code=503,
            detail="Identity verification unavailable",
            error_code="auth_unavailable",
            error_message="Identity verification unavailable",
            retryable=True,
        ) from exc
    except AuthVerificationError as exc:
        raise unauthorized("Invalid bearer token", error_code="invalid_token") from exc
    async with get_session_factory()() as session:
        resolved = await resolve_authorization_actor(request, verified, session, rate_control)
    await enforce_admin_mutation_rate_limit(
        request=request, result=verified, service=rate_control,
    )
    context = _authorization_context(resolved, request_id, correlation_id)
    return _SubmissionDispatch(
        credential_mode=False,
        command=ConfiguredSubmissionCommand(
            settings=request.app.state.settings,
            sessions=get_session_factory(),
            context=context,
        ),
        actor_profile_id=context.actor_profile_id,
        identity_link_id=context.identity_link_id,
    )


@router.post(
    "/tasks/{task_id}/submission-upload-authorizations",
    response_model=SubmissionUploadAuthorizationResponse,
    status_code=200,
    openapi_extra={"x-workstream-action-id": "submission.upload_authorize"},
    responses={
        401: {"description": "Flow authentication required"},
        404: {"description": "Task or contributor authority unavailable"},
        409: {"description": "Idempotency key binding conflict, existing operation, or revision conflict"},
        413: {"description": "Declared ZIP size exceeds the locked project archive limit"},
        422: {"description": "Invalid upload authorization metadata or Idempotency-Key"},
        429: {"description": "Subject rate limit or assignment issuance budget exhausted"},
        503: {"description": "Infrastructure or rate limiter unavailable"},
    },
)
async def authorize_submission_upload(
    task_id: UUID,
    payload: SubmissionUploadAuthorizationRequest,
    request: Request,
    response: Response,
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
    _rate_limit: Annotated[None, Depends(enforce_submission_upload_authorization_rate_limit)],
    command: Annotated[
        SubmissionUploadAuthorizationCommand,
        Depends(get_submission_upload_authorization_command),
    ],
) -> SubmissionUploadAuthorizationResponse | JSONResponse:
    """Issue or rotate a single-use upload credential bound to one exact submission attempt."""
    try:
        result = await command.authorize(
            task_id=task_id,
            idempotency_key=idempotency_key,
            payload=payload,
        )
    except SubmissionIntakeFailure as exc:
        details = None
        if exc.code == "submission_operation_exists":
            details = {
                "next_action": "read_submission_operation",
                "task_id": str(task_id),
                "idempotency_key": str(idempotency_key),
            }
        err = error_response(
            request,
            status_code=_failure_status(exc.code),
            code=exc.code,
            message=_FAILURE_MESSAGES.get(exc.code, "Submission upload authorization unavailable"),
            details=details,
            retryable=exc.code == "submission_infrastructure_unavailable",
        )
        err.headers["Cache-Control"] = "no-store"
        return err
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post(
    "/tasks/{task_id}/submissions", response_model=SubmissionAcceptedResponse, status_code=202,
    openapi_extra={
        "x-workstream-action-id": "submission.create",
        "parameters": _HEADER_PARAMETERS,
        "requestBody": {"required": True, "content": {
            "application/zip": {"schema": {"type": "string", "format": "binary"}},
        }},
    },
    responses={
        401: {"description": "Bearer or single-use SubmissionUpload credential invalid"},
        404: {"description": "Task or contributor authority unavailable"},
        408: {"description": "Upload idle or total deadline expired"},
        409: {"description": "Operation, idempotency or governed revision conflict"},
        413: {"description": "Raw ZIP exceeds the permitted limit"},
        415: {"description": "Unsupported media type or content encoding"},
        422: {"description": "Invalid packet, content mismatch, or bounded pre-submission QC feedback"},
        429: {"description": "Submission capacity exhausted"},
        503: {"description": "Infrastructure unavailable or acceptance outcome unknown"},
        504: {"description": "Pre-submission deadline expired and the operation durably ended"},
    },
)
async def submit_source(
    task_id: UUID,
    request: Request,
    headers: Annotated[SubmissionIntakeHeaders, Depends(submission_intake_headers)],
    dispatch: Annotated[_SubmissionDispatch, Depends(_get_submission_dispatch)],
) -> SubmissionAcceptedResponse | JSONResponse:
    """Acknowledge only committed acceptance, with no fabricated T5 identifiers."""
    try:
        if dispatch.credential_mode:
            assert isinstance(dispatch.command, ConfiguredUploadCredentialSubmissionCommand)
            if headers.declared_raw_bytes is None:
                raise StructuredHTTPException(
                    status_code=422,
                    detail="SubmissionUpload requests require an exact Content-Length header without Transfer-Encoding.",
                    error_code="submission_packet_invalid",
                    error_message="SubmissionUpload requests require an exact Content-Length header without Transfer-Encoding.",
                )
            receipt = await dispatch.command.submit(
                headers.metadata,
                submission_intake_body(request),
                idempotency_key=headers.idempotency_key,
                declared_raw_bytes=headers.declared_raw_bytes,
            )
        else:
            assert isinstance(dispatch.command, ConfiguredSubmissionCommand)
            assert dispatch.actor_profile_id is not None and dispatch.identity_link_id is not None
            metadata = headers.metadata
            declared_raw_bytes = headers.declared_raw_bytes
            chunks = submission_intake_body(request)
            multipart_form = None
            if headers.is_multipart:
                import json as _json
                from starlette.datastructures import UploadFile as _UploadFile
                from app.modules.artifacts.api.submission_intake import (
                    MAXIMUM_INGRESS_CHUNK_BYTES,
                    SubmissionFindingResponseInput,
                    SubmissionIntakeMetadata,
                )

                raw_cl = request.headers.get("content-length")
                if raw_cl is not None:
                    try:
                        declared_cl = int(raw_cl.strip())
                    except ValueError:
                        declared_cl = -1
                    max_multipart_bytes = request.app.state.settings.artifact_maximum_bytes + 524_288
                    if declared_cl > max_multipart_bytes:
                        raise SubmissionIntakeFailure("submission_archive_limit_exceeded")
                async with get_session_factory()() as precheck_session:
                    has_active_assignment = await precheck_session.scalar(
                        text(
                            "SELECT 1 FROM public.task_assignments "
                            "WHERE id = :aid AND task_id = :tid AND contributor_id = :cid "
                            "AND status = 'active' LIMIT 1"
                        ),
                        {
                            "aid": str(metadata.assignment_id),
                            "tid": str(task_id),
                            "cid": str(dispatch.actor_profile_id),
                        },
                    )
                if has_active_assignment is None:
                    raise SubmissionIntakeFailure("submission_unavailable")

                form = await request.form()
                multipart_form = form
                try:
                    bundle = form.get("bundle")
                    if not isinstance(bundle, _UploadFile):
                        raise StructuredHTTPException(
                            status_code=422,
                            detail="Multipart submission requires a 'bundle' ZIP file part.",
                            error_code="submission_packet_invalid",
                            error_message="Multipart submission requires a 'bundle' ZIP file part.",
                        )
                    raw_responses = form.get("finding_responses")
                    parsed_responses: tuple[SubmissionFindingResponseInput, ...] = ()
                    if raw_responses is not None:
                        if isinstance(raw_responses, _UploadFile):
                            raw_bytes = await raw_responses.read(262_145)
                            if len(raw_bytes) > 262_144:
                                raise StructuredHTTPException(
                                    status_code=413,
                                    detail="finding_responses exceeds 256 KiB limit.",
                                    error_code="submission_packet_invalid",
                                    error_message="finding_responses exceeds 256 KiB limit.",
                                )
                            raw_text = raw_bytes.decode("utf-8")
                        else:
                            raw_text = str(raw_responses)
                            if len(raw_text.encode("utf-8")) > 262_144:
                                raise StructuredHTTPException(
                                    status_code=413,
                                    detail="finding_responses exceeds 256 KiB limit.",
                                    error_code="submission_packet_invalid",
                                    error_message="finding_responses exceeds 256 KiB limit.",
                                )
                        try:
                            decoded = _json.loads(raw_text)
                            if not isinstance(decoded, list):
                                raise ValueError("finding_responses must be a JSON array")
                            parsed_responses = tuple(
                                SubmissionFindingResponseInput.model_validate(item) for item in decoded
                            )
                        except (ValueError, UnicodeDecodeError) as exc:
                            raise StructuredHTTPException(
                                status_code=422,
                                detail=f"Invalid finding_responses JSON: {exc}",
                                error_code="submission_packet_invalid",
                                error_message="Invalid finding_responses JSON payload.",
                            ) from exc
                    try:
                        metadata = SubmissionIntakeMetadata(
                            task_id=metadata.task_id,
                            assignment_id=metadata.assignment_id,
                            feedback=metadata.feedback,
                            finding_responses=parsed_responses,
                        )
                    except ValueError as exc:
                        raise StructuredHTTPException(
                            status_code=422,
                            detail=str(exc),
                            error_code="submission_packet_invalid",
                            error_message="Invalid finding_responses payload.",
                        ) from exc
                    declared_raw_bytes = bundle.size

                    async def _multipart_chunks():
                        while True:
                            chunk = await bundle.read(MAXIMUM_INGRESS_CHUNK_BYTES)
                            if not chunk:
                                break
                            yield chunk

                    chunks = _multipart_chunks()
                except Exception:
                    await form.close()
                    multipart_form = None
                    raise
            try:
                receipt = await dispatch.command.submit(
                    metadata,
                    chunks,
                    actor_id=dispatch.actor_profile_id,
                    identity_link_id=dispatch.identity_link_id,
                    idempotency_key=headers.idempotency_key,
                    declared_raw_bytes=declared_raw_bytes,
                )
            finally:
                if multipart_form is not None:
                    await multipart_form.close()
    except SubmissionIntakeFailure as exc:
        details = None
        if exc.code == "pre_submission_checker_failed":
            details = {"status": "failed", "eligible_to_submit": False, "results": exc.pre_submission_results or []}
        elif exc.code == "submission_pre_timeout":
            details = {"next_action": "retry_new_key_after_terminal"}
        message = _FAILURE_MESSAGES.get(exc.code, "Submission could not be completed")
        if dispatch.credential_mode and exc.code == "submission_outcome_unknown":
            message = "Check the original submission operation using the original task and idempotency key"
        err = error_response(
            request,
            status_code=_failure_status(exc.code),
            code=exc.code,
            message=message,
            details=details,
            retryable=exc.code in {
                "submission_capacity_exceeded",
                "submission_infrastructure_unavailable",
                "submission_outcome_unknown",
                "submission_pre_timeout",
            },
        )
        if exc.code == "submission_upload_unauthorized":
            err.headers["WWW-Authenticate"] = UPLOAD_TOKEN_SCHEME
            err.headers["Cache-Control"] = "no-store"
        return err
    return SubmissionAcceptedResponse.model_validate(receipt)


@router.get(
    "/tasks/{task_id}/submission-operations", response_model=SubmissionOperationResponse,
    openapi_extra={
        "x-workstream-action-id": "task.submission_operation.read",
        "x-workstream-management-action-id": "project.task.submission_operation.read",
    },
    responses={404: {"description": "Operation or current read authority unavailable"},
               422: {"description": "Exactly one operation UUID or actor-scoped idempotency key is required"},
               503: {"description": "Stored operation progress cannot be verified"}},
)
async def read_submission_operation(
    task_id: UUID, request: Request,
    selector: Annotated[SubmissionOperationSelector, Query()],
    reader: Annotated[SubmissionOperationReader, Depends(get_submission_operation_reader)],
) -> SubmissionOperationResponse | JSONResponse:
    """Read this operation's own evidence under current contributor or management authority."""
    try:
        return await reader.read(task_id, selector)
    except SubmissionIntakeFailure as exc:
        return error_response(request, status_code=_failure_status(exc.code), code=exc.code,
            message=_FAILURE_MESSAGES.get(exc.code, "Submission progress could not be read."),
            retryable=exc.code == "submission_infrastructure_unavailable")
