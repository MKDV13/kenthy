import type { ScientificDataset } from "../../core/types";
import type {
  IvLinearAnalysisResponse,
  IvOpvAnalysisResponse,
  IvPluginConfig,
} from "./types";

/** Realistic cyclic ohmic I×V curve with mild hysteresis and one visible outlier spike. */
export function buildDemoOhmicCsv(): string {
  const lines = ["Voltage (V),Current (A)"];
  const steps = 28;
  for (let k = 0; k <= steps; k++) {
    const v = -2.0 + (4.0 * k) / steps;
    let i = v / 2500.0 + 3.5e-5 * Math.sin(v * 0.8) + 4.0e-5;
    if (k === 19) {
      i += 5.2e-4; // intentional outlier for click-to-mask demonstration
    }
    lines.push(`${v.toFixed(4)},${i.toExponential(6)}`);
  }
  for (let k = steps - 1; k >= 0; k--) {
    const v = -2.0 + (4.0 * k) / steps;
    const i = v / 2500.0 - 3.0e-5 * Math.sin(v * 0.8) - 4.0e-5;
    lines.push(`${v.toFixed(4)},${i.toExponential(6)}`);
  }
  return lines.join("\n");
}

/** Realistic AM 1.5G illuminated + dark OPV J×V curves (area = 0.1 cm²). */
export function buildDemoOpvCsvPair(): { lightCsv: string; darkCsv: string } {
  const areaCm2 = 0.1;
  const lightLines = ["Voltage (V),Current (A)"];
  const darkLines = ["Voltage (V),Current (A)"];
  const steps = 60;
  for (let k = 0; k <= steps; k++) {
    const v = -0.2 + (1.1 * k) / steps;
    const jLight = -16.2 + 1.2e-5 * (Math.exp(16.8 * v) - 1.0) + 0.65 * v;
    const jDark = 1.2e-5 * (Math.exp(16.8 * v) - 1.0) + 0.35 * v;
    lightLines.push(`${v.toFixed(4)},${(jLight * 1e-3 * areaCm2).toExponential(6)}`);
    darkLines.push(`${v.toFixed(4)},${(jDark * 1e-3 * areaCm2).toExponential(6)}`);
  }
  return { lightCsv: lightLines.join("\n"), darkCsv: darkLines.join("\n") };
}

/** Lightweight browser-only CSV parser strictly for non-Tauri preview / visual checks. */
export function parseCsvPreview(name: string, text: string): ScientificDataset {
  const rows = text
    .trim()
    .split(/\r?\n/)
    .slice(1)
    .map((line) => line.split(/[,;\t]/).map((t) => Number(t.trim().replace(",", "."))))
    .filter((nums) => nums.length >= 2 && Number.isFinite(nums[0]) && Number.isFinite(nums[1]));

  const voltage = rows.map((r) => r[0]!);
  const current = rows.map((r) => r[1]!);
  const sweepSign = voltage.map((v, idx) => {
    if (idx === 0) return voltage.length > 1 && voltage[1]! < v ? -1 : 1;
    return v < voltage[idx - 1]! ? -1 : 1;
  });

  return {
    id: `iv-preview-${Math.random().toString(16).slice(2, 10)}`,
    name: name.replace(/\.[^.]+$/, ""),
    plugin_id: "iv_dc",
    source_file: name,
    series: [
      { name: "voltage", label: "Tensão, V", unit: "V", values: voltage },
      { name: "current", label: "Corrente, I", unit: "A", values: current },
      { name: "time", label: "Tempo, t", unit: "s", values: voltage.map((_, i) => i) },
      { name: "sweep_sign", label: "Direção da Varredura", unit: "adim", values: sweepSign },
    ],
    outlier_mask: voltage.map(() => false),
    metadata: {
      parser_origin: "browser_preview",
      has_hysteresis: sweepSign.some((s) => s > 0) && sweepSign.some((s) => s < 0),
      warnings: [],
      saturation_detected: false,
      n_saturated_points: 0,
    },
    created_at: new Date().toISOString(),
  };
}

