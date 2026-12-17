/**
 * Interactive High-DPI HTML5 Canvas 12-Lead ECG Renderer
 *
 * Supports:
 * - Standard hospital 3x4 + full 10s rhythm strip layout
 * - Full 10s 12x1 stacked layout
 * - Authentic ECG paper grid (40 ms minor / 200 ms major boxes)
 * - Smooth cursor-centered wheel zoom + click-drag pan
 * - Interactive Caliper tool (measures Δt ms, equivalent bpm, Δamp)
 * - Hover crosshair (timestamp + lead)
 * - High-resolution PNG export with clinical header
 */

const STANDARD_3X4_LAYOUT = [
  ["I", "aVR", "V1", "V4"],
  ["II", "aVL", "V2", "V5"],
  ["III", "aVF", "V3", "V6"],
];

const THEMES = {
  pink: {
    bg: "#fff8f8",
    majorGrid: "rgba(224, 108, 108, 0.72)",
    minorGrid: "rgba(242, 182, 182, 0.65)",
    trace: "#111111",
    label: "#111111",
    labelBg: "rgba(255, 248, 248, 0.88)",
    divider: "#111111",
    crosshair: "rgba(37, 99, 235, 0.45)",
    caliperLine: "#2563eb",
    caliperFill: "rgba(37, 99, 235, 0.14)",
  },
  light: {
    bg: "#ffffff",
    majorGrid: "rgba(148, 163, 184, 0.55)",
    minorGrid: "rgba(203, 213, 225, 0.45)",
    trace: "#0f172a",
    label: "#0f172a",
    labelBg: "rgba(255, 255, 255, 0.9)",
    divider: "#334155",
    crosshair: "rgba(37, 99, 235, 0.45)",
    caliperLine: "#2563eb",
    caliperFill: "rgba(37, 99, 235, 0.14)",
  },
  dark: {
    bg: "#0b1120",
    majorGrid: "rgba(51, 65, 85, 0.7)",
    minorGrid: "rgba(30, 41, 59, 0.65)",
    trace: "#34d399",
    label: "#e2e8f0",
    labelBg: "rgba(11, 17, 32, 0.85)",
    divider: "#64748b",
    crosshair: "rgba(96, 165, 250, 0.5)",
    caliperLine: "#60a5fa",
    caliperFill: "rgba(96, 165, 250, 0.18)",
  },
};

class ECGCanvasViewer {
  constructor(canvas, opts = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.onHover = opts.onHover || (() => {});
    this.onCaliperChange = opts.onCaliperChange || (() => {});
    this.onZoomChange = opts.onZoomChange || (() => {});

    // Waveform data
    this.data = null; // Float32Array length numSamples * 12 (row-major [t, lead])
    this.numSamples = 2500;
    this.numLeads = 12;
    this.fs = 250.0;
    this.leads = ["I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"];
    this.leadIndex = {};
    this.peakScale = 1.0;

    // Display settings
    this.layout = "3x4"; // '3x4' | '12x1'
    this.rhythmLead = "II";
    this.gainMultiplier = 1.0;
    this.themeName = "pink";
    this.toolMode = "pan"; // 'pan' | 'caliper'

    // World coordinate bounds: x in [0, durationS], y in [0, totalYBoxes]
    this.viewXMin = 0.0;
    this.viewXMax = 10.0;
    this.viewYMin = 0.0;
    this.viewYMax = 24.0;

    // Interaction state
    this.isDragging = false;
    this.dragStartPx = null;
    this.dragStartView = null;
    this.hoverWorld = null;
    this.caliper = null; // { x1, y1, x2, y2 } in world units

    this._bindEvents();
    this._setupResizeObserver();
  }

  get durationS() {
    return this.numSamples / this.fs;
  }

  get totalYBoxes() {
    return this.layout === "12x1" ? 48.0 : 24.0;
  }

  setWaveform(payload) {
    // Decode base64 little-endian Float32Array
    const binStr = atob(payload.waveform_b64);
    const bytes = new Uint8Array(binStr.length);
    for (let i = 0; i < binStr.length; i++) {
      bytes[i] = binStr.charCodeAt(i);
    }
    this.data = new Float32Array(bytes.buffer);
    this.numSamples = payload.num_samples;
    this.numLeads = payload.num_leads;
    this.fs = payload.fs;
    this.leads = payload.leads;
    this.peakScale = payload.peak_scale || 1.0;
    this.leadIndex = {};
    this.leads.forEach((l, i) => {
      this.leadIndex[l] = i;
    });

    this.caliper = null;
    this.onCaliperChange(null);
    this.resetView();
  }

