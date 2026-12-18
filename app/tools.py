from collections.abc import Mapping
from typing import Any

from app.permissions import (
    ToolError,
    accessible_student_ids,
    authenticate_caller,
)


STUDENT_FIELDS = ("student_id", "name", "grade", "coach_id", "status")


def list_students(
    caller_id: object,
    role: object,
    args: object,
    data: Mapping[str, Any],
) -> dict[str, Any]:
    caller = authenticate_caller(caller_id, role, data)

    if not isinstance(args, Mapping) or any(key != "name" for key in args):
        raise ToolError("invalid_request", "Invalid arguments for list_students.")

    name = args.get("name")
    if name is not None and not isinstance(name, str):
        raise ToolError("invalid_request", "name must be a string.")
    name_filter = name.strip().casefold() if name else ""

    allowed_ids = accessible_student_ids(caller, data)
    students = [
        {field: student[field] for field in STUDENT_FIELDS}
        for student in data["students"]
        if student["student_id"] in allowed_ids
        and (
            not name_filter
            or name_filter in student["name"].strip().casefold()
        )
    ]
    return {"ok": True, "data": {"students": students}}
