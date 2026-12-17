/**
 * EchoNext 100k Web Visualizer — Main Frontend Application
 */

const SHD_LABELS = {
  shd_moderate_or_greater_flag: "Any SHD (≥ Mod)",
  lvef_lte_45_flag: "LVEF ≤ 45%",
  lvef_lte_40_flag: "LVEF ≤ 40%",
  lvef_lte_35_flag: "LVEF ≤ 35%",
  lvwt_gte_13_flag: "LVWT ≥ 1.3 cm",
  aortic_stenosis_moderate_or_greater_flag: "AS ≥ Mod",
  aortic_regurgitation_moderate_or_greater_flag: "AR ≥ Mod",
  mitral_regurgitation_moderate_or_greater_flag: "MR ≥ Mod",
  tricuspid_regurgitation_moderate_or_greater_flag: "TR ≥ Mod",
  pulmonary_regurgitation_moderate_or_greater_flag: "PR ≥ Mod",
  rv_systolic_dysfunction_moderate_or_greater_flag: "RV Dysfxn ≥ Mod",
  pericardial_effusion_moderate_large_flag: "Pericardial Effusion",
  pasp_gte_45_flag: "PASP ≥ 45",
  tr_max_gte_32_flag: "TR Vmax ≥ 3.2",
};

const state = {
  activeTab: "viewer",
  edaScope: "filtered", // 'filtered' | 'all'
  filters: {
    q: "",
    split: "",
    sex: "",
    location_setting: "",
    review_status: "",
    lvef_band: "",
    lvef_min: "",
    lvef_max: "",
    age_min: "",
    age_max: "",
    shd_flags: "",
    lvef_only: false,
    sort_by: "csv_row_idx",
    sort_dir: "asc",
    random_seed: 42,
  },
  limit: 50,
  offset: 0,
  total: 0,
  items: [],
  selectedEcgKey: null,
  currentDetail: null,
  readOnly: false,
};

const $ = (id) => document.getElementById(id);

function showToast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.remove("show"), 2600);
}

function fmtNum(val, suffix = "", decimals = 0) {
  if (val === null || val === undefined || Number.isNaN(val)) return "N/A";
  const num = Number(val);
  return `${decimals > 0 ? num.toFixed(decimals) : Math.round(num)}${suffix}`;
}

function lvefClass(val) {
  if (val === null || val === undefined) return "lvef-na";
  if (val <= 35) return "lvef-severe";
  if (val <= 45) return "lvef-mod";
  return "lvef-normal";
}

function buildFilterParams(includePagination = true) {
  const p = new URLSearchParams();
  const f = state.filters;
  if (f.q) p.set("q", f.q);
  if (f.split) p.set("split", f.split);
  if (f.sex) p.set("sex", f.sex);
  if (f.location_setting) p.set("location_setting", f.location_setting);
  if (f.review_status) p.set("review_status", f.review_status);
  if (f.lvef_band) p.set("lvef_band", f.lvef_band);
  if (f.lvef_min !== "") p.set("lvef_min", f.lvef_min);
  if (f.lvef_max !== "") p.set("lvef_max", f.lvef_max);
  if (f.age_min !== "") p.set("age_min", f.age_min);
  if (f.age_max !== "") p.set("age_max", f.age_max);
  if (f.shd_flags) p.set("shd_flags", f.shd_flags);
  if (f.lvef_only) p.set("lvef_only", "true");

  if (includePagination) {
    p.set("sort_by", f.sort_by);
    p.set("sort_dir", f.sort_dir);
    if (f.sort_by === "random") p.set("random_seed", String(f.random_seed));
    p.set("limit", String(state.limit));
    p.set("offset", String(state.offset));
  }
  return p;
}

async function apiFetch(url, opts = {}) {
  const res = await fetch(url, opts);
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      if (err.detail) msg = err.detail;
    } catch {}
    throw new Error(msg);
  }
  return res.json();
}

// Initialize ECG Canvas Viewer
const ecgViewer = new ECGCanvasViewer($("ecgCanvas"), {
  onHover: (info) => {
    const hud = $("ecgHoverHud");
    if (!info) {
      hud.textContent = "";
      return;
    }
    hud.textContent = `${info.lead || "—"}  |  t = ${info.timeS.toFixed(3)} s`;
  },
  onCaliperChange: (c) => {
    const hud = $("ecgCaliperHud");
    const clearBtn = $("clearCaliperBtn");
    if (!c || c.dtMs < 1) {
      hud.style.display = "none";
      clearBtn.style.display = "none";
      return;
    }
    const bpmText = c.bpm ? ` (${Math.round(c.bpm)} bpm)` : "";
    hud.textContent = `Δt: ${Math.round(c.dtMs)} ms${bpmText}  |  Δy: ${c.dyBoxes.toFixed(2)} boxes`;
    hud.style.display = "block";
    clearBtn.style.display = "inline-flex";
  },
  onZoomChange: (z) => {
    $("zoomReadout").textContent = `${z.toFixed(1)}×`;
  },
});

/* ---------------- Cohort Loading & Rendering ---------------- */

async function loadHealth() {
  try {
    const h = await apiFetch("/api/health");
    state.readOnly = Boolean(h.read_only);
    $("healthSubtitle").textContent =
      `${h.total_ecgs.toLocaleString()} ECGs · DuckDB` + (state.readOnly ? " (read-only)" : "");
    $("reviewCountBadge").textContent = String(h.reviewed_ecgs);
    $("modelsCountBadge").textContent = String(h.models_count ?? 0);
    $("notesCountBadge").textContent = String(h.notes_count ?? 0);
    if (state.readOnly) {
      $("saveReviewBtn").disabled = true;
      $("saveReviewBtn").title = "Server started in read-only mode";
      $("saveModelBtn").disabled = true;
      $("saveNoteBtn").disabled = true;
    }
  } catch (e) {
    $("healthSubtitle").textContent = "Backend connection error";
  }
}

async function loadFilterOptions() {
  const opts = await apiFetch("/api/filters/options");
  const shdSel = $("shdFlagSelect");
  shdSel.innerHTML = '<option value="">Any / All</option>';
  opts.shd_flags.forEach((f) => {
    const o = document.createElement("option");
    o.value = f.key;
    o.textContent = f.label;
    shdSel.appendChild(o);
  });
}

async function loadCohort(autoSelectFirst = false) {
  const listEl = $("cohortList");
  listEl.innerHTML = '<div class="empty-state">Querying DuckDB…</div>';

  try {
    const params = buildFilterParams(true);
    const data = await apiFetch(`/api/ecgs?${params.toString()}`);
    state.total = data.total;
    state.items = data.items;

    renderCohortList();

    if (autoSelectFirst && state.items.length > 0) {
      selectEcg(state.items[0].ecg_key);
    }
    if (state.activeTab === "eda" && state.edaScope === "filtered") {
      loadEda();
    }
  } catch (e) {
    listEl.innerHTML = `<div class="empty-state">Error: ${e.message}</div>`;
  }
}

