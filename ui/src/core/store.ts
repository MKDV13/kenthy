import { create } from "zustand";
import { uiPluginRegistry } from "../plugins/registry";
import { getBridge } from "./bridge";
import { formatWorkbenchError } from "./errors";
import type {
  ActiveTask,
  AppInfo,
  DemoOutcome,
  EngineConnectionStatus,
  EngineHealth,
  GlobalPlotStyle,
  KthProject,
  PlotExportFormat,
  PlotLegendLoc,
  PlotPaletteId,
  PlotPresetId,
  PluginErrorRecord,
  PluginManifest,
  PluginTaskOptions,
  RpcProgressParams,
  ThemeMode,
  WorkbenchToast,
} from "./types";

const MAX_HISTORY_ENTRIES = 50;
const APP_VERSION = "0.1.0";

export const SUPPORTED_LEGEND_LOCS: readonly PlotLegendLoc[] = [
  "best",
  "upper left",
  "upper right",
  "lower left",
  "lower right",
  "outside_right",
  "outside_top",
  "outside_bottom",
  "hidden",
  "none",
];

export const PLOT_PALETTES: Record<PlotPaletteId, readonly string[]> = {
  okabe_ito: ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#333333"],
  paul_tol: ["#4477AA", "#EE6677", "#228833", "#CCBB44", "#66CCEE", "#AA3377", "#BBBBBB"],
  classic_lab: ["#1F1F1F", "#D62728", "#1F77B4", "#2CA02C", "#9467BD", "#FF7F0E", "#8C564B"],
  grayscale_pub: ["#111111", "#444444", "#737373", "#969696", "#2B2B2B", "#5E5E5E", "#BDBDBD"],
};

export const PLOT_STYLE_PRESETS: Record<PlotPresetId, GlobalPlotStyle> = {
  origin_publication: {
    preset: "origin_publication",
    palette: "okabe_ito",
    dpi: 300,
    format: "PNG",
    grid: false,
    ticks_in: true,
    minor_ticks: true,
    box_frame: true,
    decimal_comma: false,
    legend_loc: "best",
    font_family: "sans-serif",
    font_size: 11,
    line_width: 1.5,
    marker_size: 3.8,
    spine_width: 1.1,
    figure_width_in: 7.2,
    figure_height_in: 5.0,
  },
  presentation: {
    preset: "presentation",
    palette: "okabe_ito",
    dpi: 300,
    format: "PNG",
    grid: true,
    ticks_in: true,
    minor_ticks: false,
    box_frame: true,
    decimal_comma: false,
    legend_loc: "best",
    font_family: "sans-serif",
    font_size: 13.5,
    line_width: 2.2,
    marker_size: 5.2,
    spine_width: 1.4,
    figure_width_in: 8.6,
    figure_height_in: 5.4,
  },
  compact_paper: {
    preset: "compact_paper",
    palette: "paul_tol",
    dpi: 600,
    format: "SVG",
    grid: false,
    ticks_in: true,
    minor_ticks: true,
    box_frame: true,
    decimal_comma: false,
    legend_loc: "best",
    font_family: "sans-serif",
    font_size: 9,
    line_width: 1.2,
    marker_size: 3.0,
    spine_width: 0.95,
    figure_width_in: 3.5,
    figure_height_in: 2.7,
  },
  acs_single: {
    preset: "acs_single",
    palette: "okabe_ito",
    dpi: 600,
    format: "SVG",
    grid: false,
    ticks_in: true,
    minor_ticks: true,
    box_frame: true,
    decimal_comma: false,
    legend_loc: "best",
    font_family: "sans-serif",
    font_size: 8.5,
    line_width: 1.1,
    marker_size: 2.8,
    spine_width: 0.85,
    figure_width_in: 3.33,
    figure_height_in: 2.5,
  },
  acs_double: {
    preset: "acs_double",
    palette: "okabe_ito",
    dpi: 600,
    format: "SVG",
    grid: false,
    ticks_in: true,
    minor_ticks: true,
    box_frame: true,
    decimal_comma: false,
    legend_loc: "best",
    font_family: "sans-serif",
    font_size: 10.0,
    line_width: 1.35,
    marker_size: 3.4,
    spine_width: 1.0,
    figure_width_in: 7.0,
    figure_height_in: 4.4,
  },
  nature_single: {
    preset: "nature_single",
    palette: "paul_tol",
    dpi: 600,
    format: "PDF",
    grid: false,
    ticks_in: true,
    minor_ticks: true,
    box_frame: true,
    decimal_comma: false,
    legend_loc: "best",
    font_family: "sans-serif",
    font_size: 8.0,
    line_width: 1.0,
    marker_size: 2.6,
    spine_width: 0.8,
    figure_width_in: 3.5,
    figure_height_in: 2.6,
  },
  abnt_thesis: {
    preset: "abnt_thesis",
    palette: "classic_lab",
    dpi: 300,
    format: "PNG",
    grid: false,
    ticks_in: true,
    minor_ticks: true,
    box_frame: true,
    decimal_comma: true,
    legend_loc: "outside_top",
    font_family: "serif",
    font_size: 11.0,
    line_width: 1.5,
    marker_size: 3.8,
    spine_width: 1.0,
    figure_width_in: 6.3,
    figure_height_in: 4.2,
  },
};

