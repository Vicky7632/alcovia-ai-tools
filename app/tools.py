from collections.abc import Mapping
from datetime import datetime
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


def _parse_aware_datetime(value: object) -> datetime:
    if not isinstance(value, str) or not value:
        raise ToolError(
            "invalid_request",
            "Timestamps must be ISO 8601 values with a timezone.",
        )

    timestamp = f"{value[:-1]}+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(timestamp)
    except ValueError as exc:
        raise ToolError(
            "invalid_request",
            "Timestamps must be ISO 8601 values with a timezone.",
        ) from exc

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ToolError(
            "invalid_request",
            "Timestamps must be ISO 8601 values with a timezone.",
        )
    return parsed


def list_sessions(
    caller_id: object,
    role: object,
    args: object,
    data: Mapping[str, Any],
) -> dict[str, Any]:
    if (
        not isinstance(args, Mapping)
        or "student_id" not in args
        or any(key not in ("student_id", "status") for key in args)
    ):
        raise ToolError("invalid_request", "Invalid arguments for list_sessions.")

    student_id = args["student_id"]
    if (
        not isinstance(student_id, str)
        or not student_id
        or student_id != student_id.strip()
    ):
        raise ToolError("invalid_request", "student_id must be a non-empty string.")

    status = args.get("status")
    if "status" in args and status not in ("upcoming", "past"):
        raise ToolError("invalid_request", "status must be upcoming or past.")

    caller = authenticate_caller(caller_id, role, data)
    authorize_student_access(caller, student_id, data)

    meta = data.get("meta")
    if not isinstance(meta, Mapping):
        raise ToolError("invalid_request", "Reference timestamp is unavailable.")
    now = _parse_aware_datetime(meta.get("now"))

    sessions = data.get("sessions")
    if not isinstance(sessions, list):
        raise ToolError("invalid_request", "Session data is unavailable.")

    matching_sessions: list[tuple[datetime, Mapping[str, Any]]] = []
    for session in sessions:
        if not isinstance(session, Mapping):
            raise ToolError("invalid_request", "Session data is unavailable.")
        if session.get("student_id") != student_id:
            continue

        start = _parse_aware_datetime(session.get("start"))
        if status == "upcoming" and start <= now:
            continue
        if status == "past" and start > now:
            continue
        matching_sessions.append((start, session))

    matching_sessions.sort(key=lambda item: item[0])
    unique_sessions: list[Mapping[str, Any]] = []
    seen_session_ids: set[str] = set()
    for _, session in matching_sessions:
        session_id = session["session_id"]
        if session_id in seen_session_ids:
            continue
        seen_session_ids.add(session_id)
        unique_sessions.append(session)

    return {
        "ok": True,
        "data": {
            "sessions": [
                {
                    "session_id": session["session_id"],
                    "student_id": session["student_id"],
                    "type": session["type"],
                    "mentor_name": session["mentor_name"],
                    "start": session["start"],
                    "duration_min": session["duration_min"],
                    "status": session["status"],
                    "summary": (
                        session.get("summary_for_family") or None
                        if caller.role == "parent"
                        else None
                    ),
                }
                for session in unique_sessions
            ]
        },
    }
