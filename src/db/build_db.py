"""Build the DuckDB analytical database (data/sql_db/thesis.duckdb).

Design principles:
1. ZERO UNZIPPING: Large MIMIC-IV `.csv.gz` files stay compressed on disk and are
   exposed as DuckDB SQL VIEWs (`v_mimic_*`).
2. MATERIALIZED COHORT INDEXES: Metadata needed for fast filtering and joining
   (`echonext_ecgs`, `mimic_echo_studies`, `mimic_ecgs`, `mimic_ecg_echo_pairs`)
   is materialized into compact indexed DuckDB tables.
3. WAVEFORM POINTERS ONLY: 23 GB of EchoNext `.npy` arrays stay outside SQL;
   `echonext_ecgs.split_row_idx` stores the exact 0-based `.npy` slice index.
4. PERSISTENT MD ANNOTATIONS: `md_reviews` uses `CREATE TABLE IF NOT EXISTS` so
   rebuilding the database never erases clinician notes.

Usage:
    conda activate thesis
    python -m src.db.build_db
    python -m src.db.build_db --pair-window-days 30 --extract-cardiac-labs
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import duckdb

from src.db import DEFAULT_DATA_DIR, DEFAULT_DB_PATH


def _sql_path(path: Path) -> str:
    """Escape a filesystem path for safe embedding inside single-quoted SQL literals."""
    return str(path.resolve()).replace("'", "''")


def build_echonext_table(con: duckdb.DuckDBPyConnection, data_dir: Path) -> None:
    """Materialize EchoNext 100k metadata with exact 0-based `.npy` row offsets per split."""
    csv_path = (
        data_dir
        / "echonext/physionet.org/files/echonext/1.1.1/echonext_metadata_100k.csv"
    )
    if not csv_path.exists():
        print(f"[skip] EchoNext CSV not found at {csv_path}")
        return

    t0 = time.perf_counter()
    print("[1/6] Building `echonext_ecgs` from echonext_metadata_100k.csv ...")

    # Detect exact column name DuckDB assigns to the leading unnamed index column (`0..99999`)
    # so ordering stays 100% deterministic across all DuckDB versions and multithreaded scans.
    first_col = con.execute(
        f"DESCRIBE SELECT * FROM read_csv_auto('{_sql_path(csv_path)}', header=true, sample_size=100)"
    ).fetchone()[0]
    quoted_first = '"' + first_col.replace('"', '""') + '"'

    con.execute(
        f"""
        CREATE OR REPLACE TABLE echonext_ecgs AS
        WITH raw AS (
            SELECT
                CAST({quoted_first} AS BIGINT) AS csv_row_idx,
                * EXCLUDE ({quoted_first})
            FROM read_csv_auto('{_sql_path(csv_path)}', header=true, sample_size=-1)
        )
        SELECT
            csv_row_idx,
            CAST(
                ROW_NUMBER() OVER (PARTITION BY split ORDER BY csv_row_idx) - 1
                AS BIGINT
            ) AS split_row_idx,
            * EXCLUDE (csv_row_idx),
            CASE WHEN lvef_value IS NOT NULL THEN CAST(lvef_value <= 35.0 AS INTEGER) END AS lvef_lte_35_flag,
            CASE WHEN lvef_value IS NOT NULL THEN CAST(lvef_value <= 40.0 AS INTEGER) END AS lvef_lte_40_flag,
            CASE WHEN lvef_value IS NOT NULL THEN CAST(lvef_value <  50.0 AS INTEGER) END AS lvef_lt_50_flag
        FROM raw
        ORDER BY csv_row_idx;
        """
    )
    n_rows = con.execute("SELECT COUNT(*) FROM echonext_ecgs").fetchone()[0]
    print(f"      -> {n_rows:,} rows materialized in {time.perf_counter() - t0:.1f}s")


def create_mimic_views(con: duckdb.DuckDBPyConnection, data_dir: Path) -> None:
    """Register zero-disk-cost SQL VIEWs directly over compressed `.csv.gz` files."""
    print("[2/6] Registering zero-unzip VIEWs over MIMIC-IV `.csv.gz` tables ...")

    mimic_root = data_dir / "mimic_iv/physionet.org/files/mimiciv/3.1"
    hosp_tables = [
        "patients",
        "admissions",
        "transfers",
        "diagnoses_icd",
        "d_icd_diagnoses",
        "procedures_icd",
        "d_icd_procedures",
        "labevents",
        "d_labitems",
        "prescriptions",
        "pharmacy",
        "omr",
        "services",
    ]
    icu_tables = [
        "icustays",
        "chartevents",
        "d_items",
    ]

    registered = 0
    for tbl in hosp_tables:
        gz_path = mimic_root / "hosp" / f"{tbl}.csv.gz"
        if gz_path.exists():
            con.execute(
                f"""
                CREATE OR REPLACE VIEW v_mimic_{tbl} AS
                SELECT * FROM read_csv_auto('{_sql_path(gz_path)}', header=true);
                """
            )
            registered += 1

    for tbl in icu_tables:
        gz_path = mimic_root / "icu" / f"{tbl}.csv.gz"
        if gz_path.exists():
            con.execute(
                f"""
                CREATE OR REPLACE VIEW v_mimic_{tbl} AS
                SELECT * FROM read_csv_auto('{_sql_path(gz_path)}', header=true);
                """
            )
            registered += 1

    echo_gz = data_dir / "mimic_echo/structured-measurement.csv.gz"
    if echo_gz.exists():
        con.execute(
            f"""
            CREATE OR REPLACE VIEW v_mimic_echo_long AS
            SELECT * FROM read_csv_auto('{_sql_path(echo_gz)}', header=true);
            """
        )
        registered += 1

    print(f"      -> {registered} compressed `.csv.gz` views registered (0 bytes unzipped)")


def build_mimic_echo_studies(con: duckdb.DuckDBPyConnection, data_dir: Path) -> None:
    """Pivot long-format MIMIC-Echo measurements into 1 row per echocardiogram study."""
    echo_gz = data_dir / "mimic_echo/structured-measurement.csv.gz"
    if not echo_gz.exists():
        print(f"[skip] MIMIC-Echo file not found at {echo_gz}")
        return

    t0 = time.perf_counter()
    print("[3/6] Pivoting `structured-measurement.csv.gz` into `mimic_echo_studies` ...")

    con.execute(
        f"""
        CREATE OR REPLACE TABLE mimic_echo_studies AS
        WITH pivoted AS (
            SELECT
                CAST(subject_id AS BIGINT) AS subject_id,
                CAST(measurement_id AS BIGINT) AS measurement_id,
                MIN(TRY_CAST(measurement_datetime AS TIMESTAMP)) AS echo_time,
                ANY_VALUE(test_type) AS test_type,

                -- Primary LVEF outcomes
                MAX(CASE WHEN measurement = 'lvef' THEN TRY_CAST(result AS DOUBLE) END) AS lvef_value,
                MAX(CASE WHEN measurement = 'lvef_upper' THEN TRY_CAST(result AS DOUBLE) END) AS lvef_upper,

                -- Chamber dimensions & wall thickness (comparable to EchoNext IVS / LVPW)
                MAX(CASE WHEN measurement = 'septal_thickness' THEN TRY_CAST(result AS DOUBLE) END) AS ivs_cm,
                MAX(CASE WHEN measurement = 'inf_lat_thickness' THEN TRY_CAST(result AS DOUBLE) END) AS lvpw_cm,
                MAX(CASE WHEN measurement = 'lvedd' THEN TRY_CAST(result AS DOUBLE) END) AS lvedd_cm,
                MAX(CASE WHEN measurement = 'lvesd' THEN TRY_CAST(result AS DOUBLE) END) AS lvesd_cm,
                MAX(CASE WHEN measurement = 'la_dimen' THEN TRY_CAST(result AS DOUBLE) END) AS la_dimen_cm,
                MAX(CASE WHEN measurement = 'la_size' THEN NULLIF(result, '') END) AS la_size,

                -- Valvular disease descriptions
                MAX(CASE WHEN measurement = 'aortic_stenosis' THEN NULLIF(result, '') END) AS aortic_stenosis,
                MAX(CASE WHEN measurement = 'aortic_regurg' THEN NULLIF(result, '') END) AS aortic_regurg,
                MAX(CASE WHEN measurement = 'mitral_stenosis' THEN NULLIF(result, '') END) AS mitral_stenosis,
                MAX(CASE WHEN measurement = 'mitral_regurg' THEN NULLIF(result, '') END) AS mitral_regurg,
                MAX(CASE WHEN measurement = 'tricuspid_regurg' THEN NULLIF(result, '') END) AS tricuspid_regurg,
                MAX(CASE WHEN measurement = 'pulm_regurg' THEN NULLIF(result, '') END) AS pulm_regurg,

                -- Right ventricle, pulmonary pressures, pericardium, diastolic function
                MAX(CASE WHEN measurement = 'rv_function' THEN NULLIF(result, '') END) AS rv_function,
                MAX(CASE WHEN measurement = 'tr_velocity' THEN TRY_CAST(result AS DOUBLE) END) AS tr_velocity_ms,
                MAX(CASE WHEN measurement = 'tr_mmhg' THEN TRY_CAST(result AS DOUBLE) END) AS tr_grad_mmhg,
                MAX(CASE WHEN measurement = 'phtn_severity' THEN NULLIF(result, '') END) AS phtn_severity,
                MAX(CASE WHEN measurement = 'pericardial_effusion' THEN NULLIF(result, '') END) AS pericardial_effusion,
                MAX(CASE WHEN measurement = 'tamponade' THEN NULLIF(result, '') END) AS tamponade,
                MAX(CASE WHEN measurement = 'diastolic_fcn' THEN NULLIF(result, '') END) AS diastolic_fcn,
                MAX(CASE WHEN measurement = 'diastolic_grade' THEN NULLIF(result, '') END) AS diastolic_grade,
                MAX(CASE WHEN measurement = 'mean_E_to_eprime' THEN TRY_CAST(result AS DOUBLE) END) AS mean_e_to_eprime,

                -- Exam context & vitals at echo
                MAX(CASE WHEN measurement = 'pt_status' THEN NULLIF(result, '') END) AS pt_status,
                MAX(CASE WHEN measurement = 'technical_quality' THEN NULLIF(result, '') END) AS technical_quality,
                MAX(CASE WHEN measurement = 'resting_hr' THEN TRY_CAST(result AS DOUBLE) END) AS resting_hr,
                MAX(CASE WHEN measurement = 'resting_sbp' THEN TRY_CAST(result AS DOUBLE) END) AS resting_sbp,
                MAX(CASE WHEN measurement = 'resting_dbp' THEN TRY_CAST(result AS DOUBLE) END) AS resting_dbp
            FROM read_csv_auto('{_sql_path(echo_gz)}', header=true)
            GROUP BY subject_id, measurement_id
        )
        SELECT
            *,
            CASE WHEN lvef_value IS NOT NULL THEN CAST(lvef_value <= 35.0 AS INTEGER) END AS lvef_lte_35_flag,
            CASE WHEN lvef_value IS NOT NULL THEN CAST(lvef_value <= 40.0 AS INTEGER) END AS lvef_lte_40_flag,
            CASE WHEN lvef_value IS NOT NULL THEN CAST(lvef_value <= 45.0 AS INTEGER) END AS lvef_lte_45_flag,
            CASE WHEN lvef_value IS NOT NULL THEN CAST(lvef_value <  50.0 AS INTEGER) END AS lvef_lt_50_flag
        FROM pivoted;
        """
    )
    total, with_lvef = con.execute(
        "SELECT COUNT(*), COUNT(lvef_value) FROM mimic_echo_studies"
    ).fetchone()
    print(
        f"      -> {total:,} echo studies ({with_lvef:,} with numeric LVEF) in {time.perf_counter() - t0:.1f}s"
    )


def build_mimic_ecgs(con: duckdb.DuckDBPyConnection, data_dir: Path) -> None:
    """Materialize MIMIC-ECG records + cleaned machine measurements and report text."""
    rec_csv = data_dir / "mimic_ecg/record_list.csv"
    mm_csv = data_dir / "mimic_ecg/machine_measurements.csv"
    if not (rec_csv.exists() and mm_csv.exists()):
        print("[skip] MIMIC-ECG CSV files not found")
        return

    t0 = time.perf_counter()
    print("[4/6] Building `mimic_ecgs` (cleaning device sentinel values & reports) ...")

    # `report_15..report_17` are nearly always empty (report_17 has only 3 non-empty rows
    # across 800k ECGs), so force VARCHAR types on `report_0..report_17` to prevent
    # CSV type-sniffing failures mid-file.
    report_type_spec = ", ".join(f"'report_{i}': 'VARCHAR'" for i in range(18))
    report_concat_args = ", ".join(f"NULLIF(TRIM(m.report_{i}), '')" for i in range(18))

    con.execute(
        f"""
        CREATE OR REPLACE TABLE mimic_ecgs AS
        WITH joined AS (
            SELECT
                CAST(r.subject_id AS BIGINT) AS subject_id,
                CAST(r.study_id AS BIGINT) AS study_id,
                TRY_CAST(r.ecg_time AS TIMESTAMP) AS ecg_time,
                r.path AS wfdb_path,
                m.cart_id,
                m.bandwidth,
                m.filtering,
                NULLIF(CONCAT_WS('; ', {report_concat_args}), '') AS machine_report,

                -- Filter out hardware missing-value sentinels (0, 29999, 61440, 65534, 65535, +/-32767)
                CASE WHEN m.rr_interval BETWEEN 200 AND 4000 THEN CAST(m.rr_interval AS DOUBLE) END AS rr_interval_ms,
                CASE WHEN m.p_onset     BETWEEN 1   AND 5000 THEN CAST(m.p_onset     AS DOUBLE) END AS p_onset_ms,
                CASE WHEN m.p_end       BETWEEN 1   AND 5000 THEN CAST(m.p_end       AS DOUBLE) END AS p_end_ms,
                CASE WHEN m.qrs_onset   BETWEEN 1   AND 5000 THEN CAST(m.qrs_onset   AS DOUBLE) END AS qrs_onset_ms,
                CASE WHEN m.qrs_end     BETWEEN 1   AND 5000 THEN CAST(m.qrs_end     AS DOUBLE) END AS qrs_end_ms,
                CASE WHEN m.t_end       BETWEEN 1   AND 5000 THEN CAST(m.t_end       AS DOUBLE) END AS t_end_ms,
                CASE WHEN m.p_axis      BETWEEN -180 AND 360 THEN CAST(m.p_axis      AS DOUBLE) END AS p_axis_deg,
                CASE WHEN m.qrs_axis    BETWEEN -180 AND 360 THEN CAST(m.qrs_axis    AS DOUBLE) END AS qrs_axis_deg,
                CASE WHEN m.t_axis      BETWEEN -180 AND 360 THEN CAST(m.t_axis      AS DOUBLE) END AS t_axis_deg
            FROM read_csv_auto('{_sql_path(rec_csv)}', header=true) r
            LEFT JOIN read_csv_auto(
                '{_sql_path(mm_csv)}',
                header=true,
                types={{{report_type_spec}}}
            ) m USING (subject_id, study_id)
        )
        SELECT
            subject_id,
            study_id,
            ecg_time,
            wfdb_path,
            cart_id,
            bandwidth,
            filtering,
            machine_report,
            ROUND(60000.0 / rr_interval_ms, 1) AS ventricular_rate,
            CASE
                WHEN qrs_onset_ms > p_onset_ms AND (qrs_onset_ms - p_onset_ms) BETWEEN 60 AND 600
                THEN qrs_onset_ms - p_onset_ms
            END AS pr_interval,
            CASE
                WHEN qrs_end_ms > qrs_onset_ms AND (qrs_end_ms - qrs_onset_ms) BETWEEN 40 AND 400
                THEN qrs_end_ms - qrs_onset_ms
            END AS qrs_duration,
            CASE
                WHEN t_end_ms > qrs_onset_ms AND (t_end_ms - qrs_onset_ms) BETWEEN 150 AND 800
                THEN t_end_ms - qrs_onset_ms
            END AS qt_interval,
            rr_interval_ms,
            p_onset_ms,
            p_end_ms,
            qrs_onset_ms,
            qrs_end_ms,
            t_end_ms,
            p_axis_deg,
            qrs_axis_deg,
            t_axis_deg
        FROM joined;
        """
    )
    n_ecgs = con.execute("SELECT COUNT(*) FROM mimic_ecgs").fetchone()[0]
    print(f"      -> {n_ecgs:,} ECG records materialized in {time.perf_counter() - t0:.1f}s")


def build_mimic_pairs(
    con: duckdb.DuckDBPyConnection,
    data_dir: Path,
    pair_window_days: int,
) -> None:
    """Link MIMIC ECGs with LVEF-labeled Echo studies within +/- `pair_window_days`."""
    patients_gz = (
        data_dir / "mimic_iv/physionet.org/files/mimiciv/3.1/hosp/patients.csv.gz"
    )
    has_patients = patients_gz.exists()

    t0 = time.perf_counter()
    print(
        f"[5/6] Pairing MIMIC ECGs and Echos within +/- {pair_window_days} days ..."
    )

    patient_join_sql = (
        f"""
        LEFT JOIN read_csv_auto('{_sql_path(patients_gz)}', header=true) p
          ON e.subject_id = CAST(p.subject_id AS BIGINT)
        """
        if has_patients
        else ""
    )
    patient_cols_sql = (
        """
        CASE
            WHEN p.gender = 'M' THEN 'male'
            WHEN p.gender = 'F' THEN 'female'
            ELSE LOWER(p.gender)
        END AS sex,
        LEAST(
            90,
            CAST(p.anchor_age AS INTEGER)
            + (EXTRACT(YEAR FROM e.ecg_time) - CAST(p.anchor_year AS INTEGER))
        ) AS age_at_ecg,
        TRY_CAST(p.dod AS DATE) AS dod,
        """
        if has_patients
        else """
        CAST(NULL AS VARCHAR) AS sex,
        CAST(NULL AS BIGINT) AS age_at_ecg,
        CAST(NULL AS DATE) AS dod,
        """
    )

    con.execute(
        f"""
        CREATE OR REPLACE TABLE mimic_ecg_echo_pairs AS
        WITH candidate_pairs AS (
            SELECT
                e.subject_id,
                e.study_id,
                e.ecg_time,
                e.wfdb_path,
                e.machine_report,
                e.ventricular_rate,
                e.pr_interval,
                e.qrs_duration,
                e.qt_interval,
                e.p_axis_deg,
                e.qrs_axis_deg,
                e.t_axis_deg,
                {patient_cols_sql}
                ec.measurement_id,
                ec.echo_time,
                ec.test_type,
                ec.pt_status,
                ec.lvef_value,
                ec.lvef_upper,
                ec.lvef_lte_35_flag,
                ec.lvef_lte_40_flag,
                ec.lvef_lte_45_flag,
                ec.lvef_lt_50_flag,
                ec.ivs_cm,
                ec.lvpw_cm,
                ec.lvedd_cm,
                ec.aortic_stenosis,
                ec.aortic_regurg,
                ec.mitral_regurg,
                ec.tricuspid_regurg,
                ec.rv_function,
                ec.tr_velocity_ms,
                ec.pericardial_effusion,

                -- Signed & absolute time difference (positive = echo occurred AFTER ecg)
                ROUND(DATEDIFF('second', e.ecg_time, ec.echo_time) / 3600.0, 2) AS hours_ecg_to_echo,
                ROUND(ABS(DATEDIFF('second', e.ecg_time, ec.echo_time)) / 3600.0, 2) AS abs_hours_diff,
                ROUND(ABS(DATEDIFF('second', e.ecg_time, ec.echo_time)) / 86400.0, 2) AS abs_days_diff,

                ROW_NUMBER() OVER (
                    PARTITION BY ec.measurement_id
                    ORDER BY ABS(DATEDIFF('second', e.ecg_time, ec.echo_time)), e.study_id
                ) AS closest_for_echo_rank,
                ROW_NUMBER() OVER (
                    PARTITION BY e.study_id
                    ORDER BY ABS(DATEDIFF('second', e.ecg_time, ec.echo_time)), ec.measurement_id
                ) AS closest_for_ecg_rank
            FROM mimic_echo_studies ec
            JOIN mimic_ecgs e
              ON ec.subject_id = e.subject_id
             AND e.ecg_time BETWEEN ec.echo_time - INTERVAL '{int(pair_window_days)} days'
                                AND ec.echo_time + INTERVAL '{int(pair_window_days)} days'
            {patient_join_sql}
            WHERE ec.lvef_value IS NOT NULL
              AND e.ecg_time IS NOT NULL
              AND ec.echo_time IS NOT NULL
        )
        SELECT
            *,
            CAST(abs_hours_diff <= 24.0 AS INTEGER) AS same_day_flag,
            CAST(abs_days_diff  <=  7.0 AS INTEGER) AS within_7d_flag
        FROM candidate_pairs;
        """
    )

    all_pairs, closest_echo_pairs, same_day = con.execute(
        """
        SELECT
            COUNT(*),
            COUNT(*) FILTER (WHERE closest_for_echo_rank = 1),
            COUNT(*) FILTER (WHERE closest_for_echo_rank = 1 AND same_day_flag = 1)
        FROM mimic_ecg_echo_pairs
        """
    ).fetchone()
    print(
        f"      -> {all_pairs:,} total pairs | {closest_echo_pairs:,} unique-echo closest pairs "
        f"({same_day:,} within +/-24h) in {time.perf_counter() - t0:.1f}s"
    )


def extract_cohort_cardiac_labs(con: duckdb.DuckDBPyConnection, data_dir: Path) -> None:
    """Optionally materialize key cardiac labs (NT-proBNP, Troponin, Creatinine, K+) for paired patients."""
    labs_gz = (
        data_dir / "mimic_iv/physionet.org/files/mimiciv/3.1/hosp/labevents.csv.gz"
    )
    items_gz = (
        data_dir / "mimic_iv/physionet.org/files/mimiciv/3.1/hosp/d_labitems.csv.gz"
    )
    if not (labs_gz.exists() and items_gz.exists()):
        print("[skip] MIMIC labevents files not found")
        return

    t0 = time.perf_counter()
    print("[opt] Extracting cardiac biomarkers from `labevents.csv.gz` for cohort subjects ...")

    # Blood chemistry itemids verified in MIMIC-IV 3.1 d_labitems:
    # 50963 = NTproBNP, 51002 = Troponin I, 51003 = Troponin T, 50912 = Creatinine, 50971 = Potassium
    con.execute(
        f"""
        CREATE OR REPLACE TABLE mimic_cohort_cardiac_labs AS
        WITH cohort_subjects AS (
            SELECT DISTINCT subject_id FROM mimic_ecg_echo_pairs
        )
        SELECT
            CAST(l.subject_id AS BIGINT) AS subject_id,
            CAST(l.hadm_id AS BIGINT) AS hadm_id,
            CAST(l.itemid AS INTEGER) AS itemid,
            d.label AS lab_name,
            TRY_CAST(l.charttime AS TIMESTAMP) AS charttime,
            TRY_CAST(l.valuenum AS DOUBLE) AS valuenum,
            l.valueuom AS unit,
            l.flag
        FROM read_csv_auto('{_sql_path(labs_gz)}', header=true) l
        JOIN cohort_subjects cs
          ON CAST(l.subject_id AS BIGINT) = cs.subject_id
        JOIN read_csv_auto('{_sql_path(items_gz)}', header=true) d
          ON CAST(l.itemid AS INTEGER) = CAST(d.itemid AS INTEGER)
        WHERE CAST(l.itemid AS INTEGER) IN (50963, 51002, 51003, 50912, 50971)
          AND TRY_CAST(l.valuenum AS DOUBLE) IS NOT NULL;
        """
    )
    n_labs = con.execute("SELECT COUNT(*) FROM mimic_cohort_cardiac_labs").fetchone()[0]
    print(f"      -> {n_labs:,} cardiac lab rows materialized in {time.perf_counter() - t0:.1f}s")


def create_unified_and_review_objects(con: duckdb.DuckDBPyConnection) -> None:
    """Create cross-dataset summary view and persistent MD review annotations table."""
    print("[6/6] Creating `v_unified_lvef_cohort` view and persistent `md_reviews` table ...")

    tables = {
        r[0]
        for r in con.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
        ).fetchall()
    }

    union_parts = []
    if "echonext_ecgs" in tables:
        union_parts.append(
            """
            SELECT
                'echonext' AS dataset,
                CAST(ecg_key AS VARCHAR) AS record_id,
                CAST(patient_key AS VARCHAR) AS patient_id,
                CAST(age_at_ecg AS DOUBLE) AS age,
                LOWER(CAST(sex AS VARCHAR)) AS sex,
                CAST(location_setting AS VARCHAR) AS clinical_setting,
                CAST(lvef_value AS DOUBLE) AS lvef_value,
                lvef_lte_35_flag,
                lvef_lte_40_flag,
                lvef_lte_45_flag,
                lvef_lt_50_flag,
                CAST(ventricular_rate AS DOUBLE) AS ventricular_rate,
                CAST(pr_interval AS DOUBLE) AS pr_interval,
                CAST(qrs_duration AS DOUBLE) AS qrs_duration,
                CAST(split AS VARCHAR) AS split
            FROM echonext_ecgs
            """
        )
    if "mimic_ecg_echo_pairs" in tables:
        union_parts.append(
            """
            SELECT
                'mimic' AS dataset,
                CAST(study_id AS VARCHAR) || '_' || CAST(measurement_id AS VARCHAR) AS record_id,
                CAST(subject_id AS VARCHAR) AS patient_id,
                CAST(age_at_ecg AS DOUBLE) AS age,
                sex,
                LOWER(pt_status) AS clinical_setting,
                lvef_value,
                lvef_lte_35_flag,
                lvef_lte_40_flag,
                lvef_lte_45_flag,
                lvef_lt_50_flag,
                ventricular_rate,
                pr_interval,
                qrs_duration,
                'unsplit' AS split
            FROM mimic_ecg_echo_pairs
            WHERE closest_for_echo_rank = 1
            """
        )

    if union_parts:
        con.execute(
            f"CREATE OR REPLACE VIEW v_unified_lvef_cohort AS {' UNION ALL '.join(union_parts)};"
        )

    # Persistent clinician review & thesis tracking tables (never overwritten on rebuild)
    con.execute(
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
    con.execute(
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
    con.execute(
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


def print_summary(con: duckdb.DuckDBPyConnection, db_path: Path) -> None:
    """Print a concise summary of created tables, views, and LVEF class counts."""
    con.execute("CHECKPOINT;")
    size_mb = db_path.stat().st_size / (1024 * 1024) if db_path.exists() else 0.0
    print("\n" + "=" * 72)
    print(f"Database ready: {db_path} ({size_mb:.1f} MB on disk)")
    print("=" * 72)

    objs = con.execute(
        """
        SELECT table_type, table_name
        FROM information_schema.tables
        WHERE table_schema = 'main'
        ORDER BY table_type, table_name
        """
    ).fetchall()
    for t_type, t_name in objs:
        print(f"  [{t_type:<10}] {t_name}")

    has_unified = any(t_name == "v_unified_lvef_cohort" for _, t_name in objs)
    if has_unified:
        print("\nCohort LVEF summary (`v_unified_lvef_cohort`):")
        rows = con.execute(
            """
            SELECT
                dataset,
                COUNT(*) AS total_records,
                COUNT(lvef_value) AS with_numeric_lvef,
                SUM(lvef_lte_35_flag) AS ef_lte_35,
                SUM(lvef_lte_40_flag) AS ef_lte_40,
                SUM(lvef_lte_45_flag) AS ef_lte_45,
                SUM(lvef_lt_50_flag)  AS ef_lt_50
            FROM v_unified_lvef_cohort
            GROUP BY dataset
            ORDER BY dataset
            """
        ).fetchall()
        for ds, tot, w_ef, le35, le40, le45, lt50 in rows:
            print(
                f"  - {ds:<8}: total={tot:,} | numeric_lvef={w_ef:,} | "
                f"<=35%: {le35 or 0:,} | <=40%: {le40 or 0:,} | "
                f"<=45%: {le45 or 0:,} | <50%: {lt50 or 0:,}"
            )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build thesis.duckdb without unzipping MIMIC-IV archives."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help=f"Root data directory (default: {DEFAULT_DATA_DIR})",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_DB_PATH,
        help=f"Output DuckDB file path (default: {DEFAULT_DB_PATH})",
    )
    parser.add_argument(
        "--pair-window-days",
        type=int,
        default=30,
        help="Max +/- days between MIMIC ECG and Echo when building mimic_ecg_echo_pairs (default: 30).",
    )
    parser.add_argument(
        "--extract-cardiac-labs",
        action="store_true",
        help="Also scan labevents.csv.gz once to materialize NT-proBNP, Troponin, Creatinine, and K+ for cohort patients.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    t_start = time.perf_counter()

    args.db_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(args.db_path), read_only=False)
    try:
        build_echonext_table(con, args.data_dir)
        create_mimic_views(con, args.data_dir)
        build_mimic_echo_studies(con, args.data_dir)
        build_mimic_ecgs(con, args.data_dir)
        build_mimic_pairs(con, args.data_dir, args.pair_window_days)
        if args.extract_cardiac_labs:
            extract_cohort_cardiac_labs(con, args.data_dir)
        create_unified_and_review_objects(con)
        print_summary(con, args.db_path)
    finally:
        con.close()

    print(f"\nCompleted in {time.perf_counter() - t_start:.1f}s.")


if __name__ == "__main__":
    main()