  setLayout(layout) {
    this.layout = layout;
    this.caliper = null;
    this.onCaliperChange(null);
    this.resetView();
  }

  setRhythmLead(lead) {
    this.rhythmLead = lead;
    this.render();
  }

  setGain(mult) {
    this.gainMultiplier = mult;
    this.render();
  }

  setTheme(themeName) {
    this.themeName = themeName;
    this.canvas.parentElement.style.background = THEMES[themeName].bg;
    this.render();
  }

  setToolMode(mode) {
    this.toolMode = mode;
    this.canvas.style.cursor = mode === "caliper" ? "crosshair" : "grab";
  }

  clearCaliper() {
    this.caliper = null;
    this.onCaliperChange(null);
    this.render();
  }

  resetView() {
    this.viewXMin = 0.0;
    this.viewXMax = this.durationS;
    this.viewYMin = 0.0;
    this.viewYMax = this.totalYBoxes;
    this.onZoomChange(1.0);
    this.render();
  }

  _getZoomFactor() {
    const spanX = this.viewXMax - this.viewXMin;
    return this.durationS / Math.max(spanX, 1e-6);
  }

  _worldToCanvas(wx, wy, w, h) {
    const cx = ((wx - this.viewXMin) / (this.viewXMax - this.viewXMin)) * w;
    const cy = h - ((wy - this.viewYMin) / (this.viewYMax - this.viewYMin)) * h;
    return [cx, cy];
  }

  _canvasToWorld(cx, cy, w, h) {
    const wx = this.viewXMin + (cx / w) * (this.viewXMax - this.viewXMin);
    const wy = this.viewYMin + ((h - cy) / h) * (this.viewYMax - this.viewYMin);
    return [wx, wy];
  }

  _leadAtWorld(wx, wy) {
    if (this.layout === "12x1") {
      const rowHeight = this.totalYBoxes / 12.0;
      const rowFromTop = Math.floor((this.totalYBoxes - wy) / rowHeight);
      if (rowFromTop >= 0 && rowFromTop < 12) {
        return this.leads[rowFromTop];
      }
      return "";
    }
    // 3x4 + rhythm (4 rows of 6 boxes each)
    const rowFromTop = Math.floor((this.totalYBoxes - wy) / 6.0);
    if (rowFromTop === 3) {
      return `${this.rhythmLead} (rhythm)`;
    }
    if (rowFromTop >= 0 && rowFromTop < 3) {
      const col = Math.min(3, Math.max(0, Math.floor((wx / this.durationS) * 4)));
      return STANDARD_3X4_LAYOUT[rowFromTop][col];
    }
    return "";
  }

  _clampView() {
    const dur = this.durationS;
    const maxY = this.totalYBoxes;
    let spanX = this.viewXMax - this.viewXMin;
    let spanY = this.viewYMax - this.viewYMin;

    if (spanX > dur) {
      this.viewXMin = 0;
      this.viewXMax = dur;
    } else {
      if (this.viewXMin < 0) {
        this.viewXMin = 0;
        this.viewXMax = spanX;
      }
      if (this.viewXMax > dur) {
        this.viewXMax = dur;
        this.viewXMin = dur - spanX;
      }
    }

    if (spanY > maxY) {
      this.viewYMin = 0;
      this.viewYMax = maxY;
    } else {
      if (this.viewYMin < 0) {
        this.viewYMin = 0;
        this.viewYMax = spanY;
      }
      if (this.viewYMax > maxY) {
        this.viewYMax = maxY;
        this.viewYMin = maxY - spanY;
      }
    }
  }

  _setupResizeObserver() {
    const ro = new ResizeObserver(() => this.render());
    ro.observe(this.canvas.parentElement);
  }

