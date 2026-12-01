"""Native immutable import membership; these facts never grant Task authority."""

from dataclasses import dataclass
from uuid import UUID


class TaskImportBatchError(RuntimeError):
    """A controlled batch outcome with bounded document-row diagnostics."""

    def __init__(self, code: str, status_code: int, row_indexes: tuple[int, ...] = ()):
        self.code, self.status_code, self.row_indexes = code, status_code, row_indexes
        self.message = {
            "task_import_source_limit_exceeded": "Reduce the task JSON to the documented upload limit.",
            "task_import_external_id_conflict": "Use unique external task identifiers for the indicated items.",
            "task_import_idempotency_mismatch": "This key belongs to different import inputs. Recover the original batch before starting a different import.",
            "task_import_batch_not_found": "Task batch unavailable. Check the project and batch identifiers.",
            "task_batch_transition_custody_invalid": "The saved publication does not match the batch. Ask an operator to investigate before retrying.",
        }.get(code, "The stored task import cannot be verified. Ask an operator to investigate before retrying.")
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class TaskImportMemberIdentity:
    """One actual ordered native row and its original canonical CREATE custody."""

    member_id: UUID
    task_id: UUID
    row_index: int
    external_task_id: str | None
    row_digest: str
    create_idempotency_key: UUID
    task_command_receipt_id: UUID
    authorization_decision_id: UUID
