"""Sync local MIMIC-IV-ECG files to the full numeric-LVEF cohort.

Performs two steps:
1. Prune leftover ECG files on disk belonging to subjects with NO numeric LVEF
   measurement (i.e., no echo at all, echo without LVEF, or `lvef_upper`-only),
   and remove any resulting empty study/subject directories.
2. Download any missing `.hea`/`.dat` files for subjects with ANY numeric LVEF
   measurement in MIMIC-Echo (`lvef`, `biplane_lvef`, `lvef_3d`, `rest_lvef`,
   `rest_biplane_lvef`), with no time-window restriction.

Usage:
    conda activate thesis
    python -m src.etl.sync_mimic_lvef_ecgs --dry-run
    python -m src.etl.sync_mimic_lvef_ecgs --workers 6
"""

from __future__ import annotations

import argparse
import shutil
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from tqdm import tqdm

from src.db import DEFAULT_DB_PATH, get_connection
from src.etl.download_mimic_ecgs import (
    AVG_BYTES_PER_ECG,
    DEFAULT_OUT_DIR,
    PHYSIONET_BASE_URL,
    download_one_file,
)

NUMERIC_LVEF_MEASUREMENTS = (
    "lvef",
    "biplane_lvef",
    "lvef_3d",
    "rest_lvef",
    "rest_biplane_lvef",
)


def query_keep_and_prune_paths(
    db_path: Path,
) -> tuple[list[str], int, list[str], int]:
    """Return `(keep_paths, keep_subjects, prune_paths, prune_subjects)`.

    `keep_paths` are all `mimic_ecgs.wfdb_path` rows for subjects with at least
    one numeric measurement in `NUMERIC_LVEF_MEASUREMENTS`.
    `prune_paths` are all remaining `mimic_ecgs.wfdb_path` rows.
    """
    meas_sql = ", ".join(f"'{m}'" for m in NUMERIC_LVEF_MEASUREMENTS)
    con = get_connection(db_path=db_path, read_only=True)
    try:
        rows = con.execute(
            f"""
            WITH numeric_lvef_subjects AS (
                SELECT DISTINCT CAST(subject_id AS BIGINT) AS subject_id
                FROM v_mimic_echo_long
                WHERE measurement IN ({meas_sql})
                  AND TRY_CAST(result AS DOUBLE) IS NOT NULL
            )
            SELECT
                e.wfdb_path,
                e.subject_id,
                (s.subject_id IS NOT NULL) AS keep_flag
            FROM mimic_ecgs e
            LEFT JOIN numeric_lvef_subjects s
              ON e.subject_id = s.subject_id
            WHERE e.wfdb_path IS NOT NULL
            ORDER BY e.wfdb_path
            """
        ).fetchall()
    finally:
        con.close()

    keep_paths: list[str] = []
    keep_subjs: set[int] = set()
    prune_paths: list[str] = []
    prune_subjs: set[int] = set()

    for wfdb_path, subject_id, keep_flag in rows:
        if keep_flag:
            keep_paths.append(wfdb_path)
            keep_subjs.add(subject_id)
        else:
            prune_paths.append(wfdb_path)
            prune_subjs.add(subject_id)

    return keep_paths, len(keep_subjs), prune_paths, len(prune_subjs)


def _prune_empty_parents(start_dir: Path, stop_root: Path) -> int:
    """Remove empty directories walking upward from `start_dir` up to `stop_root`."""
    removed = 0
    cur = start_dir
    while cur != stop_root and stop_root in cur.parents:
        try:
            cur.rmdir()
            removed += 1
        except OSError:
            break
        cur = cur.parent
    return removed


