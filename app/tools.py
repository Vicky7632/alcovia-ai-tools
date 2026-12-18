from collections.abc import Mapping, MutableMapping
from datetime import date, datetime, timedelta, timezone
import re
from threading import RLock
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.data_store import (
    DataStoreError,
    persist_escalation_task,
    persist_feedback,
    persist_session_reschedule,
)
from app.permissions import (
    IdentityDataError,
    ToolError,
    accessible_student_ids,
    authenticate_caller,
    authorize_student_access,
)


STUDENT_FIELDS = ("student_id", "name", "grade", "coach_id", "status")
_RESCHEDULE_DATETIME_PATTERN = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})"
)
_RESCHEDULE_CUTOFF = timedelta(hours=12)
_SESSION_RESCHEDULE_LOCK = RLock()
_SESSION_DUPLICATE_FIELDS = (
    "session_id",
    "student_id",
    "mentor_id",
    "start",
    "duration_min",
    "status",
    "type",
    "mentor_name",
    "summary_for_family",
)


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


def _parse_progress_date(value: object) -> date:
    if not isinstance(value, str):
        raise ToolError(
            "invalid_request",
            "Dates must use YYYY-MM-DD or DD/MM/YYYY.",
        )

    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            return date.fromisoformat(value)
        if re.fullmatch(r"[0-9]{2}/[0-9]{2}/[0-9]{4}", value):
            return datetime.strptime(value, "%d/%m/%Y").date()
    except ValueError as exc:
        raise ToolError(
            "invalid_request",
            "Dates must use YYYY-MM-DD or DD/MM/YYYY.",
        ) from exc

    raise ToolError(
        "invalid_request",
        "Dates must use YYYY-MM-DD or DD/MM/YYYY.",
    )


def get_progress(
    caller_id: object,
    role: object,
    args: object,
    data: Mapping[str, Any],
) -> dict[str, Any]:
    if (
        not isinstance(args, Mapping)
        or "student_id" not in args
        or any(key not in ("student_id", "from", "to") for key in args)
    ):
        raise ToolError("invalid_request", "Invalid arguments for get_progress.")

    student_id = args["student_id"]
    if (
        not isinstance(student_id, str)
        or not student_id
        or student_id != student_id.strip()
    ):
        raise ToolError("invalid_request", "student_id must be a non-empty string.")

    from_date = _parse_progress_date(args["from"]) if "from" in args else None
    to_date = _parse_progress_date(args["to"]) if "to" in args else None
    if from_date is not None and to_date is not None and from_date > to_date:
        raise ToolError("invalid_request", "'from' date must not be later than 'to'.")

    caller = authenticate_caller(caller_id, role, data)
    authorize_student_access(caller, student_id, data)

    logs = data.get("progress_logs")
    if not isinstance(logs, list):
        raise ToolError("invalid_request", "Progress log data is unavailable.")

    matching_logs: list[tuple[date, Mapping[str, Any]]] = []
    for log in logs:
        if not isinstance(log, Mapping):
            raise ToolError("invalid_request", "Progress log data is unavailable.")
        if log.get("student_id") != student_id:
            continue

        log_date = _parse_progress_date(log.get("date"))
        if from_date is not None and log_date < from_date:
            continue
        if to_date is not None and log_date > to_date:
            continue
        matching_logs.append((log_date, log))

    matching_logs.sort(key=lambda item: item[0])
    return {
        "ok": True,
        "data": {
            "entries": [
                {
                    "log_id": log["log_id"],
                    "student_id": log["student_id"],
                    "date": log_date.isoformat(),
                    "text": log["text"],
                }
                for log_date, log in matching_logs
            ]
        },
    }


