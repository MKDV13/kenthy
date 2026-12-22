import type { PluginManifest } from "../../core/types";

export type IvPlotMode = "linear" | "semilog" | "didv" | "hysteresis" | "opv";
export type IvAnalysisMode = "ohmic" | "opv";
export type IvBranchFilter = "all" | "forward" | "reverse";
export type IvVoltageUnit = "V" | "mV";
export type IvCurrentUnit = "A" | "mA" | "µA" | "nA";
export type IvLegendLoc = "best" | "upper left" | "lower right" | "outside_right" | "none";

export interface IvSeriesStyle {
  color?: string;
  visible: boolean;
  label?: string;
}

export interface ResolvedIvSeriesStyle {
  color: string;
  visible: boolean;
  label: string;
}

export interface IvPluginConfig {
  plotMode: IvPlotMode;
  analysisMode: IvAnalysisMode;
  activeDatasetId: string | null;
  vMin: number | null;
  vMax: number | null;
  branch: IvBranchFilter;
  includeIntercept: boolean;
  voltageUnit: IvVoltageUnit;
  currentUnit: IvCurrentUnit;
  useCurrentDensity: boolean;
  areaCm2: number;
  irradianceMwCm2: number;
  invertCurrent: boolean;
  geomFactor: number;
  thicknessCm: number | null;
  v0Rectification: number;
  didvSmoothWindow: number;
  legendLoc: IvLegendLoc;
  seriesStyles: Record<string, IvSeriesStyle>;
}

export interface IvOhmicResult {
  slope_a_per_v: number | null;
  conductance_s: number | null;
  intercept_a: number | null;
  r_ohms: number | null;
  r2: number | null;
  rmse_a: number | null;
  max_abs_residual_a: number | null;
  v_max_residual_v: number | null;
  non_linearity_pct: number | null;
  sigma_sm: number | null;
  sigma_s_cm: number | null;
  resistivity_ohm_m: number | null;
  resistivity_ohm_cm: number | null;
  effective_geom_factor_m_inv: number | null;
  include_intercept: boolean;
  n_points: number;
  n_masked_excluded: number;
  v_min_used: number | null;
  v_max_used: number | null;
  fit_curve: {
    voltage_v: number[];
    current_fit_a: number[];
    residuals_a: number[];
  };
}

export interface IvSemilogResult {
  voltage_v: number[];
  abs_current_a: number[];
  log10_abs_current: number[];
  n_discarded: number;
}

export interface IvRectificationResult {
  available: boolean;
  v0_v: number;
  i_pos_a: number | null;
  i_neg_a: number | null;
  ratio: number | null;
  log10_ratio: number | null;
  is_infinite: boolean;
  reason: string;
}

export interface IvDidvResult {
  voltage_v: number[];
  current_a: number[];
  current_smoothed_a: number[];
  g_diff_s: Array<number | null>;
  r_diff_ohm: Array<number | null>;
  smooth_window_used: number;
  g_diff_mean_s: number | null;
  g_diff_median_s: number | null;
  g_diff_max_s: number | null;
  g_diff_min_s: number | null;
  v_g_diff_max_v: number | null;
  r_diff_median_ohm: number | null;
  n_points: number;
}

export interface IvHysteresisResult {
  available: boolean;
  reason?: string;
  area_histerese_w: number | null;
  area_histerese_signed_w: number | null;
  max_opening_a: number | null;
  v_max_opening_v: number | null;
  max_deviation_pct: number | null;
  normalized_hysteresis_pct: number | null;
  area_histerese_w_cm2: number | null;
  max_opening_a_cm2: number | null;
  v_grid_v: number[];
  i_forward_a: number[];
  i_reverse_a: number[];
  delta_i_a: number[];
}

export interface IvLinearAnalysisResponse {
  ohmic: IvOhmicResult;
  semilog: IvSemilogResult;
  rectification: IvRectificationResult;
  didv: IvDidvResult | null;
  hysteresis: IvHysteresisResult;
}

export interface IvOpvAnalysisResponse {
  valid_pv: boolean;
  has_generated_power: boolean;
  crossed_v0: boolean;
  crossed_j0: boolean;
  condition: string;
  reason: string;
  n_masked_excluded: number;
  metrics: {
    j_0_ma_cm2: number | null;
    j_sc_ma_cm2: number | null;
    v_oc_v: number | null;
    v_mp_v: number | null;
    j_mp_ma_cm2: number | null;
    j_mp_signed_ma_cm2: number | null;
    p_max_mw_cm2: number | null;
    ff_fraction: number | null;
    ff_pct: number | null;
    pce_pct: number | null;
    r_s_ohm_cm2: number | null;
    r_sh_ohm_cm2: number | null;
    area_cm2: number | null;
    irradiance_mw_cm2: number | null;
  };
  curves: {
    voltage_v: number[];
    j_ma_cm2: number[];
    power_mw_cm2: number[];
    q4_voltage_v: number[];
    q4_power_mw_cm2: number[];
  };
}

export interface ExtractedIvSeries {
  voltage: number[];
  current: number[];
  time: number[];
  sweepSign: number[];
  inputIsJ: boolean;
  inputJUnit: string;
  warnings: string[];
  saturationDetected: boolean;
  nSaturatedPoints: number;
}

export const IV_DC_MANIFEST: PluginManifest = {
  id: "iv_dc",
  name: "Curvas I×V DC & OPV",
  version: "1.0.0",
  icon: "activity",
  order: 10,
  description:
    "Leitura universal (CSV/TXT/DAT/TSV/XLS), ajuste ôhmico com janela interativa e máscara de outliers, semi-log/retificação, dI/dV, histerese, caracterização OPV (J×V, P×V) e exportação OriginPro em 150–600 DPI.",
  extensions: [".csv", ".txt", ".dat", ".tsv", ".xls"],
  actions: [
    {
      name: "parse_files",
      label: "Importar Curvas I×V",
      description:
        "Lê arquivos .csv, .txt, .dat, .tsv ou .xls binários (Keithley 4200), detecta unidades, varredura ida/volta e saturação.",
      supports_progress: true,
      supports_cancel: true,
    },
    {
      name: "analyze_linear",
      label: "Análise Linear & Elétrica",
      description:
        "Executa ajuste ôhmico em janela [v_min, v_max] com máscara de outliers, semi-log, razão de retificação, dI/dV e histerese.",
      supports_progress: true,
      supports_cancel: true,
    },
    {
      name: "analyze_opv",
      label: "Caracterização Fotovoltaica (OPV)",
      description:
        "Normaliza J×V por área e irradiância e extrai Jsc, Voc, Vmp, Jmp, Pmax, FF, PCE, Rs e Rsh respeitando máscara de outliers.",
      supports_progress: true,
      supports_cancel: true,
    },
    {
      name: "export_figure",
      label: "Exportar Figura de Publicação",
      description:
        "Gera figura Matplotlib em estilo OriginPro (PNG, SVG ou PDF) em 150–600 DPI com eixos e unidades físicas explícitas.",
      supports_progress: true,
      supports_cancel: true,
    },
    {
      name: "batch_process",
      label: "Processamento em Lote I×V",
      description:
        "Processa em lote N arquivos ou curvas I×V (análise linear/OPV e exportação opcional de figuras) com isolamento de falhas, progresso e cancelamento cooperativo.",
      supports_progress: true,
      supports_cancel: true,
    },
  ],
  capabilities: {
    import: true,
    export: true,
    fit: true,
    batch: true,
    streaming: true,
  },
};
