from collections.abc import Mapping
from typing import Any

from app.permissions import (
    ToolError,
    accessible_student_ids,
    authenticate_caller,
    authorize_student_access,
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


def get_roadmap(
    caller_id: object,
    role: object,
    args: object,
    data: Mapping[str, Any],
) -> dict[str, Any]:
    if not isinstance(args, Mapping) or set(args) != {"student_id"}:
        raise ToolError("invalid_request", "Invalid arguments for get_roadmap.")

    student_id = args["student_id"]
    if (
        not isinstance(student_id, str)
        or not student_id
        or student_id != student_id.strip()
    ):
        raise ToolError("invalid_request", "student_id must be a non-empty string.")

    caller = authenticate_caller(caller_id, role, data)
    authorize_student_access(caller, student_id, data)

    roadmaps = [
        roadmap
        for roadmap in data["roadmaps"]
        if roadmap.get("student_id") == student_id
    ]
    if not roadmaps:
        raise ToolError("not_found", "Roadmap not found.")
    if len(roadmaps) != 1:
        raise ToolError("not_found", "Roadmap not found.")

    roadmap = roadmaps[0]
    return {
        "ok": True,
        "data": {
            "student_id": roadmap["student_id"],
            "updated_at": roadmap["updated_at"],
            "goals": [
                {
                    "goal_id": goal["goal_id"],
                    "title": goal["title"],
                    "milestones": [
                        {
                            "milestone_id": milestone["milestone_id"],
                            "title": milestone["title"],
                            "status": milestone["status"],
                            "due_date": milestone["due_date"],
                        }
                        for milestone in goal["milestones"]
                    ],
                }
                for goal in roadmap["goals"]
            ],
        },
    }