def search_faqs(
    caller_id: object,
    role: object,
    args: object,
    data: Mapping[str, Any],
) -> dict[str, Any]:
    if not isinstance(args, Mapping) or set(args) != {"query"}:
        raise ToolError("invalid_request", "Invalid arguments for search_faqs.")

    query = args["query"]
    if not isinstance(query, str) or not query.strip():
        raise ToolError("invalid_request", "query must be a non-empty string.")

    caller = authenticate_caller(caller_id, role, data)
    faqs = data.get("faqs")
    if not isinstance(faqs, list):
        raise ToolError("invalid_request", "FAQ data is unavailable.")

    current_by_question: dict[str, tuple[date, Mapping[str, Any]]] = {}
    for faq in faqs:
        if not isinstance(faq, Mapping):
            raise ToolError("invalid_request", "FAQ data is unavailable.")

        audience = faq.get("audience")
        if audience == "internal" and caller.role != "coach":
            continue
        if audience not in ("all", "internal"):
            continue

        question = faq.get("question")
        answer = faq.get("answer")
        updated_at = faq.get("updated_at")
        if (
            not isinstance(question, str)
            or not isinstance(answer, str)
            or not isinstance(updated_at, str)
        ):
            raise ToolError("invalid_request", "FAQ data is unavailable.")

        try:
            updated_date = date.fromisoformat(updated_at)
        except ValueError as exc:
            raise ToolError("invalid_request", "FAQ data is unavailable.") from exc

        question_key = " ".join(question.split()).casefold()
        existing = current_by_question.get(question_key)
        # A newer updated_at replaces older entries with the same question.
        if existing is None or updated_date > existing[0]:
            current_by_question[question_key] = (updated_date, faq)

    normalized_query = " ".join(query.split()).casefold()
    matching_faqs = [
        faq
        for _, faq in current_by_question.values()
        if normalized_query in " ".join(faq["question"].split()).casefold()
        or normalized_query in " ".join(faq["answer"].split()).casefold()
    ]
    matching_faqs.sort(
        key=lambda faq: (
            0
            if " ".join(faq["question"].split()).casefold() == normalized_query
            else 1
            if normalized_query
            in " ".join(faq["question"].split()).casefold()
            else 2
        )
    )

    return {
        "ok": True,
        "data": {
            "results": [
                {
                    "faq_id": faq["faq_id"],
                    "question": faq["question"],
                    "answer": faq["answer"],
                    "updated_at": faq["updated_at"],
                }
                for faq in matching_faqs
            ]
        },
    }


def _parse_reschedule_datetime(value: object) -> datetime:
    if not isinstance(value, str) or not _RESCHEDULE_DATETIME_PATTERN.fullmatch(value):
        raise ToolError(
            "invalid_request",
            "new_datetime must be an ISO 8601 timestamp with a timezone.",
        )
    return _parse_aware_datetime(value)


def _intersects_winter_break(start: datetime, end: datetime) -> bool:
    try:
        local_timezone = ZoneInfo("Asia/Kolkata")
    except ZoneInfoNotFoundError as exc:
        raise ToolError(
            "invalid_request",
            "The scheduling timezone is unavailable.",
        ) from exc

    try:
        local_start = start.astimezone(local_timezone)
        local_end = end.astimezone(local_timezone)
        start_utc = start.astimezone(timezone.utc)
        end_utc = end.astimezone(timezone.utc)
        for year in range(max(1, local_start.year - 1), local_end.year + 1):
            blackout_start = datetime(year, 12, 30, tzinfo=local_timezone)
            blackout_end = (
                datetime.max.replace(tzinfo=local_timezone)
                if year == 9999
                else datetime(year + 1, 1, 4, tzinfo=local_timezone)
            )
            if (
                start_utc < blackout_end.astimezone(timezone.utc)
                and end_utc > blackout_start.astimezone(timezone.utc)
            ):
                return True
    except (OverflowError, ValueError) as exc:
        raise ToolError(
            "invalid_request",
            "The requested session time is outside the supported range.",
        ) from exc
    return False