def prune_leftover_ecgs(
    prune_paths: list[str],
    out_dir: Path,
    dry_run: bool,
) -> tuple[int, int, int]:
    """Delete leftover `.hea`/`.dat`/`.part` files for non-LVEF subjects.

    Returns `(n_ecgs_found, n_files_deleted, bytes_reclaimed)`.
    """
    files_to_remove: list[Path] = []
    ecgs_found = 0
    total_bytes = 0

    for rel_path in prune_paths:
        found_any = False
        for ext in (".hea", ".dat", ".hea.part", ".dat.part"):
            p = out_dir / f"{rel_path}{ext}"
            if p.exists():
                found_any = True
                total_bytes += p.stat().st_size
                files_to_remove.append(p)
        if found_any:
            ecgs_found += 1

    if dry_run or not files_to_remove:
        return ecgs_found, len(files_to_remove), total_bytes

    stop_root = out_dir / "files"
    dirs_removed = 0
    for p in tqdm(files_to_remove, desc="Pruning leftover files", unit="file", dynamic_ncols=True):
        parent = p.parent
        try:
            p.unlink()
        except FileNotFoundError:
            pass
        dirs_removed += _prune_empty_parents(parent, stop_root)

    print(f"  Removed {len(files_to_remove):,} files and {dirs_removed:,} empty directories.")
    return ecgs_found, len(files_to_remove), total_bytes


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Remove leftover non-LVEF MIMIC-IV-ECG files and download missing "
            "ECGs for all numeric LVEF subjects (primary + biplane/3D/rest)."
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
        "--skip-prune",
        action="store_true",
        help="Skip removing leftover non-LVEF ECG files.",
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Skip downloading missing numeric-LVEF ECG files.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be pruned and downloaded without modifying disk.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    print(f"Querying {args.db_path} for numeric LVEF measurements: {', '.join(NUMERIC_LVEF_MEASUREMENTS)} ...")
    keep_paths, n_keep_subjs, prune_paths, n_prune_subjs = query_keep_and_prune_paths(args.db_path)

    # --- Step 1: Prune leftover non-LVEF ECGs ---
    if not args.skip_prune:
        print("\n[Step 1/2] Checking leftover non-LVEF ECGs on disk ...")
        n_ecgs_prune, n_files_prune, bytes_prune = prune_leftover_ecgs(
            prune_paths=prune_paths,
            out_dir=args.out_dir,
            dry_run=args.dry_run,
        )
        action_word = "Would remove" if args.dry_run else "Removed"
        print(
            f"  Non-LVEF cohort in DB : {len(prune_paths):,} ECGs ({n_prune_subjs:,} subjects)\n"
            f"  {action_word:21s} : {n_ecgs_prune:,} ECGs ({n_files_prune:,} files, "
            f"{bytes_prune / (1024 ** 3):.2f} GB)"
        )

    # --- Step 2: Download missing numeric-LVEF ECGs ---
    if not args.skip_download:
        print("\n[Step 2/2] Checking missing numeric-LVEF ECGs (primary + biplane/3D/rest) ...")
        missing_files: list[str] = []
        already_complete = 0
        for rel_path in keep_paths:
            hea_rel = f"{rel_path}.hea"
            dat_rel = f"{rel_path}.dat"
            hea_ok = (args.out_dir / hea_rel).exists() and (args.out_dir / hea_rel).stat().st_size > 0
            dat_ok = (args.out_dir / dat_rel).exists() and (args.out_dir / dat_rel).stat().st_size > 0
            if hea_ok and dat_ok:
                already_complete += 1
            else:
                if not hea_ok:
                    missing_files.append(hea_rel)
                if not dat_ok:
                    missing_files.append(dat_rel)

        remaining_ecgs = len(keep_paths) - already_complete
        est_gb = (remaining_ecgs * AVG_BYTES_PER_ECG) / (1024 ** 3)
        args.out_dir.mkdir(parents=True, exist_ok=True)
        free_gb = shutil.disk_usage(args.out_dir).free / (1024 ** 3)

        print(f"  Target numeric-LVEF ECGs : {len(keep_paths):,} ({n_keep_subjs:,} unique subjects)")
        print(f"  Already on disk          : {already_complete:,} ECGs")
        print(f"  Remaining to download    : {remaining_ecgs:,} ECGs ({len(missing_files):,} files)")
        print(f"  Estimated download       : ~{est_gb:.2f} GB  |  Disk free: {free_gb:.1f} GB")

        fail_log = args.out_dir.parent / "failed_downloads.txt"

        if args.dry_run:
            return

        if not missing_files:
            print("All numeric-LVEF ECG files are already present on disk.")
            if fail_log.exists():
                fail_log.unlink()
                print(f"Removed stale failure log: {fail_log}")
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
            fail_log.write_text("\n".join(f"{rel}\t{err}" for rel, err in failed) + "\n")
            print(f"Failed file list written to: {fail_log}")
            print("Re-run the same command to retry only the failed/missing files.")
        elif fail_log.exists():
            fail_log.unlink()
            print(f"Removed stale failure log: {fail_log}")


if __name__ == "__main__":
    main()