function renderCohortList() {
  const listEl = $("cohortList");
  const start = state.total === 0 ? 0 : state.offset + 1;
  const end = Math.min(state.total, state.offset + state.items.length);
  $("cohortCountLabel").textContent =
    state.total > 0
      ? `${start.toLocaleString()}–${end.toLocaleString()} of ${state.total.toLocaleString()}`
      : "0 matches";

  const curPage = Math.floor(state.offset / state.limit) + 1;
  const totalPages = Math.max(1, Math.ceil(state.total / state.limit));
  $("pageLabel").textContent = `${curPage}/${totalPages.toLocaleString()}`;
  $("prevPageBtn").disabled = state.offset <= 0;
  $("nextPageBtn").disabled = state.offset + state.limit >= state.total;

  if (state.items.length === 0) {
    listEl.innerHTML = '<div class="empty-state">No ECGs match the current filters.</div>';
    return;
  }

  listEl.innerHTML = "";
  state.items.forEach((item) => {
    const div = document.createElement("div");
    div.className = "cohort-item" + (item.ecg_key === state.selectedEcgKey ? " selected" : "");
    div.dataset.ecgKey = item.ecg_key;

    const efText = item.lvef_value !== null ? `EF ${item.lvef_value.toFixed(0)}%` : "EF N/A";
    const reviewedMark = item.review_updated_at ? '<span class="review-dot" title="MD Reviewed">✓</span>' : "";

    div.innerHTML = `
      <div class="cohort-item-top">
        <span class="cohort-ecg-key">#${item.ecg_key}${reviewedMark}</span>
        <span class="lvef-tag ${lvefClass(item.lvef_value)}">${efText}</span>
      </div>
      <div class="cohort-item-sub">
        <span>${fmtNum(item.age_at_ecg, "y")} ${item.sex || "?"} · ${item.location_setting || "?"}</span>
        <span>${item.split}</span>
      </div>
    `;
    div.addEventListener("click", () => selectEcg(item.ecg_key));
    listEl.appendChild(div);
  });
}

/* ---------------- ECG Detail & Waveform ---------------- */

async function selectEcg(ecgKey) {
  state.selectedEcgKey = Number(ecgKey);

  // Highlight in sidebar
  document.querySelectorAll(".cohort-item").forEach((el) => {
    el.classList.toggle("selected", Number(el.dataset.ecgKey) === state.selectedEcgKey);
  });

  $("ecgLoading").style.display = "flex";
  try {
    const [detail, waveform] = await Promise.all([
      apiFetch(`/api/ecgs/${ecgKey}`),
      apiFetch(`/api/ecgs/${ecgKey}/waveform`),
    ]);

    state.currentDetail = detail;
    renderCaseDetail(detail);
    ecgViewer.setWaveform(waveform);
  } catch (e) {
    showToast(`Failed to load ECG #${ecgKey}: ${e.message}`);
  } finally {
    $("ecgLoading").style.display = "none";
  }
}

function renderCaseDetail(detail) {
  const r = detail.record;
  $("caseTitle").textContent = `ECG #${r.ecg_key}`;

  const efBadge = $("caseLvefBadge");
  efBadge.textContent = r.lvef_value !== null ? `LVEF: ${r.lvef_value.toFixed(1)}%` : "LVEF: N/A";
  efBadge.className = `lvef-hero ${lvefClass(r.lvef_value)}`;

  $("caseSplitBadge").textContent = `${r.split}[${r.split_row_idx}]`;

  $("caseSubtitle").textContent =
    `Patient ${r.patient_key}  ·  ${fmtNum(r.age_at_ecg, "y")} ${r.sex || "?"}  ·  ` +
    `${r.location_setting || "?"} (${r.acquisition_year || "?"})  ·  ` +
    `HR ${fmtNum(r.ventricular_rate, " bpm")}  ·  PR ${fmtNum(r.pr_interval, " ms")}  ·  ` +
    `QRS ${fmtNum(r.qrs_duration, " ms")}  ·  QTc ${fmtNum(r.qt_corrected, " ms")}`;

  // Patient multi-ECG timeline
  const tl = $("patientTimeline");
  tl.innerHTML = "";
  if (detail.patient_ecgs && detail.patient_ecgs.length > 1) {
    const lbl = document.createElement("span");
    lbl.className = "timeline-label";
    lbl.textContent = `Patient ECGs (${detail.patient_ecgs.length}):`;
    tl.appendChild(lbl);
    detail.patient_ecgs.forEach((pe) => {
      const btn = document.createElement("button");
      btn.className = "timeline-chip" + (pe.ecg_key === r.ecg_key ? " current" : "");
      const ef = pe.lvef_value !== null ? ` · EF ${pe.lvef_value.toFixed(0)}%` : "";
      btn.textContent = `${pe.acquisition_year || "?"} #${pe.ecg_key}${ef}`;
      btn.addEventListener("click", () => selectEcg(pe.ecg_key));
      tl.appendChild(btn);
    });
  }

  // Positive SHD chips
  const chipsEl = $("shdPositiveChips");
  chipsEl.innerHTML = "";
  const positives = Object.entries(SHD_LABELS).filter(([k]) => r[k] === 1);
  if (positives.length === 0) {
    chipsEl.innerHTML = '<span class="shd-chip shd-chip-none">No positive SHD flags</span>';
  } else {
    positives.forEach(([, label]) => {
      const span = document.createElement("span");
      span.className = "shd-chip";
      span.textContent = label;
      chipsEl.appendChild(span);
    });
  }

  $("echoMetaNote").textContent =
    r.most_recent_ecg === 1 ? "Most recent ECG for patient" : "Prior ECG for patient";

  // Structured Echo key-value grid
  const kvItems = [
    ["LVEF", fmtNum(r.lvef_value, "%", 1)],
    ["IVS", fmtNum(r.ivs_measurement, " cm", 2)],
    ["LVPW", fmtNum(r.lvpw_measurement, " cm", 2)],
    ["PASP", fmtNum(r.pasp_value, " mmHg", 0)],
    ["TR Vmax", fmtNum(r.tr_max_velocity_value, " m/s", 2)],
    ["RV Function", r.rv_systolic_function_value || "N/A"],
    ["Aortic Stenosis", r.aortic_stenosis_value || "N/A"],
    ["Aortic Regurg", r.aortic_regurgitation_value || "N/A"],
    ["Mitral Regurg", r.mitral_regurgitation_value || "N/A"],
    ["Tricuspid Regurg", r.tricuspid_regurgitation_value || "N/A"],
    ["Pulm Regurg", r.pulmonary_regurgitation_value || "N/A"],
    ["Pericardial Eff.", r.pericardial_effusion_value || "N/A"],
  ];

  $("echoKvGrid").innerHTML = kvItems
    .map(
      ([k, v]) => `
      <div class="kv-item">
        <div class="kv-label">${k}</div>
        <div class="kv-val">${v}</div>
      </div>`
    )
    .join("");

  // Populate MD review form
  const rev = detail.review;
  $("signalQualitySelect").value = rev?.signal_quality || "";
  $("labelConfidenceSelect").value = rev?.label_confidence || "";
  $("clinicalNotesInput").value = rev?.clinical_notes || "";
  $("reviewerInput").value = rev?.reviewer || localStorage.getItem("echonext_reviewer") || "MD";
  $("reviewTimestamp").textContent = rev?.updated_at
    ? `Saved ${new Date(rev.updated_at).toLocaleString()} by ${rev.reviewer}`
    : "Not reviewed yet";
  $("deleteReviewBtn").style.display = rev && !state.readOnly ? "inline-flex" : "none";
  $("reviewSaveStatus").textContent = "";
}