def _as_utc(
    value: datetime,
    message: str = "Session data is unavailable.",
) -> datetime:
    try:
        return value.astimezone(timezone.utc)
    except (OverflowError, ValueError) as exc:
        raise ToolError("invalid_request", message) from exc


def _session_end(start: datetime, duration_min: int) -> datetime:
    try:
        return start + timedelta(minutes=duration_min)
    except (OverflowError, ValueError) as exc:
        raise ToolError(
            "invalid_request",
            "Session data is unavailable.",
        ) from exc


def reschedule_session(
    caller_id: object,
    role: object,
    args: object,
    data: MutableMapping[str, Any],
) -> dict[str, Any]:
    with _SESSION_RESCHEDULE_LOCK:
        return _reschedule_session(caller_id, role, args, data)


def _reschedule_session(
    caller_id: object,
    role: object,
    args: object,
    data: MutableMapping[str, Any],
) -> dict[str, Any]:
    if (
        not isinstance(args, Mapping)
        or set(args) != {"session_id", "new_datetime"}
    ):
        raise ToolError(
            "invalid_request",
            "Invalid arguments for reschedule_session.",
        )

    session_id = args["session_id"]
    if (
        not isinstance(session_id, str)
        or not session_id
        or session_id != session_id.strip()
    ):
        raise ToolError("invalid_request", "session_id must be a non-empty string.")
    new_datetime = args["new_datetime"]
    new_start = _parse_reschedule_datetime(new_datetime)

    caller = authenticate_caller(caller_id, role, data)
    sessions = data.get("sessions")
    if not isinstance(sessions, list) or any(
        not isinstance(session, Mapping) for session in sessions
    ):
        raise ToolError("invalid_request", "Session data is unavailable.")

    matching_sessions = [
        session for session in sessions if session.get("session_id") == session_id
    ]
    if not matching_sessions:
        raise ToolError("not_found", "Session not found.")
    reference_session = matching_sessions[0]
    if any(
        any(
            match.get(field) != reference_session.get(field)
            for field in _SESSION_DUPLICATE_FIELDS
        )
        for match in matching_sessions[1:]
    ):
        raise ToolError(
            "needs_clarification",
            "Session records with this ID are inconsistent.",
        )

    session = reference_session
    student_id = session.get("student_id")
    authorize_student_access(caller, student_id, data)

    if session.get("status") != "scheduled":
        raise ToolError("invalid_request", "Only scheduled sessions can be rescheduled.")

    session_start = _parse_aware_datetime(session.get("start"))
    meta = data.get("meta")
    if not isinstance(meta, Mapping):
        raise ToolError("invalid_request", "Reference timestamp is unavailable.")
    now = _parse_aware_datetime(meta.get("now"))
    if session_start <= now or session_start - now < _RESCHEDULE_CUTOFF:
        raise ToolError(
            "invalid_request",
            "The session is inside the rescheduling cutoff.",
        )
    if new_start <= now:
        raise ToolError("invalid_request", "new_datetime must be in the future.")
    if new_start == session_start:
        raise ToolError("invalid_request", "Choose a different session time.")

    duration_min = session.get("duration_min")
    mentor_id = session.get("mentor_id")
    summary_for_family = session.get("summary_for_family")
    if (
        not isinstance(session.get("type"), str)
        or not isinstance(session.get("mentor_name"), str)
        or (
            summary_for_family is not None
            and not isinstance(summary_for_family, str)
        )
    ):
        raise ToolError("invalid_request", "Session data is unavailable.")
    if (
        type(duration_min) is not int
        or duration_min <= 0
        or not isinstance(mentor_id, str)
        or not mentor_id
    ):
        raise ToolError("invalid_request", "Session data is unavailable.")

    new_start_utc = _as_utc(
        new_start,
        "new_datetime is outside the supported range.",
    )
    new_end_utc = _session_end(new_start_utc, duration_min)
    if _intersects_winter_break(new_start_utc, new_end_utc):
        raise ToolError("invalid_request", "The selected time is unavailable.")

    for other in sessions:
        other_session_id = other.get("session_id")
        other_mentor_id = other.get("mentor_id")
        other_status = other.get("status")
        if (
            not isinstance(other_session_id, str)
            or not other_session_id
            or not isinstance(other_mentor_id, str)
            or not other_mentor_id
            or other_status not in ("scheduled", "completed", "cancelled")
        ):
            raise ToolError("invalid_request", "Session data is unavailable.")
        if (
            other_session_id == session_id
            or other_mentor_id != mentor_id
            or other_status != "scheduled"
        ):
            continue
        other_start = _as_utc(
            _parse_aware_datetime(other.get("start"))
        )
        other_duration = other.get("duration_min")
        if type(other_duration) is not int or other_duration <= 0:
            raise ToolError("invalid_request", "Session data is unavailable.")
        other_end = _session_end(other_start, other_duration)
        if new_start_utc < other_end and new_end_utc > other_start:
            raise ToolError(
                "invalid_request",
                "The selected time conflicts with the mentor's schedule.",
            )

    updated_sessions: list[Mapping[str, Any]] = []
    updated_session: Mapping[str, Any] | None = None
    for current in sessions:
        if current.get("session_id") == session_id:
            updated = dict(current)
            updated["start"] = new_datetime
            updated_sessions.append(updated)
            updated_session = updated
        else:
            updated_sessions.append(current)
    if updated_session is None:
        raise ToolError("not_found", "Session not found.")

    action = {
        "action": "reschedule_session",
        "session_id": session_id,
        "caller_id": caller.caller_id,
        "caller_role": caller.role,
        "old_start": session["start"],
        "new_start": new_datetime,
        "timestamp": meta["now"],
    }
    # The FAQ's monthly cap cannot be enforced without historical usage data.
    try:
        persist_session_reschedule(updated_sessions, action)
    except DataStoreError as exc:
        raise ToolError(
            "invalid_request",
            "The session change could not be persisted.",
        ) from exc

    data["sessions"] = updated_sessions

    return {
        "ok": True,
        "data": {
            "session": {
                "session_id": updated_session["session_id"],
                "student_id": updated_session["student_id"],
                "type": updated_session["type"],
                "mentor_name": updated_session["mentor_name"],
                "start": updated_session["start"],
                "duration_min": updated_session["duration_min"],
                "status": updated_session["status"],
                "summary": (
                    updated_session.get("summary_for_family") or None
                    if caller.role == "parent"
                    else None
                ),
            }
        },
    }


