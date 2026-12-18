import copy
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.data_store as data_store
import app.main as main
from app.data_store import DATA_FILES, DataStoreError


@pytest.fixture
def reset_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    data_dir = tmp_path / "data"
    original_dir = tmp_path / "data_original"
    data_dir.mkdir()
    original_dir.mkdir()

    snapshot_bytes: dict[str, bytes] = {}
    current_bytes: dict[str, bytes] = {}
    for key, filename in DATA_FILES.items():
        snapshot_bytes[filename] = (
            json.dumps({"snapshot": key, "file": filename}) + "\n"
        ).encode("utf-8")
        current_bytes[filename] = (
            json.dumps({"current": key, "file": filename}) + "\n"
        ).encode("utf-8")
        (original_dir / filename).write_bytes(snapshot_bytes[filename])
        (data_dir / filename).write_bytes(current_bytes[filename])

    actions_log = tmp_path / "actions_log.jsonl"
    original_log = b'{"action":"before_reset"}\n'
    actions_log.write_bytes(original_log)

    monkeypatch.setattr(data_store, "DATA_DIR", data_dir)
    monkeypatch.setattr(data_store, "ORIGINAL_DATA_DIR", original_dir)
    monkeypatch.setattr(data_store, "ACTIONS_LOG_PATH", actions_log)

    return {
        "data_dir": data_dir,
        "original_dir": original_dir,
        "actions_log": actions_log,
        "original_log": original_log,
        "snapshot_bytes": snapshot_bytes,
        "current_bytes": current_bytes,
        "initial_dataset": {"marker": "before reset"},
    }


@pytest.fixture
def client(
    reset_files: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    monkeypatch.setattr(
        main,
        "load_dataset",
        lambda: copy.deepcopy(reset_files["initial_dataset"]),
    )
    with TestClient(main.app) as test_client:
        yield test_client


def _read_dataset(directory: Path) -> dict[str, Any]:
    return {
        key: json.loads((directory / filename).read_text(encoding="utf-8"))
        for key, filename in DATA_FILES.items()
    }


def test_reset_dataset_restores_all_files_and_clears_action_log(
    reset_files: dict[str, Any],
) -> None:
    original_snapshot = {
        filename: (reset_files["original_dir"] / filename).read_bytes()
        for filename in DATA_FILES.values()
    }

    restored = data_store.reset_dataset()

    assert restored == _read_dataset(reset_files["original_dir"])
    assert {
        filename: (reset_files["data_dir"] / filename).read_bytes()
        for filename in DATA_FILES.values()
    } == reset_files["snapshot_bytes"]
    assert reset_files["actions_log"].read_bytes() == b""
    assert {
        filename: (reset_files["original_dir"] / filename).read_bytes()
        for filename in DATA_FILES.values()
    } == original_snapshot


def test_reset_creates_empty_action_log_when_it_did_not_exist(
    reset_files: dict[str, Any],
) -> None:
    reset_files["actions_log"].unlink()

    data_store.reset_dataset()

    assert {
        filename: (reset_files["data_dir"] / filename).read_bytes()
        for filename in DATA_FILES.values()
    } == reset_files["snapshot_bytes"]
    assert reset_files["actions_log"].exists()
    assert reset_files["actions_log"].read_bytes() == b""


def test_reset_endpoint_updates_in_memory_dataset(
    client: TestClient,
    reset_files: dict[str, Any],
) -> None:
    response = client.post("/reset")

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "data": {"message": "Dataset reset successfully."},
    }
    assert client.app.state.dataset == _read_dataset(reset_files["original_dir"])
    assert reset_files["actions_log"].read_bytes() == b""


def test_invalid_original_snapshot_does_not_modify_current_state(
    reset_files: dict[str, Any],
) -> None:
    malformed_file = reset_files["original_dir"] / DATA_FILES["parents"]
    malformed_file.write_text("{bad json", encoding="utf-8")

    with pytest.raises(DataStoreError):
        data_store.reset_dataset()

    assert {
        filename: (reset_files["data_dir"] / filename).read_bytes()
        for filename in DATA_FILES.values()
    } == reset_files["current_bytes"]
    assert reset_files["actions_log"].read_bytes() == reset_files["original_log"]


