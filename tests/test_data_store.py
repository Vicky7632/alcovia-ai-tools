import shutil
from pathlib import Path

import pytest

import app.data_store as data_store
from app.data_store import (
    DATA_FILES,
    DataStoreError,
    load_dataset,
    persist_session_reschedule,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_DATA_DIR = PROJECT_ROOT / "data"


def _copy_dataset(destination: Path) -> None:
    destination.mkdir()
    for filename in DATA_FILES.values():
        shutil.copyfile(SOURCE_DATA_DIR / filename, destination / filename)


def test_load_dataset_preserves_first_loaded_snapshot(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    original_dir = tmp_path / "data_original"
    _copy_dataset(data_dir)

    original_bytes = {
        filename: (data_dir / filename).read_bytes()
        for filename in DATA_FILES.values()
    }

    loaded = load_dataset(data_dir, original_dir)

    assert len(loaded["students"]) == 15
    assert set(loaded) == set(DATA_FILES)
    assert {
        filename: (original_dir / filename).read_bytes()
        for filename in DATA_FILES.values()
    } == original_bytes

    (data_dir / "sessions.json").write_text("[]", encoding="utf-8")
    load_dataset(data_dir, original_dir)

    assert (original_dir / "sessions.json").read_bytes() == original_bytes["sessions.json"]


def test_load_dataset_reports_invalid_json(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    original_dir = tmp_path / "data_original"
    _copy_dataset(data_dir)
    (data_dir / "meta.json").write_text("{invalid", encoding="utf-8")

    with pytest.raises(DataStoreError, match="Unable to load meta.json"):
        load_dataset(data_dir, original_dir)

    assert not original_dir.exists()


def test_persist_session_reschedule_handles_action_log_exists_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions_path = tmp_path / "sessions.json"
    actions_log_path = tmp_path / "actions_log.jsonl"
    original_sessions = b"[]\n"
    sessions_path.write_bytes(original_sessions)
    monkeypatch.setattr(data_store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(data_store, "ACTIONS_LOG_PATH", actions_log_path)

    path_type = type(actions_log_path)
    original_exists = path_type.exists

    def fail_action_log_exists(path: Path) -> bool:
        if path == actions_log_path:
            raise OSError("injected action-log path check failure")
        return original_exists(path)

    monkeypatch.setattr(path_type, "exists", fail_action_log_exists)

    with pytest.raises(DataStoreError, match="Unable to persist session change"):
        persist_session_reschedule([], {"action": "reschedule_session"})

    assert sessions_path.read_bytes() == original_sessions
    assert not original_exists(actions_log_path)