export const DEFAULT_PLOT_STYLE: GlobalPlotStyle = {
  ...PLOT_STYLE_PRESETS.origin_publication,
};

function clampFinite(value: unknown, fallback: number, min: number, max: number): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return fallback;
  }
  return Math.max(min, Math.min(max, value));
}

export function normalizePlotStyle(raw?: Partial<GlobalPlotStyle> | null): GlobalPlotStyle {
  const input = raw && typeof raw === "object" ? raw : {};
  const presetId: PlotPresetId =
    input.preset && input.preset in PLOT_STYLE_PRESETS ? input.preset : "origin_publication";
  const base = PLOT_STYLE_PRESETS[presetId];
  const palette: PlotPaletteId =
    input.palette && input.palette in PLOT_PALETTES ? input.palette : base.palette;
  const format: PlotExportFormat =
    input.format === "PNG" || input.format === "SVG" || input.format === "PDF"
      ? input.format
      : base.format;
  const dpi = input.dpi === 150 || input.dpi === 300 || input.dpi === 600
    ? input.dpi
    : base.dpi;
  const legendLoc: PlotLegendLoc =
    typeof input.legend_loc === "string" &&
    SUPPORTED_LEGEND_LOCS.includes(input.legend_loc as PlotLegendLoc)
      ? (input.legend_loc as PlotLegendLoc)
      : base.legend_loc;
  return {
    preset: presetId,
    palette,
    dpi,
    format,
    grid: typeof input.grid === "boolean" ? input.grid : base.grid,
    ticks_in: typeof input.ticks_in === "boolean" ? input.ticks_in : base.ticks_in,
    minor_ticks: typeof input.minor_ticks === "boolean" ? input.minor_ticks : base.minor_ticks,
    box_frame: typeof input.box_frame === "boolean" ? input.box_frame : base.box_frame,
    decimal_comma:
      typeof input.decimal_comma === "boolean" ? input.decimal_comma : base.decimal_comma,
    legend_loc: legendLoc,
    font_family:
      typeof input.font_family === "string" && input.font_family.trim().length > 0
        ? input.font_family.trim()
        : base.font_family,
    font_size: clampFinite(input.font_size, base.font_size, 6, 36),
    line_width: clampFinite(input.line_width, base.line_width, 0.4, 6.0),
    marker_size: clampFinite(input.marker_size, base.marker_size, 1.0, 16.0),
    spine_width: clampFinite(input.spine_width, base.spine_width, 0.4, 4.0),
    figure_width_in: clampFinite(input.figure_width_in, base.figure_width_in, 2.0, 24.0),
    figure_height_in: clampFinite(input.figure_height_in, base.figure_height_in, 2.0, 24.0),
  };
}

export function createEmptyProject(name = "Novo Projeto"): KthProject {
  const now = new Date().toISOString();
  return {
    schema_version: "1.0.0",
    app_version: APP_VERSION,
    name,
    active_plugin: null,
    datasets: [],
    workspace_state: {
      active_view: "workbench",
    },
    plot_style: { ...DEFAULT_PLOT_STYLE },
    created_at: now,
    updated_at: now,
  };
}

