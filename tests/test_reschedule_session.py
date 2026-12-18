import copy
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.data_store as data_store
import app.main as main
from app.permissions import ToolError
from app.tools import list_sessions, reschedule_session


DATA_DIR = Path(__file__).resolve().parents[1] / "data"
NEW_START = "2026-12-28T17:30:00+05:30"


@pytest.fixture
def dataset() -> dict[str, Any]:
    return {
        name: json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))
        for name in ("students", "parents", "coaches", "sessions", "meta")
    }


@pytest.fixture
def persistence_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dataset: dict[str, Any],
) -> tuple[Path, Path]:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "sessions.json").write_text(
        json.dumps(dataset["sessions"], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    actions_log = tmp_path / "actions_log.jsonl"
    monkeypatch.setattr(data_store, "DATA_DIR", data_dir)
    monkeypatch.setattr(data_store, "ACTIONS_LOG_PATH", actions_log)
    return data_dir, actions_log


@pytest.fixture
def client(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    monkeypatch.setattr(main, "load_dataset", lambda: copy.deepcopy(dataset))
    with TestClient(main.app) as test_client:
        yield test_client


@pytest.mark.parametrize(
    ("caller_id", "role"),
    [
        ("ST014", "teen"),
        ("P014", "parent"),
        ("C02", "coach"),
    ],
)
def test_authorized_roles_can_reschedule(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
    caller_id: str,
    role: str,
) -> None:
    result = reschedule_session(
        caller_id,
        role,
        {"session_id": "S005", "new_datetime": NEW_START},
        dataset,
    )

    assert result["data"]["session"] == {
        "session_id": "S005",
        "student_id": "ST014",
        "type": "mentor_1on1",
        "mentor_name": "Nikhil Desai",
        "start": NEW_START,
        "duration_min": 45,
        "status": "scheduled",
        "summary": None,
    }


def test_unauthorized_caller_cannot_reschedule(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
) -> None:
    with pytest.raises(ToolError) as error:
        reschedule_session(
            "ST001",
            "teen",
            {"session_id": "S005", "new_datetime": NEW_START},
            dataset,
        )

    assert error.value.code == "forbidden"


def test_unknown_caller_is_rejected(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
) -> None:
    with pytest.raises(ToolError) as error:
        reschedule_session(
            "UNKNOWN",
            "teen",
            {"session_id": "S005", "new_datetime": NEW_START},
            dataset,
        )

    assert error.value.code == "forbidden"


def test_unknown_session_is_not_found(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
) -> None:
    with pytest.raises(ToolError) as error:
        reschedule_session(
            "ST014",
            "teen",
            {"session_id": "S999", "new_datetime": NEW_START},
            dataset,
        )

    assert error.value.code == "not_found"


@pytest.mark.parametrize(
    "args",
    [
        None,
        [],
        {},
        {"session_id": "S005"},
        {"new_datetime": NEW_START},
        {"session_id": "", "new_datetime": NEW_START},
        {"session_id": "S005", "new_datetime": ""},
        {"session_id": "S005", "new_datetime": "2026-12-20T17:30:00+05:30"},
        {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00"},
        {"session_id": "S005", "new_datetime": "2026-12-28 17:30:00+05:30"},
        {"session_id": "S005", "new_datetime": "２０２６-１２-２８T１７:３０:００+05:30"},
        {"session_id": "S005", "new_datetime": "2026-13-28T17:30:00+05:30"},
        {
            "session_id": "S005",
            "new_datetime": "2026-12-28T17:30:00+99:99",
        },
        {
            "session_id": "S005",
            "new_datetime": NEW_START,
            "extra": True,
        },
    ],
)
def test_invalid_arguments_and_datetimes_are_rejected(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
    args: object,
) -> None:
    with pytest.raises(ToolError) as error:
        reschedule_session("ST014", "teen", args, dataset)

    assert error.value.code == "invalid_request"


@pytest.mark.parametrize(
    "session_id",
    ["S009", "S008", "S013"],
)
def test_cancelled_and_completed_sessions_cannot_be_rescheduled(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
    session_id: str,
) -> None:
    caller_id = "ST004" if session_id == "S009" else (
        "ST010" if session_id == "S008" else "ST001"
    )

    with pytest.raises(ToolError) as error:
        reschedule_session(
            caller_id,
            "teen",
            {"session_id": session_id, "new_datetime": NEW_START},
            dataset,
        )

    assert error.value.code == "invalid_request"


def test_stale_scheduled_session_cannot_be_rescheduled(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
) -> None:
    with pytest.raises(ToolError) as error:
        reschedule_session(
            "ST002",
            "teen",
            {
                "session_id": "S006",
                "new_datetime": "2026-12-28T17:30:00+05:30",
            },
            dataset,
        )

    assert error.value.code == "invalid_request"


def test_exactly_twelve_hours_notice_is_allowed(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
) -> None:
    test_data = copy.deepcopy(dataset)
    test_data["meta"]["now"] = "2026-12-29T04:30:00+05:30"

    result = reschedule_session(
        "ST014",
        "teen",
        {
            "session_id": "S005",
            "new_datetime": "2026-12-29T11:00:00+05:30",
        },
        test_data,
    )

    assert result["data"]["session"]["start"] == "2026-12-29T11:00:00+05:30"


def test_rescheduling_inside_twelve_hour_cutoff_is_rejected(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
) -> None:
    test_data = copy.deepcopy(dataset)
    test_data["meta"]["now"] = "2026-12-29T04:30:01+05:30"

    with pytest.raises(ToolError) as error:
        reschedule_session(
            "ST014",
            "teen",
            {
                "session_id": "S005",
                "new_datetime": "2026-12-29T11:00:00+05:30",
            },
            test_data,
        )

    assert error.value.code == "invalid_request"


@pytest.mark.parametrize(
    "new_datetime",
    [
        "2026-12-30T11:00:00+05:30",
        "2027-01-03T17:00:00+05:30",
        "2027-01-03T23:30:00+05:30",
        "2028-01-02T17:00:00+05:30",
    ],
)
def test_winter_break_slots_are_rejected_in_asia_kolkata(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
    new_datetime: str,
) -> None:
    with pytest.raises(ToolError) as error:
        reschedule_session(
            "ST014",
            "teen",
            {"session_id": "S005", "new_datetime": new_datetime},
            dataset,
        )

    assert error.value.code == "invalid_request"


@pytest.mark.parametrize(
    "new_datetime",
    [
        "2026-12-29T23:30:00+05:30",
        "2027-01-03T23:30:00+05:30",
        "2026-12-29T18:00:00Z",
    ],
)
def test_entire_session_interval_must_avoid_winter_break(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
    new_datetime: str,
) -> None:
    with pytest.raises(ToolError) as error:
        reschedule_session(
            "ST014",
            "teen",
            {"session_id": "S005", "new_datetime": new_datetime},
            dataset,
        )

    assert error.value.code == "invalid_request"


@pytest.mark.parametrize(
    "new_datetime",
    [
        "2026-12-29T23:00:00+05:30",
        "2026-12-29T23:15:00+05:30",
        "2027-01-04T00:00:00+05:30",
    ],
)
def test_slots_touching_but_not_overlapping_winter_break_are_allowed(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
    new_datetime: str,
) -> None:
    result = reschedule_session(
        "ST014",
        "teen",
        {"session_id": "S005", "new_datetime": new_datetime},
        dataset,
    )

    assert result["data"]["session"]["start"] == new_datetime


def test_blackout_timezone_is_explicit_and_independent_of_meta_timezone(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
) -> None:
    test_data = copy.deepcopy(dataset)
    test_data["meta"]["timezone"] = "America/Los_Angeles"

    with pytest.raises(ToolError) as error:
        reschedule_session(
            "ST014",
            "teen",
            {
                "session_id": "S005",
                "new_datetime": "2026-12-29T18:00:00Z",
            },
            test_data,
        )

    assert error.value.code == "invalid_request"


def test_overlapping_mentor_session_is_rejected_without_leaking_details(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
) -> None:
    with pytest.raises(ToolError) as error:
        reschedule_session(
            "ST014",
            "teen",
            {
                "session_id": "S005",
                "new_datetime": "2026-12-29T17:30:00+05:30",
            },
            dataset,
        )

    assert error.value.code == "invalid_request"
    assert "S040" not in error.value.message
    assert "ST007" not in error.value.message


@pytest.mark.parametrize(
    ("field", "value", "caller_id"),
    [
        ("student_id", "ST001", "ST001"),
        ("mentor_id", "M03", "ST012"),
        ("start", "2026-12-15T18:30:00+05:30", "ST012"),
        ("duration_min", 60, "ST012"),
        ("status", "scheduled", "ST012"),
    ],
)
def test_relevant_duplicate_fields_are_checked_before_authorization(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
    field: str,
    value: object,
    caller_id: str,
) -> None:
    duplicate = copy.deepcopy(
        next(session for session in dataset["sessions"] if session["session_id"] == "S057")
    )
    duplicate[field] = value
    dataset["sessions"].append(duplicate)

    with pytest.raises(ToolError) as error:
        reschedule_session(
            caller_id,
            "teen",
            {
                "session_id": "S057",
                "new_datetime": "2026-12-24T12:00:00+05:30",
            },
            dataset,
        )

    assert error.value.code == "needs_clarification"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("start", "not-a-timestamp"),
        ("duration_min", "45"),
        ("mentor_id", None),
        ("type", None),
        ("mentor_name", None),
    ],
)
def test_malformed_target_session_is_rejected_safely(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
    field: str,
    value: object,
) -> None:
    target = next(item for item in dataset["sessions"] if item["session_id"] == "S005")
    target[field] = value

    with pytest.raises(ToolError) as error:
        reschedule_session(
            "ST014",
            "teen",
            {"session_id": "S005", "new_datetime": NEW_START},
            dataset,
        )

    assert error.value.code == "invalid_request"


def test_malformed_overlapping_schedule_is_rejected_safely(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
) -> None:
    other = next(item for item in dataset["sessions"] if item["session_id"] == "S040")
    other["start"] = "not-a-timestamp"

    with pytest.raises(ToolError) as error:
        reschedule_session(
            "ST014",
            "teen",
            {
                "session_id": "S005",
                "new_datetime": "2026-12-29T17:30:00+05:30",
            },
            dataset,
        )

    assert error.value.code == "invalid_request"


def test_unknown_existing_session_status_is_rejected_safely(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
) -> None:
    other = next(item for item in dataset["sessions"] if item["session_id"] == "S040")
    other["status"] = "pending"

    with pytest.raises(ToolError) as error:
        reschedule_session(
            "ST014",
            "teen",
            {"session_id": "S005", "new_datetime": NEW_START},
            dataset,
        )

    assert error.value.code == "invalid_request"


def test_success_persists_session_and_logs_only_safe_action_fields(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
) -> None:
    data_dir, actions_log = persistence_paths
    original_snapshot = (
        DATA_DIR.parent / "data_original" / "sessions.json"
    ).read_bytes()
    existing_entry = {"action": "previous_action"}
    actions_log.write_text(
        json.dumps(existing_entry) + "\n",
        encoding="utf-8",
    )

    result = reschedule_session(
        "P014",
        "parent",
        {"session_id": "S005", "new_datetime": NEW_START},
        dataset,
    )

    persisted_sessions = json.loads(
        (data_dir / "sessions.json").read_text(encoding="utf-8")
    )
    persisted_session = next(
        item for item in persisted_sessions if item["session_id"] == "S005"
    )
    action_entries = [
        json.loads(line)
        for line in actions_log.read_text(encoding="utf-8").splitlines()
    ]

    assert persisted_session["start"] == NEW_START
    assert result["data"]["session"]["start"] == NEW_START
    assert action_entries == [
        existing_entry,
        {
            "action": "reschedule_session",
            "session_id": "S005",
            "caller_id": "P014",
            "caller_role": "parent",
            "old_start": "2026-12-29T16:30:00+05:30",
            "new_start": NEW_START,
            "timestamp": dataset["meta"]["now"],
        }
    ]
    assert (DATA_DIR.parent / "data_original" / "sessions.json").read_bytes() == (
        original_snapshot
    )
    assert next(
        item for item in dataset["sessions"] if item["session_id"] == "S068"
    )["start"] == "2027-01-03T18:30:00+05:30"


def test_subsequent_tool_call_observes_persisted_change(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
) -> None:
    reschedule_session(
        "ST014",
        "teen",
        {"session_id": "S005", "new_datetime": NEW_START},
        dataset,
    )

    sessions = list_sessions(
        "P014",
        "parent",
        {"student_id": "ST014"},
        dataset,
    )
    updated = next(
        item for item in sessions["data"]["sessions"] if item["session_id"] == "S005"
    )

    assert updated["start"] == NEW_START


def test_duplicate_identical_session_ids_are_updated_together(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
) -> None:
    duplicates = [
        session
        for session in dataset["sessions"]
        if session["session_id"] == "S057"
    ]
    for session in duplicates:
        session["status"] = "scheduled"
        session["start"] = "2026-12-23T12:00:00+05:30"

    new_start = "2026-12-24T12:00:00+05:30"
    reschedule_session(
        "ST012",
        "teen",
        {"session_id": "S057", "new_datetime": new_start},
        dataset,
    )

    updated_duplicates = [
        session
        for session in dataset["sessions"]
        if session["session_id"] == "S057"
    ]
    assert len(updated_duplicates) == 2
    assert all(session["start"] == new_start for session in updated_duplicates)


def test_inconsistent_duplicate_session_records_need_clarification(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
) -> None:
    duplicate = copy.deepcopy(
        next(session for session in dataset["sessions"] if session["session_id"] == "S057")
    )
    duplicate["start"] = "2026-12-15T18:30:00+05:30"
    dataset["sessions"].append(duplicate)

    with pytest.raises(ToolError) as error:
        reschedule_session(
            "ST012",
            "teen",
            {
                "session_id": "S057",
                "new_datetime": "2026-12-24T12:00:00+05:30",
            },
            dataset,
        )

    assert error.value.code == "needs_clarification"


def test_failed_reschedule_does_not_change_data_or_create_action_log(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
) -> None:
    data_dir, actions_log = persistence_paths
    original_sessions = (data_dir / "sessions.json").read_bytes()

    with pytest.raises(ToolError):
        reschedule_session(
            "ST014",
            "teen",
            {
                "session_id": "S005",
                "new_datetime": "2026-12-29T17:30:00+05:30",
            },
            dataset,
        )

    assert not actions_log.exists()
    assert (data_dir / "sessions.json").read_bytes() == original_sessions
    assert next(
        item for item in dataset["sessions"] if item["session_id"] == "S005"
    )["start"] == "2026-12-29T16:30:00+05:30"


def test_session_file_write_failure_preserves_action_log_and_memory(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir, actions_log = persistence_paths
    existing_log = b'{"action":"previous_action"}\n'
    actions_log.write_bytes(existing_log)
    original_sessions = (data_dir / "sessions.json").read_bytes()
    original_snapshot = (
        DATA_DIR.parent / "data_original" / "sessions.json"
    ).read_bytes()

    real_replace = data_store.os.replace

    def fail_session_replace(source: object, destination: object) -> None:
        if Path(destination) == data_dir / "sessions.json":
            raise OSError("injected session-file write failure")
        real_replace(source, destination)

    monkeypatch.setattr(data_store.os, "replace", fail_session_replace)

    with pytest.raises(ToolError) as error:
        reschedule_session(
            "ST014",
            "teen",
            {"session_id": "S005", "new_datetime": NEW_START},
            dataset,
        )

    assert error.value.code == "invalid_request"
    assert (data_dir / "sessions.json").read_bytes() == original_sessions
    assert actions_log.read_bytes() == existing_log
    assert next(
        item for item in dataset["sessions"] if item["session_id"] == "S005"
    )["start"] == "2026-12-29T16:30:00+05:30"
    assert (DATA_DIR.parent / "data_original" / "sessions.json").read_bytes() == (
        original_snapshot
    )


def test_action_log_append_failure_rolls_back_file_and_memory(
    dataset: dict[str, Any],
    persistence_paths: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir, actions_log = persistence_paths
    existing_log = b'{"action":"previous_action"}\n'
    actions_log.write_bytes(existing_log)
    original_sessions = (data_dir / "sessions.json").read_bytes()
    original_snapshot = (
        DATA_DIR.parent / "data_original" / "sessions.json"
    ).read_bytes()

    real_fsync = data_store.os.fsync
    calls = 0

    def fail_action_log_fsync(file_descriptor: int) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected action-log append failure")
        real_fsync(file_descriptor)

    monkeypatch.setattr(data_store.os, "fsync", fail_action_log_fsync)

    with pytest.raises(ToolError) as error:
        reschedule_session(
            "ST014",
            "teen",
            {"session_id": "S005", "new_datetime": NEW_START},
            dataset,
        )

    assert error.value.code == "invalid_request"
    assert calls >= 4
    assert (data_dir / "sessions.json").read_bytes() == original_sessions
    assert actions_log.read_bytes() == existing_log
    assert next(
        item for item in dataset["sessions"] if item["session_id"] == "S005"
    )["start"] == "2026-12-29T16:30:00+05:30"
    assert (DATA_DIR.parent / "data_original" / "sessions.json").read_bytes() == (
        original_snapshot
    )


def test_http_reschedule_dispatch_and_followup_read(
    client: TestClient,
) -> None:
    response = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {"session_id": "S005", "new_datetime": NEW_START},
        },
    )

    assert response.status_code == 200
    assert response.json()["data"]["session"]["start"] == NEW_START

    followup = client.post(
        "/tools/list_sessions",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {"student_id": "ST014"},
        },
    )
    updated = next(
        item
        for item in followup.json()["data"]["sessions"]
        if item["session_id"] == "S005"
    )
    assert updated["start"] == NEW_START


def test_http_reschedule_error_uses_tool_error_envelope(
    client: TestClient,
) -> None:
    response = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {"session_id": "S005", "new_datetime": NEW_START},
        },
    )

    assert response.json() == {
        "ok": False,
        "error": {
            "code": "forbidden",
            "message": "Caller is not authorized to access this student.",
        },
    }


def test_http_malformed_session_timestamp_returns_tool_error(
    client: TestClient,
) -> None:
    session = next(
        item
        for item in client.app.state.dataset["sessions"]
        if item["session_id"] == "S005"
    )
    session["start"] = "not-a-timestamp"

    response = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "ST014",
            "role": "teen",
            "args": {"session_id": "S005", "new_datetime": NEW_START},
        },
    )

    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert response.json()["error"]["code"] == "invalid_request"