/* ---------------- MD Reviews CRUD ---------------- */

async function saveReview(e) {
  e.preventDefault();
  if (!state.selectedEcgKey) return;
  const reviewer = $("reviewerInput").value.trim() || "MD";
  localStorage.setItem("echonext_reviewer", reviewer);

  const payload = {
    signal_quality: $("signalQualitySelect").value || null,
    label_confidence: $("labelConfidenceSelect").value || null,
    clinical_notes: $("clinicalNotesInput").value.trim() || null,
    reviewer,
  };

  try {
    const res = await apiFetch(`/api/reviews/${state.selectedEcgKey}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (state.currentDetail) state.currentDetail.review = res.review;
    $("reviewTimestamp").textContent = `Saved just now by ${reviewer}`;
    $("deleteReviewBtn").style.display = "inline-flex";
    $("reviewSaveStatus").textContent = "Saved ✓";
    showToast(`Saved MD review for ECG #${state.selectedEcgKey}`);
    loadHealth();
    // Update checkmark in sidebar item
    const item = state.items.find((x) => x.ecg_key === state.selectedEcgKey);
    if (item) {
      item.review_updated_at = res.review?.updated_at || new Date().toISOString();
      renderCohortList();
    }
  } catch (err) {
    showToast(`Error saving review: ${err.message}`);
  }
}

async function deleteReview() {
  if (!state.selectedEcgKey) return;
  try {
    await apiFetch(`/api/reviews/${state.selectedEcgKey}`, { method: "DELETE" });
    if (state.currentDetail) state.currentDetail.review = null;
    $("signalQualitySelect").value = "";
    $("labelConfidenceSelect").value = "";
    $("clinicalNotesInput").value = "";
    $("reviewTimestamp").textContent = "Not reviewed yet";
    $("deleteReviewBtn").style.display = "none";
    showToast(`Deleted review for ECG #${state.selectedEcgKey}`);
    loadHealth();
    const item = state.items.find((x) => x.ecg_key === state.selectedEcgKey);
    if (item) {
      item.review_updated_at = null;
      renderCohortList();
    }
  } catch (err) {
    showToast(`Error deleting review: ${err.message}`);
  }
}

async function loadReviewsTable() {
  const tbody = $("reviewsTbody");
  tbody.innerHTML = '<tr><td colspan="10" class="empty-cell">Loading reviews…</td></tr>';
  try {
    const data = await apiFetch("/api/reviews");
    $("reviewCountBadge").textContent = String(data.total);
    if (data.items.length === 0) {
      tbody.innerHTML = '<tr><td colspan="10" class="empty-cell">No reviews saved yet.</td></tr>';
      return;
    }
    tbody.innerHTML = data.items
      .map(
        (r) => `
      <tr>
        <td><strong>#${r.ecg_key}</strong></td>
        <td>${r.split || "—"}</td>
        <td>${r.patient_key || "—"}</td>
        <td><span class="lvef-tag ${lvefClass(r.lvef_value)}">${fmtNum(r.lvef_value, "%", 1)}</span></td>
        <td>${r.signal_quality || "—"}</td>
        <td>${r.label_confidence || "—"}</td>
        <td>${r.reviewer || "—"}</td>
        <td style="max-width:280px; white-space:normal;">${(r.clinical_notes || "—").replace(/</g, "&lt;")}</td>
        <td>${r.updated_at ? new Date(r.updated_at).toLocaleString() : "—"}</td>
        <td><button class="mini-btn jump-review-btn" data-key="${r.ecg_key}">Open</button></td>
      </tr>`
      )
      .join("");

    tbody.querySelectorAll(".jump-review-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        switchTab("viewer");
        selectEcg(Number(btn.dataset.key));
      });
    });
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="10" class="empty-cell">Error: ${e.message}</td></tr>`;
  }
}

/* ---------------- EDA Dashboard & Offline Canvas Charts ---------------- */

async function loadEda() {
  const params = state.edaScope === "filtered" ? buildFilterParams(false) : new URLSearchParams();
  $("edaScopeNote").textContent =
    state.edaScope === "filtered"
      ? "Showing live DuckDB statistics for your active sidebar filters"
      : "Showing live DuckDB statistics across the entire 100,000-ECG EchoNext dataset";

  try {
    const data = await apiFetch(`/api/eda?${params.toString()}`);
    renderEdaKpis(data.summary);
    drawBarHistogram($("lvefChartCanvas"), data.lvef_hist, {
      color: "#2563eb",
      binWidth: 5,
      suffix: "%",
      markers: [
        { x: 35, label: "35%", color: "#dc2626" },
        { x: 45, label: "45%", color: "#d97706" },
      ],
    });
    drawHorizontalBars($("shdChartCanvas"), data.shd_prevalence);
    drawBarHistogram($("ageChartCanvas"), data.age_hist, {
      color: "#0ea5e9",
      binWidth: 10,
      suffix: "y",
      markers: [],
    });
    renderBreakdowns(data);
  } catch (e) {
    showToast(`EDA query failed: ${e.message}`);
  }
}

function renderEdaKpis(s) {
  const pct = (n, d) => (d > 0 ? `${((n / d) * 100).toFixed(1)}%` : "0%");
  const kpis = [
    ["Total ECGs", s.total_ecgs.toLocaleString(), `${s.unique_patients.toLocaleString()} unique patients`],
    ["With Numeric LVEF", s.with_numeric_lvef.toLocaleString(), `${pct(s.with_numeric_lvef, s.total_ecgs)} of cohort`],
    ["Mean / Median LVEF", s.mean_lvef !== null ? `${s.mean_lvef}%` : "N/A", `Median: ${s.median_lvef ?? "N/A"}%`],
    ["LVEF ≤ 35%", s.ef_lte_35.toLocaleString(), `${pct(s.ef_lte_35, s.with_numeric_lvef)} of labeled`],
    ["LVEF ≤ 45%", s.ef_lte_45.toLocaleString(), `${pct(s.ef_lte_45, s.with_numeric_lvef)} of labeled`],
    ["Mean Age", s.mean_age !== null ? `${s.mean_age} y` : "N/A", `MD Reviewed: ${s.reviewed_count.toLocaleString()}`],
  ];
  $("edaKpiGrid").innerHTML = kpis
    .map(
      ([label, val, sub]) => `
    <div class="kpi-card">
      <div class="kpi-label">${label}</div>
      <div class="kpi-value">${val}</div>
      <div class="kpi-sub">${sub}</div>
    </div>`
    )
    .join("");
}

function setupChartCanvas(canvas) {
  const rect = canvas.parentElement.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  const w = Math.max(300, Math.floor(rect.width));
  const h = Math.max(220, Math.floor(rect.height));
  canvas.width = Math.floor(w * dpr);
  canvas.height = Math.floor(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return { ctx, w, h };
}

function drawBarHistogram(canvas, bins, opts) {
  const { ctx, w, h } = setupChartCanvas(canvas);
  if (!bins || bins.length === 0) {
    ctx.fillStyle = "#64748b";
    ctx.font = "13px Inter, sans-serif";
    ctx.fillText("No numeric data in current filter.", 20, 40);
    return;
  }

  const pad = { top: 20, right: 16, bottom: 32, left: 54 };
  const plotW = w - pad.left - pad.right;
  const plotH = h - pad.top - pad.bottom;

  const maxCount = Math.max(...bins.map((b) => b.count), 1);
  const minBin = bins[0].bin_start;
  const maxBin = bins[bins.length - 1].bin_start + opts.binWidth;

  // Y gridlines
  ctx.strokeStyle = "#e2e8f0";
  ctx.fillStyle = "#64748b";
  ctx.font = "11px Inter, sans-serif";
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  for (let i = 0; i <= 4; i++) {
    const val = Math.round((maxCount * i) / 4);
    const y = pad.top + plotH - (i / 4) * plotH;
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(w - pad.right, y);
    ctx.stroke();
    ctx.fillText(val.toLocaleString(), pad.left - 6, y);
  }

  // Bars
  const barSlot = plotW / bins.length;
  bins.forEach((b, idx) => {
    const bh = (b.count / maxCount) * plotH;
    const x = pad.left + idx * barSlot + 2;
    const bw = Math.max(4, barSlot - 4);
    const y = pad.top + plotH - bh;
    ctx.fillStyle = b.bin_start < 35 && opts.suffix === "%" ? "#ef4444"
      : b.bin_start < 45 && opts.suffix === "%" ? "#f59e0b"
      : opts.color;
    ctx.fillRect(x, y, bw, bh);

    if (idx % Math.max(1, Math.floor(bins.length / 8)) === 0) {
      ctx.fillStyle = "#475569";
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      ctx.fillText(`${b.bin_start}${opts.suffix}`, x + bw / 2, pad.top + plotH + 6);
    }
  });

  // Vertical reference markers (e.g., 35% and 45%)
  (opts.markers || []).forEach((m) => {
    const frac = (m.x - minBin) / Math.max(1, maxBin - minBin);
    if (frac >= 0 && frac <= 1) {
      const mx = pad.left + frac * plotW;
      ctx.strokeStyle = m.color;
      ctx.lineWidth = 1.5;
      ctx.setLineDash([4, 3]);
      ctx.beginPath();
      ctx.moveTo(mx, pad.top);
      ctx.lineTo(mx, pad.top + plotH);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = m.color;
      ctx.font = "700 11px Inter, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(m.label, mx, pad.top - 12);
    }
  });
}

function drawHorizontalBars(canvas, items) {
  const { ctx, w, h } = setupChartCanvas(canvas);
  const top = (items || []).slice(0, 10);
  if (top.length === 0) return;

  const pad = { top: 8, right: 56, bottom: 10, left: 165 };
  const plotW = Math.max(60, w - pad.left - pad.right);
  const plotH = h - pad.top - pad.bottom;
  const rowH = plotH / top.length;
  const maxPct = Math.max(...top.map((d) => d.pct), 1);

  top.forEach((d, idx) => {
    const y = pad.top + idx * rowH;
    const barH = Math.max(10, rowH - 8);
    const bw = (d.pct / maxPct) * plotW;

    ctx.fillStyle = "#334155";
    ctx.font = "11.5px Inter, sans-serif";
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    ctx.fillText(d.label, pad.left - 8, y + barH / 2 + 2);

    ctx.fillStyle = "#e2e8f0";
    ctx.fillRect(pad.left, y + 2, plotW, barH);
    ctx.fillStyle = idx === 0 ? "#dc2626" : "#2563eb";
    ctx.fillRect(pad.left, y + 2, bw, barH);

    ctx.fillStyle = "#0f172a";
    ctx.font = "600 11px monospace";
    ctx.textAlign = "left";
    ctx.fillText(`${d.pct.toFixed(1)}%`, pad.left + plotW + 6, y + barH / 2 + 2);
  });
}

function renderBreakdowns(data) {
  const renderSection = (title, rows) => {
    const total = rows.reduce((acc, r) => acc + r.count, 0) || 1;
    return `
      <div class="breakdown-section">
        <div class="breakdown-title">${title}</div>
        ${rows
          .map((r) => {
            const p = ((r.count / total) * 100).toFixed(1);
            return `
            <div class="bar-row">
              <span>${r.label}</span>
              <div class="bar-track"><div class="bar-fill" style="width:${p}%"></div></div>
              <span class="bar-val">${r.count.toLocaleString()} (${p}%)</span>
            </div>`;
          })
          .join("")}
      </div>`;
  };

  $("breakdownBars").innerHTML =
    renderSection("Dataset Split", data.by_split) +
    renderSection("Clinical Setting", data.by_setting) +
    renderSection("Sex", data.by_sex);
}

/* ---------------- Tabs & Event Wiring ---------------- */

function switchTab(tabName) {
  state.activeTab = tabName;
  document.querySelectorAll(".nav-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tabName}`);
  });
  if (tabName === "viewer") {
    requestAnimationFrame(() => ecgViewer.render());
  } else if (tabName === "eda") {
    loadEda();
  } else if (tabName === "reviews") {
    loadReviewsTable();
  } else if (tabName === "models") {
    loadModels();
  } else if (tabName === "notes") {
    loadModelsForDropdown();
    loadNotes();
  }
}