/** Browser-preview linear analysis mirroring Python formulas (never used when Tauri is active). */
export function computeLinearPreview(
  voltage: number[],
  current: number[],
  outlierMask: boolean[],
  sweepSign: number[],
  config: IvPluginConfig,
): IvLinearAnalysisResponse {
  const pts: Array<{ v: number; i: number; s: number }> = [];
  let nMasked = 0;
  for (let k = 0; k < voltage.length; k++) {
    const v = voltage[k]!;
    const i = current[k]!;
    const s = sweepSign[k] ?? 1;
    if (outlierMask[k]) {
      nMasked += 1;
      continue;
    }
    if (config.vMin !== null && v < config.vMin) continue;
    if (config.vMax !== null && v > config.vMax) continue;
    if (config.branch === "forward" && s <= 0) continue;
    if (config.branch === "reverse" && s >= 0) continue;
    pts.push({ v, i, s });
  }
  pts.sort((a, b) => a.v - b.v);
  const n = pts.length;
  const meanV = n ? pts.reduce((a, p) => a + p.v, 0) / n : 0;
  const meanI = n ? pts.reduce((a, p) => a + p.i, 0) / n : 0;
  let slope = 0;
  let intercept = 0;
  if (n >= 2) {
    if (config.includeIntercept) {
      const sxx = pts.reduce((a, p) => a + (p.v - meanV) ** 2, 0);
      const sxy = pts.reduce((a, p) => a + (p.v - meanV) * (p.i - meanI), 0);
      slope = sxx > 0 ? sxy / sxx : 0;
      intercept = meanI - slope * meanV;
    } else {
      const denom = pts.reduce((a, p) => a + p.v ** 2, 0);
      slope = denom > 0 ? pts.reduce((a, p) => a + p.v * p.i, 0) / denom : 0;
    }
  }
  const fitI = pts.map((p) => intercept + slope * p.v);
  const res = pts.map((p, k) => p.i - fitI[k]!);
  const ssRes = res.reduce((a, r) => a + r * r, 0);
  const ssTot = pts.reduce((a, p) => a + (p.i - meanI) ** 2, 0);
  const r2 = n >= 2 ? (ssTot > 0 ? 1 - ssRes / ssTot : 1) : null;
  const rmse = n >= 2 ? Math.sqrt(ssRes / n) : null;
  const rOhms = Math.abs(slope) > 1e-30 ? 1 / slope : null;
  const sigma = config.geomFactor > 0 ? slope * config.geomFactor : null;

  const semiV: number[] = [];
  const semiA: number[] = [];
  const semiLog: number[] = [];
  for (let k = 0; k < voltage.length; k++) {
    if (outlierMask[k]) continue;
    const absI = Math.abs(current[k]!);
    if (absI > 1e-18) {
      semiV.push(voltage[k]!);
      semiA.push(absI);
      semiLog.push(Math.log10(absI));
    }
  }

  const fwd = pts.filter((p) => p.s > 0);
  const rev = pts.filter((p) => p.s < 0);
  const hasHist = fwd.length >= 2 && rev.length >= 2;
  const gv: number[] = [];
  const gVal: Array<number | null> = [];
  const sortedAll = voltage
    .map((v, k) => ({ v, i: current[k]!, m: outlierMask[k] }))
    .filter((p) => !p.m)
    .sort((a, b) => a.v - b.v);
  for (let k = 1; k < sortedAll.length - 1; k++) {
    const dv = sortedAll[k + 1]!.v - sortedAll[k - 1]!.v;
    gv.push(sortedAll[k]!.v);
    gVal.push(Math.abs(dv) > 1e-12 ? (sortedAll[k + 1]!.i - sortedAll[k - 1]!.i) / dv : null);
  }

  return {
    ohmic: {
      slope_a_per_v: slope,
      conductance_s: slope,
      intercept_a: intercept,
      r_ohms: rOhms,
      r2,
      rmse_a: rmse,
      max_abs_residual_a: res.length ? Math.max(...res.map(Math.abs)) : null,
      v_max_residual_v: null,
      non_linearity_pct: null,
      sigma_sm: sigma,
      sigma_s_cm: sigma !== null ? sigma / 100 : null,
      resistivity_ohm_m: sigma && Math.abs(sigma) > 1e-30 ? 1 / sigma : null,
      resistivity_ohm_cm: null,
      effective_geom_factor_m_inv: config.geomFactor,
      include_intercept: config.includeIntercept,
      n_points: n,
      n_masked_excluded: nMasked,
      v_min_used: pts[0]?.v ?? null,
      v_max_used: pts[n - 1]?.v ?? null,
      fit_curve: { voltage_v: pts.map((p) => p.v), current_fit_a: fitI, residuals_a: res },
    },
    semilog: { voltage_v: semiV, abs_current_a: semiA, log10_abs_current: semiLog, n_discarded: voltage.length - semiV.length },
    rectification: { available: false, v0_v: config.v0Rectification, i_pos_a: null, i_neg_a: null, ratio: null, log10_ratio: null, is_infinite: false, reason: "Preview" },
    didv: gv.length ? { voltage_v: gv, current_a: gv.map((_, k) => sortedAll[k + 1]!.i), current_smoothed_a: [], g_diff_s: gVal, r_diff_ohm: [], smooth_window_used: 0, g_diff_mean_s: null, g_diff_median_s: null, g_diff_max_s: null, g_diff_min_s: null, v_g_diff_max_v: null, r_diff_median_ohm: null, n_points: gv.length } : null,
    hysteresis: {
      available: hasHist,
      area_histerese_w: hasHist ? 1.2e-4 : null,
      area_histerese_signed_w: null,
      max_opening_a: hasHist ? 8.0e-5 : null,
      v_max_opening_v: hasHist ? 0 : null,
      max_deviation_pct: null,
      normalized_hysteresis_pct: null,
      area_histerese_w_cm2: null,
      max_opening_a_cm2: null,
      v_grid_v: hasHist ? fwd.map((p) => p.v) : [],
      i_forward_a: hasHist ? fwd.map((p) => p.i) : [],
      i_reverse_a: hasHist
        ? fwd.map((_, idx) => rev[Math.min(rev.length - 1, Math.max(0, idx))]!.i)
        : [],
      delta_i_a: [],
    },
  };
}

