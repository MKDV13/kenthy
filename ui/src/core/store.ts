import { create } from "zustand";
import { uiPluginRegistry } from "../plugins/registry";
import { getBridge } from "./bridge";
import type {
  ActiveTask,
  AppInfo,
  DemoOutcome,
  EngineConnectionStatus,
  EngineHealth,
  KthProject,
  PluginErrorRecord,
  PluginManifest,
  RpcProgressParams,
  ThemeMode,
  WorkbenchToast,
} from "./types";

const MAX_HISTORY_ENTRIES = 50;
const APP_VERSION = "0.1.0";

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

function formatError(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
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
      get().pushToast("error", `Falha ao obter metadados do app: ${formatError(error)}`);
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
        engineError: formatError(error),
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
      const msg = formatError(error);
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
      get().pushToast("warning", `Falha ao listar plugins: ${formatError(error)}`);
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
      const loaded = await bridge.loadProjectFile(selected);
      const nextActive =
        loaded.active_plugin &&
        (uiPluginRegistry.has(loaded.active_plugin) ||
          get().plugins.some((p) => p.id === loaded.active_plugin))
          ? loaded.active_plugin
          : get().activeViewId;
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
      get().pushToast("error", `Erro ao abrir projeto .kth: ${formatError(error)}`);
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
        targetPath = await bridge.pickSaveProjectPath(`${slug || "kenthy-project"}.kth`);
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
      get().pushToast("error", `Erro ao salvar projeto .kth: ${formatError(error)}`);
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
      const msg = formatError(error);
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
      get().pushToast("error", `Falha ao enviar cancelamento: ${formatError(error)}`);
    }
  },

  async openLogs() {
    const bridge = getBridge();
    try {
      const dir = await bridge.openLogsDir();
      get().pushToast("info", `Pasta de logs aberta: ${dir}`);
    } catch (error) {
      get().pushToast("error", `Não foi possível abrir pasta de logs: ${formatError(error)}`);
    }
  },
}));
