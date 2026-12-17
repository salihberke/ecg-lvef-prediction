"""Selectively download MIMIC-IV-ECG v1.0 WFDB files (.hea + .dat) from PhysioNet.

By default, downloads ALL ECGs belonging to patients who have at least one
echocardiogram study with a numeric LVEF (`mimic_echo_studies.lvef_value IS NOT NULL`),
with NO time-window restriction.

Features:
- Skips files already present and non-empty on disk (safe to resume anytime).
- Atomic writes via `.part` temp files so `Ctrl+C` never leaves corrupted files.
- Thread-local HTTP keep-alive sessions (`requests.Session`) + retry/backoff on 429/5xx.
- Checks free disk space and logs any failures to `failed_downloads.txt`.

Usage:
    conda activate thesis
    python -m src.etl.download_mimic_ecgs --dry-run
    python -m src.etl.download_mimic_ecgs --workers 6
"""

from __future__ import annotations

import argparse
import os
import random
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from tqdm import tqdm

from src.db import DEFAULT_DATA_DIR, DEFAULT_DB_PATH, get_connection

PHYSIONET_BASE_URL = "https://physionet.org/files/mimic-iv-ecg/1.0"
DEFAULT_OUT_DIR = DEFAULT_DATA_DIR / "mimic_ecg" / "mimic-iv-ecg-1.0"
AVG_BYTES_PER_ECG = 121_000  # ~600 B (.hea) + ~120 KB (.dat)
RETRYABLE_STATUS = {429, 500, 502, 503, 504}

_thread_local = threading.local()


def _get_session() -> requests.Session:
    """Return a thread-local requests.Session with HTTP keep-alive."""
    sess = getattr(_thread_local, "session", None)
    if sess is None:
        sess = requests.Session()
        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=4)
        sess.mount("https://", adapter)
        sess.mount("http://", adapter)
        sess.headers.update({"User-Agent": "mimic-iv-ecg-selective-downloader/1.0"})
        _thread_local.session = sess
    return sess


def query_target_wfdb_paths(
    db_path: Path,
    all_echo: bool = False,
    window_days: int | None = None,
) -> tuple[list[str], int]:
    """Query thesis.duckdb for distinct wfdb_path values matching the echo cohort."""
    con = get_connection(db_path=db_path, read_only=True)
    try:
        lvef_clause = "" if all_echo else "AND ec.lvef_value IS NOT NULL"
        window_clause = (
            f"AND e.ecg_time BETWEEN ec.echo_time - INTERVAL '{int(window_days)} days' "
            f"AND ec.echo_time + INTERVAL '{int(window_days)} days'"
            if window_days is not None
            else ""
        )
        rows = con.execute(
            f"""
            SELECT DISTINCT e.wfdb_path, e.subject_id
            FROM mimic_ecgs e
            WHERE e.wfdb_path IS NOT NULL
              AND EXISTS (
                  SELECT 1
                  FROM mimic_echo_studies ec
                  WHERE ec.subject_id = e.subject_id
                    {lvef_clause}
                    {window_clause}
              )
            ORDER BY e.wfdb_path
            """
        ).fetchall()
    finally:
        con.close()

    wfdb_paths = [r[0] for r in rows]
    n_subjects = len({r[1] for r in rows})
    return wfdb_paths, n_subjects


