# 12-Lead ECG → LVEF Screening Pipeline

**End-to-end clinical ML, data engineering, and clinician-in-the-loop visualization system for detecting reduced Left Ventricular Ejection Fraction (`LVEF < 40%`) from standard 10-second 12-lead ECGs.**

> **Data Governance Notice:** This repository contains **code, schemas, architecture, and synthetic demos only**. Zero patient records, waveforms, or PhysioNet clinical datasets are stored in this repository or its Git history.

![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![DuckDB](https://img.shields.io/badge/DuckDB-Zero--Unzip_SQL-FFF000?logo=duckdb&logoColor=black)
![FastAPI](https://img.shields.io/badge/FastAPI-Clinician_Portal-009688?logo=fastapi&logoColor=white)
![Test AUROC](https://img.shields.io/badge/EchoNext_Test_AUROC-0.8943-2563EB)
![Params](https://img.shields.io/badge/Baseline_Size-170K_params_(666_KB)-10B981)
![License: MIT](https://img.shields.io/badge/License-MIT-slate)

- **Interactive Showcase (GitHub Pages):** [`docs/index.html`](docs/index.html) *(includes a live HTML5 Canvas 12-lead ECG viewer running on 100% synthetic waveforms)*
- **Project Roadmap:** [`ROADMAP.md`](ROADMAP.md)

---

## Executive Summary

Echocardiography is the gold standard for diagnosing Heart Failure with Reduced Ejection Fraction (HFrEF, `LVEF < 40%`), but it is costly and capacity-constrained. Standard 12-lead ECGs are ubiquitous, inexpensive, and take 10 seconds.

This project builds a **reproducible, low-footprint ML engineering pipeline** across two major hospital cohorts—**EchoNext 1.1.1** (100,000 ECGs, Columbia/Allen) and **MIMIC-IV v3.1 + MIMIC-Echo + MIMIC-IV-ECG** (576,287 numeric-LVEF-patient ECGs, BIDMC)—engineered to run on a single consumer workstation (**NVIDIA RTX 4060 8 GB VRAM, 15 GiB RAM, 219 GB SSD**):

| Engineering Pillar | Concrete Implementation | Impact |
| :--- | :--- | :--- |
| **Analytical Storage** | Zero-unzip DuckDB SQL views over 10 GB MIMIC `.csv.gz` + materialized cohort indexes & 0-based `.npy` row pointers ([`src/db/build_db.py`](src/db/build_db.py)) | **191 MB** unified DB; avoids ~50+ GB uncompressed CSV bloat |
| **Resumable Selective ETL** | Multithreaded PhysioNet WFDB downloader with keep-alive, `429/5xx` exponential backoff, atomic `.part` writes, and cohort pruning ([`src/etl/`](src/etl/)) | Synced **576,287** numeric-LVEF ECGs; pruned 42,230 non-LVEF ECGs (**~4.74 GB** reclaimed) |
| **Domain-Shift & Data Quality** | Detected cross-hospital **`aVL ↔ aVF` lead-order swap** (500/500 MIMIC spot-check), `500 → 250 Hz` mismatch, `~1.4%` WFDB `NaN` dropouts, and SQL hardware sentinel cleaning | Prevents silent accuracy collapse during cross-hospital external validation |
| **Memory-Mapped Training** | Lazy `np.load(..., mmap_mode="r")` batch generator streaming `~7.7 MB/batch` from a 17.4 GB training tensor ([`notebooks/echonext_lvef40_tf.ipynb`](notebooks/echonext_lvef40_tf.ipynb)) | Eliminates OOM & swap thrashing on 15 GiB RAM |
| **Frugal Deep Learning** | 4-block 1D-CNN (**170,625 params / 666.5 KB**) with patient-grouped splits & inverse-frequency class weighting | **0.8943 Test AUROC / 0.6560 AUPRC** (4.4× random baseline) in **~16 min** on RTX 4060 |
| **Clinician-in-the-Loop UI** | FastAPI + zero-dependency HTML5 Canvas 3×4 + rhythm strip ECG viewer (`25 mm/s` grid, calipers, live DuckDB EDA, persistent `md_reviews` & model registry) ([`src/viz/web/`](src/viz/web/)) | Bridges ML engineers and MD collaborators for error & signal-quality review |

---

## System Architecture

```mermaid
flowchart LR
    A["PhysioNet Sources<br/>EchoNext 1.1.1 (100k)<br/>MIMIC-IV 3.1 + Echo + ECG"] --> B["Selective ETL (src/etl/)<br/>Resumable WFDB Downloader<br/>& Numeric-LVEF Pruning"]
    B --> C["Analytical DB (DuckDB)<br/>thesis.duckdb (191 MB)<br/>Zero-Unzip Views + Cohort Tables"]
    C --> D["Clinician Web App (src/viz/web/)<br/>FastAPI + HTML5 Canvas 3x4 ECG<br/>EDA, MD Reviews & Model Registry"]
    C --> E["Unified Tensor Pipeline<br/>250 Hz, Lead Reorder (aVL/aVF)<br/>NaN Handling, mmap .npy"]
    E --> F["Deep Learning Models<br/>170K 1D-CNN Baseline<br/>-> 1D-ResNet / Multimodal"]
    F --> G["Internal & External Eval<br/>EchoNext Test + MIMIC-IV<br/>AUROC, AUPRC, Calibration, Subgroups"]
```

---

## Verified Baseline Results (`LVEF < 40%` on EchoNext)

Evaluated on official **patient-grouped splits** (validation and test contain strictly 1 latest ECG per unique patient to prevent patient-level data leakage).

### Dataset Splits (Numeric LVEF Subset)

| Split | ECG Count | Positive (`LVEF < 40%`) | Prevalence |
| :--- | ---: | ---: | ---: |
| **Train** | 66,018 | 13,599 | 20.6% |
| **Validation** | 4,112 | 654 | 15.9% |
| **Held-out Test** | 4,827 | 719 | 14.9% |

### Lightweight 1D-CNN Baseline Architecture & Metrics

- **Input**: `(2500, 12)` `float32` (10 s @ 250 Hz, 12 leads, streamed via `mmap_mode="r"`, `batch_size=64`)
- **Backbone**: `Conv1D(32, k=7) → Conv1D(64, k=5) → Conv1D(128, k=5) → Conv1D(256, k=3)` with `BatchNorm → ReLU → MaxPool1D(2)` and `GlobalAveragePooling1D`
- **Head**: `Dropout(0.3) → Dense(64, ReLU) → Dense(1, sigmoid)`
- **Model Size**: **170,625 total parameters** (`169,665` trainable — **666.5 KB**)
- **Optimization**: `Adam(1e-3)`, `binary_crossentropy`, `class_weight = {0: 1.0, 1: 3.85}`, `ReduceLROnPlateau(patience=2)`, `EarlyStopping(patience=4, monitor="val_auroc")`
- **Training Time**: ~16 minutes (best checkpoint at Epoch 6 on a single RTX 4060 8 GB)

| Split | AUROC | AUPRC | Random AUPRC Baseline | Lift over Random |
| :--- | :---: | :---: | :---: | :---: |
| **Validation (`n = 4,112`)** | **0.9068** | **0.7019** | 0.159 | **4.41×** |
| **Held-out Test (`n = 4,827`)** | **0.8943** | **0.6560** | 0.149 | **4.40×** |

---

## Project Milestones & Engineering Roadmap

| Phase | Scope & Key Deliverables | Status |
| :--- | :--- | :--- |
| **Phase 0 — Environment & Data Acquisition** | Reproducible Conda environment ([`environment.yml`](environment.yml)); PhysioNet acquisition of EchoNext 1.1.1 (~23 GB), MIMIC-IV v3.1 (~10 GB compressed), MIMIC-Echo (181 MB), and selective numeric-LVEF sync of MIMIC-IV-ECG (~67 GB vs. ~97 GB full). | **Completed** |
| **Phase 1 — Analytical DB & Clinician Visualization** | Zero-unzip DuckDB warehouse (`thesis.duckdb`, 191 MB), sentinel cleaning, unified cohort views, 3×4 hospital-style plotter ([`src/viz/ecg_plot.py`](src/viz/ecg_plot.py)), EDA notebook, and FastAPI + HTML5 Canvas clinician review & experiment registry platform ([`src/viz/web/`](src/viz/web/)). | **Completed** *(minor extensions: MIMIC QTc, `subject_id` splits)* |
| **Phase 2 — MIMIC Waveform ETL & Harmonization** | `load_mimic_waveform()` with `aVF ↔ aVL` lead reordering, `500 Hz → 250 Hz` resampling, `~1.4%` NaN/flatline flagging, matched normalization to `(N, 1, 2500, 12)` `mmap` `.npy`, and cross-hospital distribution checks. | **In Progress** *(selective sync & 500-record spot-check done; tensor ETL next)* |
| **Phase 3 — Modeling & External Validation** | Baseline 1D-CNN on EchoNext (**0.8943 Test AUROC**); next: 1D-ResNet with ECG augmentations, multimodal waveform + 7-feature tabular fusion, multi-task LVEF + 12 SHD heads, and **zero-shot + fine-tuned external validation on MIMIC-IV** (`±24h`, `±7d`, `±30d` windows). | **In Progress** *(EchoNext baseline verified; ResNet & MIMIC validation next)* |
| **Phase 4 — Reporting & Reproducibility** | CONSORT cohort flowcharts, Table 1 demographics, ROC/PR/calibration curves, subgroup fairness audits (age, sex, clinical setting, arrhythmia/pacing), MD clinical error review, and model cards. | **Planned** |

---

## Repository Structure

```text
.
├── docs/                           # GitHub Pages showcase + interactive synthetic 12-lead ECG demo
│   ├── index.html                  # Portfolio landing page (ML Engineer showcase)
│   ├── ecg_canvas.js               # Zero-dependency high-DPI HTML5 Canvas ECG engine
│   ├── synthetic_ecg.js            # Mathematical 12-lead ECG generator (zero patient data)
│   ├── app.js                      # Interactive demo controls & milestone UI
│   └── styles.css                  # Responsive UI styling
├── src/
│   ├── db/
│   │   ├── __init__.py             # DuckDB connection helpers & O(1) mmap waveform loader
│   │   └── build_db.py             # Zero-unzip DuckDB warehouse builder (EchoNext + MIMIC-IV)
│   ├── etl/
│   │   ├── download_mimic_ecgs.py  # Resumable multithreaded PhysioNet WFDB downloader
│   │   └── sync_mimic_lvef_ecgs.py # Numeric-LVEF cohort sync & non-LVEF disk pruning
│   └── viz/
│       ├── ecg_plot.py             # Matplotlib 3x4 + rhythm strip clinical ECG renderer
│       └── web/                    # FastAPI + HTML5 Canvas clinician portal & experiment tracker
├── notebooks/
│   ├── echonext_eda.ipynb          # EchoNext 100k cohort analysis & quality checks
│   └── echonext_lvef40_tf.ipynb    # Memory-mapped 170K-param 1D-CNN baseline (0.8943 AUROC)
├── environment.yml                 # Reproducible Conda + CUDA 12.4 environment
├── ROADMAP.md                      # Living engineering checklist & progress log
└── LICENSE                         # MIT License
```

---

## Local Setup & Usage

### 1. Preview the Interactive Showcase (Zero Data Required)
```bash
python3 -m http.server 8080 --directory docs
# Open http://localhost:8080 in your browser
```

### 2. Reproducible Python Environment (for Credentialed PhysioNet Users)
Both EchoNext and MIMIC-IV require [PhysioNet Credentialed Access](https://physionet.org/) and adherence to the PhysioNet Data Use Agreement (DUA). Place downloaded datasets under `data/` (excluded via `.gitignore`).

```bash
conda env create -f environment.yml
conda activate thesis

# 1. Build zero-unzip analytical database (data/sql_db/thesis.duckdb)
python -m src.db.build_db --pair-window-days 30

# 2. Dry-run & execute selective MIMIC-IV-ECG sync for numeric-LVEF subjects
python -m src.etl.sync_mimic_lvef_ecgs --dry-run
python -m src.etl.sync_mimic_lvef_ecgs --workers 6

# 3. Launch the local FastAPI + HTML5 Canvas clinician review portal
python -m src.viz.web
```

---

## Clinical & Ethical Disclaimer

- **Non-diagnostic screening research**: This software is for research and clinical decision-support prototyping only; it is **not** a certified medical device or a replacement for echocardiography.
- **Data Privacy**: All datasets used during local development are HIPAA Safe Harbor de-identified under PhysioNet Credentialed DUAs. Strict `.gitignore` rules and pre-release audits ensure zero patient records, identifiers, or clinical waveforms are ever committed to version control.
