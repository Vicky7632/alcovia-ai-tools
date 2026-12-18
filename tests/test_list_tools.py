import copy
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.data_store as data_store
import app.main as main


DATA_DIR = Path(__file__).resolve().parents[1] / "data"
EXPECTED_REQUIRED = {
    "list_students": [],
    "get_roadmap": ["student_id"],
    "list_sessions": ["student_id"],
    "get_progress": ["student_id"],
    "search_faqs": ["query"],
    "reschedule_session": ["session_id", "new_datetime"],
    "escalate_to_coach": ["student_id", "reason", "summary"],
    "log_feedback": ["student_id", "text"],
}
EXPECTED_PROPERTIES = {
    "list_students": {"name": "string"},
    "get_roadmap": {"student_id": "string"},
    "list_sessions": {"student_id": "string", "status": "string"},
    "get_progress": {
        "student_id": "string",
        "from": "string",
        "to": "string",
    },
    "search_faqs": {"query": "string"},
    "reschedule_session": {
        "session_id": "string",
        "new_datetime": "string",
    },
    "escalate_to_coach": {
        "student_id": "string",
        "reason": "string",
        "summary": "string",
    },
    "log_feedback": {"student_id": "string", "text": "string"},
}


@pytest.fixture
def dataset() -> dict[str, Any]:
    return {
        name: json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))
        for name in ("students", "parents", "coaches")
    }


@pytest.fixture
def actions_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    path = tmp_path / "actions_log.jsonl"
    path.write_text('{"action":"existing"}\n', encoding="utf-8")
    monkeypatch.setattr(data_store, "ACTIONS_LOG_PATH", path)
    return path


@pytest.fixture
def client(
    dataset: dict[str, Any],
    actions_log: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    monkeypatch.setattr(main, "load_dataset", lambda: copy.deepcopy(dataset))
    with TestClient(main.app) as test_client:
        yield test_client


def test_tools_endpoint_returns_200_and_stable_tool_list(
    client: TestClient,
) -> None:
    first = client.get("/tools")
    second = client.get("/tools")

    assert first.status_code == 200
    assert first.json() == second.json()
    assert isinstance(first.json()["tools"], list)


def test_all_eight_tools_are_present_exactly_once(client: TestClient) -> None:
    tools = client.get("/tools").json()["tools"]
    names = [tool["name"] for tool in tools]

    assert names == list(EXPECTED_REQUIRED)
    assert len(names) == 8
    assert len(names) == len(set(names))


def test_tool_descriptions_and_parameter_schemas_are_valid(
    client: TestClient,
) -> None:
    tools = client.get("/tools").json()["tools"]

    for tool in tools:
        assert isinstance(tool["description"], str)
        assert tool["description"].strip()

        schema = tool["parameters"]
        assert schema["type"] == "object"
        assert isinstance(schema["properties"], dict)
        assert schema["required"] == EXPECTED_REQUIRED[tool["name"]]
        assert set(schema["properties"]) == set(
            EXPECTED_PROPERTIES[tool["name"]]
        )
        assert schema["additionalProperties"] is False
        assert set(schema["required"]).issubset(schema["properties"])

        for name, property_schema in schema["properties"].items():
            assert property_schema["type"] == EXPECTED_PROPERTIES[tool["name"]][name]
            assert isinstance(property_schema.get("description"), str)
            assert property_schema["description"].strip()


def test_optional_status_enum_and_date_format_descriptions(
    client: TestClient,
) -> None:
    tools = {
        tool["name"]: tool
        for tool in client.get("/tools").json()["tools"]
    }

    status = tools["list_sessions"]["parameters"]["properties"]["status"]
    assert status["enum"] == ["upcoming", "past"]
    assert "status" not in tools["list_sessions"]["parameters"]["required"]

    progress = tools["get_progress"]["parameters"]
    assert "from" not in progress["required"]
    assert "to" not in progress["required"]
    for name in ("from", "to"):
        description = progress["properties"][name]["description"]
        assert "YYYY-MM-DD" in description
        assert "DD/MM/YYYY" in description

    new_datetime = tools["reschedule_session"]["parameters"]["properties"][
        "new_datetime"
    ]["description"]
    assert "ISO 8601" in new_datetime
    assert "timezone" in new_datetime


def test_tools_endpoint_does_not_mutate_dataset_or_action_log(
    client: TestClient,
    actions_log: Path,
) -> None:
    dataset_before = copy.deepcopy(client.app.state.dataset)
    log_before = actions_log.read_bytes()

    response = client.get("/tools")

    assert response.status_code == 200
    assert client.app.state.dataset == dataset_before
    assert actions_log.read_bytes() == log_before


def test_tools_endpoint_does_not_depend_on_loaded_dataset(
    client: TestClient,
) -> None:
    client.app.state.dataset = None

    response = client.get("/tools")

    assert response.status_code == 200
    assert len(response.json()["tools"]) == 8


def test_existing_post_dispatch_behavior_is_unchanged(
    client: TestClient,
) -> None:
    response = client.post(
        "/tools/list_students",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {},
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "data": {
            "students": [
                {
                    "student_id": "ST001",
                    "name": "Ishaan Verma",
                    "grade": 8,
                    "coach_id": "C01",
                    "status": "active",
                }
            ]
        },
    }