  _bindEvents() {
    this.canvas.style.cursor = "grab";

    this.canvas.addEventListener("wheel", (e) => {
      e.preventDefault();
      if (!this.data) return;
      const rect = this.canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const [wx, wy] = this._canvasToWorld(mx, my, rect.width, rect.height);

      const zoomFactor = e.deltaY < 0 ? 0.82 : 1.22;
      const newSpanX = Math.min(this.durationS, Math.max(0.4, (this.viewXMax - this.viewXMin) * zoomFactor));
      const newSpanY = Math.min(this.totalYBoxes, Math.max(2.0, (this.viewYMax - this.viewYMin) * zoomFactor));

      const rx = (wx - this.viewXMin) / (this.viewXMax - this.viewXMin);
      const ry = (wy - this.viewYMin) / (this.viewYMax - this.viewYMin);

      this.viewXMin = wx - rx * newSpanX;
      this.viewXMax = this.viewXMin + newSpanX;
      this.viewYMin = wy - ry * newSpanY;
      this.viewYMax = this.viewYMin + newSpanY;
      this._clampView();

      this.onZoomChange(this._getZoomFactor());
      this.render();
    }, { passive: false });

    this.canvas.addEventListener("mousedown", (e) => {
      if (!this.data || e.button !== 0) return;
      const rect = this.canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      this.isDragging = true;

      if (this.toolMode === "caliper") {
        const [wx, wy] = this._canvasToWorld(mx, my, rect.width, rect.height);
        this.caliper = { x1: wx, y1: wy, x2: wx, y2: wy };
        this._emitCaliper();
        this.render();
      } else {
        this.canvas.style.cursor = "grabbing";
        this.dragStartPx = { x: mx, y: my };
        this.dragStartView = {
          xMin: this.viewXMin,
          xMax: this.viewXMax,
          yMin: this.viewYMin,
          yMax: this.viewYMax,
        };
      }
    });

    window.addEventListener("mousemove", (e) => {
      if (!this.data) return;
      const rect = this.canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const inside = mx >= 0 && mx <= rect.width && my >= 0 && my <= rect.height;

      if (this.isDragging) {
        if (this.toolMode === "caliper" && this.caliper) {
          const [wx, wy] = this._canvasToWorld(
            Math.min(rect.width, Math.max(0, mx)),
            Math.min(rect.height, Math.max(0, my)),
            rect.width,
            rect.height
          );
          this.caliper.x2 = wx;
          this.caliper.y2 = wy;
          this._emitCaliper();
          this.render();
        } else if (this.dragStartPx && this.dragStartView) {
          const dxPx = mx - this.dragStartPx.x;
          const dyPx = my - this.dragStartPx.y;
          const spanX = this.dragStartView.xMax - this.dragStartView.xMin;
          const spanY = this.dragStartView.yMax - this.dragStartView.yMin;
          const dxW = -(dxPx / rect.width) * spanX;
          const dyW = (dyPx / rect.height) * spanY;
          this.viewXMin = this.dragStartView.xMin + dxW;
          this.viewXMax = this.dragStartView.xMax + dxW;
          this.viewYMin = this.dragStartView.yMin + dyW;
          this.viewYMax = this.dragStartView.yMax + dyW;
          this._clampView();
          this.render();
        }
        return;
      }

      if (inside) {
        const [wx, wy] = this._canvasToWorld(mx, my, rect.width, rect.height);
        this.hoverWorld = { x: wx, y: wy };
        const lead = this._leadAtWorld(wx, wy);
        this.onHover({ timeS: wx, lead });
        this.render();
      } else if (this.hoverWorld) {
        this.hoverWorld = null;
        this.onHover(null);
        this.render();
      }
    });

    window.addEventListener("mouseup", () => {
      if (!this.isDragging) return;
      this.isDragging = false;
      this.dragStartPx = null;
      this.dragStartView = null;
      this.canvas.style.cursor = this.toolMode === "caliper" ? "crosshair" : "grab";
    });

    this.canvas.addEventListener("dblclick", () => {
      this.resetView();
    });
  }

  _emitCaliper() {
    if (!this.caliper) {
      this.onCaliperChange(null);
      return;
    }
    const dtMs = Math.abs(this.caliper.x2 - this.caliper.x1) * 1000.0;
    const bpm = dtMs >= 40 ? 60000.0 / dtMs : null;
    const dyBoxes = Math.abs(this.caliper.y2 - this.caliper.y1);
    this.onCaliperChange({ dtMs, bpm, dyBoxes });
  }