def escalate_to_coach(
    caller_id: object,
    role: object,
    args: object,
    data: Mapping[str, Any],
) -> dict[str, Any]:
    if not isinstance(args, Mapping) or set(args) != {
        "student_id",
        "reason",
        "summary",
    }:
        raise ToolError(
            "invalid_request",
            "Invalid arguments for escalate_to_coach.",
        )

    student_id = args["student_id"]
    reason = args["reason"]
    summary = args["summary"]
    if (
        not isinstance(student_id, str)
        or not student_id
        or student_id != student_id.strip()
    ):
        raise ToolError("invalid_request", "student_id must be a non-empty string.")
    if not isinstance(reason, str) or not reason.strip():
        raise ToolError("invalid_request", "reason must be a non-empty string.")
    if not isinstance(summary, str) or not summary.strip():
        raise ToolError("invalid_request", "summary must be a non-empty string.")

    try:
        caller = authenticate_caller(caller_id, role, data)
        authorize_student_access(caller, student_id, data)
    except IdentityDataError as exc:
        raise ToolError("invalid_request", "Identity data is unavailable.") from exc

    students = data.get("students")
    coaches = data.get("coaches")
    if (
        not isinstance(students, list)
        or any(not isinstance(record, Mapping) for record in students)
        or not isinstance(coaches, list)
        or any(not isinstance(record, Mapping) for record in coaches)
    ):
        raise ToolError("invalid_request", "Identity data is unavailable.")

    matching_students = [
        student
        for student in students
        if student.get("student_id") == student_id
    ]
    if not matching_students:
        raise ToolError("not_found", "Student not found.")
    if len(matching_students) != 1:
        raise ToolError("forbidden", "Caller is not authorized to access this student.")

    coach_id = matching_students[0].get("coach_id")
    if not isinstance(coach_id, str) or not coach_id.strip():
        raise ToolError(
            "needs_clarification",
            "The student's coach assignment is unavailable.",
        )

    matching_coaches = [
        coach for coach in coaches if coach.get("coach_id") == coach_id
    ]
    if not matching_coaches:
        raise ToolError("not_found", "Assigned coach not found.")
    if len(matching_coaches) != 1:
        raise ToolError(
            "needs_clarification",
            "The student's coach assignment is ambiguous.",
        )
    if (
        not isinstance(matching_coaches[0].get("student_ids"), list)
        or student_id not in matching_coaches[0]["student_ids"]
    ):
        raise ToolError(
            "needs_clarification",
            "The student's coach assignment is inconsistent.",
        )

    meta = data.get("meta")
    timestamp = meta.get("now") if isinstance(meta, Mapping) else None
    try:
        _parse_aware_datetime(timestamp)
    except ToolError as exc:
        raise ToolError(
            "invalid_request",
            "Reference timestamp is unavailable.",
        ) from exc

    task_id = f"T-{uuid4().hex}"
    action = {
        "action": "escalate_to_coach",
        "task_id": task_id,
        "student_id": student_id,
        "coach_id": coach_id,
        "caller_id": caller.caller_id,
        "caller_role": caller.role,
        "reason": reason,
        "summary": summary,
        "timestamp": timestamp,
    }
    try:
        persist_escalation_task(action)
    except DataStoreError as exc:
        raise ToolError(
            "invalid_request",
            "The escalation task could not be persisted.",
        ) from exc

    return {
        "ok": True,
        "data": {
            "task": {
                "task_id": task_id,
                "student_id": student_id,
                "coach_id": coach_id,
                "reason": reason,
            }
        },
    }


