import json
from pathlib import Path
from typing import Any

import pytest

from app.permissions import (
    Caller,
    ToolError,
    accessible_student_ids,
    authenticate_caller,
    authorize_student_access,
)


DATA_DIR = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture
def identity_data() -> dict[str, Any]:
    return {
        name: json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))
        for name in ("students", "parents", "coaches")
    }


@pytest.mark.parametrize(
    ("caller_id", "role", "student_id"),
    [
        ("ST001", "teen", "ST001"),
        ("P001", "parent", "ST001"),
        ("C01", "coach", "ST001"),
    ],
)
def test_each_role_can_access_an_assigned_student(
    identity_data: dict[str, Any],
    caller_id: str,
    role: str,
    student_id: str,
) -> None:
    caller = authenticate_caller(caller_id, role, identity_data)

    authorize_student_access(caller, student_id, identity_data)


def test_parent_can_access_both_linked_students(identity_data: dict[str, Any]) -> None:
    caller = authenticate_caller("P004", "parent", identity_data)

    assert accessible_student_ids(caller, identity_data) == frozenset(
        {"ST005", "ST006"}
    )
    authorize_student_access(caller, "ST005", identity_data)
    authorize_student_access(caller, "ST006", identity_data)


@pytest.mark.parametrize("parent_id", ["P006", "P007"])
def test_each_parent_linked_to_shared_student_can_access_it(
    identity_data: dict[str, Any],
    parent_id: str,
) -> None:
    caller = authenticate_caller(parent_id, "parent", identity_data)

    authorize_student_access(caller, "ST008", identity_data)


def test_unknown_caller_and_role_mismatch_are_forbidden(
    identity_data: dict[str, Any],
) -> None:
    with pytest.raises(ToolError) as unknown:
        authenticate_caller("P999", "parent", identity_data)
    with pytest.raises(ToolError) as mismatch:
        authenticate_caller("P001", "teen", identity_data)

    assert unknown.value.code == "forbidden"
    assert mismatch.value.code == "forbidden"
    assert unknown.value.message == mismatch.value.message


@pytest.mark.parametrize(
    ("caller_id", "role", "student_id"),
    [
        ("P001", "parent", "ST006"),
        ("C01", "coach", "ST006"),
        ("ST001", "teen", "ST002"),
    ],
)
def test_caller_cannot_access_unlinked_student(
    identity_data: dict[str, Any],
    caller_id: str,
    role: str,
    student_id: str,
) -> None:
    caller = authenticate_caller(caller_id, role, identity_data)

    with pytest.raises(ToolError) as error:
        authorize_student_access(caller, student_id, identity_data)

    assert error.value.code == "forbidden"
    assert student_id not in error.value.message
    assert "+91-" not in error.value.message


def test_missing_student_is_not_found(identity_data: dict[str, Any]) -> None:
    caller = authenticate_caller("P001", "parent", identity_data)

    with pytest.raises(ToolError) as error:
        authorize_student_access(caller, "ST999", identity_data)

    assert error.value.code == "not_found"
    assert error.value.to_response() == {
        "ok": False,
        "error": {"code": "not_found", "message": "Student not found."},
    }


@pytest.mark.parametrize(
    "code",
    ["forbidden", "not_found", "invalid_request", "needs_clarification"],
)
def test_tool_error_response_matches_contract(code: str) -> None:
    error = ToolError(code, "Request could not be completed.")

    assert error.to_response() == {
        "ok": False,
        "error": {
            "code": code,
            "message": "Request could not be completed.",
        },
    }


@pytest.mark.parametrize(
    ("caller_id", "role"),
    [
        (None, "parent"),
        ("", "parent"),
        (" P001", "parent"),
        (1, "parent"),
        ("P001", None),
        ("P001", "administrator"),
        ("ST001", "student"),
    ],
)
def test_malformed_caller_information_is_invalid_request(
    identity_data: dict[str, Any],
    caller_id: object,
    role: object,
) -> None:
    with pytest.raises(ToolError) as error:
        authenticate_caller(caller_id, role, identity_data)

    assert error.value.code == "invalid_request"


def test_malformed_relationship_fails_closed(identity_data: dict[str, Any]) -> None:
    caller = authenticate_caller("P001", "parent", identity_data)
    parent = next(
        record for record in identity_data["parents"] if record["parent_id"] == "P001"
    )
    parent["student_ids"] = None

    with pytest.raises(ToolError) as error:
        authorize_student_access(caller, "ST001", identity_data)

    assert error.value.code == "forbidden"


def test_forged_role_context_cannot_authorize_access(
    identity_data: dict[str, Any],
) -> None:
    with pytest.raises(ToolError) as error:
        authorize_student_access(Caller("P001", "coach"), "ST001", identity_data)

    assert error.value.code == "forbidden"
