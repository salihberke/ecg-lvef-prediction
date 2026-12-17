"""Hospital-style 12-lead ECG plotting (standard 3x4 + Lead II rhythm strip on ECG paper)."""

from __future__ import annotations

from pathlib import Path
from typing import Mapping, Sequence

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import MultipleLocator

from src.db import DEFAULT_DATA_DIR, ECHONEXT_LEADS, get_connection, load_echonext_waveform

# Standard clinical 3x4 layout: 4 columns of 2.5s each across 3 rows
STANDARD_3X4_LAYOUT: tuple[tuple[str, ...], ...] = (
    ("I", "aVR", "V1", "V4"),
    ("II", "aVL", "V2", "V5"),
    ("III", "aVF", "V3", "V6"),
)


def plot_12lead_ecg(
    ecg: np.ndarray,
    fs: float = 250.0,
    lead_names: Sequence[str] = ECHONEXT_LEADS,
    rhythm_lead: str = "II",
    title: str | None = None,
    subtitle: str | None = None,
    amplitude_note: str = "25 mm/s | 1 small box = 40 ms | EchoNext normalized amplitude",
    figsize: tuple[float, float] = (16.5, 8.8),
) -> tuple[plt.Figure, plt.Axes]:
    """Plot a (T, 12) ECG array in standard hospital 3x4 + rhythm strip format.

    Parameters
    ----------
    ecg:
        2D array of shape ``(num_samples, 12)`` (e.g., ``(2500, 12)`` for 10s @ 250 Hz).
    fs:
        Sampling frequency in Hz (250 Hz for EchoNext, 500 Hz for MIMIC-ECG).
    lead_names:
        Ordered names matching the 12 columns of ``ecg``.
    rhythm_lead:
        Lead shown across the full 10-second bottom rhythm strip (default ``'II'``).
    title:
        Primary header line (e.g., patient demographics & LVEF).
    subtitle:
        Secondary header line (e.g., HR, PR, QRS, QTc, SHD summary).
    amplitude_note:
        Footer note describing sweep speed and amplitude units.
    figsize:
        Matplotlib figure size in inches.
    """
    ecg = np.asarray(ecg, dtype=np.float64)
    if ecg.ndim != 2 or ecg.shape[1] != 12:
        raise ValueError(f"Expected ecg shape (T, 12), got {ecg.shape}")

    lead_to_col = {name: i for i, name in enumerate(lead_names)}
    n_samples = ecg.shape[0]
    duration_s = n_samples / float(fs)
    col_dur = duration_s / 4.0  # 2.5 s per column for a 10 s ECG
    t = np.arange(n_samples) / float(fs)

    # Robust global scale so QRS peaks fit comfortably in each row without clipping
    # while preserving relative amplitude differences across all 12 leads.
    peak_scale = float(np.nanpercentile(np.abs(ecg), 99.5))
    if not np.isfinite(peak_scale) or peak_scale < 1e-6:
        peak_scale = 1.0

    # Grid geometry in "big box" units vertically:
    # 50 big boxes horizontally (10s / 0.2s) x 24 big boxes vertically (6 big boxes per row)
    big_boxes_per_row = 6.0
    total_y_boxes = 4.0 * big_boxes_per_row  # 24 big boxes tall
    # Scale peak amplitude to ~2.1 big boxes so neighboring leads never overlap
    gain = 2.1 / peak_scale

    # Row baselines (top to bottom): rows 0, 1, 2 (3x4 leads) and row 3 (rhythm strip)
    baselines = [21.0, 15.0, 9.0, 3.0]

    fig, ax = plt.subplots(figsize=figsize, facecolor="white")
    ax.set_facecolor("#fff8f8")

    # Configure authentic ECG paper grid: 1 big box = 0.20s (x) x 1.0 unit (y)
    ax.set_xlim(0.0, duration_s)
    ax.set_ylim(0.0, total_y_boxes)

    ax.xaxis.set_major_locator(MultipleLocator(0.20))
    ax.xaxis.set_minor_locator(MultipleLocator(0.04))
    ax.yaxis.set_major_locator(MultipleLocator(1.0))
    ax.yaxis.set_minor_locator(MultipleLocator(0.2))

    ax.grid(which="major", color="#e06c6c", linewidth=0.85, alpha=0.75, zorder=0)
    ax.grid(which="minor", color="#f2b6b6", linewidth=0.40, alpha=0.65, zorder=0)

    # Hide numeric axis ticks (keep clean ECG paper border)
    ax.tick_params(which="both", bottom=False, left=False, labelbottom=False, labelleft=False)
    for spine in ax.spines.values():
        spine.set_color("#c95a5a")
        spine.set_linewidth(1.1)

    # Plot the 3x4 standard leads
    for row_idx, row_leads in enumerate(STANDARD_3X4_LAYOUT):
        y0 = baselines[row_idx]
        for col_idx, lead in enumerate(row_leads):
            t_start = col_idx * col_dur
            t_end = (col_idx + 1) * col_dur
            s0 = int(round(t_start * fs))
            s1 = min(n_samples, int(round(t_end * fs)))

            sig = ecg[s0:s1, lead_to_col[lead]] * gain + y0
            ax.plot(t[s0:s1], sig, color="#111111", linewidth=1.05, zorder=3)

            # Lead label at upper-left of each 2.5s segment
            ax.text(
                t_start + 0.08,
                y0 + 1.85,
                lead,
                fontsize=10.5,
                fontweight="bold",
                color="#111111",
                va="top",
                ha="left",
                zorder=4,
                bbox=dict(facecolor="#fff8f8", edgecolor="none", pad=1.2, alpha=0.85),
            )

            # Vertical column-switch marker between adjacent leads
            if col_idx > 0:
                ax.plot(
                    [t_start, t_start],
                    [y0 - 0.65, y0 + 0.65],
                    color="#111111",
                    linewidth=1.2,
                    zorder=4,
                )

    # Plot full 10-second bottom rhythm strip
    rhythm_y0 = baselines[3]
    rhythm_sig = ecg[:, lead_to_col[rhythm_lead]] * gain + rhythm_y0
    ax.plot(t, rhythm_sig, color="#111111", linewidth=1.05, zorder=3)
    ax.text(
        0.08,
        rhythm_y0 + 1.85,
        f"{rhythm_lead} (rhythm)",
        fontsize=10.5,
        fontweight="bold",
        color="#111111",
        va="top",
        ha="left",
        zorder=4,
        bbox=dict(facecolor="#fff8f8", edgecolor="none", pad=1.2, alpha=0.85),
    )

    # Clinical printout header & footer
    if title:
        fig.suptitle(title, fontsize=13, fontweight="bold", y=0.985, color="#111111")
    if subtitle:
        ax.set_title(subtitle, fontsize=10.5, pad=8, color="#222222", loc="left")
    if amplitude_note:
        ax.set_xlabel(amplitude_note, fontsize=9, color="#555555", labelpad=6)

    fig.tight_layout(rect=(0, 0, 1, 0.955 if title else 1.0))
    return fig, ax