function navigateCohort(delta) {
  if (state.items.length === 0) return;
  const idx = state.items.findIndex((x) => x.ecg_key === state.selectedEcgKey);
  const nextIdx = idx === -1 ? 0 : idx + delta;
  if (nextIdx >= 0 && nextIdx < state.items.length) {
    selectEcg(state.items[nextIdx].ecg_key);
    const el = document.querySelector(`.cohort-item[data-ecg-key="${state.items[nextIdx].ecg_key}"]`);
    if (el) el.scrollIntoView({ block: "nearest" });
  }
}

function triggerFilterRefresh() {
  state.offset = 0;
  loadCohort(false);
}

function bindUI() {
  // Navigation tabs
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  // Sidebar collapse
  $("toggleSidebarBtn").addEventListener("click", () => {
    $("sidebar").classList.toggle("collapsed");
    setTimeout(() => ecgViewer.render(), 220);
  });

  // Quick search (debounced)
  let searchTimer = null;
  $("quickSearchInput").addEventListener("input", (e) => {
    state.filters.q = e.target.value.trim();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.offset = 0;
      loadCohort(true);
    }, 260);
  });
  $("quickSearchClear").addEventListener("click", () => {
    $("quickSearchInput").value = "";
    state.filters.q = "";
    triggerFilterRefresh();
  });

  // LVEF band pills
  $("lvefBandPills").querySelectorAll(".pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("lvefBandPills").querySelectorAll(".pill").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.filters.lvef_band = btn.dataset.band;
      triggerFilterRefresh();
    });
  });

  // Dropdown & input filters
  $("splitSelect").addEventListener("change", (e) => {
    state.filters.split = e.target.value;
    triggerFilterRefresh();
  });
  $("sexSelect").addEventListener("change", (e) => {
    state.filters.sex = e.target.value;
    triggerFilterRefresh();
  });
  $("settingSelect").addEventListener("change", (e) => {
    state.filters.location_setting = e.target.value;
    triggerFilterRefresh();
  });
  $("reviewStatusSelect").addEventListener("change", (e) => {
    state.filters.review_status = e.target.value;
    triggerFilterRefresh();
  });
  $("shdFlagSelect").addEventListener("change", (e) => {
    state.filters.shd_flags = e.target.value;
    triggerFilterRefresh();
  });
  $("lvefOnlyCheckbox").addEventListener("change", (e) => {
    state.filters.lvef_only = e.target.checked;
    triggerFilterRefresh();
  });

  ["lvefMinInput", "lvefMaxInput", "ageMinInput", "ageMaxInput"].forEach((id) => {
    const keyMap = {
      lvefMinInput: "lvef_min",
      lvefMaxInput: "lvef_max",
      ageMinInput: "age_min",
      ageMaxInput: "age_max",
    };
    $(id).addEventListener("change", (e) => {
      state.filters[keyMap[id]] = e.target.value;
      triggerFilterRefresh();
    });
  });

  $("sortSelect").addEventListener("change", (e) => {
    const [col, dir] = e.target.value.split(":");
    state.filters.sort_by = col;
    state.filters.sort_dir = dir;
    triggerFilterRefresh();
  });

  $("randomSortBtn").addEventListener("click", () => {
    state.filters.sort_by = "random";
    state.filters.sort_dir = "asc";
    state.filters.random_seed = Math.floor(Math.random() * 1_000_000);
    $("sortSelect").value = "random:asc";
    state.offset = 0;
    loadCohort(true);
  });

  $("resetFiltersBtn").addEventListener("click", () => {
    state.filters = {
      q: "",
      split: "",
      sex: "",
      location_setting: "",
      review_status: "",
      lvef_band: "",
      lvef_min: "",
      lvef_max: "",
      age_min: "",
      age_max: "",
      shd_flags: "",
      lvef_only: false,
      sort_by: "csv_row_idx",
      sort_dir: "asc",
      random_seed: 42,
    };
    $("quickSearchInput").value = "";
    $("splitSelect").value = "";
    $("sexSelect").value = "";
    $("settingSelect").value = "";
    $("reviewStatusSelect").value = "";
    $("shdFlagSelect").value = "";
    $("lvefMinInput").value = "";
    $("lvefMaxInput").value = "";
    $("ageMinInput").value = "";
    $("ageMaxInput").value = "";
    $("lvefOnlyCheckbox").checked = false;
    $("sortSelect").value = "csv_row_idx:asc";
    $("lvefBandPills").querySelectorAll(".pill").forEach((b) => {
      b.classList.toggle("active", b.dataset.band === "");
    });
    triggerFilterRefresh();
  });

  // Pagination & prev/next
  $("prevPageBtn").addEventListener("click", () => {
    state.offset = Math.max(0, state.offset - state.limit);
    loadCohort(false);
  });
  $("nextPageBtn").addEventListener("click", () => {
    if (state.offset + state.limit < state.total) {
      state.offset += state.limit;
      loadCohort(false);
    }
  });
  $("prevEcgBtn").addEventListener("click", () => navigateCohort(-1));
  $("nextEcgBtn").addEventListener("click", () => navigateCohort(1));

  // ECG Toolbar controls
  $("layoutToggle").querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("layoutToggle").querySelectorAll(".seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      ecgViewer.setLayout(btn.dataset.layout);
      $("ecgStage").style.height = btn.dataset.layout === "12x1" ? "760px" : "540px";
      setTimeout(() => ecgViewer.render(), 20);
    });
  });

  $("rhythmLeadSelect").addEventListener("change", (e) => ecgViewer.setRhythmLead(e.target.value));
  $("gainSelect").addEventListener("change", (e) => ecgViewer.setGain(Number(e.target.value)));
  $("themeSelect").addEventListener("change", (e) => ecgViewer.setTheme(e.target.value));

  $("toolModeToggle").querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("toolModeToggle").querySelectorAll(".seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      ecgViewer.setToolMode(btn.dataset.tool);
    });
  });

  $("clearCaliperBtn").addEventListener("click", () => ecgViewer.clearCaliper());
  $("resetZoomBtn").addEventListener("click", () => ecgViewer.resetView());
  $("exportPngBtn").addEventListener("click", () => {
    if (!state.currentDetail) return;
    const r = state.currentDetail.record;
    ecgViewer.exportPNG(
      `EchoNext ECG #${r.ecg_key} | Patient ${r.patient_key} | LVEF: ${fmtNum(r.lvef_value, "%", 1)}`,
      $("caseSubtitle").textContent,
      `echonext_ecg_${r.ecg_key}.png`
    );
  });

  // Review form
  $("reviewForm").addEventListener("submit", saveReview);
  $("deleteReviewBtn").addEventListener("click", deleteReview);
  $("refreshReviewsBtn").addEventListener("click", loadReviewsTable);

  // Quick "+ Note" button from ECG header
  $("noteThisEcgBtn").addEventListener("click", () => {
    switchTab("notes");
    resetNoteForm();
    if (state.selectedEcgKey) {
      $("noteLinkedEcgInput").value = String(state.selectedEcgKey);
      $("noteTitleInput").focus();
    }
  });

  // Models tab bindings
  bindModelsUI();
  // Notes tab bindings
  bindNotesUI();

  // EDA scope toggle
  $("edaScopeToggle").querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("edaScopeToggle").querySelectorAll(".seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.edaScope = btn.dataset.scope;
      loadEda();
    });
  });

  // Keyboard shortcuts
  window.addEventListener("keydown", (e) => {
    const tag = (e.target.tagName || "").toLowerCase();
    const isTyping = tag === "input" || tag === "textarea" || tag === "select";

    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
      if (state.activeTab === "viewer" && state.selectedEcgKey) {
        e.preventDefault();
        $("reviewForm").requestSubmit();
      }
      return;
    }

    if (isTyping) return;

    if (e.key === "/") {
      e.preventDefault();
      $("quickSearchInput").focus();
    } else if (e.key === "ArrowDown" || e.key === "j") {
      e.preventDefault();
      navigateCohort(1);
    } else if (e.key === "ArrowUp" || e.key === "k") {
      e.preventDefault();
      navigateCohort(-1);
    } else if (e.key.toLowerCase() === "c") {
      const nextTool = ecgViewer.toolMode === "caliper" ? "pan" : "caliper";
      ecgViewer.setToolMode(nextTool);
      $("toolModeToggle").querySelectorAll(".seg-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.tool === nextTool);
      });
      showToast(nextTool === "caliper" ? "Caliper mode ON (drag to measure)" : "Pan/Zoom mode");
    } else if (e.key.toLowerCase() === "r") {
      ecgViewer.resetView();
    }
  });
}

