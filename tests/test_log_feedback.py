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
from app.tools import log_feedback


DATA_DIR = Path(__file__).resolve().parents[1] / "data"
ARGS = {
    "student_id": "ST010",
    "text": "The last workshop was too fast. I could not finish the exercise.",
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
        ("ST010", "teen"),
        ("P010", "parent"),
        ("C03", "coach"),
    ],
)
def test_authorized_roles_can_log_feedback(
    dataset: dict[str, Any],
    actions_log: Path,
    caller_id: str,
    role: str,
) -> None:
    result = log_feedback(caller_id, role, ARGS, dataset)

    feedback = result["data"]["feedback"]
    assert result == {
        "ok": True,
        "data": {
            "feedback": {
                "feedback_id": feedback["feedback_id"],
                "student_id": "ST010",
            }
        },
    }
    assert feedback["feedback_id"].startswith("FB-")

    entry = json.loads(actions_log.read_text(encoding="utf-8").splitlines()[0])
    assert entry == {
        "action": "log_feedback",
        "feedback_id": feedback["feedback_id"],
        "student_id": "ST010",
        "caller_id": caller_id,
        "caller_role": role,
        "text": ARGS["text"],
        "timestamp": dataset["meta"]["now"],
    }
    assert "text" not in feedback


@pytest.mark.parametrize(
    ("caller_id", "role"),
    [
        ("P001", "parent"),
        ("ST001", "teen"),
        ("C01", "coach"),
        ("UNKNOWN", "parent"),
    ],
)
def test_unauthorized_caller_cannot_log_feedback(
    dataset: dict[str, Any],
    actions_log: Path,
    caller_id: str,
    role: str,
) -> None:
    with pytest.raises(ToolError) as error:
        log_feedback(caller_id, role, ARGS, dataset)

    assert error.value.code == "forbidden"
    assert not actions_log.exists()


def test_unknown_student_is_not_found_without_logging(
    dataset: dict[str, Any],
    actions_log: Path,
) -> None:
    with pytest.raises(ToolError) as error:
        log_feedback(
            "P010",
            "parent",
            {**ARGS, "student_id": "ST999"},
            dataset,
        )

    assert error.value.code == "not_found"
    assert not actions_log.exists()


@pytest.mark.parametrize(
    "args",
    [
        None,
        {},
        {"text": "Missing student id."},
        {"student_id": "ST010"},
        {**ARGS, "extra": "not allowed"},
        {**ARGS, "student_id": 10},
        {**ARGS, "student_id": ""},
        {**ARGS, "student_id": " "},
        {**ARGS, "text": None},
        {**ARGS, "text": 4},
        {**ARGS, "text": ""},
        {**ARGS, "text": " \t "},
    ],
)
def test_invalid_arguments_are_rejected_without_logging(
    dataset: dict[str, Any],
    actions_log: Path,
    args: object,
) -> None:
    with pytest.raises(ToolError) as error:
        log_feedback("P010", "parent", args, dataset)

    assert error.value.code == "invalid_request"
    assert not actions_log.exists()


def test_success_preserves_existing_action_log_entries(
    dataset: dict[str, Any],
    actions_log: Path,
) -> None:
    previous_entry = {"action": "previous_action"}
    actions_log.write_text(json.dumps(previous_entry) + "\n", encoding="utf-8")

    result = log_feedback("P010", "parent", ARGS, dataset)

    entries = [
        json.loads(line)
        for line in actions_log.read_text(encoding="utf-8").splitlines()
    ]
    assert entries[0] == previous_entry
    assert entries[1]["action"] == "log_feedback"
    assert entries[1]["feedback_id"] == result["data"]["feedback"]["feedback_id"]
    assert entries[1]["timestamp"] == dataset["meta"]["now"]


def test_sequential_feedback_entries_have_unique_ids(
    dataset: dict[str, Any],
    actions_log: Path,
) -> None:
    first = log_feedback("P010", "parent", ARGS, dataset)
    second = log_feedback("P010", "parent", ARGS, dataset)

    first_id = first["data"]["feedback"]["feedback_id"]
    second_id = second["data"]["feedback"]["feedback_id"]
    assert first_id != second_id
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
        log_feedback("P010", "parent", ARGS, dataset)

    assert error.value.code == "invalid_request"
    if existing_log:
        assert actions_log.read_bytes() == prior_content
    else:
        assert not actions_log.exists()


def test_http_feedback_success_and_error_envelopes(
    client: TestClient,
) -> None:
    response = client.post(
        "/tools/log_feedback",
        json={
            "caller_id": "ST010",
            "role": "teen",
            "args": ARGS,
        },
    )

    assert response.status_code == 200
    feedback = response.json()["data"]["feedback"]
    assert set(feedback) == {"feedback_id", "student_id"}
    assert "text" not in feedback

    forbidden = client.post(
        "/tools/log_feedback",
        json={
            "caller_id": "ST001",
            "role": "teen",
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

    invalid = client.post(
        "/tools/log_feedback",
        json={
            "caller_id": "ST010",
            "role": "teen",
            "args": {**ARGS, "text": " "},
        },
    )
    assert invalid.status_code == 200
    assert invalid.json()["ok"] is False
    assert invalid.json()["error"]["code"] == "invalid_request"
