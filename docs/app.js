/**
 * Interactive GitHub Pages Controller
 * Connects the HTML5 Canvas 12-Lead ECG Viewer (synthetic waveforms only)
 * and milestone filter controls.
 */

(function () {
  const canvas = document.getElementById("ecg-canvas");
  if (!canvas || !window.ECGCanvasViewer || !window.generateSyntheticECGPayload) {
    return;
  }

  const hoverEl = document.getElementById("status-hover");
  const zoomEl = document.getElementById("status-zoom");
  const caliperEl = document.getElementById("status-caliper");

  const presetBadgeEl = document.getElementById("preset-badge");
  const presetRiskEl = document.getElementById("preset-risk");
  const presetSummaryEl = document.getElementById("preset-summary");
  const ivHrEl = document.getElementById("iv-hr");
  const ivPrEl = document.getElementById("iv-pr");
  const ivQrsEl = document.getElementById("iv-qrs");
  const ivQtcEl = document.getElementById("iv-qtc");

  let currentPresetKey = "lbbb_hfref";
  let currentPresetObj = null;

  const viewer = new window.ECGCanvasViewer(canvas, {
    onHover(info) {
      if (!info) {
        hoverEl.textContent = "Hover trace for lead & timestamp";
        return;
      }
      hoverEl.textContent = `Lead ${info.lead || "—"} • t = ${info.timeS.toFixed(2)} s`;
    },
    onZoomChange(z) {
      zoomEl.textContent = `Zoom: ${z.toFixed(1)}×`;
    },
    onCaliperChange(cal) {
      if (!cal) {
        caliperEl.textContent = "Caliper: drag in Caliper mode to measure Δt / BPM";
        return;
      }
      const bpmText = cal.bpm ? ` (${Math.round(cal.bpm)} bpm)` : "";
      caliperEl.textContent = `Caliper: Δt = ${Math.round(cal.dtMs)} ms${bpmText} • Δy = ${cal.dyBoxes.toFixed(2)} boxes`;
    },
  });

  function loadPreset(presetKey) {
    currentPresetKey = presetKey;
    const { preset, payload } = window.generateSyntheticECGPayload(presetKey);
    currentPresetObj = preset;

    viewer.setWaveform(payload);

    // Update active preset buttons
    document.querySelectorAll("[data-preset]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.preset === presetKey);
    });

    // Update simulated metadata strip
    presetBadgeEl.textContent = preset.badge;
    presetBadgeEl.className = `preset-badge ${preset.riskLevel}`;
    presetRiskEl.textContent = preset.riskText;
    presetSummaryEl.textContent = preset.summary;

    ivHrEl.textContent = `${preset.hr} bpm`;
    ivPrEl.textContent = `${preset.prMs} ms`;
    ivQrsEl.textContent = `${preset.qrsMs} ms`;
    ivQtcEl.textContent = `${preset.qtcMs} ms`;
  }

  // Preset switchers
  document.querySelectorAll("[data-preset]").forEach((btn) => {
    btn.addEventListener("click", () => loadPreset(btn.dataset.preset));
  });

  // Layout switcher
  document.querySelectorAll("[data-layout]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const layout = btn.dataset.layout;
      viewer.setLayout(layout);
      document.querySelectorAll("[data-layout]").forEach((b) => {
        b.classList.toggle("active", b.dataset.layout === layout);
      });
    });
  });

  // Tool switcher (Pan vs Caliper)
  document.querySelectorAll("[data-tool]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.dataset.tool;
      viewer.setToolMode(mode);
      document.querySelectorAll("[data-tool]").forEach((b) => {
        b.classList.toggle("active", b.dataset.tool === mode);
      });
    });
  });

  // Theme select
  const themeSel = document.getElementById("theme-select");
  if (themeSel) {
    themeSel.addEventListener("change", (e) => viewer.setTheme(e.target.value));
  }

  // Gain select
  const gainSel = document.getElementById("gain-select");
  if (gainSel) {
    gainSel.addEventListener("change", (e) => viewer.setGain(parseFloat(e.target.value)));
  }

  // Rhythm lead select
  const rhythmSel = document.getElementById("rhythm-select");
  if (rhythmSel) {
    rhythmSel.addEventListener("change", (e) => viewer.setRhythmLead(e.target.value));
  }

  // Reset zoom & clear caliper
  const resetBtn = document.getElementById("btn-reset-view");
  if (resetBtn) {
    resetBtn.addEventListener("click", () => {
      viewer.clearCaliper();
      viewer.resetView();
    });
  }

  // Export PNG
  const exportBtn = document.getElementById("btn-export-png");
  if (exportBtn) {
    exportBtn.addEventListener("click", () => {
      const title = currentPresetObj
        ? `SYNTHETIC DEMO — ${currentPresetObj.label} (${currentPresetObj.badge})`
        : "SYNTHETIC 12-Lead ECG Demo";
      const subtitle =
        "100% Mathematically Generated Waveform (Zero Clinical Data) | 25 mm/s | 250 Hz";
      viewer.exportPNG(title, subtitle, `synthetic_ecg_${currentPresetKey}.png`);
    });
  }

  // Milestone filter buttons
  document.querySelectorAll("[data-milestone-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const filter = btn.dataset.milestoneFilter;
      document.querySelectorAll("[data-milestone-filter]").forEach((b) => {
        b.classList.toggle("active", b.dataset.milestoneFilter === filter);
      });
      document.querySelectorAll(".milestone-card").forEach((card) => {
        const show = filter === "all" || card.dataset.status === filter;
        card.classList.toggle("hidden", !show);
      });
    });
  });

  // Initial load: start on LBBB / Wide-QRS synthetic HFrEF archetype
  loadPreset("lbbb_hfref");
})();
