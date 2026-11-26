"""Public corrections for TASK documents at either HTTP intake boundary."""

from pydantic import ValidationError

from app.core.api_controls import StructuredHTTPException
from app.modules.artifacts.api.task_import_source import TaskImportSourceError
from app.core.api_validation import ApiViolation, MAX_VIOLATIONS, validation_violations
from app.modules.tasks.api.task_import import TaskImportDocument


def task_import_violations(exc: ValueError) -> tuple[tuple[ApiViolation, ...], bool]:
    """Keep declared item paths and trusted rule messages without reflecting input."""
    if not isinstance(exc, ValidationError):
        return (ApiViolation(path=("body",), code="invalid_json",
            message="Send bounded UTF-8 JSON with unique object keys and finite numbers."),), False
    errors = exc.errors(include_input=False, include_context=False, include_url=False)
    violations = validation_violations(errors, model=TaskImportDocument)
    return tuple(
        ApiViolation(path=violation.path, code="duplicate_external_task_id",
                     message="Use a different external identifier; another item in this upload uses the same one.")
        if error["type"] == "duplicate_external_task_id" else violation
        for error, violation in zip(errors, violations)
    ), len(errors) > MAX_VIOLATIONS

def task_import_source_error(exc: TaskImportSourceError) -> StructuredHTTPException:
    """Translate storage outcomes without exposing provider or authorization internals."""
    messages = {
        "task_import_source_not_found": "The task import source could not be found in this project.",
        "task_import_source_authority_denied": "You need task management access to import tasks in this project.",
        "task_import_original_upload_required": "Retry with the original JSON file and key to finish the interrupted upload.",
        "task_import_source_unverified": "The upload has not finished verification. Check its status before downloading.",
        "task_import_source_custody_invalid": "The stored upload could not be verified. Contact your operator.",
        "task_import_source_conflict": "The stored upload conflicts with the request. Check the original file and key.",
        "task_import_source_limit_exceeded": "The upload exceeds the available storage allowance. Contact your operator.",
        "task_import_source_bytes_unavailable": "The original file could not be read. Retry the download later.",
        "task_import_source_service_unavailable": "The storage service could not complete its operation. Ask your operator to check service access.",
    }
    return StructuredHTTPException(
        status_code=exc.status_code, detail=exc.code, error_code=exc.code,
        error_message=messages.get(exc.code, "Storage is temporarily unavailable. Retry the original request with the same key."),
        retryable=exc.status_code == 503,
    )