function makeId(prefix: string): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

function cloneProject(project: KthProject): KthProject {
  return JSON.parse(JSON.stringify(project)) as KthProject;
}

function getFileExtension(filename: string): string | null {
  const base = filename.split(/[\\/]/).pop() ?? filename;
  const dot = base.lastIndexOf(".");
  if (dot <= 0 || dot === base.length - 1) {
    return null;
  }
  return base.slice(dot).toLowerCase();
}

export function resolvePluginForFile(
  filename: string,
  plugins: PluginManifest[],
  activeViewId: string,
): PluginManifest | null {
  const ext = getFileExtension(filename);
  if (!ext) {
    return null;
  }
  if (activeViewId !== "workbench") {
    const active = plugins.find((p) => p.id === activeViewId);
    if (
      active?.capabilities.import &&
      active.extensions.some((e) => e.toLowerCase() === ext)
    ) {
      return active;
    }
  }
  return (
    plugins.find(
      (p) =>
        p.capabilities.import &&
        p.extensions.some((e) => e.toLowerCase() === ext),
    ) ?? null
  );
}

export function getActiveDatasetId(
  project: KthProject,
  pluginId?: string | null,
): string | null {
  const ids = new Set(project.datasets.map((d) => d.id));
  if (pluginId) {
    const pluginState = project.workspace_state[pluginId];
    if (pluginState && typeof pluginState === "object") {
      const candidate = (pluginState as Record<string, unknown>).activeDatasetId;
      if (typeof candidate === "string" && ids.has(candidate)) {
        return candidate;
      }
    }
  }
  const globalCandidate = project.workspace_state.active_dataset_id;
  if (typeof globalCandidate === "string" && ids.has(globalCandidate)) {
    return globalCandidate;
  }
  if (pluginId) {
    return project.datasets.find((d) => d.plugin_id === pluginId)?.id ?? null;
  }
  return null;
}

function confirmDiscardUnsavedChanges(isDirty: boolean, actionText: string): boolean {
  if (!isDirty) {
    return true;
  }
  if (typeof globalThis.confirm === "function") {
    return globalThis.confirm(
      `Existem alterações não salvas no projeto atual. Deseja descartá-las e ${actionText}?`,
    );
  }
  return true;
}

let unlistenProgress: (() => void) | null = null;

export interface WorkbenchState {
  theme: ThemeMode;
  appInfo: AppInfo | null;
  engineStatus: EngineConnectionStatus;
  engineHealth: EngineHealth | null;
  engineLatencyMs: number | null;
  engineError: string | null;
  plugins: PluginManifest[];
  pluginErrors: PluginErrorRecord[];
  activeViewId: string;
  project: KthProject;
  projectPath: string | null;
  isDirty: boolean;
  past: KthProject[];
  future: KthProject[];
  tasks: Record<string, ActiveTask>;
  lastDemoOutcome: DemoOutcome | null;
  leftWidth: number;
  rightWidth: number;
  toasts: WorkbenchToast[];

  setTheme: (theme: ThemeMode) => void;
  toggleTheme: () => void;
  setActiveView: (viewId: string) => void;
  setPanelWidths: (leftWidth: number, rightWidth: number) => void;
  pushToast: (level: WorkbenchToast["level"], message: string) => void;
  dismissToast: (id: string) => void;

  initialize: () => Promise<void>;
  refreshEngineHealth: () => Promise<void>;
  restartEngine: () => Promise<void>;
  refreshPlugins: () => Promise<void>;
  applyProgressEvent: (event: RpcProgressParams) => void;

  updateProject: (updater: (draft: KthProject) => KthProject) => void;
  selectDataset: (datasetId: string) => void;
  renameDataset: (datasetId: string, newName: string) => void;
  removeDataset: (datasetId: string) => void;
  applyPlotPreset: (preset: PlotPresetId) => void;
  updatePlotStyle: (patch: Partial<GlobalPlotStyle>) => void;
  undo: () => void;
  redo: () => void;
  canUndo: () => boolean;
  canRedo: () => boolean;