/* ---------------- Models Registry CRUD ---------------- */

const modelsState = {
  items: [],
  q: "",
  status: "",
  sort_by: "updated_at",
  sort_dir: "desc",
};

function escHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function loadModels() {
  const p = new URLSearchParams();
  if (modelsState.q) p.set("q", modelsState.q);
  if (modelsState.status) p.set("status", modelsState.status);
  p.set("sort_by", modelsState.sort_by);
  p.set("sort_dir", modelsState.sort_dir);

  try {
    const data = await apiFetch(`/api/models?${p.toString()}`);
    modelsState.items = data.items;
    renderModelsKpis(data.items);
    renderModelsTable(data.items);
    if (!modelsState.q && !modelsState.status) {
      $("modelsCountBadge").textContent = String(data.total);
    }
  } catch (e) {
    showToast(`Failed to load models: ${e.message}`);
  }
}

async function loadModelsForDropdown() {
  try {
    const data = await apiFetch("/api/models");
    const sel = $("noteLinkedModelSelect");
    const prev = sel.value;
    sel.innerHTML = '<option value="">— None —</option>';
    data.items.forEach((m) => {
      const o = document.createElement("option");
      o.value = m.id;
      o.textContent = `${m.name}${m.auroc != null ? ` (AUROC ${Number(m.auroc).toFixed(3)})` : ""}`;
      sel.appendChild(o);
    });
    sel.value = prev;
  } catch {}
}

