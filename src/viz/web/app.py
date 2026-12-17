"""FastAPI backend for the EchoNext 100k 12-lead ECG web visualizer.

Serves:
- Filtered, paginated EchoNext cohort metadata from ``thesis.duckdb``
- Zero-RAM-overhead memory-mapped 12-lead waveforms (Float32 base64)
- Live cohort EDA aggregations (LVEF histogram, SHD prevalences, demographics)
- Persistent clinician review annotations (``md_reviews`` table)
"""

from __future__ import annotations

import base64
import csv
import io
import math
import threading
import uuid
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.db import DEFAULT_DATA_DIR, DEFAULT_DB_PATH, ECHONEXT_LEADS

STATIC_DIR = Path(__file__).resolve().parent / "static"

SHD_FLAG_COLUMNS: dict[str, str] = {
    "shd_moderate_or_greater_flag": "Any SHD (≥ Moderate)",
    "lvef_lte_45_flag": "LVEF ≤ 45%",
    "lvef_lte_40_flag": "LVEF ≤ 40%",
    "lvef_lte_35_flag": "LVEF ≤ 35%",
    "lvwt_gte_13_flag": "LV Wall Thickness ≥ 1.3 cm",
    "aortic_stenosis_moderate_or_greater_flag": "Aortic Stenosis ≥ Mod",
    "aortic_regurgitation_moderate_or_greater_flag": "Aortic Regurg ≥ Mod",
    "mitral_regurgitation_moderate_or_greater_flag": "Mitral Regurg ≥ Mod",
    "tricuspid_regurgitation_moderate_or_greater_flag": "Tricuspid Regurg ≥ Mod",
    "pulmonary_regurgitation_moderate_or_greater_flag": "Pulmonary Regurg ≥ Mod",
    "rv_systolic_dysfunction_moderate_or_greater_flag": "RV Systolic Dysfunction ≥ Mod",
    "pericardial_effusion_moderate_large_flag": "Pericardial Effusion Mod/Large",
    "pasp_gte_45_flag": "PASP ≥ 45 mmHg",
    "tr_max_gte_32_flag": "TR Max Velocity ≥ 3.2 m/s",
}

SORTABLE_COLUMNS: dict[str, str] = {
    "ecg_key": "e.ecg_key",
    "patient_key": "e.patient_key",
    "lvef_value": "e.lvef_value",
    "age_at_ecg": "e.age_at_ecg",
    "ventricular_rate": "e.ventricular_rate",
    "qrs_duration": "e.qrs_duration",
    "qt_corrected": "e.qt_corrected",
    "acquisition_year": "e.acquisition_year",
    "csv_row_idx": "e.csv_row_idx",
}

VALID_SPLITS = ("train", "val", "test", "no_split")


def _clean_value(val: Any) -> Any:
    """Convert DuckDB / NumPy values to JSON-safe Python primitives."""
    if val is None:
        return None
    if isinstance(val, (float, np.floating)):
        if math.isnan(val) or math.isinf(val):
            return None
        return float(val)
    if isinstance(val, (np.integer,)):
        return int(val)
    if hasattr(val, "isoformat"):
        return val.isoformat()
    return val


def _rows_to_dicts(cursor: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    cols = [d[0] for d in cursor.description]
    return [
        {col: _clean_value(val) for col, val in zip(cols, row)}
        for row in cursor.fetchall()
    ]


class ReviewPayload(BaseModel):
    signal_quality: str | None = Field(default=None, max_length=64)
    label_confidence: str | None = Field(default=None, max_length=64)
    clinical_notes: str | None = Field(default=None, max_length=4000)
    reviewer: str = Field(default="MD", max_length=64)


class ModelPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    architecture: str | None = Field(default=None, max_length=120)
    task: str | None = Field(default=None, max_length=120)
    dataset: str | None = Field(default=None, max_length=160)
    status: str = Field(default="planned", max_length=32)
    auroc: float | None = None
    auprc: float | None = None
    mae: float | None = None
    other_metric: str | None = Field(default=None, max_length=160)
    features_used: str | None = Field(default=None, max_length=500)
    hyperparams: str | None = Field(default=None, max_length=1000)
    checkpoint_path: str | None = Field(default=None, max_length=500)
    git_ref: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=4000)


