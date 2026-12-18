import json
from pathlib import Path
from typing import Any

import pytest

from app.permissions import ToolError
from app.tools import list_students


DATA_DIR = Path(__file__).resolve().parents[1] / "data"
PUBLIC_FIELDS = {"student_id", "name", "grade", "coach_id", "status"}


@pytest.fixture
def dataset() -> dict[str, Any]:
    return {
        name: json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))
        for name in ("students", "parents", "coaches")
    }


@pytest.mark.parametrize(
    ("caller_id", "role", "expected_ids"),
    [
        ("ST001", "teen", ["ST001"]),
        ("P004", "parent", ["ST005", "ST006"]),
        ("C01", "coach", ["ST001", "ST002", "ST005", "ST008", "ST012"]),
    ],
)
def test_list_students_scopes_all_roles(
    dataset: dict[str, Any],
    caller_id: str,
    role: str,
    expected_ids: list[str],
) -> None:
    result = list_students(caller_id, role, {}, dataset)

    assert result["ok"] is True
    students = result["data"]["students"]
    assert [student["student_id"] for student in students] == expected_ids
    assert all(set(student) == PUBLIC_FIELDS for student in students)
    assert all(
        "phone" not in student and "parent_ids" not in student
        for student in students
    )


def test_name_filter_is_case_insensitive_and_trims_whitespace(
    dataset: dict[str, Any],
) -> None:
    result = list_students("C02", "coach", {"name": "  AARAV KHANNA "}, dataset)

    assert [student["student_id"] for student in result["data"]["students"]] == [
        "ST011"
    ]
    assert result["data"]["students"][0]["name"] == " aarav khanna"


def test_name_filter_cannot_reveal_unlinked_student(
    dataset: dict[str, Any],
) -> None:
    result = list_students("P001", "parent", {"name": "Anaya"}, dataset)

    assert result == {"ok": True, "data": {"students": []}}


def test_unknown_caller_is_forbidden(dataset: dict[str, Any]) -> None:
    with pytest.raises(ToolError) as error:
        list_students("P999", "parent", {}, dataset)

    assert error.value.code == "forbidden"
    assert "P999" not in error.value.message


def test_no_matching_name_returns_empty_results(dataset: dict[str, Any]) -> None:
    result = list_students("ST001", "teen", {"name": "not a real student"}, dataset)

    assert result == {"ok": True, "data": {"students": []}}


@pytest.mark.parametrize(
    "args",
    [
        {"name": 12},
        {"student_id": "ST001"},
    ],
)
def test_invalid_arguments_are_rejected(
    dataset: dict[str, Any],
    args: dict[str, Any],
) -> None:
    with pytest.raises(ToolError) as error:
        list_students("ST001", "teen", args, dataset)

    assert error.value.code == "invalid_request"