  newProject: (name?: string) => void;
  openProject: () => Promise<void>;
  saveProject: (saveAs?: boolean) => Promise<void>;
  invokePluginTask: <T extends Record<string, unknown> = Record<string, unknown>>(
    pluginId: string,
    action: string,
    params?: Record<string, unknown>,
    options?: PluginTaskOptions,
  ) => Promise<T>;
  startDemoProgress: (steps?: number, stepDelayMs?: number) => Promise<void>;
  cancelTask: (requestId: string) => Promise<void>;
  openLogs: () => Promise<void>;
}

export const useWorkbenchStore = create<WorkbenchState>((set, get) => ({
  theme: "dark",
  appInfo: null,
  engineStatus: "connecting",
  engineHealth: null,
  engineLatencyMs: null,
  engineError: null,
  plugins: [],
  pluginErrors: [],
  activeViewId: "workbench",
  project: createEmptyProject(),
  projectPath: null,
  isDirty: false,
  past: [],
  future: [],
  tasks: {},
  lastDemoOutcome: null,
  leftWidth: 260,
  rightWidth: 288,
  toasts: [],

  setTheme(theme) {
    set({ theme });
    if (typeof document !== "undefined") {
      document.documentElement.dataset.theme = theme;
    }
  },

  toggleTheme() {
    const next: ThemeMode = get().theme === "dark" ? "light" : "dark";
    get().setTheme(next);
  },

  setActiveView(viewId) {
    const activePlugin = viewId === "workbench" ? null : viewId;
    if (
      get().activeViewId === viewId &&
      get().project.active_plugin === activePlugin
    ) {
      return;
    }
    set((state) => ({
      activeViewId: viewId,
      project: {
        ...state.project,
        active_plugin: activePlugin,
      },
    }));
  },

  setPanelWidths(leftWidth, rightWidth) {
    set({
      leftWidth: Math.min(460, Math.max(180, Math.round(leftWidth))),
      rightWidth: Math.min(480, Math.max(200, Math.round(rightWidth))),
    });
  },

  pushToast(level, message) {
    const id = makeId("toast");
    set((state) => ({
      toasts: [...state.toasts.slice(-3), { id, level, message }],
    }));
  },

  dismissToast(id) {
    set((state) => ({
      toasts: state.toasts.filter((t) => t.id !== id),
    }));
  },

  async initialize() {
    const bridge = getBridge();
    if (typeof document !== "undefined") {
      document.documentElement.dataset.theme = get().theme;
    }

    if (unlistenProgress !== null) {
      unlistenProgress();
      unlistenProgress = null;
    }
    unlistenProgress = await bridge.subscribeRpcProgress((event) => {
      get().applyProgressEvent(event);
    });

    try {
      const appInfo = await bridge.getAppInfo();
      set({ appInfo });
    } catch (error) {
      get().pushToast("error", `Falha ao obter metadados do app: ${formatWorkbenchError(error)}`);
    }

    if (!bridge.isNative()) {
      set({
        engineStatus: "offline",
        engineError: "Preview web sem runtime Tauri conectado.",
        plugins: uiPluginRegistry.listFallbackManifests(),
      });
      return;
    }

    await Promise.all([get().refreshEngineHealth(), get().refreshPlugins()]);
  },

  async refreshEngineHealth() {
    const bridge = getBridge();
    set({ engineStatus: "connecting", engineError: null });
    try {
      const response = await bridge.engineHealth();
      set({
        engineStatus: "connected",
        engineHealth: response.health,
        engineLatencyMs: response.latency_ms,
        engineError: null,
        pluginErrors: response.health.plugin_errors,
      });
    } catch (error) {
      set({
        engineStatus: "offline",
        engineLatencyMs: null,
        engineError: formatWorkbenchError(error),
      });
    }
  },

  async restartEngine() {
    const bridge = getBridge();
    set({ engineStatus: "connecting", engineError: null });
    try {
      const response = await bridge.engineRestart();
      set({
        engineStatus: "connected",
        engineHealth: response.health,
        engineLatencyMs: response.latency_ms,
        engineError: null,
        pluginErrors: response.health.plugin_errors,
      });
      await get().refreshPlugins();
      get().pushToast("success", "Motor Python reiniciado com sucesso.");
    } catch (error) {
      const msg = formatWorkbenchError(error);
      set({
        engineStatus: "offline",
        engineLatencyMs: null,
        engineError: msg,
      });
      get().pushToast("error", `Falha ao reiniciar motor: ${msg}`);
    }
  },

  async refreshPlugins() {
    const bridge = getBridge();
    try {
      const res = await bridge.listPlugins();
      set({
        plugins: res.plugins,
        pluginErrors: res.plugin_errors,
      });
    } catch (error) {
      get().pushToast("warning", `Falha ao listar plugins: ${formatWorkbenchError(error)}`);
    }
  },

  applyProgressEvent(event) {
    const requestId = String(event.request_id);
    set((state) => {
      const existing = state.tasks[requestId];
      if (!existing) {
        return state;
      }
      return {
        tasks: {
          ...state.tasks,
          [requestId]: {
            ...existing,
            percent: Math.min(100, Math.max(0, event.percent)),
            message: event.message,
            stage: event.stage,
          },
        },
      };
    });
  },

  updateProject(updater) {
    const current = get().project;
    const nextRaw = updater(cloneProject(current));
    const next: KthProject = {
      ...nextRaw,
      updated_at: new Date().toISOString(),
    };
    set((state) => ({
      project: next,
      isDirty: true,
      past: [...state.past.slice(-(MAX_HISTORY_ENTRIES - 1)), cloneProject(current)],
      future: [],
    }));
  },

  selectDataset(datasetId) {
    const target = get().project.datasets.find((ds) => ds.id === datasetId);
    if (!target) {
      return;
    }
    set((state) => {
      const existingPluginState = state.project.workspace_state[target.plugin_id];
      const pluginStateObj =
        existingPluginState && typeof existingPluginState === "object"
          ? { ...(existingPluginState as Record<string, unknown>) }
          : {};
      return {
        activeViewId: target.plugin_id,
        project: {
          ...state.project,
          active_plugin: target.plugin_id,
          workspace_state: {
            ...state.project.workspace_state,
            active_dataset_id: target.id,
            [target.plugin_id]: {
              ...pluginStateObj,
              activeDatasetId: target.id,
            },
          },
        },
      };
    });
  },

  renameDataset(datasetId, newName) {
    const trimmed = newName.trim();
    if (!trimmed) {
      return;
    }
    const existing = get().project.datasets.find((ds) => ds.id === datasetId);
    if (!existing || existing.name === trimmed) {
      return;
    }
    const oldName = existing.name;
    get().updateProject((draft) => {
      const nextWorkspace = { ...draft.workspace_state };
      const pluginState = nextWorkspace[existing.plugin_id];
      if (pluginState && typeof pluginState === "object") {
        const pluginObj = { ...(pluginState as Record<string, unknown>) };
        const styles = pluginObj.seriesStyles;
        if (styles && typeof styles === "object") {
          const stylesMap = { ...(styles as Record<string, Record<string, unknown>>) };
          const dsStyle = stylesMap[datasetId];
          if (dsStyle && dsStyle.label === oldName) {
            stylesMap[datasetId] = { ...dsStyle, label: trimmed };
            pluginObj.seriesStyles = stylesMap;
            nextWorkspace[existing.plugin_id] = pluginObj;
          }
        }
      }
      return {
        ...draft,
        datasets: draft.datasets.map((ds) =>
          ds.id === datasetId ? { ...ds, name: trimmed } : ds,
        ),
        workspace_state: nextWorkspace,
      };
    });
  },

  removeDataset(datasetId) {
    const existing = get().project.datasets.find((ds) => ds.id === datasetId);
    if (!existing) {
      return;
    }
    get().updateProject((draft) => {
      const remaining = draft.datasets.filter((ds) => ds.id !== datasetId);
      const nextSamePlugin = remaining.find((ds) => ds.plugin_id === existing.plugin_id);
      const nextWorkspace: Record<string, unknown> = { ...draft.workspace_state };
      if (nextWorkspace.active_dataset_id === datasetId) {
        nextWorkspace.active_dataset_id = nextSamePlugin?.id ?? remaining[0]?.id ?? null;
      }
      const pluginState = nextWorkspace[existing.plugin_id];
      if (pluginState && typeof pluginState === "object") {
        const pluginObj = { ...(pluginState as Record<string, unknown>) };
        if (pluginObj.activeDatasetId === datasetId) {
          pluginObj.activeDatasetId = nextSamePlugin?.id ?? null;
        }
        const styles = pluginObj.seriesStyles;
        if (styles && typeof styles === "object" && datasetId in styles) {
          const stylesCopy = { ...(styles as Record<string, unknown>) };
          delete stylesCopy[datasetId];
          pluginObj.seriesStyles = stylesCopy;
        }
        nextWorkspace[existing.plugin_id] = pluginObj;
      }
      return {
        ...draft,
        datasets: remaining,
        workspace_state: nextWorkspace,
      };
    });
  },

  applyPlotPreset(preset) {
    const base = PLOT_STYLE_PRESETS[preset];
    get().updateProject((draft) => ({
      ...draft,
      plot_style: { ...base },
    }));
  },

  updatePlotStyle(patch) {
    get().updateProject((draft) => {
      const current = normalizePlotStyle(draft.plot_style);
      const next = normalizePlotStyle({ ...current, ...patch });
      return {
        ...draft,
        plot_style: next,
      };
    });
  },

  undo() {
    const { past, project, future } = get();
    const previous = past[past.length - 1];
    if (!previous) {
      return;
    }
    set({
      project: cloneProject(previous),
      past: past.slice(0, -1),
      future: [cloneProject(project), ...future.slice(0, MAX_HISTORY_ENTRIES - 1)],
      isDirty: true,
    });
  },

  redo() {
    const { past, project, future } = get();
    const next = future[0];
    if (!next) {
      return;
    }
    set({
      project: cloneProject(next),
      past: [...past.slice(-(MAX_HISTORY_ENTRIES - 1)), cloneProject(project)],
      future: future.slice(1),
      isDirty: true,
    });
  },

  canUndo() {
    return get().past.length > 0;
  },

  canRedo() {
    return get().future.length > 0;
  },

  newProject(name = "Novo Projeto") {
    if (!confirmDiscardUnsavedChanges(get().isDirty, "criar um novo projeto")) {
      return;
    }
    set({
      project: createEmptyProject(name),
      projectPath: null,
      isDirty: false,
      past: [],
      future: [],
      activeViewId: "workbench",
    });
    get().pushToast("info", `Projeto "${name}" criado.`);
  },

  async openProject() {
    if (!confirmDiscardUnsavedChanges(get().isDirty, "abrir outro projeto")) {
      return;
    }
    const bridge = getBridge();
    try {
      const selected = await bridge.pickOpenProjectPath();
      if (!selected) {
        return;
      }
      const loadedRaw = await bridge.loadProjectFile(selected);
      const loaded: KthProject = {
        ...loadedRaw,
        plot_style: normalizePlotStyle(loadedRaw.plot_style),
      };
      const nextActive =
        loaded.active_plugin &&
        (uiPluginRegistry.has(loaded.active_plugin) ||
          get().plugins.some((p) => p.id === loaded.active_plugin))
          ? loaded.active_plugin
          : "workbench";
      set({
        project: loaded,
        projectPath: selected,
        activeViewId: nextActive,
        isDirty: false,
        past: [],
        future: [],
      });
      get().pushToast("success", `Projeto aberto: ${loaded.name}`);
    } catch (error) {
      get().pushToast("error", `Erro ao abrir projeto .kenthy: ${formatWorkbenchError(error)}`);
    }
  },

  async saveProject(saveAs = false) {
    const bridge = getBridge();
    const { project, projectPath } = get();
    try {
      let targetPath = saveAs ? null : projectPath;
      if (!targetPath) {
        const slug = project.name
          .toLowerCase()
          .replace(/[^a-z0-9]+/g, "-")
          .replace(/^-|-$/g, "");
        targetPath = await bridge.pickSaveProjectPath(`${slug || "kenthy-project"}.kenthy`);
      }
      if (!targetPath) {
        return;
      }
      const payload: KthProject = {
        ...project,
        updated_at: new Date().toISOString(),
      };
      await bridge.saveProjectFile(targetPath, payload);
      set({
        project: payload,
        projectPath: targetPath,
        isDirty: false,
      });
      get().pushToast("success", `Projeto salvo em ${targetPath}`);
    } catch (error) {
      get().pushToast("error", `Erro ao salvar projeto .kenthy: ${formatWorkbenchError(error)}`);
    }
  },

  async invokePluginTask<T extends Record<string, unknown> = Record<string, unknown>>(
    pluginId: string,
    action: string,
    params: Record<string, unknown> = {},
    options: PluginTaskOptions = {},
  ): Promise<T> {
    const bridge = getBridge();
    const requestId = makeId(`${pluginId}-${action}`);
    const task: ActiveTask = {
      requestId,
      label: options.label ?? `${pluginId}.${action}`,
      percent: 0,
      message: options.initialMessage ?? `Executando ${pluginId}.${action}...`,
      stage: "init",
      cancelling: false,
      startedAtMs: Date.now(),
    };

    set((state) => ({
      tasks: { ...state.tasks, [requestId]: task },
    }));

    try {
      const result = await bridge.invokePlugin(
        pluginId,
        action,
        params,
        requestId,
        options.timeoutMs,
      );
      return result as T;
    } finally {
      set((state) => {
        const remaining = { ...state.tasks };
        delete remaining[requestId];
        return { tasks: remaining };
      });
    }
  },

  async startDemoProgress(steps = 30, stepDelayMs = 120) {
    const bridge = getBridge();
    const requestId = makeId("demo");
    const task: ActiveTask = {
      requestId,
      label: "Streaming Diagnóstico",
      percent: 0,
      message: "Iniciando stream JSON-RPC...",
      stage: "init",
      cancelling: false,
      startedAtMs: Date.now(),
    };

    set((state) => ({
      tasks: { ...state.tasks, [requestId]: task },
      lastDemoOutcome: null,
    }));

    try {
      const result = await bridge.runDemoProgress(requestId, steps, stepDelayMs);
      const elapsed = typeof result.elapsed_ms === "number" ? `${result.elapsed_ms} ms` : "ok";
      set((state) => {
        const remaining = { ...state.tasks };
        delete remaining[requestId];
        return {
          tasks: remaining,
          lastDemoOutcome: {
            status: "completed",
            message: `Stream concluído (${steps} etapas em ${elapsed}).`,
            timestamp: new Date().toISOString(),
          },
        };
      });
      get().pushToast("success", "Teste de streaming concluído com sucesso.");
    } catch (error) {
      const msg = formatWorkbenchError(error);
      const cancelled = msg.includes("-32001") || msg.toLowerCase().includes("cancel");
      set((state) => {
        const remaining = { ...state.tasks };
        delete remaining[requestId];
        return {
          tasks: remaining,
          lastDemoOutcome: {
            status: cancelled ? "cancelled" : "error",
            message: cancelled ? `Stream cancelado cooperativamente (${msg}).` : msg,
            timestamp: new Date().toISOString(),
          },
        };
      });
      get().pushToast(
        cancelled ? "warning" : "error",
        cancelled ? "Stream cancelado pelo usuário." : `Erro no stream: ${msg}`,
      );
    }
  },

  async cancelTask(requestId) {
    const bridge = getBridge();
    set((state) => {
      const existing = state.tasks[requestId];
      if (!existing) {
        return state;
      }
      return {
        tasks: {
          ...state.tasks,
          [requestId]: {
            ...existing,
            cancelling: true,
            message: "Enviando system.cancel...",
          },
        },
      };
    });

    try {
      await bridge.cancelRequest(requestId);
    } catch (error) {
      get().pushToast("error", `Falha ao enviar cancelamento: ${formatWorkbenchError(error)}`);
    }
  },

  async openLogs() {
    const bridge = getBridge();
    try {
      const dir = await bridge.openLogsDir();
      get().pushToast("info", `Pasta de logs aberta: ${dir}`);
    } catch (error) {
      get().pushToast("error", `Não foi possível abrir pasta de logs: ${formatWorkbenchError(error)}`);
    }
  },
}));