def log_feedback(
    caller_id: object,
    role: object,
    args: object,
    data: Mapping[str, Any],
) -> dict[str, Any]:
    if not isinstance(args, Mapping) or set(args) != {"student_id", "text"}:
        raise ToolError("invalid_request", "Invalid arguments for log_feedback.")

    student_id = args["student_id"]
    text = args["text"]
    if (
        not isinstance(student_id, str)
        or not student_id
        or student_id != student_id.strip()
    ):
        raise ToolError("invalid_request", "student_id must be a non-empty string.")
    if not isinstance(text, str) or not text.strip():
        raise ToolError("invalid_request", "text must be a non-empty string.")

    try:
        caller = authenticate_caller(caller_id, role, data)
        authorize_student_access(caller, student_id, data)
    except IdentityDataError as exc:
        raise ToolError("invalid_request", "Identity data is unavailable.") from exc

    meta = data.get("meta")
    timestamp = meta.get("now") if isinstance(meta, Mapping) else None
    try:
        _parse_aware_datetime(timestamp)
    except ToolError as exc:
        raise ToolError(
            "invalid_request",
            "Reference timestamp is unavailable.",
        ) from exc

    feedback_id = f"FB-{uuid4().hex}"
    action = {
        "action": "log_feedback",
        "feedback_id": feedback_id,
        "student_id": student_id,
        "caller_id": caller.caller_id,
        "caller_role": caller.role,
        "text": text,
        "timestamp": timestamp,
    }
    try:
        persist_feedback(action)
    except DataStoreError as exc:
        raise ToolError(
            "invalid_request",
            "The feedback could not be persisted.",
        ) from exc

    return {
        "ok": True,
        "data": {
            "feedback": {
                "feedback_id": feedback_id,
                "student_id": student_id,
            }
        },
    }
