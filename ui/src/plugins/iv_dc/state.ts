import { create } from "zustand";
import { PLOT_PALETTES } from "../../core/store";
import type { KthProject, PlotPaletteId, ScientificDataset } from "../../core/types";
import type {
  ExtractedIvSeries,
  IvCurrentUnit,
  IvLinearAnalysisResponse,
  IvOpvAnalysisResponse,
  IvPluginConfig,
  ResolvedIvSeriesStyle,
  IvVoltageUnit,
} from "./types";

export const IV_PALETTE: readonly string[] = [
  "#0072B2",
  "#D55E00",
  "#009E73",
  "#CC79A7",
  "#E69F00",
  "#56B4E9",
  "#333333",
];

export const VOLTAGE_UNIT_SCALE: Record<IvVoltageUnit, number> = {
  V: 1,
  mV: 1e3,
};

export const CURRENT_UNIT_SCALE: Record<IvCurrentUnit, number> = {
  A: 1,
  mA: 1e3,
  µA: 1e6,
  nA: 1e9,
};

export const DEFAULT_IV_CONFIG: IvPluginConfig = {
  plotMode: "linear",
  analysisMode: "ohmic",
  activeDatasetId: null,
  vMin: null,
  vMax: null,
  branch: "all",
  includeIntercept: true,
  voltageUnit: "V",
  currentUnit: "mA",
  useCurrentDensity: false,
  areaCm2: 0.1,
  irradianceMwCm2: 100,
  invertCurrent: false,
  geomFactor: 5.1,
  thicknessCm: null,
  v0Rectification: 1.0,
  didvSmoothWindow: 0,
  legendLoc: "best",
  seriesStyles: {},
};

export function getIvConfig(project: KthProject): IvPluginConfig {
  const raw = project.workspace_state.iv_dc;
  if (!raw || typeof raw !== "object") {
    return { ...DEFAULT_IV_CONFIG, seriesStyles: {} };
  }
  const legacyCleaned = { ...(raw as Record<string, unknown>) };
  delete legacyCleaned.exportDpi;
  delete legacyCleaned.exportFormat;
  const merged = {
    ...DEFAULT_IV_CONFIG,
    ...(legacyCleaned as Partial<IvPluginConfig>),
  };
  return {
    ...merged,
    seriesStyles:
      merged.seriesStyles && typeof merged.seriesStyles === "object"
        ? { ...merged.seriesStyles }
        : {},
  };
}

export function patchIvConfig(draft: KthProject, patch: Partial<IvPluginConfig>): KthProject {
  const current = getIvConfig(draft);
  const next: IvPluginConfig = {
    ...current,
    ...patch,
    seriesStyles: patch.seriesStyles ?? current.seriesStyles,
  };
  return {
    ...draft,
    active_plugin: "iv_dc",
    workspace_state: {
      ...draft.workspace_state,
      iv_dc: next,
    },
  };
}

export function getIvDatasets(project: KthProject): ScientificDataset[] {
  return project.datasets.filter((ds) => ds.plugin_id === "iv_dc");
}

export function getSeriesStyle(
  config: IvPluginConfig,
  dataset: ScientificDataset,
  index: number,
  paletteId: PlotPaletteId = "okabe_ito",
): ResolvedIvSeriesStyle {
  const palette = PLOT_PALETTES[paletteId] ?? PLOT_PALETTES.okabe_ito;
  const existing = config.seriesStyles[dataset.id];
  return {
    color: existing?.color || palette[index % palette.length]!,
    visible: existing?.visible ?? true,
    label: existing?.label || dataset.name,
  };
}

export function extractIvSeries(dataset: ScientificDataset): ExtractedIvSeries {
  const byName = new Map(dataset.series.map((s) => [s.name, s]));
  const voltage = byName.get("voltage")?.values ?? [];
  const currentSeries = byName.get("current");
  const current = currentSeries?.values ?? [];
  const time = byName.get("time")?.values ?? voltage.map((_, i) => i);
  const sweepSign = byName.get("sweep_sign")?.values ?? voltage.map(() => 1);
  const meta = dataset.metadata ?? {};
  const warnings = Array.isArray(meta.warnings)
    ? meta.warnings.filter((w): w is string => typeof w === "string")
    : [];
  return {
    voltage,
    current,
    time,
    sweepSign,
    inputIsJ: Boolean(meta.input_is_current_density),
    inputJUnit: typeof meta.input_j_unit === "string" ? meta.input_j_unit : "mA/cm²",
    warnings,
    saturationDetected: Boolean(meta.saturation_detected),
    nSaturatedPoints: typeof meta.n_saturated_points === "number" ? meta.n_saturated_points : 0,
  };
}