class NotePayload(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    category: str = Field(default="feature_idea", max_length=48)
    status: str = Field(default="idea", max_length=32)
    priority: str = Field(default="medium", max_length=16)
    tags: str | None = Field(default=None, max_length=300)
    linked_ecg_key: int | None = None
    linked_model_id: str | None = Field(default=None, max_length=64)
    pinned: bool = False
    content: str | None = Field(default=None, max_length=12000)


class EchoNextStore:
    """Thread-safe DuckDB + memory-mapped waveform accessor."""

    def __init__(
        self,
        db_path: Path = DEFAULT_DB_PATH,
        data_dir: Path = DEFAULT_DATA_DIR,
        read_only: bool = False,
    ) -> None:
        self.db_path = Path(db_path)
        self.data_dir = Path(data_dir)
        self.read_only = read_only
        self._db_lock = threading.Lock()
        self._mmap_lock = threading.Lock()
        self._mmaps: dict[str, np.ndarray] = {}

        if not self.db_path.exists():
            raise FileNotFoundError(
                f"DuckDB database not found at {self.db_path}. "
                "Run `python -m src.db.build_db` first."
            )
        self._con = duckdb.connect(str(self.db_path), read_only=self.read_only)

        if not self.read_only:
            with self._db_lock:
                self._con.execute(
                    """
                    CREATE TABLE IF NOT EXISTS md_reviews (
                        dataset VARCHAR NOT NULL,
                        record_id VARCHAR NOT NULL,
                        signal_quality VARCHAR,
                        label_confidence VARCHAR,
                        clinical_notes VARCHAR,
                        reviewer VARCHAR DEFAULT 'MD',
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY (dataset, record_id)
                    );
                    """
                )
                self._con.execute(
                    """
                    CREATE TABLE IF NOT EXISTS thesis_models (
                        id VARCHAR PRIMARY KEY,
                        name VARCHAR NOT NULL,
                        architecture VARCHAR,
                        task VARCHAR,
                        dataset VARCHAR,
                        status VARCHAR DEFAULT 'planned',
                        auroc DOUBLE,
                        auprc DOUBLE,
                        mae DOUBLE,
                        other_metric VARCHAR,
                        features_used VARCHAR,
                        hyperparams VARCHAR,
                        checkpoint_path VARCHAR,
                        git_ref VARCHAR,
                        notes VARCHAR,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                    """
                )
                self._con.execute(
                    """
                    CREATE TABLE IF NOT EXISTS thesis_notes (
                        id VARCHAR PRIMARY KEY,
                        title VARCHAR NOT NULL,
                        category VARCHAR DEFAULT 'feature_idea',
                        status VARCHAR DEFAULT 'idea',
                        priority VARCHAR DEFAULT 'medium',
                        tags VARCHAR,
                        linked_ecg_key BIGINT,
                        linked_model_id VARCHAR,
                        pinned BOOLEAN DEFAULT FALSE,
                        content VARCHAR,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                    """
                )

    def close(self) -> None:
        with self._db_lock:
            self._con.close()

    def query_dicts(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        with self._db_lock:
            cur = self._con.execute(sql, params or [])
            return _rows_to_dicts(cur)

    def query_one(self, sql: str, params: list[Any] | None = None) -> tuple[Any, ...] | None:
        with self._db_lock:
            return self._con.execute(sql, params or []).fetchone()

    def execute_write(self, sql: str, params: list[Any] | None = None) -> None:
        if self.read_only:
            raise HTTPException(
                status_code=403,
                detail="Server was started in read-only mode; MD reviews cannot be modified.",
            )
        with self._db_lock:
            self._con.execute(sql, params or [])

    def get_waveform(self, split: str, split_row_idx: int) -> np.ndarray:
        if split not in VALID_SPLITS:
            raise HTTPException(status_code=400, detail=f"Invalid split: {split}")
        with self._mmap_lock:
            arr = self._mmaps.get(split)
            if arr is None:
                npy_path = (
                    self.data_dir
                    / "echonext/physionet.org/files/echonext/1.1.1"
                    / f"EchoNext_{split}_waveforms.npy"
                )
                if not npy_path.exists():
                    raise HTTPException(
                        status_code=404,
                        detail=f"Waveform file not found: {npy_path}",
                    )
                arr = np.load(npy_path, mmap_mode="r")
                self._mmaps[split] = arr

        if split_row_idx < 0 or split_row_idx >= arr.shape[0]:
            raise HTTPException(
                status_code=404,
                detail=f"split_row_idx {split_row_idx} out of range for split '{split}'",
            )
        # Disk layout is (N, 1, 2500, 12) -> return contiguous (2500, 12) float32
        return np.ascontiguousarray(arr[int(split_row_idx), 0], dtype=np.float32)


def _build_where_clause(
    q: str | None = None,
    split: str | None = None,
    sex: str | None = None,
    location_setting: str | None = None,
    age_min: int | None = None,
    age_max: int | None = None,
    lvef_min: float | None = None,
    lvef_max: float | None = None,
    lvef_only: bool = False,
    lvef_band: str | None = None,
    shd_flags: str | None = None,
    review_status: str | None = None,
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if q and q.strip():
        term = q.strip()
        if term.isdigit():
            clauses.append(
                "(CAST(e.ecg_key AS VARCHAR) LIKE ? OR CAST(e.patient_key AS VARCHAR) LIKE ?)"
            )
            params.extend([f"{term}%", f"{term}%"])
        else:
            clauses.append(
                "(LOWER(CAST(e.location_setting AS VARCHAR)) LIKE ? OR LOWER(CAST(e.race_ethnicity AS VARCHAR)) LIKE ?)"
            )
            like = f"%{term.lower()}%"
            params.extend([like, like])

    if split:
        splits = [s.strip() for s in split.split(",") if s.strip() in VALID_SPLITS]
        if splits:
            placeholders = ", ".join("?" for _ in splits)
            clauses.append(f"e.split IN ({placeholders})")
            params.extend(splits)

    if sex and sex.strip().lower() in ("male", "female"):
        clauses.append("LOWER(e.sex) = ?")
        params.append(sex.strip().lower())

    if location_setting and location_setting.strip():
        settings = [s.strip().lower() for s in location_setting.split(",") if s.strip()]
        if settings:
            placeholders = ", ".join("?" for _ in settings)
            clauses.append(f"LOWER(e.location_setting) IN ({placeholders})")
            params.extend(settings)

    if age_min is not None:
        clauses.append("e.age_at_ecg >= ?")
        params.append(age_min)
    if age_max is not None:
        clauses.append("e.age_at_ecg <= ?")
        params.append(age_max)

    if lvef_only:
        clauses.append("e.lvef_value IS NOT NULL")
    if lvef_min is not None:
        clauses.append("e.lvef_value >= ?")
        params.append(lvef_min)
    if lvef_max is not None:
        clauses.append("e.lvef_value <= ?")
        params.append(lvef_max)

    if lvef_band:
        band = lvef_band.strip().lower()
        if band == "lte35":
            clauses.append("e.lvef_lte_35_flag = 1")
        elif band == "lte40":
            clauses.append("e.lvef_lte_40_flag = 1")
        elif band == "lte45":
            clauses.append("e.lvef_lte_45_flag = 1")
        elif band == "lt50":
            clauses.append("e.lvef_lt_50_flag = 1")
        elif band == "gte50":
            clauses.append("e.lvef_value >= 50.0")
        elif band == "missing":
            clauses.append("e.lvef_value IS NULL")

    if shd_flags:
        for flag in [f.strip() for f in shd_flags.split(",") if f.strip()]:
            if flag not in SHD_FLAG_COLUMNS:
                raise HTTPException(status_code=400, detail=f"Unknown SHD flag: {flag}")
            clauses.append(f"e.{flag} = 1")

    if review_status == "reviewed":
        clauses.append("r.record_id IS NOT NULL")
    elif review_status == "unreviewed":
        clauses.append("r.record_id IS NULL")

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return where_sql, params


def create_app(
    db_path: Path = DEFAULT_DB_PATH,
    data_dir: Path = DEFAULT_DATA_DIR,
    read_only: bool = False,
) -> FastAPI:
    app = FastAPI(
        title="EchoNext 100k ECG Visualizer",
        description="Interactive 12-lead ECG viewer, cohort explorer, EDA dashboard, and clinician review tool.",
        version="1.0.0",
    )

    store = EchoNextStore(db_path=db_path, data_dir=data_dir, read_only=read_only)
    app.state.store = store

    @app.on_event("shutdown")
    def _shutdown() -> None:
        store.close()

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        total = store.query_one("SELECT COUNT(*) FROM echonext_ecgs")
        reviews = store.query_one(
            "SELECT COUNT(*) FROM md_reviews WHERE dataset = 'echonext'"
        )
        models_count = 0
        notes_count = 0
        try:
            mc = store.query_one("SELECT COUNT(*) FROM thesis_models")
            models_count = int(mc[0]) if mc else 0
        except Exception:
            pass
        try:
            nc = store.query_one("SELECT COUNT(*) FROM thesis_notes")
            notes_count = int(nc[0]) if nc else 0
        except Exception:
            pass
        return {
            "status": "ok",
            "total_ecgs": int(total[0]) if total else 0,
            "reviewed_ecgs": int(reviews[0]) if reviews else 0,
            "models_count": models_count,
            "notes_count": notes_count,
            "read_only": store.read_only,
            "db_path": str(store.db_path),
        }

    @app.get("/api/filters/options")
    def filter_options() -> dict[str, Any]:
        splits = store.query_dicts(
            "SELECT split, COUNT(*) AS count FROM echonext_ecgs GROUP BY split ORDER BY count DESC"
        )
        settings = store.query_dicts(
            """
            SELECT LOWER(location_setting) AS value, COUNT(*) AS count
            FROM echonext_ecgs
            WHERE location_setting IS NOT NULL
            GROUP BY 1 ORDER BY count DESC
            """
        )
        sexes = store.query_dicts(
            """
            SELECT LOWER(sex) AS value, COUNT(*) AS count
            FROM echonext_ecgs
            WHERE sex IS NOT NULL
            GROUP BY 1 ORDER BY count DESC
            """
        )
        ranges = store.query_dicts(
            """
            SELECT
                MIN(age_at_ecg) AS age_min,
                MAX(age_at_ecg) AS age_max,
                MIN(lvef_value) AS lvef_min,
                MAX(lvef_value) AS lvef_max,
                MIN(acquisition_year) AS year_min,
                MAX(acquisition_year) AS year_max
            FROM echonext_ecgs
            """
        )[0]
        return {
            "splits": splits,
            "location_settings": settings,
            "sexes": sexes,
            "ranges": ranges,
            "shd_flags": [
                {"key": k, "label": v} for k, v in SHD_FLAG_COLUMNS.items()
            ],
            "leads": list(ECHONEXT_LEADS),
        }

    @app.get("/api/ecgs")
    def list_ecgs(
        q: str | None = None,
        split: str | None = None,
        sex: str | None = None,
        location_setting: str | None = None,
        age_min: int | None = None,
        age_max: int | None = None,
        lvef_min: float | None = None,
        lvef_max: float | None = None,
        lvef_only: bool = False,
        lvef_band: str | None = None,
        shd_flags: str | None = None,
        review_status: str | None = None,
        sort_by: str = "csv_row_idx",
        sort_dir: str = "asc",
        random_seed: int | None = None,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        where_sql, params = _build_where_clause(
            q=q,
            split=split,
            sex=sex,
            location_setting=location_setting,
            age_min=age_min,
            age_max=age_max,
            lvef_min=lvef_min,
            lvef_max=lvef_max,
            lvef_only=lvef_only,
            lvef_band=lvef_band,
            shd_flags=shd_flags,
            review_status=review_status,
        )

        join_sql = """
            FROM echonext_ecgs e
            LEFT JOIN md_reviews r
              ON r.dataset = 'echonext' AND r.record_id = CAST(e.ecg_key AS VARCHAR)
        """

        total_row = store.query_one(
            f"SELECT COUNT(*) {join_sql} {where_sql}",
            params,
        )
        total = int(total_row[0]) if total_row else 0

        if sort_by == "random":
            seed = int(random_seed) if random_seed is not None else 42
            order_sql = f"ORDER BY hash(e.ecg_key + {seed})"
        else:
            col = SORTABLE_COLUMNS.get(sort_by, "e.csv_row_idx")
            direction = "DESC" if sort_dir.lower() == "desc" else "ASC"
            order_sql = f"ORDER BY {col} {direction} NULLS LAST, e.ecg_key ASC"

        rows = store.query_dicts(
            f"""
            SELECT
                e.ecg_key,
                e.patient_key,
                e.split,
                e.split_row_idx,
                e.age_at_ecg,
                e.sex,
                e.location_setting,
                e.acquisition_year,
                e.lvef_value,
                e.lvef_lte_35_flag,
                e.lvef_lte_45_flag,
                e.shd_moderate_or_greater_flag,
                e.ventricular_rate,
                e.qrs_duration,
                e.qt_corrected,
                r.signal_quality AS review_signal_quality,
                r.label_confidence AS review_label_confidence,
                r.updated_at AS review_updated_at
            {join_sql}
            {where_sql}
            {order_sql}
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        )

        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": rows,
        }

    @app.get("/api/ecgs/{ecg_key}")
    def get_ecg_detail(ecg_key: int) -> dict[str, Any]:
        rows = store.query_dicts(
            """
            SELECT e.*
            FROM echonext_ecgs e
            WHERE e.ecg_key = ?
            LIMIT 1
            """,
            [ecg_key],
        )
        if not rows:
            raise HTTPException(status_code=404, detail=f"ECG {ecg_key} not found")

        record = rows[0]
        review_rows = store.query_dicts(
            """
            SELECT dataset, record_id, signal_quality, label_confidence,
                   clinical_notes, reviewer, updated_at
            FROM md_reviews
            WHERE dataset = 'echonext' AND record_id = ?
            LIMIT 1
            """,
            [str(ecg_key)],
        )
        patient_ecgs = store.query_dicts(
            """
            SELECT ecg_key, acquisition_year, lvef_value, split, location_setting,
                   shd_moderate_or_greater_flag
            FROM echonext_ecgs
            WHERE patient_key = ?
            ORDER BY acquisition_year ASC NULLS LAST, ecg_key ASC
            LIMIT 50
            """,
            [record["patient_key"]],
        )
        return {
            "record": record,
            "review": review_rows[0] if review_rows else None,
            "patient_ecgs": patient_ecgs,
        }

    @app.get("/api/ecgs/{ecg_key}/waveform")
    def get_ecg_waveform(ecg_key: int) -> dict[str, Any]:
        row = store.query_one(
            "SELECT split, split_row_idx FROM echonext_ecgs WHERE ecg_key = ? LIMIT 1",
            [ecg_key],
        )
        if not row:
            raise HTTPException(status_code=404, detail=f"ECG {ecg_key} not found")

        split, split_row_idx = str(row[0]), int(row[1])
        ecg = store.get_waveform(split, split_row_idx)  # (2500, 12) float32

        peak_scale = float(np.nanpercentile(np.abs(ecg), 99.5))
        if not math.isfinite(peak_scale) or peak_scale < 1e-6:
            peak_scale = 1.0

        # Replace any non-finite values with 0 for safe browser Canvas rendering
        if not np.isfinite(ecg).all():
            ecg = np.nan_to_num(ecg, nan=0.0, posinf=0.0, neginf=0.0)

        payload_b64 = base64.b64encode(ecg.astype("<f4", copy=False).tobytes()).decode("ascii")
        return {
            "ecg_key": ecg_key,
            "split": split,
            "split_row_idx": split_row_idx,
            "fs": 250.0,
            "num_samples": int(ecg.shape[0]),
            "num_leads": int(ecg.shape[1]),
            "leads": list(ECHONEXT_LEADS),
            "peak_scale": round(peak_scale, 5),
            "waveform_b64": payload_b64,
        }

    @app.get("/api/eda")
    def get_eda(
        q: str | None = None,
        split: str | None = None,
        sex: str | None = None,
        location_setting: str | None = None,
        age_min: int | None = None,
        age_max: int | None = None,
        lvef_min: float | None = None,
        lvef_max: float | None = None,
        lvef_only: bool = False,
        lvef_band: str | None = None,
        shd_flags: str | None = None,
        review_status: str | None = None,
    ) -> dict[str, Any]:
        where_sql, params = _build_where_clause(
            q=q,
            split=split,
            sex=sex,
            location_setting=location_setting,
            age_min=age_min,
            age_max=age_max,
            lvef_min=lvef_min,
            lvef_max=lvef_max,
            lvef_only=lvef_only,
            lvef_band=lvef_band,
            shd_flags=shd_flags,
            review_status=review_status,
        )

        join_sql = """
            FROM echonext_ecgs e
            LEFT JOIN md_reviews r
              ON r.dataset = 'echonext' AND r.record_id = CAST(e.ecg_key AS VARCHAR)
        """

        shd_sums = ", ".join(
            f"SUM(CASE WHEN e.{col} = 1 THEN 1 ELSE 0 END) AS {col}"
            for col in SHD_FLAG_COLUMNS
        )

        summary = store.query_dicts(
            f"""
            SELECT
                COUNT(*) AS total_ecgs,
                COUNT(DISTINCT e.patient_key) AS unique_patients,
                COUNT(e.lvef_value) AS with_numeric_lvef,
                ROUND(AVG(e.lvef_value), 2) AS mean_lvef,
                ROUND(MEDIAN(e.lvef_value), 2) AS median_lvef,
                ROUND(AVG(e.age_at_ecg), 1) AS mean_age,
                COUNT(r.record_id) AS reviewed_count,
                SUM(CASE WHEN e.lvef_lte_35_flag = 1 THEN 1 ELSE 0 END) AS ef_lte_35,
                SUM(CASE WHEN e.lvef_lte_40_flag = 1 THEN 1 ELSE 0 END) AS ef_lte_40,
                SUM(CASE WHEN e.lvef_lte_45_flag = 1 THEN 1 ELSE 0 END) AS ef_lte_45,
                SUM(CASE WHEN e.lvef_lt_50_flag = 1 THEN 1 ELSE 0 END) AS ef_lt_50,
                SUM(CASE WHEN e.lvef_value >= 50.0 THEN 1 ELSE 0 END) AS ef_gte_50,
                {shd_sums}
            {join_sql}
            {where_sql}
            """,
            params,
        )[0]

        lvef_hist = store.query_dicts(
            f"""
            SELECT
                CAST(FLOOR(LEAST(80, GREATEST(5, e.lvef_value)) / 5.0) * 5 AS INTEGER) AS bin_start,
                COUNT(*) AS count
            {join_sql}
            {where_sql} {"AND" if where_sql else "WHERE"} e.lvef_value IS NOT NULL
            GROUP BY 1
            ORDER BY 1
            """,
            params,
        )

        age_hist = store.query_dicts(
            f"""
            SELECT
                CAST(FLOOR(LEAST(90, GREATEST(10, e.age_at_ecg)) / 10.0) * 10 AS INTEGER) AS bin_start,
                COUNT(*) AS count
            {join_sql}
            {where_sql} {"AND" if where_sql else "WHERE"} e.age_at_ecg IS NOT NULL
            GROUP BY 1
            ORDER BY 1
            """,
            params,
        )

        by_split = store.query_dicts(
            f"""
            SELECT e.split AS label, COUNT(*) AS count
            {join_sql}
            {where_sql}
            GROUP BY 1
            ORDER BY count DESC
            """,
            params,
        )

        by_setting = store.query_dicts(
            f"""
            SELECT COALESCE(LOWER(e.location_setting), 'unknown') AS label, COUNT(*) AS count
            {join_sql}
            {where_sql}
            GROUP BY 1
            ORDER BY count DESC
            """,
            params,
        )

        by_sex = store.query_dicts(
            f"""
            SELECT COALESCE(LOWER(e.sex), 'unknown') AS label, COUNT(*) AS count
            {join_sql}
            {where_sql}
            GROUP BY 1
            ORDER BY count DESC
            """,
            params,
        )

        total = summary["total_ecgs"] or 0
        shd_prevalence = []
        for col, label in SHD_FLAG_COLUMNS.items():
            cnt = int(summary.get(col) or 0)
            shd_prevalence.append(
                {
                    "key": col,
                    "label": label,
                    "count": cnt,
                    "pct": round((cnt / total) * 100.0, 2) if total > 0 else 0.0,
                }
            )
        shd_prevalence.sort(key=lambda x: x["count"], reverse=True)

        return {
            "summary": {
                "total_ecgs": total,
                "unique_patients": summary["unique_patients"] or 0,
                "with_numeric_lvef": summary["with_numeric_lvef"] or 0,
                "mean_lvef": summary["mean_lvef"],
                "median_lvef": summary["median_lvef"],
                "mean_age": summary["mean_age"],
                "reviewed_count": summary["reviewed_count"] or 0,
                "ef_lte_35": summary["ef_lte_35"] or 0,
                "ef_lte_40": summary["ef_lte_40"] or 0,
                "ef_lte_45": summary["ef_lte_45"] or 0,
                "ef_lt_50": summary["ef_lt_50"] or 0,
                "ef_gte_50": summary["ef_gte_50"] or 0,
            },
            "lvef_hist": lvef_hist,
            "age_hist": age_hist,
            "shd_prevalence": shd_prevalence,
            "by_split": by_split,
            "by_setting": by_setting,
            "by_sex": by_sex,
        }

    @app.get("/api/reviews")
    def list_reviews() -> dict[str, Any]:
        rows = store.query_dicts(
            """
            SELECT
                r.record_id,
                TRY_CAST(r.record_id AS BIGINT) AS ecg_key,
                r.signal_quality,
                r.label_confidence,
                r.clinical_notes,
                r.reviewer,
                r.updated_at,
                e.patient_key,
                e.split,
                e.age_at_ecg,
                e.sex,
                e.location_setting,
                e.lvef_value,
                e.shd_moderate_or_greater_flag
            FROM md_reviews r
            LEFT JOIN echonext_ecgs e
              ON CAST(e.ecg_key AS VARCHAR) = r.record_id
            WHERE r.dataset = 'echonext'
            ORDER BY r.updated_at DESC
            """
        )
        return {"total": len(rows), "items": rows}

    @app.get("/api/reviews/export.csv")
    def export_reviews_csv() -> StreamingResponse:
        rows = list_reviews()["items"]
        buf = io.StringIO()
        fieldnames = [
            "ecg_key",
            "patient_key",
            "split",
            "age_at_ecg",
            "sex",
            "location_setting",
            "lvef_value",
            "shd_moderate_or_greater_flag",
            "signal_quality",
            "label_confidence",
            "clinical_notes",
            "reviewer",
            "updated_at",
        ]
        writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv",
            headers={
                "Content-Disposition": "attachment; filename=echonext_md_reviews.csv"
            },
        )

    @app.put("/api/reviews/{ecg_key}")
    def upsert_review(ecg_key: int, payload: ReviewPayload) -> dict[str, Any]:
        exists = store.query_one(
            "SELECT 1 FROM echonext_ecgs WHERE ecg_key = ? LIMIT 1", [ecg_key]
        )
        if not exists:
            raise HTTPException(status_code=404, detail=f"ECG {ecg_key} not found")

        store.execute_write(
            """
            INSERT INTO md_reviews (
                dataset, record_id, signal_quality, label_confidence,
                clinical_notes, reviewer, updated_at
            )
            VALUES ('echonext', ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT (dataset, record_id) DO UPDATE SET
                signal_quality = EXCLUDED.signal_quality,
                label_confidence = EXCLUDED.label_confidence,
                clinical_notes = EXCLUDED.clinical_notes,
                reviewer = EXCLUDED.reviewer,
                updated_at = EXCLUDED.updated_at
            """,
            [
                str(ecg_key),
                payload.signal_quality,
                payload.label_confidence,
                payload.clinical_notes,
                payload.reviewer.strip() or "MD",
            ],
        )
        saved = store.query_dicts(
            """
            SELECT dataset, record_id, signal_quality, label_confidence,
                   clinical_notes, reviewer, updated_at
            FROM md_reviews
            WHERE dataset = 'echonext' AND record_id = ?
            LIMIT 1
            """,
            [str(ecg_key)],
        )
        return {"status": "saved", "review": saved[0] if saved else None}

    @app.delete("/api/reviews/{ecg_key}")
    def delete_review(ecg_key: int) -> dict[str, Any]:
        store.execute_write(
            "DELETE FROM md_reviews WHERE dataset = 'echonext' AND record_id = ?",
            [str(ecg_key)],
        )
        return {"status": "deleted", "ecg_key": ecg_key}

    # ---------------- Models Registry CRUD ----------------

    @app.get("/api/models")
    def list_models(
        q: str | None = None,
        status: str | None = None,
        task: str | None = None,
        sort_by: str = "updated_at",
        sort_dir: str = "desc",
    ) -> dict[str, Any]:
        clauses: list[str] = []
        params: list[Any] = []
        if q and q.strip():
            like = f"%{q.strip().lower()}%"
            clauses.append(
                "(LOWER(name) LIKE ? OR LOWER(COALESCE(architecture, '')) LIKE ? "
                "OR LOWER(COALESCE(features_used, '')) LIKE ? OR LOWER(COALESCE(notes, '')) LIKE ?)"
            )
            params.extend([like, like, like, like])
        if status and status.strip():
            clauses.append("LOWER(status) = ?")
            params.append(status.strip().lower())
        if task and task.strip():
            clauses.append("LOWER(COALESCE(task, '')) LIKE ?")
            params.append(f"%{task.strip().lower()}%")

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sort_map = {
            "updated_at": "updated_at",
            "created_at": "created_at",
            "name": "name",
            "auroc": "auroc",
            "auprc": "auprc",
            "mae": "mae",
        }
        col = sort_map.get(sort_by, "updated_at")
        direction = "ASC" if sort_dir.lower() == "asc" else "DESC"

        rows = store.query_dicts(
            f"""
            SELECT * FROM thesis_models
            {where_sql}
            ORDER BY {col} {direction} NULLS LAST, updated_at DESC
            """,
            params,
        )
        return {"total": len(rows), "items": rows}

    @app.post("/api/models")
    def create_model(payload: ModelPayload) -> dict[str, Any]:
        model_id = uuid.uuid4().hex[:10]
        store.execute_write(
            """
            INSERT INTO thesis_models (
                id, name, architecture, task, dataset, status,
                auroc, auprc, mae, other_metric, features_used,
                hyperparams, checkpoint_path, git_ref, notes,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """,
            [
                model_id,
                payload.name.strip(),
                payload.architecture,
                payload.task,
                payload.dataset,
                payload.status,
                payload.auroc,
                payload.auprc,
                payload.mae,
                payload.other_metric,
                payload.features_used,
                payload.hyperparams,
                payload.checkpoint_path,
                payload.git_ref,
                payload.notes,
            ],
        )
        saved = store.query_dicts(
            "SELECT * FROM thesis_models WHERE id = ? LIMIT 1", [model_id]
        )
        return {"status": "created", "model": saved[0]}

    @app.put("/api/models/{model_id}")
    def update_model(model_id: str, payload: ModelPayload) -> dict[str, Any]:
        exists = store.query_one(
            "SELECT 1 FROM thesis_models WHERE id = ? LIMIT 1", [model_id]
        )
        if not exists:
            raise HTTPException(status_code=404, detail=f"Model {model_id} not found")
        store.execute_write(
            """
            UPDATE thesis_models SET
                name = ?,
                architecture = ?,
                task = ?,
                dataset = ?,
                status = ?,
                auroc = ?,
                auprc = ?,
                mae = ?,
                other_metric = ?,
                features_used = ?,
                hyperparams = ?,
                checkpoint_path = ?,
                git_ref = ?,
                notes = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            [
                payload.name.strip(),
                payload.architecture,
                payload.task,
                payload.dataset,
                payload.status,
                payload.auroc,
                payload.auprc,
                payload.mae,
                payload.other_metric,
                payload.features_used,
                payload.hyperparams,
                payload.checkpoint_path,
                payload.git_ref,
                payload.notes,
                model_id,
            ],
        )
        saved = store.query_dicts(
            "SELECT * FROM thesis_models WHERE id = ? LIMIT 1", [model_id]
        )
        return {"status": "updated", "model": saved[0]}

    @app.delete("/api/models/{model_id}")
    def delete_model(model_id: str) -> dict[str, Any]:
        store.execute_write("DELETE FROM thesis_models WHERE id = ?", [model_id])
        return {"status": "deleted", "id": model_id}

    @app.get("/api/models/export.csv")
    def export_models_csv() -> StreamingResponse:
        rows = list_models()["items"]
        buf = io.StringIO()
        fieldnames = [
            "id", "name", "architecture", "task", "dataset", "status",
            "auroc", "auprc", "mae", "other_metric", "features_used",
            "hyperparams", "checkpoint_path", "git_ref", "notes",
            "created_at", "updated_at",
        ]
        writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=thesis_models.csv"},
        )

    # ---------------- Notes & Feature Ideas CRUD ----------------

    @app.get("/api/notes")
    def list_notes(
        q: str | None = None,
        category: str | None = None,
        status: str | None = None,
        priority: str | None = None,
    ) -> dict[str, Any]:
        clauses: list[str] = []
        params: list[Any] = []
        if q and q.strip():
            like = f"%{q.strip().lower()}%"
            clauses.append(
                "(LOWER(title) LIKE ? OR LOWER(COALESCE(content, '')) LIKE ? "
                "OR LOWER(COALESCE(tags, '')) LIKE ?)"
            )
            params.extend([like, like, like])
        if category and category.strip():
            clauses.append("LOWER(category) = ?")
            params.append(category.strip().lower())
        if status and status.strip():
            clauses.append("LOWER(status) = ?")
            params.append(status.strip().lower())
        if priority and priority.strip():
            clauses.append("LOWER(priority) = ?")
            params.append(priority.strip().lower())

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = store.query_dicts(
            f"""
            SELECT * FROM thesis_notes
            {where_sql}
            ORDER BY pinned DESC, updated_at DESC
            """,
            params,
        )
        return {"total": len(rows), "items": rows}

    @app.post("/api/notes")
    def create_note(payload: NotePayload) -> dict[str, Any]:
        note_id = uuid.uuid4().hex[:10]
        store.execute_write(
            """
            INSERT INTO thesis_notes (
                id, title, category, status, priority, tags,
                linked_ecg_key, linked_model_id, pinned, content,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """,
            [
                note_id,
                payload.title.strip(),
                payload.category,
                payload.status,
                payload.priority,
                payload.tags,
                payload.linked_ecg_key,
                payload.linked_model_id,
                bool(payload.pinned),
                payload.content,
            ],
        )
        saved = store.query_dicts(
            "SELECT * FROM thesis_notes WHERE id = ? LIMIT 1", [note_id]
        )
        return {"status": "created", "note": saved[0]}

    @app.put("/api/notes/{note_id}")
    def update_note(note_id: str, payload: NotePayload) -> dict[str, Any]:
        exists = store.query_one(
            "SELECT 1 FROM thesis_notes WHERE id = ? LIMIT 1", [note_id]
        )
        if not exists:
            raise HTTPException(status_code=404, detail=f"Note {note_id} not found")
        store.execute_write(
            """
            UPDATE thesis_notes SET
                title = ?,
                category = ?,
                status = ?,
                priority = ?,
                tags = ?,
                linked_ecg_key = ?,
                linked_model_id = ?,
                pinned = ?,
                content = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            [
                payload.title.strip(),
                payload.category,
                payload.status,
                payload.priority,
                payload.tags,
                payload.linked_ecg_key,
                payload.linked_model_id,
                bool(payload.pinned),
                payload.content,
                note_id,
            ],
        )
        saved = store.query_dicts(
            "SELECT * FROM thesis_notes WHERE id = ? LIMIT 1", [note_id]
        )
        return {"status": "updated", "note": saved[0]}

    @app.delete("/api/notes/{note_id}")
    def delete_note(note_id: str) -> dict[str, Any]:
        store.execute_write("DELETE FROM thesis_notes WHERE id = ?", [note_id])
        return {"status": "deleted", "id": note_id}

    @app.get("/api/notes/export.md")
    def export_notes_md() -> StreamingResponse:
        rows = list_notes()["items"]
        lines = ["# Thesis Notes & Feature Building Ideas\n"]
        for r in rows:
            pin = " [PINNED]" if r.get("pinned") else ""
            lines.append(f"## {r['title']}{pin}")
            meta = [
                f"Category: `{r.get('category')}`",
                f"Status: `{r.get('status')}`",
                f"Priority: `{r.get('priority')}`",
            ]
            if r.get("tags"):
                meta.append(f"Tags: {r['tags']}")
            if r.get("linked_ecg_key"):
                meta.append(f"Linked ECG: `#{r['linked_ecg_key']}`")
            lines.append("- " + " | ".join(meta))
            if r.get("content"):
                lines.append("\n" + r["content"].strip())
            lines.append("\n---\n")
        content = "\n".join(lines)
        return StreamingResponse(
            iter([content]),
            media_type="text/markdown",
            headers={"Content-Disposition": "attachment; filename=thesis_notes_ideas.md"},
        )

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    return app
