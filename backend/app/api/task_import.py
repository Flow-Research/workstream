"""Public corrections for TASK documents at either HTTP intake boundary."""

from pydantic import ValidationError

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
