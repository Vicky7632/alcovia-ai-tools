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
from app.tools import escalate_to_coach


DATA_DIR = Path(__file__).resolve().parents[1] / "data"
ARGS = {
    "student_id": "ST009",
    "reason": "mentor_change",
    "summary": "Please review the student's coaching needs.",
}


@pytest.fixture
def dataset() -> dict[str, Any]:
    return {
        name: json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))
        for name in ("students", "parents", "coaches", "meta")
    }


@pytest.fixture
def actions_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    path = tmp_path / "actions_log.jsonl"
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


@pytest.mark.parametrize(
    ("caller_id", "role"),
    [
        ("ST009", "teen"),
        ("P009", "parent"),
        ("C02", "coach"),
    ],
)
def test_authorized_roles_can_escalate(
    dataset: dict[str, Any],
    actions_log: Path,
    caller_id: str,
    role: str,
) -> None:
    result = escalate_to_coach(caller_id, role, ARGS, dataset)

    assert result["ok"] is True
    task = result["data"]["task"]
    assert set(task) == {"task_id", "student_id", "coach_id", "reason"}
    assert task["task_id"].startswith("T-")
    assert task["student_id"] == "ST009"
    assert task["coach_id"] == "C02"
    assert task["reason"] == "mentor_change"

    entry = json.loads(actions_log.read_text(encoding="utf-8").splitlines()[0])
    assert entry == {
        "action": "escalate_to_coach",
        "task_id": task["task_id"],
        "student_id": "ST009",
        "coach_id": "C02",
        "caller_id": caller_id,
        "caller_role": role,
        "reason": "mentor_change",
        "summary": ARGS["summary"],
        "timestamp": dataset["meta"]["now"],
    }


@pytest.mark.parametrize(
    ("caller_id", "role", "student_id"),
    [
        ("P001", "parent", "ST009"),
        ("C01", "coach", "ST009"),
        ("ST001", "teen", "ST009"),
        ("UNKNOWN", "parent", "ST009"),
    ],
)
def test_unauthorized_caller_cannot_escalate(
    dataset: dict[str, Any],
    actions_log: Path,
    caller_id: str,
    role: str,
    student_id: str,
) -> None:
    with pytest.raises(ToolError) as error:
        escalate_to_coach(
            caller_id,
            role,
            {**ARGS, "student_id": student_id},
            dataset,
        )

    assert error.value.code == "forbidden"
    assert not actions_log.exists()


def test_unknown_student_is_not_found_without_logging(
    dataset: dict[str, Any],
    actions_log: Path,
) -> None:
    with pytest.raises(ToolError) as error:
        escalate_to_coach(
            "P009",
            "parent",
            {**ARGS, "student_id": "ST999"},
            dataset,
        )

    assert error.value.code == "not_found"
    assert not actions_log.exists()


@pytest.mark.parametrize(
    ("change", "expected_code"),
    [
        ("missing", "not_found"),
        ("duplicate", "needs_clarification"),
        ("inconsistent", "needs_clarification"),
    ],
)
def test_unresolvable_assigned_coach_fails_closed(
    dataset: dict[str, Any],
    actions_log: Path,
    change: str,
    expected_code: str,
) -> None:
    if change == "missing":
        dataset["coaches"] = [
            coach for coach in dataset["coaches"] if coach["coach_id"] != "C02"
        ]
    elif change == "duplicate":
        coach = next(
            coach for coach in dataset["coaches"] if coach["coach_id"] == "C02"
        )
        dataset["coaches"].append(copy.deepcopy(coach))
    else:
        coach = next(
            coach for coach in dataset["coaches"] if coach["coach_id"] == "C02"
        )
        coach["student_ids"].remove("ST009")

    with pytest.raises(ToolError) as error:
        escalate_to_coach("P009", "parent", ARGS, dataset)

    assert error.value.code == expected_code
    assert not actions_log.exists()


