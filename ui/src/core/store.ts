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
  PlotPaletteId,
  PlotPresetId,
  PluginErrorRecord,
  PluginManifest,
  RpcProgressParams,
  ThemeMode,
  WorkbenchToast,
} from "./types";

const MAX_HISTORY_ENTRIES = 50;
const APP_VERSION = "0.1.0";

export const PLOT_PALETTES: Record<PlotPaletteId, readonly string[]> = {
  okabe_ito: ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#333333"],
  paul_tol: ["#4477AA", "#EE6677", "#228833", "#CCBB44", "#66CCEE", "#AA3377", "#BBBBBB"],
  classic_lab: ["#1F1F1F", "#D62728", "#1F77B4", "#2CA02C", "#9467BD", "#FF7F0E", "#8C564B"],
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
    font_family: "sans-serif",
    font_size: 9,
    line_width: 1.2,
    marker_size: 3.0,
    spine_width: 0.95,
    figure_width_in: 3.5,
    figure_height_in: 2.7,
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
  return {
    preset: presetId,
    palette,
    dpi,
    format,
    grid: typeof input.grid === "boolean" ? input.grid : base.grid,
    ticks_in: typeof input.ticks_in === "boolean" ? input.ticks_in : base.ticks_in,
    minor_ticks: typeof input.minor_ticks === "boolean" ? input.minor_ticks : base.minor_ticks,
    box_frame: typeof input.box_frame === "boolean" ? input.box_frame : base.box_frame,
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
  applyPlotPreset: (preset: PlotPresetId) => void;
  updatePlotStyle: (patch: Partial<GlobalPlotStyle>) => void;
  undo: () => void;
  redo: () => void;
  canUndo: () => boolean;
  canRedo: () => boolean;

  newProject: (name?: string) => void;
  openProject: () => Promise<void>;
  saveProject: (saveAs?: boolean) => Promise<void>;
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
    get().updateProject((draft) => ({
      ...draft,
      active_plugin: activePlugin,
    }));
    set({ activeViewId: viewId });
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