  _drawToContext(ctx, w, h, includeInteractive = true) {
    const theme = THEMES[this.themeName] || THEMES.pink;

    ctx.save();
    ctx.fillStyle = theme.bg;
    ctx.fillRect(0, 0, w, h);

    const spanX = this.viewXMax - this.viewXMin;
    const spanY = this.viewYMax - this.viewYMin;

    // 1. Minor ECG grid (40 ms x 0.2 big boxes) — hide if zoomed way out in 12x1
    const pxPerMinorX = (0.04 / spanX) * w;
    if (pxPerMinorX >= 3.0) {
      ctx.beginPath();
      ctx.strokeStyle = theme.minorGrid;
      ctx.lineWidth = 0.6;

      const xStart = Math.ceil(this.viewXMin / 0.04) * 0.04;
      for (let x = xStart; x <= this.viewXMax + 1e-6; x += 0.04) {
        const cx = ((x - this.viewXMin) / spanX) * w;
        ctx.moveTo(cx, 0);
        ctx.lineTo(cx, h);
      }
      const yStart = Math.ceil(this.viewYMin / 0.2) * 0.2;
      for (let y = yStart; y <= this.viewYMax + 1e-6; y += 0.2) {
        const cy = h - ((y - this.viewYMin) / spanY) * h;
        ctx.moveTo(0, cy);
        ctx.lineTo(w, cy);
      }
      ctx.stroke();
    }

    // 2. Major ECG grid (200 ms x 1.0 big box)
    ctx.beginPath();
    ctx.strokeStyle = theme.majorGrid;
    ctx.lineWidth = 1.0;

    const xMajStart = Math.ceil(this.viewXMin / 0.2) * 0.2;
    for (let x = xMajStart; x <= this.viewXMax + 1e-6; x += 0.2) {
      const cx = ((x - this.viewXMin) / spanX) * w;
      ctx.moveTo(cx, 0);
      ctx.lineTo(cx, h);
    }
    const yMajStart = Math.ceil(this.viewYMin / 1.0) * 1.0;
    for (let y = yMajStart; y <= this.viewYMax + 1e-6; y += 1.0) {
      const cy = h - ((y - this.viewYMin) / spanY) * h;
      ctx.moveTo(0, cy);
      ctx.lineTo(w, cy);
    }
    ctx.stroke();

    if (!this.data) {
      ctx.fillStyle = theme.label;
      ctx.font = "600 14px Inter, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("Select a synthetic ECG preset above to inspect the 12-lead waveform", w / 2, h / 2);
      ctx.restore();
      return;
    }

    const baseGain = (this.layout === "12x1" ? 1.55 : 2.1) / this.peakScale;
    const gain = baseGain * this.gainMultiplier;

    const drawSegment = (leadName, s0, s1, y0) => {
      const col = this.leadIndex[leadName];
      if (col === undefined) return;
      ctx.beginPath();
      ctx.strokeStyle = theme.trace;
      ctx.lineWidth = 1.25;
      ctx.lineJoin = "round";

      let started = false;
      for (let i = s0; i < s1; i++) {
        const t = i / this.fs;
        if (t < this.viewXMin - 0.02 || t > this.viewXMax + 0.02) continue;
        const val = this.data[i * this.numLeads + col];
        const wy = y0 + val * gain;
        const [cx, cy] = this._worldToCanvas(t, wy, w, h);
        if (!started) {
          ctx.moveTo(cx, cy);
          started = true;
        } else {
          ctx.lineTo(cx, cy);
        }
      }
      ctx.stroke();
    };

    const drawLeadLabel = (text, wx, wy) => {
      const [cx, cy] = this._worldToCanvas(wx, wy, w, h);
      ctx.font = "700 12px Inter, sans-serif";
      const metrics = ctx.measureText(text);
      const padX = 4;
      const boxH = 16;
      ctx.fillStyle = theme.labelBg;
      ctx.fillRect(cx - 2, cy - 2, metrics.width + padX * 2, boxH);
      ctx.fillStyle = theme.label;
      ctx.textBaseline = "top";
      ctx.textAlign = "left";
      ctx.fillText(text, cx + 2, cy);
    };

    if (this.layout === "3x4") {
      const baselines = [21.0, 15.0, 9.0, 3.0];
      const colDur = this.durationS / 4.0;

      for (let r = 0; r < 3; r++) {
        const y0 = baselines[r];
        for (let c = 0; c < 4; c++) {
          const lead = STANDARD_3X4_LAYOUT[r][c];
          const tStart = c * colDur;
          const tEnd = (c + 1) * colDur;
          const s0 = Math.round(tStart * this.fs);
          const s1 = Math.min(this.numSamples, Math.round(tEnd * this.fs));

          drawSegment(lead, s0, s1, y0);
          drawLeadLabel(lead, tStart + 0.08, y0 + 2.15);

          // Vertical lead-switch tick between columns
          if (c > 0) {
            const [dx, dyTop] = this._worldToCanvas(tStart, y0 + 0.7, w, h);
            const [, dyBot] = this._worldToCanvas(tStart, y0 - 0.7, w, h);
            ctx.beginPath();
            ctx.strokeStyle = theme.divider;
            ctx.lineWidth = 1.4;
            ctx.moveTo(dx, dyTop);
            ctx.lineTo(dx, dyBot);
            ctx.stroke();
          }
        }
      }

      // Full 10s rhythm strip on bottom row
      const ry0 = baselines[3];
      drawSegment(this.rhythmLead, 0, this.numSamples, ry0);
      drawLeadLabel(`${this.rhythmLead} (rhythm)`, 0.08, ry0 + 2.15);
    } else {
      // 12x1 full 10-second stacked layout
      const rowHeight = this.totalYBoxes / 12.0; // 4.0 big boxes per lead
      for (let i = 0; i < 12; i++) {
        const lead = this.leads[i];
        const y0 = this.totalYBoxes - (i + 0.5) * rowHeight;
        drawSegment(lead, 0, this.numSamples, y0);
        drawLeadLabel(lead, this.viewXMin + 0.06 * (spanX / this.durationS) * 2.0, y0 + 1.45);
      }
    }

    // 3. Interactive overlays (Caliper & Crosshair)
    if (includeInteractive) {
      if (this.caliper) {
        const [x1, y1] = this._worldToCanvas(this.caliper.x1, this.caliper.y1, w, h);
        const [x2, y2] = this._worldToCanvas(this.caliper.x2, this.caliper.y2, w, h);
        const left = Math.min(x1, x2);
        const width = Math.abs(x2 - x1);

        ctx.fillStyle = theme.caliperFill;
        ctx.fillRect(left, 0, width, h);

        ctx.strokeStyle = theme.caliperLine;
        ctx.lineWidth = 1.5;
        ctx.setLineDash([5, 4]);
        ctx.beginPath();
        ctx.moveTo(x1, 0);
        ctx.lineTo(x1, h);
        ctx.moveTo(x2, 0);
        ctx.lineTo(x2, h);
        ctx.stroke();
        ctx.setLineDash([]);

        // Horizontal connector at midpoint y
        const midY = (y1 + y2) / 2;
        ctx.beginPath();
        ctx.moveTo(x1, midY);
        ctx.lineTo(x2, midY);
        ctx.stroke();
      }

      if (this.hoverWorld && !this.isDragging) {
        const [hx, hy] = this._worldToCanvas(this.hoverWorld.x, this.hoverWorld.y, w, h);
        ctx.strokeStyle = theme.crosshair;
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(hx, 0);
        ctx.lineTo(hx, h);
        ctx.moveTo(0, hy);
        ctx.lineTo(w, hy);
        ctx.stroke();
        ctx.setLineDash([]);
      }
    }

    ctx.restore();
  }