@pytest.mark.parametrize(
    "args",
    [
        None,
        {},
        {"reason": "mentor_change", "summary": "Please review."},
        {"student_id": "ST009", "summary": "Please review."},
        {"student_id": "ST009", "reason": "mentor_change"},
        {**ARGS, "extra": "not allowed"},
        {**ARGS, "student_id": 9},
        {**ARGS, "student_id": ""},
        {**ARGS, "student_id": " "},
        {**ARGS, "reason": None},
        {**ARGS, "reason": ""},
        {**ARGS, "reason": "  "},
        {**ARGS, "summary": 12},
        {**ARGS, "summary": ""},
        {**ARGS, "summary": "\t"},
    ],
)
def test_invalid_arguments_are_rejected_without_logging(
    dataset: dict[str, Any],
    actions_log: Path,
    args: object,
) -> None:
    with pytest.raises(ToolError) as error:
        escalate_to_coach("P009", "parent", args, dataset)

    assert error.value.code == "invalid_request"
    assert not actions_log.exists()


def test_success_preserves_existing_log_and_returns_private_projection(
    dataset: dict[str, Any],
    actions_log: Path,
) -> None:
    previous_entry = {"action": "previous_action"}
    actions_log.write_text(json.dumps(previous_entry) + "\n", encoding="utf-8")

    result = escalate_to_coach("P009", "parent", ARGS, dataset)

    assert result["data"]["task"] == {
        "task_id": result["data"]["task"]["task_id"],
        "student_id": "ST009",
        "coach_id": "C02",
        "reason": "mentor_change",
    }
    assert "summary" not in result["data"]["task"]
    assert "email" not in result["data"]["task"]
    entries = [
        json.loads(line)
        for line in actions_log.read_text(encoding="utf-8").splitlines()
    ]
    assert entries[0] == previous_entry
    assert entries[1]["timestamp"] == dataset["meta"]["now"]
    assert entries[1]["summary"] == ARGS["summary"]


def test_sequential_escalations_use_unique_task_ids(
    dataset: dict[str, Any],
    actions_log: Path,
) -> None:
    first = escalate_to_coach("P009", "parent", ARGS, dataset)
    second = escalate_to_coach("P009", "parent", ARGS, dataset)

    assert (
        first["data"]["task"]["task_id"]
        != second["data"]["task"]["task_id"]
    )
    assert len(actions_log.read_text(encoding="utf-8").splitlines()) == 2


@pytest.mark.parametrize("existing_log", [False, True])
def test_partial_action_log_append_is_rolled_back(
    dataset: dict[str, Any],
    actions_log: Path,
    monkeypatch: pytest.MonkeyPatch,
    existing_log: bool,
) -> None:
    prior_content = b'{"action":"previous_action"}\n'
    if existing_log:
        actions_log.write_bytes(prior_content)

    path_type = type(actions_log)
    original_open = path_type.open

    class PartialWrite:
        def __init__(self, file: Any) -> None:
            self.file = file

        def __enter__(self) -> "PartialWrite":
            self.file.__enter__()
            return self

        def __exit__(self, *args: object) -> object:
            return self.file.__exit__(*args)

        def write(self, content: bytes) -> int:
            self.file.write(content[:8])
            self.file.flush()
            raise OSError("injected partial append failure")

        def flush(self) -> None:
            self.file.flush()

        def fileno(self) -> int:
            return self.file.fileno()

    def fail_partial_append(
        path: Path,
        mode: str = "r",
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        file = original_open(path, mode, *args, **kwargs)
        if path == actions_log and mode == "ab":
            return PartialWrite(file)
        return file

    monkeypatch.setattr(path_type, "open", fail_partial_append)

    with pytest.raises(ToolError) as error:
        escalate_to_coach("P009", "parent", ARGS, dataset)

    assert error.value.code == "invalid_request"
    if existing_log:
        assert actions_log.read_bytes() == prior_content
    else:
        assert not actions_log.exists()


def test_http_escalation_success_and_forbidden_error(
    client: TestClient,
) -> None:
    response = client.post(
        "/tools/escalate_to_coach",
        json={
            "caller_id": "P009",
            "role": "parent",
            "args": ARGS,
        },
    )

    assert response.status_code == 200
    task = response.json()["data"]["task"]
    assert set(task) == {"task_id", "student_id", "coach_id", "reason"}

    forbidden = client.post(
        "/tools/escalate_to_coach",
        json={
            "caller_id": "P001",
            "role": "parent",
            "args": ARGS,
        },
    )
    assert forbidden.status_code == 200
    assert forbidden.json() == {
        "ok": False,
        "error": {
            "code": "forbidden",
            "message": "Caller is not authorized to access this student.",
        },
    }
