/**
 * Pure Mathematical Synthetic 12-Lead ECG Generator (Zero Clinical / Patient Data)
 *
 * Generates physiologically plausible 10-second, 250 Hz, 12-lead waveforms
 * (I, II, III, aVR, aVL, aVF, V1–V6) using Gaussian-sum P-QRS-T morphology
 * with consistent Einthoven & Goldberger limb-lead equations and realistic
 * precordial progression.
 *
 * Strictly for interactive UI demonstration on GitHub Pages without exposing
 * any PhysioNet / EchoNext / MIMIC-IV patient records.
 */

const SYNTHETIC_LEADS = [
  "I",
  "II",
  "III",
  "aVR",
  "aVL",
  "aVF",
  "V1",
  "V2",
  "V3",
  "V4",
  "V5",
  "V6",
];

const SYNTHETIC_PRESETS = {
  normal: {
    id: "normal",
    label: "Normal Sinus Rhythm",
    badge: "Preserved LVEF (Simulated ~62%)",
    riskLevel: "low",
    riskText: "Low Risk — Simulated P(LVEF < 40%) = 0.04",
    hr: 72,
    prMs: 158,
    qrsMs: 88,
    qtcMs: 412,
    summary:
      "Synthetic baseline: narrow QRS (88 ms), normal upright P-waves in I/II/aVF, smooth R-wave progression across V1→V6, and concordant upright T-waves.",
    // Beat template parameters
    hrvAmp: 0.018,
    baselineWander: 0.025,
    noiseStd: 0.014,
    // Limb lead base waves (Lead I & Lead II); III, aVR, aVL, aVF derived mathematically
    leadI: [
      { mu: -0.16, sigma: 0.024, amp: 0.11 }, // P
      { mu: -0.028, sigma: 0.008, amp: -0.08 }, // Q
      { mu: 0.0, sigma: 0.011, amp: 0.82 }, // R
      { mu: 0.028, sigma: 0.009, amp: -0.14 }, // S
      { mu: 0.25, sigma: 0.052, amp: 0.24 }, // T
    ],
    leadII: [
      { mu: -0.16, sigma: 0.024, amp: 0.15 }, // P
      { mu: -0.028, sigma: 0.008, amp: -0.1 }, // Q
      { mu: 0.0, sigma: 0.011, amp: 1.12 }, // R
      { mu: 0.028, sigma: 0.009, amp: -0.18 }, // S
      { mu: 0.25, sigma: 0.052, amp: 0.34 }, // T
    ],
    precordial: {
      V1: [
        { mu: -0.16, sigma: 0.022, amp: 0.06 },
        { mu: -0.012, sigma: 0.009, amp: 0.24 }, // small r
        { mu: 0.018, sigma: 0.013, amp: -0.95 }, // deep S
        { mu: 0.25, sigma: 0.05, amp: -0.08 },
      ],
      V2: [
        { mu: -0.16, sigma: 0.022, amp: 0.07 },
        { mu: -0.01, sigma: 0.01, amp: 0.48 },
        { mu: 0.02, sigma: 0.013, amp: -1.1 },
        { mu: 0.245, sigma: 0.05, amp: 0.28 },
      ],
      V3: [
        { mu: -0.16, sigma: 0.023, amp: 0.08 },
        { mu: -0.006, sigma: 0.011, amp: 0.85 },
        { mu: 0.022, sigma: 0.012, amp: -0.68 },
        { mu: 0.245, sigma: 0.052, amp: 0.42 },
      ],
      V4: [
        { mu: -0.16, sigma: 0.023, amp: 0.09 },
        { mu: -0.026, sigma: 0.008, amp: -0.09 },
        { mu: 0.0, sigma: 0.011, amp: 1.32 },
        { mu: 0.026, sigma: 0.01, amp: -0.26 },
        { mu: 0.25, sigma: 0.052, amp: 0.44 },
      ],
      V5: [
        { mu: -0.16, sigma: 0.024, amp: 0.09 },
        { mu: -0.028, sigma: 0.008, amp: -0.11 },
        { mu: 0.0, sigma: 0.011, amp: 1.18 },
        { mu: 0.028, sigma: 0.009, amp: -0.14 },
        { mu: 0.25, sigma: 0.052, amp: 0.34 },
      ],
      V6: [
        { mu: -0.16, sigma: 0.024, amp: 0.08 },
        { mu: -0.028, sigma: 0.008, amp: -0.09 },
        { mu: 0.0, sigma: 0.011, amp: 0.94 },
        { mu: 0.028, sigma: 0.009, amp: -0.08 },
        { mu: 0.25, sigma: 0.052, amp: 0.26 },
      ],
    },
  },

  lbbb_hfref: {
    id: "lbbb_hfref",
    label: "Wide-QRS / LBBB Pattern",
    badge: "Reduced LVEF (Simulated ~24%)",
    riskLevel: "high",
    riskText: "High Risk — Simulated P(LVEF < 40%) = 0.91",
    hr: 86,
    prMs: 184,
    qrsMs: 164,
    qtcMs: 482,
    summary:
      "Synthetic conduction delay morphology: wide notched monophasic R-waves in lateral leads (I, aVL, V5–V6), deep broad S-waves in V1–V3, and discordant ST–T inversion—classic features correlated with reduced LVEF.",
    hrvAmp: 0.01,
    baselineWander: 0.03,
    noiseStd: 0.016,
    leadI: [
      { mu: -0.185, sigma: 0.026, amp: 0.1 },
      { mu: -0.018, sigma: 0.024, amp: 0.85 }, // broad notched R peak 1
      { mu: 0.042, sigma: 0.026, amp: 0.96 }, // broad notched R peak 2
      { mu: 0.14, sigma: 0.045, amp: -0.14 }, // ST depression
      { mu: 0.275, sigma: 0.062, amp: -0.38 }, // discordant inverted T
    ],
    leadII: [
      { mu: -0.185, sigma: 0.026, amp: 0.14 },
      { mu: -0.015, sigma: 0.024, amp: 0.52 },
      { mu: 0.048, sigma: 0.028, amp: -0.45 },
      { mu: 0.275, sigma: 0.06, amp: 0.14 },
    ],
    precordial: {
      V1: [
        { mu: -0.185, sigma: 0.024, amp: 0.05 },
        { mu: -0.038, sigma: 0.012, amp: 0.1 }, // tiny r
        { mu: 0.015, sigma: 0.036, amp: -1.45 }, // deep broad QS/S
        { mu: 0.14, sigma: 0.05, amp: 0.18 }, // discordant ST elevation
        { mu: 0.275, sigma: 0.062, amp: 0.48 }, // upright discordant T
      ],
      V2: [
        { mu: -0.185, sigma: 0.024, amp: 0.06 },
        { mu: -0.038, sigma: 0.012, amp: 0.14 },
        { mu: 0.018, sigma: 0.036, amp: -1.62 },
        { mu: 0.145, sigma: 0.05, amp: 0.22 },
        { mu: 0.275, sigma: 0.062, amp: 0.56 },
      ],
      V3: [
        { mu: -0.185, sigma: 0.024, amp: 0.07 },
        { mu: -0.032, sigma: 0.014, amp: 0.24 },
        { mu: 0.022, sigma: 0.034, amp: -1.25 },
        { mu: 0.275, sigma: 0.062, amp: 0.36 },
      ],
      V4: [
        { mu: -0.185, sigma: 0.025, amp: 0.08 },
        { mu: -0.012, sigma: 0.024, amp: 0.55 },
        { mu: 0.046, sigma: 0.028, amp: -0.42 },
        { mu: 0.275, sigma: 0.06, amp: -0.16 },
      ],
      V5: [
        { mu: -0.185, sigma: 0.026, amp: 0.09 },
        { mu: -0.016, sigma: 0.024, amp: 0.94 },
        { mu: 0.044, sigma: 0.026, amp: 1.06 },
        { mu: 0.14, sigma: 0.048, amp: -0.16 },
        { mu: 0.275, sigma: 0.062, amp: -0.44 },
      ],
      V6: [
        { mu: -0.185, sigma: 0.026, amp: 0.08 },
        { mu: -0.016, sigma: 0.024, amp: 0.88 },
        { mu: 0.044, sigma: 0.026, amp: 0.98 },
        { mu: 0.14, sigma: 0.048, amp: -0.15 },
        { mu: 0.275, sigma: 0.062, amp: -0.4 },
      ],
    },
  },

  anterior_scar: {
    id: "anterior_scar",
    label: "Anterior Scar / Low-Voltage",
    badge: "Reduced LVEF (Simulated ~31%)",
    riskLevel: "high",
    riskText: "High Risk — Simulated P(LVEF < 40%) = 0.84",
    hr: 94,
    prMs: 168,
    qrsMs: 126,
    qtcMs: 458,
    summary:
      "Synthetic ischemic cardiomyopathy pattern: attenuated limb voltage, pathological Q-waves with poor R-wave progression across V1–V4, and deep anterior T-wave inversions.",
    hrvAmp: 0.012,
    baselineWander: 0.028,
    noiseStd: 0.017,
    leadI: [
      { mu: -0.165, sigma: 0.024, amp: 0.08 },
      { mu: -0.022, sigma: 0.012, amp: -0.16 },
      { mu: 0.012, sigma: 0.016, amp: 0.44 },
      { mu: 0.042, sigma: 0.014, amp: -0.12 },
      { mu: 0.24, sigma: 0.052, amp: -0.18 },
    ],
    leadII: [
      { mu: -0.165, sigma: 0.024, amp: 0.12 },
      { mu: -0.024, sigma: 0.01, amp: -0.08 },
      { mu: 0.008, sigma: 0.016, amp: 0.56 },
      { mu: 0.04, sigma: 0.014, amp: -0.15 },
      { mu: 0.24, sigma: 0.052, amp: 0.12 },
    ],
    precordial: {
      V1: [
        { mu: -0.165, sigma: 0.022, amp: 0.05 },
        { mu: 0.004, sigma: 0.024, amp: -0.82 }, // QS scar
        { mu: 0.235, sigma: 0.052, amp: -0.22 },
      ],
      V2: [
        { mu: -0.165, sigma: 0.022, amp: 0.06 },
        { mu: 0.006, sigma: 0.026, amp: -1.04 }, // QS scar
        { mu: 0.115, sigma: 0.04, amp: 0.12 }, // mild persistent ST coving
        { mu: 0.24, sigma: 0.054, amp: -0.46 }, // deep inverted T
      ],
      V3: [
        { mu: -0.165, sigma: 0.022, amp: 0.07 },
        { mu: -0.004, sigma: 0.024, amp: -0.92 }, // pathological Q
        { mu: 0.036, sigma: 0.014, amp: 0.2 }, // poor R progression
        { mu: 0.12, sigma: 0.042, amp: 0.1 },
        { mu: 0.24, sigma: 0.054, amp: -0.54 }, // deep anterior T inversion
      ],
      V4: [
        { mu: -0.165, sigma: 0.023, amp: 0.07 },
        { mu: -0.018, sigma: 0.016, amp: -0.48 },
        { mu: 0.02, sigma: 0.016, amp: 0.42 },
        { mu: 0.24, sigma: 0.054, amp: -0.44 },
      ],
      V5: [
        { mu: -0.165, sigma: 0.024, amp: 0.08 },
        { mu: -0.022, sigma: 0.012, amp: -0.18 },
        { mu: 0.012, sigma: 0.016, amp: 0.62 },
        { mu: 0.044, sigma: 0.013, amp: -0.12 },
        { mu: 0.24, sigma: 0.054, amp: -0.26 },
      ],
      V6: [
        { mu: -0.165, sigma: 0.024, amp: 0.07 },
        { mu: -0.022, sigma: 0.012, amp: -0.1 },
        { mu: 0.012, sigma: 0.016, amp: 0.56 },
        { mu: 0.044, sigma: 0.013, amp: -0.09 },
        { mu: 0.24, sigma: 0.054, amp: -0.14 },
      ],
    },
  },
};