function renderModelsKpis(items) {
  const aurocs = items.map((m) => m.auroc).filter((v) => v !== null && v !== undefined);
  const maes = items.map((m) => m.mae).filter((v) => v !== null && v !== undefined);
  const bestAuroc = aurocs.length ? Math.max(...aurocs).toFixed(4) : "—";
  const bestMae = maes.length ? `${Math.min(...maes).toFixed(2)}%` : "—";
  const bestCount = items.filter((m) => m.status === "best" || m.status === "baseline").length;
  const activeCount = items.filter((m) => m.status === "training" || m.status === "planned").length;

  const kpis = [
    ["Logged Models", String(items.length), "Stored in thesis_models"],
    ["Best AUROC", bestAuroc, aurocs.length ? `across ${aurocs.length} evaluated` : "No AUROC logged yet"],
    ["Lowest MAE", bestMae, maes.length ? `across ${maes.length} regression runs` : "No MAE logged yet"],
    ["Best / Baseline", String(bestCount), `${activeCount} planned or training`],
  ];
  $("modelsKpiGrid").innerHTML = kpis
    .map(
      ([label, val, sub]) => `
      <div class="kpi-card">
        <div class="kpi-label">${label}</div>
        <div class="kpi-value">${val}</div>
        <div class="kpi-sub">${sub}</div>
      </div>`
    )
    .join("");
}

function renderModelsTable(items) {
  const tbody = $("modelsTbody");
  if (!items.length) {
    tbody.innerHTML =
      '<tr><td colspan="9" class="empty-cell">No models logged yet. Click "+ Log Model" to track your first experiment.</td></tr>';
    return;
  }

  tbody.innerHTML = items
    .map((m) => {
      const auroc = m.auroc != null ? Number(m.auroc).toFixed(4) : "—";
      const auprc = m.auprc != null ? Number(m.auprc).toFixed(4) : "—";
      const mae = m.mae != null ? `${Number(m.mae).toFixed(2)}%` : "—";
      const metaLine = [m.architecture, m.git_ref ? `git:${m.git_ref}` : ""].filter(Boolean).join(" · ");
      const featLine = [m.features_used, m.checkpoint_path].filter(Boolean).join(" | ");
      return `
        <tr>
          <td>
            <strong>${escHtml(m.name)}</strong>
            ${metaLine ? `<div class="model-sub">${escHtml(metaLine)}</div>` : ""}
            ${m.notes ? `<div class="model-sub">${escHtml(m.notes.slice(0, 120))}</div>` : ""}
          </td>
          <td><span class="status-pill status-${escHtml(m.status || "planned")}">${escHtml(m.status || "planned")}</span></td>
          <td>
            <div>${escHtml(m.task || "—")}</div>
            <div class="model-sub">${escHtml(m.dataset || "")}</div>
          </td>
          <td class="metric-num">${auroc}</td>
          <td class="metric-num">${auprc}</td>
          <td class="metric-num">
            ${mae}
            ${m.other_metric ? `<div class="model-sub">${escHtml(m.other_metric)}</div>` : ""}
          </td>
          <td style="max-width:220px; white-space:normal;">
            <span class="model-sub">${escHtml(featLine || "—")}</span>
          </td>
          <td>${m.updated_at ? new Date(m.updated_at).toLocaleDateString() : "—"}</td>
          <td>
            <div class="row-actions">
              <button class="mini-btn edit-model-btn" data-id="${escHtml(m.id)}">Edit</button>
              <button class="mini-btn del-model-btn" data-id="${escHtml(m.id)}" title="Delete">✕</button>
            </div>
          </td>
        </tr>`;
    })
    .join("");

  tbody.querySelectorAll(".edit-model-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const m = modelsState.items.find((x) => x.id === btn.dataset.id);
      if (m) openModelForm(m);
    });
  });
  tbody.querySelectorAll(".del-model-btn").forEach((btn) => {
    btn.addEventListener("click", () => deleteModel(btn.dataset.id));
  });
}

