# Ejection Fraction Estimation from ECG Signals Using Machine Learning Methods for the Early Diagnosis of Heart Failure

**End-to-end multi-hospital clinical ML, data engineering, and clinician-in-the-loop visualization pipeline for screening reduced Left Ventricular Ejection Fraction (`LVEF ≤ 40%`) from standard 10-second 12-lead ECGs.**

> **Academic Context:** BIM437 Computer Engineering Design — Senior Design Project, Department of Computer Engineering, **Eskişehir Technical University**

> **Data Governance Notice:** This repository contains **code, schemas, and architecture documentation only**. Zero patient records, waveforms, or PhysioNet clinical datasets are stored in this repository or its Git history.

![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![PyTorch](https://img.shields.io/badge/PyTorch-Deep_Learning-EE4C2C?logo=pytorch&logoColor=white)
![DuckDB](https://img.shields.io/badge/DuckDB-Analytical_SQL-FFF000?logo=duckdb&logoColor=black)
![FastAPI](https://img.shields.io/badge/FastAPI-Clinician_Portal-009688?logo=fastapi&logoColor=white)
![Test AUROC](https://img.shields.io/badge/EchoNext_Test_AUROC-0.8943-2563EB)
![Params](https://img.shields.io/badge/Baseline_Size-170K_params_(666_KB)-10B981)
![License: MIT](https://img.shields.io/badge/License-MIT-slate)

---

## Clinical Background & Objectives

Heart Failure with Reduced Ejection Fraction (HFrEF, **`LVEF ≤ 40%`**) frequently progresses silently until acute hospitalization. Left Ventricular Ejection Fraction measures the percentage of blood pumped out of the left ventricle per contraction (`≤ 40%` Reduced · `41–49%` Mildly Reduced · `≥ 50%` Preserved).

| Modality | Typical Clinical Workflow | Availability & Cost | Role in This Project |
| :--- | :--- | :--- | :--- |
| **Echocardiogram (Ultrasound)** | 30–45 min, requires specialist | High cost, capacity-constrained | Gold-standard ground-truth LVEF labels for training & validation |
| **12-Lead ECG + AI Screening** | 5–10 min clinical workflow (10 s capture) | Ubiquitous, low-cost, primary-care ready | Non-invasive pre-screening input to flag high-risk `LVEF ≤ 40%` cases early |

### Primary Goals & Original Value
1. **Early Non-Invasive Screening (`LVEF ≤ 40%`)**: Train deep learning models on paired ECG–Echo records so a routine 12-lead ECG alone can flag patients needing confirmatory echocardiography.
2. **Multi-Hospital Cohort Unification (`~676,000` ECGs)**: Harmonize **EchoNext 1.1.1** (`100,000` ECGs) and **MIMIC-IV + Echo/ECG** (`576,287` ECGs) across two distinct hospital systems into one reproducible pipeline for real-world generalization.
3. **Consumer-Hardware Reproducibility**: Engineer DuckDB SQL analytics and memory-mapped tensor streaming so >100 GB clinical cohorts run cleanly on a single student workstation (`RTX 4060 8 GB`, `15 GB RAM`).

---

## Engineering Pillars

| Engineering Pillar | Concrete Implementation | Impact |
| :--- | :--- | :--- |
| **Analytical Metadata DB** | DuckDB SQL views directly over compressed MIMIC `.csv.gz` files + materialized cohort indexes & 0-based `.npy` row pointers ([`src/db/build_db.py`](src/db/build_db.py)) | Queries clinical tables directly without decompressing ~50+ GB of raw CSVs |
| **Resumable Selective ETL** | Multithreaded PhysioNet WFDB downloader with keep-alive, `429/5xx` exponential backoff, atomic `.part` writes, and cohort pruning ([`src/etl/`](src/etl/)) | Synced **576,287** numeric-LVEF ECGs; pruned 42,230 non-LVEF ECGs (**~4.74 GB** reclaimed) |
| **Cross-Hospital Harmonization** | Detected **`aVL ↔ aVF` lead-order swap** (500/500 MIMIC spot-check), `500 → 250 Hz` sampling mismatch, `~1.4%` WFDB `NaN` dropouts, and SQL sentinel cleaning | Prevents silent accuracy collapse during cross-hospital training & validation |
| **Unified Memory-Mapped Store** | Lazy `np.load(..., mmap_mode="r")` batch streaming (`~7.7 MB/batch`) from standardized 12-lead 250 Hz `.npy` tensors ([`notebooks/echonext_lvef40_tf.ipynb`](notebooks/echonext_lvef40_tf.ipynb)) | Eliminates OOM & swap thrashing on 15 GB RAM |
| **Frugal Deep Learning** | 4-block 1D-CNN baseline (**170,625 params / 666.5 KB**) with patient-grouped splits & inverse-frequency class weighting | **0.8943 Test AUROC / 0.6560 AUPRC** (4.4× random baseline) in **~16 min** on RTX 4060 |
| **Clinician-in-the-Loop UI** | FastAPI + zero-dependency HTML5 Canvas 3×4 + rhythm strip ECG viewer (`25 mm/s` grid, calipers, live DuckDB EDA, persistent `md_reviews`) ([`src/viz/web/`](src/viz/web/)) | Enables clinical error review and signal-quality auditing alongside ML experiments |

---

## System Architecture

Structured around a four-container software system boundary (C4 Container view) with an accompanying clinician review portal:

```mermaid
flowchart LR
    EXT["PhysioNet Repositories<br/>(HIPAA De-identified / DUA)<br/>EchoNext 1.1.1 (.npy)<br/>MIMIC-IV (.csv.gz, WFDB)"]

    subgraph SYS["ECG-to-LVEF Screening System"]
        ETL["ETL & Signal Harmonization<br/>(Python / WFDB / SciPy)<br/>Selective sync, aVL/aVF reorder,<br/>500→250 Hz, NaN & sentinel cleaning"]
        DB[("Analytical Metadata DB<br/>(DuckDB — thesis.duckdb)<br/>SQL views, cohort labels,<br/>EDA & patient-grouped splits")]
        STORE[("Unified Waveform Store<br/>(Memory-Mapped .npy)<br/>Standardized 12-lead 250 Hz<br/>low-RAM lazy streaming")]
        ML["ML Training & Eval Engine<br/>(PyTorch / GPU)<br/>1D-CNN, 1D-ResNet, Multimodal<br/>AUROC, AUPRC & Calibration"]
        UI["Clinician Review Portal<br/>(FastAPI + HTML5 Canvas)<br/>3x4 ECG Viewer, EDA & md_reviews"]
    end

    EXT -->|"Clinical files (DUA)"| ETL
    ETL -->|"Cleaned tables & splits"| DB
    ETL -->|"Harmonized 250 Hz .npy"| STORE
    DB <-->|"Labels, splits & metrics"| ML
    STORE -->|"Lazy batch streaming"| ML
    DB <--> UI
    STORE --> UI
```

---

## Multi-Hospital Datasets & Modeling Plan

### 1. Multi-Hospital Datasets (`~676,287` Total ECGs)

| Cohort | ECG Count | Unique Patients | Status | Role |
| :--- | ---: | ---: | :--- | :--- |
| **EchoNext 1.1.1** *(Columbia/Allen)* | 100,000 | 36,286 | **Ready** | Preprocessed 250 Hz cohort; used for Stage 1 baseline & unified training |
| **MIMIC-IV + Echo/ECG** *(BIDMC)* | 576,287 | 66,613 | **Processing** | Selective sync done; signal harmonization (`500→250 Hz`, `aVL/aVF`, NaNs) underway |

### 2. Two-Stage Deep Learning Strategy
- **Stage 1 — Baseline (Completed on EchoNext):** Lightweight **1D-CNN** serving as an end-to-end reference point.
- **Stage 2 — Combined Multi-Hospital Models (Planned):**
  - **1D-ResNet** for deeper multi-scale waveform representations.
  - **Multimodal Fusion** combining 12-lead ECG waveforms with clinical tabular features (`Age`, `Sex`, `PR`, `QRS`, `QTc`).
- **Success Target & Metrics:** Achieve **Test AUROC ≥ 0.80** across unified 2-hospital evaluation. Because reduced LVEF is imbalanced (~15% prevalence in test, where an all-negative classifier gets ~85% accuracy while missing every patient), primary metrics are **AUROC** and **AUPRC**, paired with calibration and sensitivity-prioritized operating thresholds.

---

## Verified Baseline Results (`LVEF ≤ 40%` on EchoNext)

Evaluated on official **patient-grouped splits** (validation and test contain strictly 1 latest ECG per unique patient to prevent patient-level data leakage).

### EchoNext Numeric-LVEF Splits

| Split | ECG Count | Positive (`LVEF ≤ 40%`) | Prevalence |
| :--- | ---: | ---: | ---: |
| **Train** | 66,018 | 13,599 | 20.6% |
| **Validation** | 4,112 | 654 | 15.9% |
| **Held-out Test** | 4,827 | 719 | 14.9% |

### Lightweight 1D-CNN Baseline Architecture & Performance

- **Input:** `(2500, 12)` `float32` (10 s @ 250 Hz, 12 leads, streamed via `mmap_mode="r"`, `batch_size=64`)
- **Backbone:** `Conv1D(32, k=7) → Conv1D(64, k=5) → Conv1D(128, k=5) → Conv1D(256, k=3)` with `BatchNorm → ReLU → MaxPool1D(2)` and `GlobalAveragePooling1D`
- **Head:** `Dropout(0.3) → Dense(64, ReLU) → Dense(1, sigmoid)`
- **Model Size:** **170,625 total parameters** (`169,665` trainable — **666.5 KB**)
- **Optimization:** `Adam(1e-3)`, `binary_crossentropy`, `class_weight = {0: 1.0, 1: 3.85}`, `ReduceLROnPlateau(patience=2)`, `EarlyStopping(patience=4, monitor="val_auroc")`
- **Training Time:** ~16 minutes (best checkpoint at Epoch 6 on a single RTX 4060 8 GB)

| Split | AUROC | AUPRC | Random AUPRC Baseline | Lift over Random |
| :--- | :---: | :---: | :---: | :---: |
| **Validation (`n = 4,112`)** | **0.9068** | **0.7019** | 0.159 | **4.41×** |
| **Held-out Test (`n = 4,827`)** | **0.8943** | **0.6560** | 0.149 | **4.40×** |

---

## Project Plan (7-Month Schedule: November – May)

| Work Package | Timeline | Scope & Key Deliverables | Status |
| :--- | :--- | :--- | :--- |
| **WP1 — Data Preparation** | Nov – Jan *(3 mos)* | EchoNext & MIMIC-IV acquisition, DuckDB analytical warehouse, ECG–echo pairing, signal cleaning/harmonization (`aVL/aVF`, `250 Hz`, NaNs), and patient-level splits. | **In Progress** *(DuckDB & EchoNext EDA complete; MIMIC cleaning underway; EchoNext baseline trained ahead of WP2)* |
| **WP2 — Model Development** | Feb – Apr *(3 mos)* | Unified PyTorch `Dataset`/`DataLoader`, 1D-ResNet & multimodal fusion (`ECG + Age/Sex/PR/QRS/QTc`), class weighting, hyperparameter tuning & model selection. | **Planned** |
| **WP3 — Evaluation & Reporting** | May *(1 mo)* | Internal & cross-hospital test metrics, calibration, subgroup & error analysis, clinical review, final thesis report & reproducible artifacts. | **Planned** |

---

## Constraints & Risk Management

### Realistic Engineering, Clinical & Legal Constraints
- **Hardware & Budget:** Local student workstation (`RTX 4060 8 GB VRAM`, `15 GB RAM`, limited SSD vs. >100 GB clinical data), with University ML & CV Lab available for final heavy runs.
- **Data & Signal Heterogeneity:** Cross-hospital format shift (`250 Hz` EchoNext vs. `500 Hz` raw mV MIMIC-IV, swapped `aVL/aVF` leads, `~1.4%` NaNs) and `~5–7%` natural inter-observer variance in echocardiographic LVEF measurements.
- **Legal, Ethical & Privacy:** Both cohorts are HIPAA Safe Harbor de-identified under PhysioNet Credentialed DUAs; all clinical data remains strictly local with zero patient records in GitHub.
- **Clinical Scope & Safety:** Screening and triage decision-support only; operating points must prioritize clinical sensitivity to limit false negatives.

### Key Risks & Contingency Plans (Plan B)

| Risk | WP | Mitigation / Plan B |
| :--- | :---: | :--- |
| **Cross-Hospital Domain Shift** *(model overfits to one hospital's signals)* | WP1–WP2 | Balance batches across hospitals and evaluate each hospital independently to verify generalization. |
| **Noisy Labels & Missing Features** *(echo variance or incomplete tabular fields)* | WP1–WP2 | Restrict ECG–echo pairs to tight time windows, filter invalid sentinels, and fall back to ECG-only 1D-ResNet if tabular features are incomplete. |
| **Compute & Memory Bottlenecks** *(676k ECGs exceed laptop RAM/VRAM)* | WP1–WP2 | Tune hyperparameters on a smaller patient subset, train with smaller memory-mapped PyTorch batches, and move final heavy runs to the University ML & CV Lab. |
| **Class Imbalance & Missed Cases** *(false negatives carry clinical risk)* | WP2–WP3 | Apply class-weighted loss during training and tune the validation decision threshold downward to favor sensitivity. |

---

## Sustainability Alignment (UN SDGs) & Widespread Impact

### Alignment with UN Sustainable Development Goals
- **SDG 3 — Good Health & Well-Being** *(Primary Goal, Targets 3.4 & 3.8)*: Fast, low-cost early heart failure screening from routine ECGs to reduce non-communicable disease mortality.
- **SDG 9 — Industry, Innovation & Infrastructure** *(Target 9.5)*: Open, reproducible biomedical AI infrastructure and unified multi-hospital clinical data engineering.
- **SDG 10 — Reduced Inequalities** *(Target 10.2)*: Brings specialist-level cardiac screening support to rural, primary-care, and resource-limited clinics without echocardiography.
- **SDG 17 — Partnerships for the Goals** *(Target 17.6)*: Builds on open PhysioNet datasets and contributes a reproducible pipeline back to the research community.

### Widespread Impact
- **Clinical Impact:** Faster non-invasive low-LVEF triage in ERs, primary care, and rural hospitals to prioritize confirmatory echocardiography.
- **Economic Value:** Reduces unnecessary echo referrals so specialists and ultrasound equipment focus on highest-risk patients.
- **Engineering Value:** Reusable, low-footprint DuckDB schema and multi-hospital ECG ingestion pipeline adaptable to other cardiac AI tasks.
- **Academic Impact:** Reproducible two-hospital low-LVEF benchmark documented in the senior thesis, forming a potential foundation for future publication.

---

## Repository Structure

```text
.
├── src/
│   ├── db/
│   │   ├── __init__.py             # DuckDB connection helpers & O(1) mmap waveform loader
│   │   └── build_db.py             # DuckDB analytical warehouse builder (EchoNext + MIMIC-IV)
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
└── LICENSE                         # MIT License
```

---

## Clinical & Ethical Disclaimer

- **Research Use Only:** This software is designed strictly for research and clinical decision-support prototyping; it is **not** a certified medical device and **does not** replace echocardiography.
- **Data Privacy:** All datasets used during local development are HIPAA Safe Harbor de-identified under PhysioNet Credentialed DUAs. Strict `.gitignore` rules and pre-release audits ensure zero patient records, identifiers, or clinical waveforms are ever committed to version control.
