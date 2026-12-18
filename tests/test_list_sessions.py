import copy
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.permissions import ToolError
from app.tools import list_sessions


DATA_DIR = Path(__file__).resolve().parents[1] / "data"
SESSION_FIELDS = {
    "session_id",
    "student_id",
    "type",
    "mentor_name",
    "start",
    "duration_min",
    "status",
    "summary",
}


@pytest.fixture
def dataset() -> dict[str, Any]:
    return {
        name: json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))
        for name in ("students", "parents", "coaches", "sessions", "meta")
    }


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.parametrize(
    ("caller_id", "role", "student_id", "expected_session_ids"),
    [
        ("ST001", "teen", "ST001", ["S015", "S014", "S013", "S001", "S016"]),
        ("P004", "parent", "ST005", ["S030", "S029", "S031", "S032", "S002"]),
        ("C01", "coach", "ST001", ["S015", "S014", "S013", "S001", "S016"]),
    ],
)
def test_authorized_roles_list_only_the_requested_student_sessions(
    dataset: dict[str, Any],
    caller_id: str,
    role: str,
    student_id: str,
    expected_session_ids: list[str],
) -> None:
    result = list_sessions(caller_id, role, {"student_id": student_id}, dataset)

    assert [item["session_id"] for item in result["data"]["sessions"]] == (
        expected_session_ids
    )
    assert all(item["student_id"] == student_id for item in result["data"]["sessions"])


def test_unauthorized_student_access_is_forbidden(dataset: dict[str, Any]) -> None:
    with pytest.raises(ToolError) as error:
        list_sessions("ST001", "teen", {"student_id": "ST002"}, dataset)

    assert error.value.code == "forbidden"


def test_unknown_student_is_not_found(dataset: dict[str, Any]) -> None:
    with pytest.raises(ToolError) as error:
        list_sessions("ST001", "teen", {"student_id": "ST999"}, dataset)

    assert error.value.code == "not_found"


def test_upcoming_and_past_use_meta_timestamp(dataset: dict[str, Any]) -> None:
    upcoming = list_sessions(
        "ST001",
        "teen",
        {"student_id": "ST001", "status": "upcoming"},
        dataset,
    )
    past = list_sessions(
        "ST001",
        "teen",
        {"student_id": "ST001", "status": "past"},
        dataset,
    )

    assert [item["session_id"] for item in upcoming["data"]["sessions"]] == [
        "S001",
        "S016",
    ]
    assert [item["session_id"] for item in past["data"]["sessions"]] == [
        "S015",
        "S014",
        "S013",
    ]


def test_timezone_offsets_are_compared_as_aware_instants(
    dataset: dict[str, Any],
) -> None:
    result = list_sessions(
        "ST007",
        "teen",
        {"student_id": "ST007", "status": "upcoming"},
        dataset,
    )

    assert [item["session_id"] for item in result["data"]["sessions"]] == [
        "S007",
        "S040",
    ]
    assert result["data"]["sessions"][0]["start"] == "2026-12-21T06:00:00Z"


def test_time_filter_does_not_override_session_state(dataset: dict[str, Any]) -> None:
    result = list_sessions(
        "ST004",
        "teen",
        {"student_id": "ST004", "status": "upcoming"},
        dataset,
    )

    assert [item["session_id"] for item in result["data"]["sessions"]] == [
        "S009",
        "S028",
    ]
    assert result["data"]["sessions"][0]["status"] == "cancelled"

    past = list_sessions(
        "ST002",
        "teen",
        {"student_id": "ST002", "status": "past"},
        dataset,
    )
    stale_scheduled_session = next(
        item for item in past["data"]["sessions"] if item["session_id"] == "S006"
    )
    assert stale_scheduled_session["status"] == "scheduled"