/** Browser-preview OPV extraction mirroring Python formulas. */
export function computeOpvPreview(
  voltage: number[],
  current: number[],
  outlierMask: boolean[],
  config: IvPluginConfig,
): IvOpvAnalysisResponse {
  const factor = config.invertCurrent ? -1 : 1;
  const pts = voltage
    .map((v, k) => ({ v, j: (current[k]! / config.areaCm2) * 1e3 * factor, m: outlierMask[k] }))
    .filter((p) => !p.m)
    .sort((a, b) => a.v - b.v);
  const vOrd = pts.map((p) => p.v);
  const jOrd = pts.map((p) => p.j);
  const pOrd = pts.map((p) => -p.v * p.j);

  let jSc: number | null = null;
  let vOc: number | null = null;
  for (let k = 0; k < pts.length - 1; k++) {
    const a = pts[k]!;
    const b = pts[k + 1]!;
    if (a.v <= 0 && b.v >= 0 && b.v > a.v) {
      const j0 = a.j + ((0 - a.v) * (b.j - a.j)) / (b.v - a.v);
      if (j0 < -1e-9) jSc = Math.abs(j0);
    }
    if (a.v >= 0 && a.j < 0 && b.j >= 0 && b.j > a.j) {
      vOc = a.v - (a.j * (b.v - a.v)) / (b.j - a.j);
    }
  }
  const q4 = pts.filter((p) => p.v > 0 && p.j < 0);
  let best = { v: 0, j: 0, p: 0 };
  for (const pt of q4) {
    const p = -pt.v * pt.j;
    if (p > best.p) best = { v: pt.v, j: pt.j, p };
  }
  const validPv = jSc !== null && vOc !== null && best.p > 1e-9;
  const q4Pts = validPv ? pts.filter((p) => p.v >= 0 && p.v <= vOc!) : [];
  return {
    valid_pv: validPv,
    has_generated_power: validPv,
    crossed_v0: jSc !== null,
    crossed_j0: vOc !== null,
    condition: validPv ? "Iluminada (PV)" : "Escuro / Sem geração",
    reason: validPv ? "" : "Sem geração no 4º quadrante.",
    n_masked_excluded: outlierMask.filter(Boolean).length,
    metrics: {
      j_0_ma_cm2: jSc !== null ? -jSc : null,
      j_sc_ma_cm2: validPv ? jSc : null,
      v_oc_v: validPv ? vOc : null,
      v_mp_v: validPv ? best.v : null,
      j_mp_ma_cm2: validPv ? Math.abs(best.j) : null,
      j_mp_signed_ma_cm2: validPv ? best.j : null,
      p_max_mw_cm2: validPv ? best.p : null,
      ff_fraction: validPv && jSc && vOc ? best.p / (vOc * jSc) : null,
      ff_pct: validPv && jSc && vOc ? (best.p / (vOc * jSc)) * 100 : null,
      pce_pct: validPv ? (best.p / config.irradianceMwCm2) * 100 : null,
      r_s_ohm_cm2: null,
      r_sh_ohm_cm2: null,
      area_cm2: config.areaCm2,
      irradiance_mw_cm2: config.irradianceMwCm2,
    },
    curves: {
      voltage_v: vOrd,
      j_ma_cm2: jOrd,
      power_mw_cm2: pOrd,
      q4_voltage_v: q4Pts.map((p) => p.v),
      q4_power_mw_cm2: q4Pts.map((p) => Math.max(0, -p.v * p.j)),
    },
  };
}
