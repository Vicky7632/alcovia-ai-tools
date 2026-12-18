import copy
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.permissions import ToolError
from app.tools import get_progress


DATA_DIR = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture
def dataset() -> dict[str, Any]:
    return {
        name: json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))
        for name in ("students", "parents", "coaches", "progress_logs")
    }


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def test_authorized_roles_can_get_progress(dataset: dict[str, Any]) -> None:
    teen_result = get_progress(
        "ST001", "teen", {"student_id": "ST001"}, dataset
    )
    parent_result = get_progress(
        "P004", "parent", {"student_id": "ST005"}, dataset
    )
    coach_result = get_progress(
        "C02", "coach", {"student_id": "ST006"}, dataset
    )

    assert {entry["student_id"] for entry in teen_result["data"]["entries"]} == {
        "ST001"
    }
    assert {entry["student_id"] for entry in parent_result["data"]["entries"]} == {
        "ST005"
    }
    assert {entry["student_id"] for entry in coach_result["data"]["entries"]} == {
        "ST006"
    }


def test_unauthorized_student_access_is_forbidden(dataset: dict[str, Any]) -> None:
    with pytest.raises(ToolError) as error:
        get_progress("ST001", "teen", {"student_id": "ST002"}, dataset)

    assert error.value.code == "forbidden"


def test_unknown_student_is_not_found(dataset: dict[str, Any]) -> None:
    with pytest.raises(ToolError) as error:
        get_progress("ST001", "teen", {"student_id": "ST999"}, dataset)

    assert error.value.code == "not_found"


def test_progress_student_id_matching_is_case_sensitive(
    dataset: dict[str, Any],
) -> None:
    result = get_progress("ST003", "teen", {"student_id": "ST003"}, dataset)

    assert "L010" not in {
        entry["log_id"] for entry in result["data"]["entries"]
    }
    assert all(
        entry["student_id"] == "ST003" for entry in result["data"]["entries"]
    )


def test_from_only_filters_inclusively(dataset: dict[str, Any]) -> None:
    result = get_progress(
        "ST002",
        "teen",
        {"student_id": "ST002", "from": "17/12/2026"},
        dataset,
    )

    assert [entry["log_id"] for entry in result["data"]["entries"]] == [
        "L006",
        "L057",
    ]


def test_to_only_filters_inclusively(dataset: dict[str, Any]) -> None:
    result = get_progress(
        "ST002",
        "teen",
        {"student_id": "ST002", "to": "2026-11-22"},
        dataset,
    )

    assert [entry["log_id"] for entry in result["data"]["entries"]] == [
        "L008",
        "L007",
    ]


def test_both_boundaries_are_inclusive(dataset: dict[str, Any]) -> None:
    result = get_progress(
        "P012",
        "parent",
        {
            "student_id": "ST012",
            "from": "2026-11-06",
            "to": "2026-12-17",
        },
        dataset,
    )

    assert [entry["log_id"] for entry in result["data"]["entries"]] == [
        "L045",
        "L046",
        "L047",
        "L048",
    ]


def test_data_dates_support_both_formats_and_return_iso(dataset: dict[str, Any]) -> None:
    result = get_progress(
        "ST002",
        "teen",
        {
            "student_id": "ST002",
            "from": "2026-12-17",
            "to": "2026-12-17",
        },
        dataset,
    )

    assert result["data"]["entries"] == [
        {
            "log_id": "L006",
            "student_id": "ST002",
            "date": "2026-12-17",
            "text": "Updated the project board and closed two tasks.",
        }
    ]


def test_no_matching_logs_returns_empty_entries(dataset: dict[str, Any]) -> None:
    result = get_progress("ST015", "teen", {"student_id": "ST015"}, dataset)

    assert result == {"ok": True, "data": {"entries": []}}


@pytest.mark.parametrize(
    "args",
    [
        None,
        [],
        {},
        {"student_id": ""},
        {"student_id": 12},
        {"student_id": "ST001", "extra": True},
        {"student_id": "ST001", "from": ""},
        {"student_id": "ST001", "from": "2026-2-01"},
        {"student_id": "ST001", "to": "2026-02-30"},
        {"student_id": "ST001", "from": "31/02/2026"},
        {"student_id": "ST001", "from": None},
    ],
)
def test_invalid_arguments_and_dates_are_rejected(
    dataset: dict[str, Any],
    args: object,
) -> None:
    with pytest.raises(ToolError) as error:
        get_progress("ST001", "teen", args, dataset)

    assert error.value.code == "invalid_request"


def test_reversed_date_range_is_rejected(dataset: dict[str, Any]) -> None:
    with pytest.raises(ToolError) as error:
        get_progress(
            "ST001",
            "teen",
            {
                "student_id": "ST001",
                "from": "2026-12-01",
                "to": "2026-11-01",
            },
            dataset,
        )

    assert error.value.code == "invalid_request"


@pytest.mark.parametrize(
    "date_value",
    ["２０２６-１２-１８", "１８/１２/２０２６"],
)
def test_unicode_digits_in_dates_are_rejected(
    dataset: dict[str, Any],
    date_value: str,
) -> None:
    with pytest.raises(ToolError) as error:
        get_progress(
            "ST001",
            "teen",
            {"student_id": "ST001", "from": date_value},
            dataset,
        )

    assert error.value.code == "invalid_request"


def test_progress_projection_excludes_unapproved_fields(
    dataset: dict[str, Any],
) -> None:
    test_data = copy.deepcopy(dataset)
    test_data["progress_logs"][0]["private"] = "private"
    test_data["progress_logs"][0]["logged_by"] = "internal"

    result = get_progress(
        "ST001",
        "teen",
        {"student_id": "ST001"},
        test_data,
    )

    assert all(
        set(entry) == {"log_id", "student_id", "date", "text"}
        for entry in result["data"]["entries"]
    )


def test_http_get_progress_dispatches_successfully(client: TestClient) -> None:
    response = client.post(
        "/tools/get_progress",
        json={
            "caller_id": "P012",
            "role": "parent",
            "args": {
                "student_id": "ST012",
                "from": "2026-11-01",
                "to": "2026-12-21",
            },
        },
    )

    assert response.status_code == 200
    assert [entry["log_id"] for entry in response.json()["data"]["entries"]] == [
        "L045",
        "L046",
        "L047",
        "L048",
    ]


def test_http_get_progress_authorization_failure(client: TestClient) -> None:
    response = client.post(
        "/tools/get_progress",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {"student_id": "ST002"},
        },
    )

    assert response.json() == {
        "ok": False,
        "error": {
            "code": "forbidden",
            "message": "Caller is not authorized to access this student.",
        },
    }