function openModelForm(model = null) {
  $("modelFormCard").style.display = "block";
  $("modelFormTitle").textContent = model ? `Edit Model: ${model.name}` : "Log New Model Experiment";
  $("modelIdInput").value = model?.id || "";
  $("modelNameInput").value = model?.name || "";
  $("modelArchInput").value = model?.architecture || "";
  $("modelTaskInput").value = model?.task || "";
  $("modelDatasetInput").value = model?.dataset || "EchoNext";
  $("modelStatusSelect").value = model?.status || "planned";
  $("modelAurocInput").value = model?.auroc ?? "";
  $("modelAuprcInput").value = model?.auprc ?? "";
  $("modelMaeInput").value = model?.mae ?? "";
  $("modelOtherMetricInput").value = model?.other_metric || "";
  $("modelFeaturesInput").value = model?.features_used || "";
  $("modelHyperparamsInput").value = model?.hyperparams || "";
  $("modelCheckpointInput").value = model?.checkpoint_path || "";
  $("modelGitRefInput").value = model?.git_ref || "";
  $("modelNotesInput").value = model?.notes || "";
  $("modelNameInput").focus();
}

function closeModelForm() {
  $("modelFormCard").style.display = "none";
}

async function saveModel(e) {
  e.preventDefault();
  const id = $("modelIdInput").value.trim();
  const numOrNull = (val) => (val === "" ? null : Number(val));
  const strOrNull = (val) => (val.trim() === "" ? null : val.trim());

  const payload = {
    name: $("modelNameInput").value.trim(),
    architecture: strOrNull($("modelArchInput").value),
    task: strOrNull($("modelTaskInput").value),
    dataset: strOrNull($("modelDatasetInput").value),
    status: $("modelStatusSelect").value || "planned",
    auroc: numOrNull($("modelAurocInput").value),
    auprc: numOrNull($("modelAuprcInput").value),
    mae: numOrNull($("modelMaeInput").value),
    other_metric: strOrNull($("modelOtherMetricInput").value),
    features_used: strOrNull($("modelFeaturesInput").value),
    hyperparams: strOrNull($("modelHyperparamsInput").value),
    checkpoint_path: strOrNull($("modelCheckpointInput").value),
    git_ref: strOrNull($("modelGitRefInput").value),
    notes: strOrNull($("modelNotesInput").value),
  };

  try {
    if (id) {
      await apiFetch(`/api/models/${id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast(`Updated model "${payload.name}"`);
    } else {
      await apiFetch("/api/models", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      showToast(`Logged model "${payload.name}"`);
    }
    closeModelForm();
    loadModels();
    loadHealth();
  } catch (err) {
    showToast(`Failed to save model: ${err.message}`);
  }
}

async function deleteModel(id) {
  const m = modelsState.items.find((x) => x.id === id);
  if (!confirm(`Delete model "${m?.name || id}"?`)) return;
  try {
    await apiFetch(`/api/models/${id}`, { method: "DELETE" });
    showToast("Model deleted");
    loadModels();
    loadHealth();
  } catch (err) {
    showToast(`Delete failed: ${err.message}`);
  }
}

function bindModelsUI() {
  $("newModelBtn").addEventListener("click", () => openModelForm(null));
  $("closeModelFormBtn").addEventListener("click", closeModelForm);
  $("cancelModelBtn").addEventListener("click", closeModelForm);
  $("modelForm").addEventListener("submit", saveModel);
  $("refreshModelsBtn").addEventListener("click", loadModels);

  let mSearchTimer = null;
  $("modelSearchInput").addEventListener("input", (e) => {
    modelsState.q = e.target.value.trim();
    clearTimeout(mSearchTimer);
    mSearchTimer = setTimeout(loadModels, 220);
  });
  $("modelStatusFilter").addEventListener("change", (e) => {
    modelsState.status = e.target.value;
    loadModels();
  });
  $("modelSortSelect").addEventListener("change", (e) => {
    const [col, dir] = e.target.value.split(":");
    modelsState.sort_by = col;
    modelsState.sort_dir = dir;
    loadModels();
  });
}

/* ---------------- Notes & Feature Building Ideas CRUD ---------------- */

const NOTE_CAT_LABELS = {
  feature_idea: "Feature Idea",
  preprocessing: "Preprocessing",
  research_note: "Research Note",
  clinical_insight: "Clinical Insight",
  paper_note: "Paper Note",
  todo: "To-Do",
};

const notesState = {
  items: [],
  selectedId: null,
  q: "",
  category: "",
  status: "",
  priority: "",
};

async function loadNotes() {
  const p = new URLSearchParams();
  if (notesState.q) p.set("q", notesState.q);
  if (notesState.category) p.set("category", notesState.category);
  if (notesState.status) p.set("status", notesState.status);
  if (notesState.priority) p.set("priority", notesState.priority);

  try {
    const data = await apiFetch(`/api/notes?${p.toString()}`);
    notesState.items = data.items;
    renderNotesList(data.items);
    if (!notesState.q && !notesState.category && !notesState.status && !notesState.priority) {
      $("notesCountBadge").textContent = String(data.total);
    }
  } catch (e) {
    showToast(`Failed to load notes: ${e.message}`);
  }
}

function renderNotesList(items) {
  const list = $("notesList");
  if (!items.length) {
    list.innerHTML =
      '<div class="empty-state">No notes or feature ideas match. Use the editor on the right to add one!</div>';
    return;
  }

  list.innerHTML = items
    .map((n) => {
      const catLbl = NOTE_CAT_LABELS[n.category] || n.category;
      const tags = (n.tags || "")
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean)
        .map((t) => `<span class="tag-chip">#${escHtml(t)}</span>`)
        .join(" ");
      const ecgChip = n.linked_ecg_key
        ? `<button type="button" class="link-chip jump-ecg-chip" data-key="${n.linked_ecg_key}">ECG #${n.linked_ecg_key}</button>`
        : "";
      const pinPrefix = n.pinned ? "📌 " : "";
      const activeCls = n.id === notesState.selectedId ? " active" : "";

      return `
        <div class="note-card${activeCls}" data-id="${escHtml(n.id)}">
          <div class="note-card-top">
            <div class="note-card-title">${pinPrefix}${escHtml(n.title)}</div>
            <span class="prio-${escHtml(n.priority || "medium")}">${escHtml((n.priority || "medium").toUpperCase())}</span>
          </div>
          <div class="note-card-badges">
            <span class="cat-pill cat-${escHtml(n.category)}">${escHtml(catLbl)}</span>
            <span class="status-pill status-${escHtml(n.status)}">${escHtml((n.status || "idea").replace("_", " "))}</span>
            ${ecgChip}
            ${tags}
          </div>
          ${n.content ? `<div class="note-card-body">${escHtml(n.content)}</div>` : ""}
          <div class="note-card-footer">
            <span>Updated ${n.updated_at ? new Date(n.updated_at).toLocaleString() : "—"}</span>
            <span>Click card to edit</span>
          </div>
        </div>`;
    })
    .join("");

  list.querySelectorAll(".note-card").forEach((card) => {
    card.addEventListener("click", (e) => {
      if (e.target.closest(".jump-ecg-chip")) return;
      const note = notesState.items.find((x) => x.id === card.dataset.id);
      if (note) populateNoteForm(note);
    });
  });

  list.querySelectorAll(".jump-ecg-chip").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      switchTab("viewer");
      selectEcg(Number(btn.dataset.key));
    });
  });
}

