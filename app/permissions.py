from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal


Role = Literal["teen", "parent", "coach"]
ErrorCode = Literal[
    "forbidden",
    "not_found",
    "invalid_request",
    "needs_clarification",
]

IDENTITY_SOURCES: tuple[tuple[Role, str, str], ...] = (
    ("teen", "students", "student_id"),
    ("parent", "parents", "parent_id"),
    ("coach", "coaches", "coach_id"),
)


class ToolError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def to_response(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
            },
        }


class IdentityDataError(RuntimeError):
    """Raised when identity records cannot be safely used for authorization."""


@dataclass(frozen=True)
class Caller:
    caller_id: str
    role: Role


def _records(data: Mapping[str, Any], collection: str) -> list[Mapping[str, Any]]:
    records = data.get(collection)
    if not isinstance(records, list) or any(
        not isinstance(record, Mapping) for record in records
    ):
        raise IdentityDataError("Identity records are unavailable.")
    return records


def _matching_records(
    records: list[Mapping[str, Any]], id_field: str, identifier: str
) -> list[Mapping[str, Any]]:
    return [record for record in records if record.get(id_field) == identifier]


def _contains_link(record: Mapping[str, Any], field: str, identifier: str) -> bool:
    links = record.get(field)
    return isinstance(links, list) and identifier in links


def _verified_caller(caller: Caller, data: Mapping[str, Any]) -> Caller:
    if not isinstance(caller, Caller):
        raise ToolError("invalid_request", "Caller must be authenticated.")
    return authenticate_caller(caller.caller_id, caller.role, data)


def authenticate_caller(
    caller_id: object,
    role: object,
    data: Mapping[str, Any],
) -> Caller:
    if (
        not isinstance(caller_id, str)
        or not caller_id
        or caller_id != caller_id.strip()
    ):
        raise ToolError("invalid_request", "caller_id must be a non-empty string.")

    if not isinstance(role, str) or role not in ("teen", "parent", "coach"):
        raise ToolError(
            "invalid_request",
            "role must be one of: teen, parent, coach.",
        )

    matches: list[Role] = []
    for actual_role, collection, id_field in IDENTITY_SOURCES:
        records = _records(data, collection)
        matches.extend(
            actual_role
            for _ in _matching_records(records, id_field, caller_id)
        )

    if len(matches) != 1 or matches[0] != role:
        raise ToolError("forbidden", "Caller is not authorized.")

    return Caller(caller_id=caller_id, role=matches[0])


def _is_linked_student(
    caller: Caller,
    student: Mapping[str, Any],
    data: Mapping[str, Any],
) -> bool:
    student_id = student.get("student_id")

    if caller.role == "teen":
        return caller.caller_id == student_id

    if caller.role == "parent":
        parents = _matching_records(
            _records(data, "parents"), "parent_id", caller.caller_id
        )
        return (
            len(parents) == 1
            and _contains_link(parents[0], "student_ids", student_id)
            and _contains_link(student, "parent_ids", caller.caller_id)
        )

    coaches = _matching_records(
        _records(data, "coaches"), "coach_id", caller.caller_id
    )
    return (
        len(coaches) == 1
        and student.get("coach_id") == caller.caller_id
        and _contains_link(coaches[0], "student_ids", student_id)
    )


def authorize_student_access(
    caller: Caller,
    student_id: object,
    data: Mapping[str, Any],
) -> None:
    caller = _verified_caller(caller, data)
    if (
        not isinstance(student_id, str)
        or not student_id
        or student_id != student_id.strip()
    ):
        raise ToolError("invalid_request", "student_id must be a non-empty string.")

    students = _matching_records(
        _records(data, "students"), "student_id", student_id
    )
    if not students:
        raise ToolError("not_found", "Student not found.")
    if len(students) != 1 or not _is_linked_student(caller, students[0], data):
        raise ToolError(
            "forbidden",
            "Caller is not authorized to access this student.",
        )


def accessible_student_ids(
    caller: Caller,
    data: Mapping[str, Any],
) -> frozenset[str]:
    caller = _verified_caller(caller, data)

    return frozenset(
        student["student_id"]
        for student in _records(data, "students")
        if isinstance(student.get("student_id"), str)
        and _is_linked_student(caller, student, data)
    )
