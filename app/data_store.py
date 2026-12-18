import json
import shutil
import tempfile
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