def test_tools_post_uses_restored_in_memory_dataset_after_reset(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def report_student_source(
        caller_id: object,
        role: object,
        args: object,
        dataset: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "data": {
                "student_source": dataset.get("students", {}).get(
                    "snapshot",
                    "pre-reset",
                )
            },
        }

    monkeypatch.setattr(main, "list_students", report_student_source)

    reset_response = client.post("/reset")
    assert reset_response.status_code == 200

    students_response = client.post(
        "/tools/list_students",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {},
        },
    )

    assert students_response.status_code == 200
    assert students_response.json() == {
        "ok": True,
        "data": {"student_source": "students"},
    }


@pytest.mark.parametrize("failed_target", ["parents.json", "actions_log.jsonl"])
def test_replacement_failure_rolls_back_dataset_and_action_log(
    reset_files: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    failed_target: str,
) -> None:
    real_replace = data_store.os.replace
    failed_once = False

    def fail_one_replacement(source: object, destination: object) -> None:
        nonlocal failed_once
        destination_path = Path(destination)
        if destination_path.name == failed_target and not failed_once:
            failed_once = True
            raise OSError("injected replacement failure")
        real_replace(source, destination)

    monkeypatch.setattr(data_store.os, "replace", fail_one_replacement)

    with pytest.raises(DataStoreError, match="Unable to reset dataset"):
        data_store.reset_dataset()

    assert {
        filename: (reset_files["data_dir"] / filename).read_bytes()
        for filename in DATA_FILES.values()
    } == reset_files["current_bytes"]
    assert reset_files["actions_log"].read_bytes() == reset_files["original_log"]


def test_rollback_failure_raises_clear_data_store_error(
    reset_files: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_replace = data_store.os.replace
    students_path = reset_files["data_dir"] / DATA_FILES["students"]
    parents_path = reset_files["data_dir"] / DATA_FILES["parents"]
    parent_failure_triggered = False
    student_replace_count = 0

    def fail_forward_and_rollback(
        source: object,
        destination: object,
    ) -> None:
        nonlocal parent_failure_triggered, student_replace_count
        destination_path = Path(destination)
        if destination_path == parents_path and not parent_failure_triggered:
            parent_failure_triggered = True
            raise OSError("injected replacement failure")
        if destination_path == students_path:
            student_replace_count += 1
            if student_replace_count == 2:
                raise OSError("injected rollback failure")
        real_replace(source, destination)

    monkeypatch.setattr(data_store.os, "replace", fail_forward_and_rollback)

    with pytest.raises(
        DataStoreError,
        match="Unable to safely reset dataset",
    ):
        data_store.reset_dataset()


def test_reset_endpoint_maps_storage_failure_to_contract_envelope(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    initial_dataset = copy.deepcopy(client.app.state.dataset)

    def fail_reset() -> dict[str, Any]:
        raise DataStoreError("internal storage detail")

    monkeypatch.setattr(main, "reset_dataset", fail_reset)
    response = client.post("/reset")

    assert response.status_code == 200
    assert response.json() == {
        "ok": False,
        "error": {
            "code": "invalid_request",
            "message": "Unable to reset the dataset.",
        },
    }
    assert client.app.state.dataset == initial_dataset


def test_reset_persistence_failure_keeps_in_memory_dataset_unchanged(
    client: TestClient,
    reset_files: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    initial_dataset = copy.deepcopy(client.app.state.dataset)
    real_replace = data_store.os.replace
    failed_once = False
    failed_path = reset_files["data_dir"] / DATA_FILES["parents"]

    def fail_one_replacement(source: object, destination: object) -> None:
        nonlocal failed_once
        if Path(destination) == failed_path and not failed_once:
            failed_once = True
            raise OSError("injected replacement failure")
        real_replace(source, destination)

    monkeypatch.setattr(data_store.os, "replace", fail_one_replacement)
    response = client.post("/reset")

    assert response.status_code == 200
    assert response.json() == {
        "ok": False,
        "error": {
            "code": "invalid_request",
            "message": "Unable to reset the dataset.",
        },
    }
    assert client.app.state.dataset == initial_dataset
    assert {
        filename: (reset_files["data_dir"] / filename).read_bytes()
        for filename in DATA_FILES.values()
    } == reset_files["current_bytes"]
    assert reset_files["actions_log"].read_bytes() == reset_files["original_log"]
