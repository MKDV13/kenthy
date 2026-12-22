export type RequestId = string | number;

export interface RpcErrorObject {
  code: number;
  message: string;
  data?: unknown;
}

export interface RpcProgressParams {
  request_id: RequestId;
  percent: number;
  message: string;
  stage?: string;
}

export interface PluginActionManifest {
  name: string;
  label: string;
  description: string;
  supports_progress?: boolean;
  supports_cancel?: boolean;
}

export interface PluginCapabilities {
  import: boolean;
  export: boolean;
  fit: boolean;
  batch: boolean;
  streaming?: boolean;
}

export interface PluginManifest {
  id: string;
  name: string;
  version: string;
  icon: string;
  order: number;
  description: string;
  extensions: string[];
  actions: PluginActionManifest[];
  capabilities: PluginCapabilities;
}

export interface PluginErrorRecord {
  plugin_dir: string;
  error: string;
}

export interface ListPluginsResponse {
  plugins: PluginManifest[];
  plugin_errors: PluginErrorRecord[];
}

export interface DatasetSeries {
  name: string;
  label: string;
  unit: string;
  values: number[];
  uncertainty?: number[];
}

export interface ScientificDataset {
  id: string;
  name: string;
  plugin_id: string;
  source_file?: string | null;
  series: DatasetSeries[];
  outlier_mask: boolean[];
  metadata: Record<string, unknown>;
  created_at: string;
}

export type PlotPresetId =
  | "origin_publication"
  | "presentation"
  | "compact_paper"
  | "acs_single"
  | "acs_double"
  | "nature_single"
  | "abnt_thesis";
export type PlotPaletteId = "okabe_ito" | "paul_tol" | "classic_lab" | "grayscale_pub";
export type PlotExportFormat = "PNG" | "SVG" | "PDF";
export type PlotExportDpi = 150 | 300 | 600;
export type PlotLegendLoc =
  | "best"
  | "upper left"
  | "upper right"
  | "lower left"
  | "lower right"
  | "outside_right"
  | "outside_top"
  | "outside_bottom"
  | "hidden"
  | "none";

export interface GlobalPlotStyle {
  preset: PlotPresetId;
  palette: PlotPaletteId;
  dpi: PlotExportDpi;
  format: PlotExportFormat;
  grid: boolean;
  ticks_in: boolean;
  minor_ticks: boolean;
  box_frame: boolean;
  decimal_comma: boolean;
  legend_loc: PlotLegendLoc;
  font_family: string;
  font_size: number;
  line_width: number;
  marker_size: number;
  spine_width: number;
  figure_width_in: number;
  figure_height_in: number;
}

export interface KthProject {
  schema_version: "1.0.0";
  app_version: string;
  name: string;
  active_plugin: string | null;
  datasets: ScientificDataset[];
  workspace_state: Record<string, unknown>;
  plot_style?: GlobalPlotStyle;
  created_at: string;
  updated_at: string;
}

export interface AppInfo {
  name: string;
  version: string;
  tauri_version: string;
  os: string;
  arch: string;
  data_dir: string;
  logs_dir: string;
  sidecar_running: boolean;
}

export interface EngineHealth {
  status: string;
  engine_version: string;
  python_version: string;
  pid: number;
  uptime_ms: number;
  plugins_loaded: number;
  plugin_errors: PluginErrorRecord[];
}

export interface HealthResponse {
  health: EngineHealth;
  latency_ms: number;
}

export type EngineConnectionStatus = "connecting" | "connected" | "offline";
export type ThemeMode = "dark" | "light";

export interface ActiveTask {
  requestId: string;
  label: string;
  percent: number;
  message: string;
  stage?: string;
  cancelling: boolean;
  startedAtMs: number;
}

export interface PluginTaskOptions {
  label?: string;
  initialMessage?: string;
  timeoutMs?: number;
}

export interface DemoOutcome {
  status: "completed" | "cancelled" | "error";
  message: string;
  timestamp: string;
}

export interface WorkbenchToast {
  id: string;
  level: "info" | "success" | "warning" | "error";
  message: string;
}
