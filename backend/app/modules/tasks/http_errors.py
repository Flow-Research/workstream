"""One TASK error projection for single and all-member HTTP commands."""

from app.core.api_controls import StructuredHTTPException
from app.core.api_validation import ApiViolation
from app.modules.tasks.service import TaskServiceError


def task_http_error(exc: TaskServiceError) -> StructuredHTTPException:
    """Expose owner-declared classifications, never arbitrary exception text."""
    stored_task = getattr(exc, "field_context", "request") == "task"
    violations = tuple(ApiViolation(
        path=("task" if stored_task else "body", field), code="required_nonempty",
        message=("Edit this field on the draft task before publishing."
                 if stored_task else "Provide a non-empty value for this field."),
    ) for field in getattr(exc, "fields", ()) if field in {"title", "description", "reason"})
    return StructuredHTTPException(
        status_code=exc.status_code, detail=exc.code,
        error_code=exc.code, error_message=exc.message,
        violations=violations, retryable=getattr(exc, "retryable", False),
    )