  render() {
    const parent = this.canvas.parentElement;
    if (!parent) return;
    const rect = parent.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const w = Math.max(1, Math.floor(rect.width));
    const h = Math.max(1, Math.floor(rect.height));

    if (this.canvas.width !== Math.floor(w * dpr) || this.canvas.height !== Math.floor(h * dpr)) {
      this.canvas.width = Math.floor(w * dpr);
      this.canvas.height = Math.floor(h * dpr);
    }

    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this._drawToContext(this.ctx, w, h, true);
  }

  exportPNG(titleText, subtitleText, filename = "synthetic_ecg_demo.png") {
    const outW = 1920;
    const headerH = 74;
    const plotH = this.layout === "12x1" ? 1280 : 960;
    const outH = headerH + plotH;

    const off = document.createElement("canvas");
    off.width = outW;
    off.height = outH;
    const ctx = off.getContext("2d");

    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, outW, headerH);
    ctx.fillStyle = "#0f172a";
    ctx.font = "700 22px Inter, sans-serif";
    ctx.fillText(titleText || "EchoNext 12-Lead ECG", 24, 30);
    ctx.fillStyle = "#475569";
    ctx.font = "500 15px Inter, sans-serif";
    ctx.fillText(subtitleText || "25 mm/s | 250 Hz | EchoNext normalized amplitude", 24, 56);

    ctx.save();
    ctx.translate(0, headerH);
    this._drawToContext(ctx, outW, plotH, false);
    ctx.restore();

    const link = document.createElement("a");
    link.download = filename;
    link.href = off.toDataURL("image/png");
    link.click();
  }
}

window.ECGCanvasViewer = ECGCanvasViewer;