def test_start_equal_to_meta_now_is_past(dataset: dict[str, Any]) -> None:
    test_data = copy.deepcopy(dataset)
    session = next(item for item in test_data["sessions"] if item["session_id"] == "S001")
    session["start"] = test_data["meta"]["now"]

    upcoming = list_sessions(
        "ST001",
        "teen",
        {"student_id": "ST001", "status": "upcoming"},
        test_data,
    )
    past = list_sessions(
        "ST001",
        "teen",
        {"student_id": "ST001", "status": "past"},
        test_data,
    )

    assert "S001" not in [item["session_id"] for item in upcoming["data"]["sessions"]]
    assert "S001" in [item["session_id"] for item in past["data"]["sessions"]]


def test_no_matching_sessions_returns_empty_list(dataset: dict[str, Any]) -> None:
    result = list_sessions(
        "ST015",
        "teen",
        {"student_id": "ST015", "status": "past"},
        dataset,
    )

    assert result == {"ok": True, "data": {"sessions": []}}


@pytest.mark.parametrize(
    "args",
    [
        None,
        [],
        {},
        {"student_id": ""},
        {"student_id": 12},
        {"student_id": "ST001", "extra": True},
        {"student_id": "ST001", "status": "future"},
        {"student_id": "ST001", "status": None},
    ],
)
def test_invalid_arguments_are_rejected(
    dataset: dict[str, Any],
    args: object,
) -> None:
    with pytest.raises(ToolError) as error:
        list_sessions("ST001", "teen", args, dataset)

    assert error.value.code == "invalid_request"


def test_naive_session_timestamp_is_rejected(dataset: dict[str, Any]) -> None:
    test_data = copy.deepcopy(dataset)
    session = next(item for item in test_data["sessions"] if item["session_id"] == "S001")
    session["start"] = "2026-12-22T18:00:00"

    with pytest.raises(ToolError) as error:
        list_sessions("ST001", "teen", {"student_id": "ST001"}, test_data)

    assert error.value.code == "invalid_request"


def test_session_output_omits_internal_and_private_fields(
    dataset: dict[str, Any],
) -> None:
    result = list_sessions("ST001", "teen", {"student_id": "ST001"}, dataset)

    assert all(set(session) == SESSION_FIELDS for session in result["data"]["sessions"])
    assert all(
        "internal_note" not in session
        and "mentor_id" not in session
        and "summary_for_family" not in session
        for session in result["data"]["sessions"]
    )
    assert all(session["summary"] is None for session in result["data"]["sessions"])


def test_parent_receives_family_summary(dataset: dict[str, Any]) -> None:
    result = list_sessions("P002", "parent", {"student_id": "ST002"}, dataset)
    session = next(
        item for item in result["data"]["sessions"] if item["session_id"] == "S017"
    )

    assert session["summary"] == "Reviewed progress and set tasks for next week."


@pytest.mark.parametrize(
    ("caller_id", "role"),
    [("ST002", "teen"), ("C01", "coach")],
)
def test_non_parent_does_not_receive_family_summary(
    dataset: dict[str, Any],
    caller_id: str,
    role: str,
) -> None:
    result = list_sessions(caller_id, role, {"student_id": "ST002"}, dataset)
    session = next(
        item for item in result["data"]["sessions"] if item["session_id"] == "S017"
    )

    assert session["summary"] is None


def test_duplicate_session_ids_appear_only_once(dataset: dict[str, Any]) -> None:
    result = list_sessions("ST012", "teen", {"student_id": "ST012"}, dataset)
    session_ids = [
        item["session_id"] for item in result["data"]["sessions"]
    ]

    assert session_ids.count("S057") == 1
    assert len(session_ids) == len(set(session_ids))


def test_http_list_sessions_dispatches_successfully(client: TestClient) -> None:
    response = client.post(
        "/tools/list_sessions",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {"student_id": "ST001", "status": "upcoming"},
        },
    )

    assert response.status_code == 200
    assert [item["session_id"] for item in response.json()["data"]["sessions"]] == [
        "S001",
        "S016",
    ]
