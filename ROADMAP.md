# Thesis Roadmap — 12-Lead ECG to LVEF Prediction

This file is tracked in Git alongside the codebase so `ROADMAP.md` + `git log` serve as a living research journal of **what we built**, **what is in progress**, and **what comes next**.

---

## Git Workflow Convention
- **Commit prefixes**: `feat(db):`, `feat(etl):`, `feat(viz):`, `feat(model):`, `exp:`, `fix:`, `docs:`, `chore:`
- **Milestone tags**: Tag major thesis checkpoints (e.g. `v0.1-db-foundation`, `v0.2-mimic-waveforms`, `v0.3-baseline-model`).
- **Rule**: Never commit raw/processed clinical data (`data/`), DuckDB files, or model checkpoints—only reproducible code, SQL schemas, configs, and roadmap updates.

---

## Phase 0 — Environment & Data Acquisition
- [x] Create Conda environment (`environment.yml`: PyTorch + CUDA 12.4, DuckDB, WFDB, PyDICOM, SciPy, scikit-learn)
- [x] Download **EchoNext 1.1.1** (100k ECGs, metadata CSV, split `.npy` waveforms & tabular features — ~23 GB)
- [x] Download **MIMIC-IV v3.1** `hosp/` & `icu/` compressed `.csv.gz` tables (~10 GB)
- [x] Download **MIMIC-Echo** `structured-measurement.csv.gz` (~181 MB)
- [x] Download **MIMIC-IV-ECG** metadata (`record_list.csv`, `machine_measurements.csv`, `waveform_note_links.csv`)
- [ ] Clean up duplicate CSVs and incomplete `index.html` stubs in `data/mimic_ecg/`
- [x] Selectively download & sync **MIMIC-IV-ECG** `.hea`/`.dat` waveforms for the full numeric-LVEF cohort (`576,287` ECGs across `66,613` subjects; pruned `42,230` non-LVEF ECGs saving ~4.74 GB)

## Phase 1 — Analytical Database & Visualization (`thesis.duckdb`)
- [x] Build DuckDB database (`src/db/build_db.py`) with zero-unzip views over MIMIC-IV `.csv.gz` (`v_mimic_*`)
- [x] Materialize `echonext_ecgs` with exact 0-based `split_row_idx` pointers into `.npy` splits and LVEF flags (`<=35`, `<=40`, `<=45`, `<50`)
- [x] Pivot `mimic_echo_studies` (1 row per echo study) and build `mimic_ecgs` (sentinel cleaning + report concatenation)
- [x] Build `mimic_ecg_echo_pairs` (`±30d` window, time deltas, closest-pair rankings, demographics) and `v_unified_lvef_cohort`
- [x] Add persistent clinician review table (`md_reviews`)
- [x] Add memory-mapped EchoNext waveform loader (`src/db/__init__.py`) and hospital-style 3x4 + rhythm strip ECG plotter (`src/viz/ecg_plot.py`)
- [x] Create EchoNext cohort EDA & 12-lead ECG viewer notebook (`notebooks/echonext_eda.ipynb`)
- [x] Build locally hosted EchoNext web visualizer (`src/viz/web/`: FastAPI + interactive HTML5 Canvas 12-lead ECG viewer, cohort filters, live EDA dashboard, and `md_reviews` clinician annotation panel)
- [ ] Add `qt_corrected` (QTc) to `mimic_ecgs` and `v_unified_lvef_cohort`
- [ ] Create deterministic patient-grouped (`subject_id`) train/val/test split for MIMIC paired cohort
- [ ] Run `--extract-cardiac-labs` (NT-proBNP, Troponin, Creatinine, K+) if needed for clinical analysis / multimodal features

## Phase 2 — MIMIC Waveform Ingestion & Unified Tensor Pipeline (`src/etl/`)
- [x] Write selective download & pruning ETL scripts (`src/etl/download_mimic_ecgs.py`, `src/etl/sync_mimic_lvef_ecgs.py`) with keep-alive, `429/5xx` backoff, and atomic `.part` writes
- [x] Run 500-record MIMIC WFDB spot-check (detected `aVF ↔ aVL` lead-order swap vs. EchoNext and `~1.4%` NaN dropout rate)
- [ ] Add `load_mimic_waveform(wfdb_path)` in `src/db/__init__.py` (WFDB reader + lead-order check) and MIMIC plotting helper in `src/viz/ecg_plot.py`
- [ ] Build ETL pipeline (`src/etl/`) to convert paired MIMIC WFDB (500 Hz, raw mV) → memory-mappable `.npy` (`(N, 1, 2500, 12)`, 250 Hz, filtered & normalized) in `data/processed_tensors/`
- [ ] Store `tensor_row_idx` mapping in `thesis.duckdb` so EchoNext and MIMIC share one unified `mmap_mode="r"` PyTorch `Dataset`
- [ ] Run signal quality & domain-shift sanity checks (lead order, NaNs/flatlines, amplitude distribution EchoNext vs. MIMIC)

## Phase 3 — Modeling & Evaluation (`src/models/`)
- [ ] Implement unified PyTorch `Dataset` / `DataLoader` (EchoNext + MIMIC, waveform + optional tabular)
- [x] Train baseline 12-lead ECG → LVEF `< 40%` 1D-CNN on EchoNext (`170K` params, `mmap_mode="r"`, **Test AUROC = `0.8943`**, **AUPRC = `0.6560`** in ~16 min on RTX 4060)
- [ ] Scale to stronger backbones (1D-ResNet + ECG augmentations, multimodal 7-feature tabular fusion, multi-task LVEF + 12 SHD heads)
- [ ] External validation on MIMIC-IV paired ECG–Echo cohort (zero-shot transfer + fine-tuning)
- [ ] Subgroup & error analysis (clinical setting, age/sex, arrhythmias/pacing, time gap `abs_hours_diff`, MD review cases)

## Phase 4 — Thesis Writing & Reproducibility
- [ ] Export cohort flowcharts, Table 1 demographics, ROC/PR/calibration curves, and representative ECG figures
- [ ] Finalize reproducible scripts, model cards, and thesis chapters

---

## Progress Log
- **2026-12-04**: Initialized Git repository with strict `.gitignore` (protecting clinical data) and created `ROADMAP.md` capturing Phase 0–1 foundation.
- **2026-12-04**: Added EchoNext 100k cohort EDA & 12-lead ECG viewer notebook (`notebooks/echonext_eda.ipynb`).
