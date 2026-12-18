import shutil
from pathlib import Path

import pytest

from app.data_store import DATA_FILES, DataStoreError, load_dataset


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
