"""CLI entrypoint for launching the EchoNext 100k web visualizer.

Usage:
    conda activate thesis
    python -m src.viz.web
    python -m src.viz.web --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn

from src.db import DEFAULT_DATA_DIR, DEFAULT_DB_PATH
from src.viz.web.app import create_app


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Launch the EchoNext 100k 12-lead ECG web visualizer."
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind host (use 0.0.0.0 to expose on LAN; default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Bind port (default: 8000).",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_DB_PATH,
        help=f"Path to thesis.duckdb (default: {DEFAULT_DB_PATH}).",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help=f"Root data directory containing EchoNext .npy files (default: {DEFAULT_DATA_DIR}).",
    )
    parser.add_argument(
        "--read-only",
        action="store_true",
        help="Open DuckDB in read-only mode (disables MD review saving, allows concurrent read-only notebooks).",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    app = create_app(
        db_path=args.db_path,
        data_dir=args.data_dir,
        read_only=args.read_only,
    )
    print(f"EchoNext Visualizer running at http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