def _fmt(val: object, suffix: str = "", decimals: int = 0) -> str:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return "N/A"
    if isinstance(val, (int, np.integer)):
        return f"{int(val)}{suffix}"
    if isinstance(val, (float, np.floating)):
        return f"{val:.{decimals}f}{suffix}"
    return f"{val}{suffix}"


def plot_echonext_case(
    ecg_key: int | None = None,
    split: str | None = None,
    split_row_idx: int | None = None,
    con=None,
    data_dir: Path | str = DEFAULT_DATA_DIR,
) -> tuple[plt.Figure, plt.Axes, Mapping[str, object]]:
    """Fetch an EchoNext case from thesis.duckdb and render its clinical 12-lead ECG.

    Specify either ``ecg_key`` OR ``(split, split_row_idx)``. If neither is given,
    plots the first available low-EF case (``lvef_lte_35_flag = 1``).
    """
    own_con = con is None
    if own_con:
        con = get_connection(read_only=True)

    try:
        if ecg_key is not None:
            df = con.execute(
                "SELECT * FROM echonext_ecgs WHERE ecg_key = ? LIMIT 1",
                [int(ecg_key)],
            ).df()
        elif split is not None and split_row_idx is not None:
            df = con.execute(
                "SELECT * FROM echonext_ecgs WHERE split = ? AND split_row_idx = ? LIMIT 1",
                [split, int(split_row_idx)],
            ).df()
        else:
            df = con.execute(
                "SELECT * FROM echonext_ecgs WHERE lvef_lte_35_flag = 1 LIMIT 1"
            ).df()
    finally:
        if own_con:
            con.close()

    if df.empty:
        raise ValueError("No matching EchoNext record found in `echonext_ecgs`.")

    row = df.iloc[0].to_dict()
    ecg = load_echonext_waveform(row["split"], int(row["split_row_idx"]), data_dir=data_dir)

    title = (
        f"EchoNext ECG #{row['ecg_key']}  |  Patient {row['patient_key']}  |  "
        f"{_fmt(row['age_at_ecg'], 'y')} {row['sex']} ({row['location_setting']})  |  "
        f"LVEF: {_fmt(row['lvef_value'], '%', decimals=1)}"
    )
    subtitle = (
        f"HR: {_fmt(row['ventricular_rate'], ' bpm')}   |   "
        f"PR: {_fmt(row['pr_interval'], ' ms')}   |   "
        f"QRS: {_fmt(row['qrs_duration'], ' ms')}   |   "
        f"QTc: {_fmt(row['qt_corrected'], ' ms')}   |   "
        f"SHD>=Mod: {_fmt(row['shd_moderate_or_greater_flag'])}   |   "
        f"Split: {row['split']}[{int(row['split_row_idx'])}]"
    )

    fig, ax = plot_12lead_ecg(ecg, fs=250.0, title=title, subtitle=subtitle)
    return fig, ax, row