function populateNoteForm(note) {
  notesState.selectedId = note.id;
  $("noteFormTitle").textContent = "Edit Note / Feature Idea";
  $("noteIdInput").value = note.id;
  $("noteTitleInput").value = note.title || "";
  $("noteCategorySelect").value = note.category || "feature_idea";
  $("noteStatusSelect").value = note.status || "idea";
  $("notePrioritySelect").value = note.priority || "medium";
  $("noteTagsInput").value = note.tags || "";
  $("noteLinkedEcgInput").value = note.linked_ecg_key ?? "";
  $("noteLinkedModelSelect").value = note.linked_model_id || "";
  $("notePinnedCheckbox").checked = Boolean(note.pinned);
  $("noteContentInput").value = note.content || "";
  $("deleteNoteBtn").style.display = !state.readOnly ? "inline-flex" : "none";
  renderNotesList(notesState.items);
}

function resetNoteForm() {
  notesState.selectedId = null;
  $("noteFormTitle").textContent = "New Note / Feature Idea";
  $("noteIdInput").value = "";
  $("noteTitleInput").value = "";
  $("noteCategorySelect").value = "feature_idea";
  $("noteStatusSelect").value = "idea";
  $("notePrioritySelect").value = "medium";
  $("noteTagsInput").value = "";
  $("noteLinkedEcgInput").value = "";
  $("noteLinkedModelSelect").value = "";
  $("notePinnedCheckbox").checked = false;
  $("noteContentInput").value = "";
  $("deleteNoteBtn").style.display = "none";
  renderNotesList(notesState.items);
}

async function saveNote(e) {
  e.preventDefault();
  const id = $("noteIdInput").value.trim();
  const ecgRaw = $("noteLinkedEcgInput").value.trim();
  const payload = {
    title: $("noteTitleInput").value.trim(),
    category: $("noteCategorySelect").value,
    status: $("noteStatusSelect").value,
    priority: $("notePrioritySelect").value,
    tags: $("noteTagsInput").value.trim() || null,
    linked_ecg_key: ecgRaw ? Number(ecgRaw) : null,
    linked_model_id: $("noteLinkedModelSelect").value || null,
    pinned: $("notePinnedCheckbox").checked,
    content: $("noteContentInput").value.trim() || null,
  };

  try {
    if (id) {
      const res = await apiFetch(`/api/notes/${id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      notesState.selectedId = res.note.id;
      showToast(`Updated note "${payload.title}"`);
    } else {
      const res = await apiFetch("/api/notes", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      notesState.selectedId = res.note.id;
      $("noteIdInput").value = res.note.id;
      $("noteFormTitle").textContent = "Edit Note / Feature Idea";
      $("deleteNoteBtn").style.display = "inline-flex";
      showToast(`Saved note "${payload.title}"`);
    }
    loadNotes();
    loadHealth();
  } catch (err) {
    showToast(`Failed to save note: ${err.message}`);
  }
}

async function deleteNote() {
  const id = $("noteIdInput").value.trim();
  if (!id) return;
  if (!confirm("Delete this note?")) return;
  try {
    await apiFetch(`/api/notes/${id}`, { method: "DELETE" });
    showToast("Note deleted");
    resetNoteForm();
    loadNotes();
    loadHealth();
  } catch (err) {
    showToast(`Delete failed: ${err.message}`);
  }
}

function bindNotesUI() {
  $("newNoteBtn").addEventListener("click", () => {
    resetNoteForm();
    $("noteTitleInput").focus();
  });
  $("resetNoteFormBtn").addEventListener("click", resetNoteForm);
  $("noteForm").addEventListener("submit", saveNote);
  $("deleteNoteBtn").addEventListener("click", deleteNote);
  $("refreshNotesBtn").addEventListener("click", loadNotes);
  $("useCurrentEcgBtn").addEventListener("click", () => {
    if (state.selectedEcgKey) {
      $("noteLinkedEcgInput").value = String(state.selectedEcgKey);
    } else {
      showToast("No ECG selected in viewer yet");
    }
  });

  let nSearchTimer = null;
  $("noteSearchInput").addEventListener("input", (e) => {
    notesState.q = e.target.value.trim();
    clearTimeout(nSearchTimer);
    nSearchTimer = setTimeout(loadNotes, 220);
  });

  $("noteCategoryPills").querySelectorAll(".pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("noteCategoryPills").querySelectorAll(".pill").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      notesState.category = btn.dataset.cat;
      loadNotes();
    });
  });

  $("noteStatusFilter").addEventListener("change", (e) => {
    notesState.status = e.target.value;
    loadNotes();
  });
  $("notePriorityFilter").addEventListener("change", (e) => {
    notesState.priority = e.target.value;
    loadNotes();
  });
}

/* ---------------- Bootstrap ---------------- */

async function init() {
  bindUI();
  await Promise.all([loadHealth(), loadFilterOptions()]);
  await loadCohort(true);
}

init();
