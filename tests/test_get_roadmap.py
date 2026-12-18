import copy
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.permissions import ToolError
from app.tools import get_roadmap


DATA_DIR = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture
def dataset() -> dict[str, Any]:
    return {
        name: json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))
        for name in ("students", "parents", "coaches", "roadmaps")
    }


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def _expected_roadmap(roadmap: dict[str, Any]) -> dict[str, Any]:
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


@pytest.mark.parametrize(
    ("caller_id", "role", "student_id"),
    [
        ("ST001", "teen", "ST001"),
        ("P001", "parent", "ST001"),
        ("C01", "coach", "ST001"),
    ],
)
def test_authorized_callers_can_get_roadmap(
    dataset: dict[str, Any],
    caller_id: str,
    role: str,
    student_id: str,
) -> None:
    roadmap = next(
        item for item in dataset["roadmaps"] if item["student_id"] == student_id
    )

    assert get_roadmap(
        caller_id,
        role,
        {"student_id": student_id},
        dataset,
    ) == _expected_roadmap(roadmap)


def test_unauthorized_student_access_is_forbidden(dataset: dict[str, Any]) -> None:
    with pytest.raises(ToolError) as error:
        get_roadmap("ST001", "teen", {"student_id": "ST002"}, dataset)

    assert error.value.code == "forbidden"


def test_unknown_student_is_not_found(dataset: dict[str, Any]) -> None:
    with pytest.raises(ToolError) as error:
        get_roadmap("ST001", "teen", {"student_id": "ST999"}, dataset)

    assert error.value.code == "not_found"
    assert error.value.message == "Student not found."


def test_existing_student_without_roadmap_is_not_found(
    dataset: dict[str, Any],
) -> None:
    with pytest.raises(ToolError) as error:
        get_roadmap("ST015", "teen", {"student_id": "ST015"}, dataset)

    assert error.value.code == "not_found"
    assert error.value.message == "Roadmap not found."


@pytest.mark.parametrize(
    "args",
    [
        None,
        [],
        {},
        {"student_id": ""},
        {"student_id": " "},
        {"student_id": 12},
        {"student_id": "ST001", "extra": True},
    ],
)
def test_invalid_arguments_are_rejected(
    dataset: dict[str, Any],
    args: object,
) -> None:
    with pytest.raises(ToolError) as error:
        get_roadmap("ST001", "teen", args, dataset)

    assert error.value.code == "invalid_request"


def test_roadmap_projection_excludes_unapproved_source_fields(
    dataset: dict[str, Any],
) -> None:
    test_data = copy.deepcopy(dataset)
    roadmap = test_data["roadmaps"][0]
    roadmap["internal_note"] = "private"
    roadmap["goals"][0]["private"] = "private"
    roadmap["goals"][0]["milestones"][0]["phone"] = "private"

    result = get_roadmap(
        "ST001",
        "teen",
        {"student_id": "ST001"},
        test_data,
    )
    roadmap_result = result["data"]

    assert set(roadmap_result) == {"student_id", "updated_at", "goals"}
    for goal in roadmap_result["goals"]:
        assert set(goal) == {"goal_id", "title", "milestones"}
        for milestone in goal["milestones"]:
            assert set(milestone) == {
                "milestone_id",
                "title",
                "status",
                "due_date",
            }


def test_http_get_roadmap_success(
    client: TestClient,
    dataset: dict[str, Any],
) -> None:
    response = client.post(
        "/tools/get_roadmap",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {"student_id": "ST001"},
        },
    )

    assert response.status_code == 200
    roadmap = next(
        item for item in dataset["roadmaps"] if item["student_id"] == "ST001"
    )
    assert response.json() == _expected_roadmap(roadmap)


def test_http_get_roadmap_authorization_failure(client: TestClient) -> None:
    response = client.post(
        "/tools/get_roadmap",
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
