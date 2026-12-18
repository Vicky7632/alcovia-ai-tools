import json
import os
import shutil
import tempfile
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any


DATA_FILES = {
    "students": "students.json",
    "parents": "parents.json",
    "coaches": "coaches.json",
    "roadmaps": "roadmaps.json",
    "sessions": "sessions.json",
    "progress_logs": "progress_logs.json",
    "faqs": "faqs.json",
    "meta": "meta.json",
    "sample_calls": "sample_calls.json",
}

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
ORIGINAL_DATA_DIR = PROJECT_ROOT / "data_original"
ACTIONS_LOG_PATH = PROJECT_ROOT / "actions_log.jsonl"
_PERSISTENCE_LOCK = threading.RLock()


class DataStoreError(RuntimeError):
    """Raised when a dataset cannot be loaded or safely snapshotted."""


def _read_json_files(directory: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = {}
    for key, filename in DATA_FILES.items():
        path = directory / filename
        try:
            with path.open(encoding="utf-8") as file:
                loaded[key] = json.load(file)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise DataStoreError(f"Unable to load {filename}") from exc
    return loaded


def _ensure_original_snapshot(data_dir: Path, original_dir: Path) -> None:
    if original_dir.exists():
        _read_json_files(original_dir)
        return

    temporary_dir: Path | None = None
    try:
        temporary_dir = Path(
            tempfile.mkdtemp(prefix=f".{original_dir.name}-", dir=original_dir.parent)
        )
        for filename in DATA_FILES.values():
            shutil.copyfile(data_dir / filename, temporary_dir / filename)

        try:
            temporary_dir.rename(original_dir)
            temporary_dir = None
        except FileExistsError:
            _read_json_files(original_dir)
    except OSError as exc:
        raise DataStoreError("Unable to preserve the original dataset") from exc
    finally:
        if temporary_dir is not None and temporary_dir.exists():
            shutil.rmtree(temporary_dir)


def load_dataset(
    data_dir: Path = DATA_DIR,
    original_dir: Path = ORIGINAL_DATA_DIR,
) -> dict[str, Any]:
    """Load the current JSON dataset and preserve its first-loaded baseline."""
    data_dir = Path(data_dir)
    original_dir = Path(original_dir)

    if not data_dir.is_dir():
        raise DataStoreError("Dataset directory does not exist")

    loaded = _read_json_files(data_dir)
    _ensure_original_snapshot(data_dir, original_dir)
    return loaded


def _atomic_write_bytes(path: Path, content: bytes) -> None:
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{path.name}-",
            dir=path.parent,
            delete=False,
        ) as file:
            temporary_path = Path(file.name)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_path, path)
        temporary_path = None
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def persist_session_reschedule(
    sessions: list[Mapping[str, Any]],
    action: Mapping[str, Any],
) -> None:
    try:
        sessions_content = (
            json.dumps(sessions, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
        action_content = (
            json.dumps(action, ensure_ascii=False, separators=(",", ":")) + "\n"
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise DataStoreError("Unable to serialize session change") from exc

    sessions_path = DATA_DIR / DATA_FILES["sessions"]
    with _PERSISTENCE_LOCK:
        sessions_written = False
        action_log_opened = False
        try:
            action_log_existed = ACTIONS_LOG_PATH.exists()
            original_sessions = sessions_path.read_bytes()
            original_log_size = (
                ACTIONS_LOG_PATH.stat().st_size if action_log_existed else 0
            )
            _atomic_write_bytes(sessions_path, sessions_content)
            sessions_written = True

            with ACTIONS_LOG_PATH.open("ab") as log_file:
                action_log_opened = True
                if log_file.write(action_content) != len(action_content):
                    raise OSError("Incomplete action log write")
                log_file.flush()
                os.fsync(log_file.fileno())
        except OSError as exc:
            rollback_errors: list[OSError] = []
            if action_log_opened:
                try:
                    if action_log_existed:
                        with ACTIONS_LOG_PATH.open("r+b") as log_file:
                            log_file.truncate(original_log_size)
                            log_file.flush()
                            os.fsync(log_file.fileno())
                    elif ACTIONS_LOG_PATH.exists():
                        ACTIONS_LOG_PATH.unlink()
                except OSError as rollback_error:
                    rollback_errors.append(rollback_error)

            if sessions_written:
                try:
                    _atomic_write_bytes(sessions_path, original_sessions)
                except OSError as rollback_error:
                    rollback_errors.append(rollback_error)

            if rollback_errors:
                raise DataStoreError(
                    "Unable to safely persist session change"
                ) from rollback_errors[0]
            raise DataStoreError("Unable to persist session change") from exc


def _persist_action_log_entry(
    action: Mapping[str, Any],
    action_description: str,
) -> None:
    try:
        action_content = (
            json.dumps(action, ensure_ascii=False, separators=(",", ":")) + "\n"
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise DataStoreError(f"Unable to serialize {action_description}") from exc

    with _PERSISTENCE_LOCK:
        action_log_existed = False
        action_log_opened = False
        try:
            action_log_existed = ACTIONS_LOG_PATH.exists()
            original_log_size = (
                ACTIONS_LOG_PATH.stat().st_size if action_log_existed else 0
            )
            with ACTIONS_LOG_PATH.open("ab") as log_file:
                action_log_opened = True
                if log_file.write(action_content) != len(action_content):
                    raise OSError("Incomplete action log write")
                log_file.flush()
                os.fsync(log_file.fileno())
        except OSError as exc:
            rollback_errors: list[OSError] = []
            if action_log_opened:
                try:
                    if action_log_existed:
                        with ACTIONS_LOG_PATH.open("r+b") as log_file:
                            log_file.truncate(original_log_size)
                            log_file.flush()
                            os.fsync(log_file.fileno())
                    else:
                        ACTIONS_LOG_PATH.unlink(missing_ok=True)
                except OSError as rollback_error:
                    rollback_errors.append(rollback_error)

            if rollback_errors:
                raise DataStoreError(
                    f"Unable to safely persist {action_description}"
                ) from rollback_errors[0]
            raise DataStoreError(f"Unable to persist {action_description}") from exc


def persist_escalation_task(action: Mapping[str, Any]) -> None:
    _persist_action_log_entry(action, "escalation task")


def persist_feedback(action: Mapping[str, Any]) -> None:
    _persist_action_log_entry(action, "feedback")


def _read_json_snapshot(directory: Path) -> tuple[dict[str, Any], dict[str, bytes]]:
    loaded: dict[str, Any] = {}
    contents: dict[str, bytes] = {}
    for key, filename in DATA_FILES.items():
        try:
            content = (directory / filename).read_bytes()
            loaded[key] = json.loads(content.decode("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise DataStoreError(f"Unable to load {filename}") from exc
        contents[filename] = content
    return loaded, contents


def _prepare_replacement(path: Path, content: bytes) -> Path:
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{path.name}-",
            dir=path.parent,
            delete=False,
        ) as file:
            temporary_path = Path(file.name)
            if file.write(content) != len(content):
                raise OSError("Incomplete reset file write")
            file.flush()
            os.fsync(file.fileno())
        return temporary_path
    except OSError:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise


def _discard_temporary_files(paths: list[Path]) -> list[OSError]:
    errors: list[OSError] = []
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            errors.append(exc)
    return errors


def reset_dataset() -> dict[str, Any]:
    with _PERSISTENCE_LOCK:
        restored_data, snapshot_contents = _read_json_snapshot(ORIGINAL_DATA_DIR)
        replacements = {
            DATA_DIR / filename: snapshot_contents[filename]
            for filename in DATA_FILES.values()
        }
        replacements[ACTIONS_LOG_PATH] = b""

        previous_contents: dict[Path, bytes | None] = {}
        try:
            for path in replacements:
                try:
                    previous_contents[path] = path.read_bytes()
                except FileNotFoundError:
                    previous_contents[path] = None
        except OSError as exc:
            raise DataStoreError("Unable to prepare dataset reset") from exc

        prepared: dict[Path, Path] = {}
        try:
            for path, content in replacements.items():
                prepared[path] = _prepare_replacement(path, content)
        except OSError as exc:
            cleanup_errors = _discard_temporary_files(list(prepared.values()))
            if cleanup_errors:
                raise DataStoreError(
                    "Unable to safely prepare dataset reset"
                ) from cleanup_errors[0]
            raise DataStoreError("Unable to prepare dataset reset") from exc

        attempted: list[Path] = []
        try:
            for path, temporary_path in list(prepared.items()):
                attempted.append(path)
                os.replace(temporary_path, path)
                del prepared[path]
        except OSError as exc:
            rollback_errors: list[OSError] = []
            for path in reversed(attempted):
                previous_content = previous_contents[path]
                try:
                    if previous_content is None:
                        path.unlink(missing_ok=True)
                    else:
                        _atomic_write_bytes(path, previous_content)
                except OSError as rollback_error:
                    rollback_errors.append(rollback_error)

            rollback_errors.extend(
                _discard_temporary_files(list(prepared.values()))
            )
            if rollback_errors:
                raise DataStoreError(
                    "Unable to safely reset dataset"
                ) from rollback_errors[0]
            raise DataStoreError("Unable to reset dataset") from exc

        return restored_data