export function formatSci(value: number | null | undefined, digits = 3): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  const abs = Math.abs(value);
  if (abs === 0) return "0";
  if (abs >= 0.01 && abs < 1e4) {
    return value.toFixed(Math.min(digits, 4));
  }
  return value.toExponential(Math.max(1, digits - 1));
}

export function formatFixed(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  return value.toFixed(digits);
}

export function formatOhms(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  const abs = Math.abs(value);
  if (abs >= 1e9) return `${(value / 1e9).toFixed(3)} GΩ`;
  if (abs >= 1e6) return `${(value / 1e6).toFixed(3)} MΩ`;
  if (abs >= 1e3) return `${(value / 1e3).toFixed(3)} kΩ`;
  return `${value.toFixed(2)} Ω`;
}

export function buildIvCsvExport(
  datasets: ScientificDataset[],
  config: IvPluginConfig,
  linearMap: Record<string, IvLinearAnalysisResponse>,
  opvMap: Record<string, IvOpvAnalysisResponse>,
): string {
  const lines: string[] = [];
  if (config.analysisMode === "opv") {
    lines.push(
      "Serie,Condicao,Jsc (mA/cm2),Voc (V),Vmp (V),Jmp (mA/cm2),Pmax (mW/cm2),FF (%),PCE (%),Rs (Ohm*cm2),Rsh (Ohm*cm2),Outliers_Mascarados",
    );
    for (const ds of datasets) {
      const pv = opvMap[ds.id];
      if (!pv) continue;
      const m = pv.metrics;
      const masked = ds.outlier_mask.filter(Boolean).length;
      lines.push(
        [
          `"${ds.name.replace(/"/g, '""')}"`,
          `"${pv.condition}"`,
          m.j_sc_ma_cm2 ?? "",
          m.v_oc_v ?? "",
          m.v_mp_v ?? "",
          m.j_mp_ma_cm2 ?? "",
          m.p_max_mw_cm2 ?? "",
          m.ff_pct ?? "",
          m.pce_pct ?? "",
          m.r_s_ohm_cm2 ?? "",
          m.r_sh_ohm_cm2 ?? "",
          masked,
        ].join(","),
      );
    }
  } else {
    lines.push(
      "Serie,R (Ohm),G (S),R2,Intercepto (A),RMSE (A),Sigma (S/m),Area_Histerese (W),Razao_Retificacao (adim),Pontos_Ajuste,Outliers_Mascarados",
    );
    for (const ds of datasets) {
      const lin = linearMap[ds.id];
      if (!lin) continue;
      const o = lin.ohmic;
      const masked = ds.outlier_mask.filter(Boolean).length;
      lines.push(
        [
          `"${ds.name.replace(/"/g, '""')}"`,
          o.r_ohms ?? "",
          o.conductance_s ?? "",
          o.r2 ?? "",
          o.intercept_a ?? "",
          o.rmse_a ?? "",
          o.sigma_sm ?? "",
          lin.hysteresis.area_histerese_w ?? "",
          lin.rectification.ratio ?? "",
          o.n_points,
          masked,
        ].join(","),
      );
    }
  }
  return `${lines.join("\n")}\n`;
}

export interface IvRuntimeState {
  linearResults: Record<string, IvLinearAnalysisResponse>;
  opvResults: Record<string, IvOpvAnalysisResponse>;
  analyzing: boolean;
  error: string | null;
  setResults: (
    linearResults: Record<string, IvLinearAnalysisResponse>,
    opvResults: Record<string, IvOpvAnalysisResponse>,
  ) => void;
  setLinearResults: (linearResults: Record<string, IvLinearAnalysisResponse>) => void;
  setOpvResults: (opvResults: Record<string, IvOpvAnalysisResponse>) => void;
  setAnalyzing: (analyzing: boolean) => void;
  setError: (error: string | null) => void;
  reset: () => void;
}

export const useIvRuntimeStore = create<IvRuntimeState>((set) => ({
  linearResults: {},
  opvResults: {},
  analyzing: false,
  error: null,
  setResults: (linearResults, opvResults) => set({ linearResults, opvResults, error: null }),
  setLinearResults: (linearResults) => set({ linearResults, error: null }),
  setOpvResults: (opvResults) => set({ opvResults, error: null }),
  setAnalyzing: (analyzing) => set({ analyzing }),
  setError: (error) => set({ error }),
  reset: () => set({ linearResults: {}, opvResults: {}, analyzing: false, error: null }),
}));
