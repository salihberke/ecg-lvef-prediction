"""Database utilities for querying thesis.duckdb and memory-mapped waveforms."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    import duckdb

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_DB_PATH = DEFAULT_DATA_DIR / "sql_db" / "thesis.duckdb"

ECHONEXT_LEADS = (
    "I",
    "II",
    "III",
    "aVR",
    "aVL",
    "aVF",
    "V1",
    "V2",
    "V3",
    "V4",
    "V5",
    "V6",
)


def get_connection(
    db_path: Path | str = DEFAULT_DB_PATH,
    read_only: bool = True,
) -> "duckdb.DuckDBPyConnection":
    """Open a DuckDB connection to thesis.duckdb.

    Use ``read_only=True`` (default) for notebooks and visualizers so multiple
    processes can query concurrently. Switch to ``read_only=False`` only when
    inserting/updating ``md_reviews`` or rebuilding tables.
    """
    import duckdb

    path = Path(db_path)
    if read_only and not path.exists():
        raise FileNotFoundError(
            f"Database not found at {path}. Run `python -m src.db.build_db` first."
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        return duckdb.connect(str(path), read_only=read_only)
    except duckdb.ConnectionException as exc:
        if read_only and "different configuration than existing connections" in str(exc):
            return duckdb.connect(str(path), read_only=False)
        raise


def load_echonext_waveform(
    split: str,
    split_row_idx: int,
    data_dir: Path | str = DEFAULT_DATA_DIR,
) -> np.ndarray:
    """Read a single (2500, 12) EchoNext ECG via memory-mapping (zero full-file RAM load).

    Parameters
    ----------
    split:
        One of ``'train'``, ``'val'``, ``'test'``, or ``'no_split'``.
    split_row_idx:
        0-based row index inside ``EchoNext_<split>_waveforms.npy``
        (stored in ``echonext_ecgs.split_row_idx``).
    data_dir:
        Path to the ``data/`` directory.

    Returns
    -------
    np.ndarray
        Array of shape ``(2500, 12)`` (10 seconds @ 250 Hz across 12 standard leads).
    """
    valid_splits = {"train", "val", "test", "no_split"}
    if split not in valid_splits:
        raise ValueError(f"Invalid split {split!r}; expected one of {sorted(valid_splits)}")

    npy_path = (
        Path(data_dir)
        / "echonext/physionet.org/files/echonext/1.1.1"
        / f"EchoNext_{split}_waveforms.npy"
    )
    arr = np.load(npy_path, mmap_mode="r")
    # Stored shape on disk is (N, 1, 2500, 12); return a small (2500, 12) copy in RAM
    return np.array(arr[int(split_row_idx), 0], dtype=np.float32)