function mulberry32(seed) {
  let a = seed >>> 0;
  return function () {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function evalGaussians(dt, waves) {
  let sum = 0.0;
  for (let i = 0; i < waves.length; i++) {
    const w = waves[i];
    const z = (dt - w.mu) / w.sigma;
    if (z > -4.5 && z < 4.5) {
      sum += w.amp * Math.exp(-0.5 * z * z);
    }
  }
  return sum;
}

function float32ToBase64(float32Arr) {
  const bytes = new Uint8Array(float32Arr.buffer);
  const chunkSize = 0x8000;
  const parts = [];
  for (let i = 0; i < bytes.length; i += chunkSize) {
    parts.push(String.fromCharCode.apply(null, bytes.subarray(i, i + chunkSize)));
  }
  return btoa(parts.join(""));
}

/**
 * Generate a 10s @ 250 Hz synthetic 12-lead ECG payload compatible with ECGCanvasViewer.
 */
function generateSyntheticECGPayload(presetKey) {
  const preset = SYNTHETIC_PRESETS[presetKey] || SYNTHETIC_PRESETS.normal;
  const fs = 250.0;
  const durationS = 10.0;
  const numSamples = Math.round(fs * durationS); // 2500
  const numLeads = 12;

  // Deterministic PRNG per preset so traces are reproducible on reload
  const seedMap = { normal: 104729, lbbb_hfref: 224737, anterior_scar: 350377 };
  const rand = mulberry32(seedMap[preset.id] || 42);
  const randn = () => {
    const u1 = Math.max(1e-7, rand());
    const u2 = rand();
    return Math.sqrt(-2.0 * Math.log(u1)) * Math.cos(2.0 * Math.PI * u2);
  };

  // Generate beat centers across [-0.5, 10.5] seconds with gentle respiratory sinus arrhythmia
  const meanRR = 60.0 / preset.hr;
  const beats = [];
  let tBeat = 0.35;
  while (tBeat < durationS + 0.6) {
    beats.push(tBeat);
    const respMod = preset.hrvAmp * Math.sin(2.0 * Math.PI * 0.24 * tBeat);
    tBeat += meanRR * (1.0 + respMod + 0.006 * randn());
  }

  const data = new Float32Array(numSamples * numLeads);
  let maxAbs = 0.001;

  // Slight per-lead phase offsets for subtle baseline wander
  const wanderPhases = Array.from({ length: numLeads }, () => rand() * Math.PI * 2);

  for (let i = 0; i < numSamples; i++) {
    const t = i / fs;

    // Find nearest 2 beats to evaluate P-QRS-T cleanly
    let bIdx = 0;
    while (bIdx + 1 < beats.length && Math.abs(beats[bIdx + 1] - t) < Math.abs(beats[bIdx] - t)) {
      bIdx++;
    }
    const dt = t - beats[bIdx];

    // Evaluate Lead I & Lead II, then derive III, aVR, aVL, aVF via Einthoven/Goldberger
    const vI = evalGaussians(dt, preset.leadI);
    const vII = evalGaussians(dt, preset.leadII);
    const vIII = vII - vI;
    const vaVR = -0.5 * (vI + vII);
    const vaVL = vI - 0.5 * vII;
    const vaVF = vII - 0.5 * vI;

    const vals = [
      vI,
      vII,
      vIII,
      vaVR,
      vaVL,
      vaVF,
      evalGaussians(dt, preset.precordial.V1),
      evalGaussians(dt, preset.precordial.V2),
      evalGaussians(dt, preset.precordial.V3),
      evalGaussians(dt, preset.precordial.V4),
      evalGaussians(dt, preset.precordial.V5),
      evalGaussians(dt, preset.precordial.V6),
    ];

    const baseOffset = i * numLeads;
    for (let l = 0; l < numLeads; l++) {
      const wander =
        preset.baselineWander * Math.sin(2.0 * Math.PI * 0.22 * t + wanderPhases[l]);
      const sample = vals[l] + wander + preset.noiseStd * randn();
      data[baseOffset + l] = sample;
      const a = Math.abs(sample);
      if (a > maxAbs) maxAbs = a;
    }
  }

  return {
    preset,
    payload: {
      waveform_b64: float32ToBase64(data),
      num_samples: numSamples,
      num_leads: numLeads,
      fs,
      leads: SYNTHETIC_LEADS,
      peak_scale: maxAbs * 0.72,
    },
  };
}

window.SYNTHETIC_PRESETS = SYNTHETIC_PRESETS;
window.generateSyntheticECGPayload = generateSyntheticECGPayload;