def download_one_file(
    rel_file: str,
    out_dir: Path,
    base_url: str,
    timeout: float,
    max_retries: int,
) -> tuple[str, bool, int, str]:
    """Download a single `.hea` or `.dat` file atomically.

    Returns ``(rel_file, ok, bytes_written, error_msg)``.
    """
    dest = out_dir / rel_file
    if dest.exists() and dest.stat().st_size > 0:
        return (rel_file, True, 0, "")

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.with_suffix(dest.suffix + ".part")
    url = f"{base_url.rstrip('/')}/{rel_file}"
    sess = _get_session()

    last_err = ""
    for attempt in range(1, max_retries + 1):
        try:
            with sess.get(url, stream=True, timeout=timeout) as resp:
                if resp.status_code in RETRYABLE_STATUS:
                    retry_after = resp.headers.get("Retry-After")
                    wait_s = (
                        float(retry_after)
                        if retry_after and retry_after.isdigit()
                        else min(60.0, (2 ** attempt) + random.uniform(0.2, 1.0))
                    )
                    last_err = f"HTTP {resp.status_code}"
                    time.sleep(wait_s)
                    continue

                if resp.status_code != 200:
                    return (rel_file, False, 0, f"HTTP {resp.status_code}")

                expected_len = resp.headers.get("Content-Length")
                written = 0
                with open(tmp_path, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)
                            written += len(chunk)

                if expected_len is not None and written != int(expected_len):
                    raise IOError(
                        f"Incomplete read: got {written} B, expected {expected_len} B"
                    )
                if written == 0:
                    raise IOError("Empty response body")

                os.replace(tmp_path, dest)
                return (rel_file, True, written, "")

        except (requests.RequestException, OSError) as exc:
            last_err = str(exc)
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            if attempt < max_retries:
                time.sleep(min(60.0, (2 ** attempt) + random.uniform(0.2, 1.0)))

    return (rel_file, False, 0, last_err)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Selectively download MIMIC-IV-ECG v1.0 waveforms (.hea + .dat) "
            "for patients with numeric LVEF echo results (no time window)."
        )
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_DB_PATH,
        help=f"Path to thesis.duckdb (default: {DEFAULT_DB_PATH})",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help=f"Local MIMIC-IV-ECG 1.0 root directory (default: {DEFAULT_OUT_DIR})",
    )
    parser.add_argument(
        "--base-url",
        type=str,
        default=PHYSIONET_BASE_URL,
        help=f"Remote base URL (default: {PHYSIONET_BASE_URL})",
    )
    parser.add_argument(
        "--all-echo",
        action="store_true",
        help="Include all patients with any echo study (default: numeric LVEF only).",
    )
    parser.add_argument(
        "--window-days",
        type=int,
        default=None,
        help="Optional +/- days window around echo_time (default: None = no window).",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=6,
        help="Number of parallel download threads (default: 6; keep <=8 for PhysioNet).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="Per-request HTTP timeout in seconds (default: 30).",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=5,
        help="Max retries per file on transient errors / 429 (default: 5).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print matched counts, missing files, and disk estimate without downloading.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cohort_label = "ALL echo subjects" if args.all_echo else "numeric LVEF subjects"
    window_label = "no time window" if args.window_days is None else f"+/- {args.window_days}d"

    print(f"Querying {args.db_path} ({cohort_label}, {window_label}) ...")
    wfdb_paths, n_subjects = query_target_wfdb_paths(
        db_path=args.db_path,
        all_echo=args.all_echo,
        window_days=args.window_days,
    )

    missing_files: list[str] = []
    already_complete_ecgs = 0
    for rel_path in wfdb_paths:
        hea_rel = f"{rel_path}.hea"
        dat_rel = f"{rel_path}.dat"
        hea_ok = (args.out_dir / hea_rel).exists() and (args.out_dir / hea_rel).stat().st_size > 0
        dat_ok = (args.out_dir / dat_rel).exists() and (args.out_dir / dat_rel).stat().st_size > 0
        if hea_ok and dat_ok:
            already_complete_ecgs += 1
        else:
            if not hea_ok:
                missing_files.append(hea_rel)
            if not dat_ok:
                missing_files.append(dat_rel)

    remaining_ecgs = len(wfdb_paths) - already_complete_ecgs
    est_gb = (remaining_ecgs * AVG_BYTES_PER_ECG) / (1024 ** 3)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    free_gb = shutil.disk_usage(args.out_dir).free / (1024 ** 3)

    print(f"  Matched ECGs      : {len(wfdb_paths):,} ({n_subjects:,} unique subjects)")
    print(f"  Already on disk   : {already_complete_ecgs:,} ECGs")
    print(f"  Remaining         : {remaining_ecgs:,} ECGs ({len(missing_files):,} files)")
    print(f"  Estimated download: ~{est_gb:.1f} GB  |  Disk free: {free_gb:.1f} GB")

    if est_gb > free_gb * 0.95:
        print(
            f"[WARNING] Estimated download (~{est_gb:.1f} GB) is close to or exceeds "
            f"available disk space ({free_gb:.1f} GB)."
        )

    if args.dry_run or not missing_files:
        if not missing_files:
            print("All matched ECG files are already present on disk.")
        return

    failed: list[tuple[str, str]] = []
    total_bytes = 0
    t0 = time.perf_counter()

    print(f"\nDownloading {len(missing_files):,} files with {args.workers} workers ...")
    try:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [
                pool.submit(
                    download_one_file,
                    rel_file,
                    args.out_dir,
                    args.base_url,
                    args.timeout,
                    args.retries,
                )
                for rel_file in missing_files
            ]
            with tqdm(total=len(futures), unit="file", dynamic_ncols=True) as pbar:
                for fut in as_completed(futures):
                    rel_file, ok, n_bytes, err = fut.result()
                    if ok:
                        total_bytes += n_bytes
                    else:
                        failed.append((rel_file, err))
                    pbar.update(1)
                    if total_bytes > 0 and pbar.n % 200 == 0:
                        mb_s = (total_bytes / (1024 * 1024)) / max(
                            1e-6, time.perf_counter() - t0
                        )
                        pbar.set_postfix(
                            MB_s=f"{mb_s:.1f}",
                            failed=len(failed),
                            refresh=False,
                        )
    except KeyboardInterrupt:
        print("\nInterrupted by user. Completed files are safely saved; re-run to resume.")

    elapsed = time.perf_counter() - t0
    gb_done = total_bytes / (1024 ** 3)
    print(
        f"\nFinished in {elapsed / 60:.1f} min | Downloaded {gb_done:.2f} GB | "
        f"Failed: {len(failed):,}"
    )

    if failed:
        fail_log = args.out_dir.parent / "failed_downloads.txt"
        fail_log.write_text(
            "\n".join(f"{rel}\t{err}" for rel, err in failed) + "\n"
        )
        print(f"Failed file list written to: {fail_log}")
        print("Re-run the same command to retry only the failed/missing files.")


if __name__ == "__main__":
    main()
