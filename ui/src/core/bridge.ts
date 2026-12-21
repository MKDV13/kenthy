import type {
  AppInfo,
  HealthResponse,
  KthProject,
  ListPluginsResponse,
  RpcProgressParams,
} from "./types";

export const RPC_PROGRESS_EVENT = "kenthy://rpc-progress";

export interface FileDialogFilter {
  name: string;
  extensions: string[];
}

export interface BridgeAdapter {
  isNative(): boolean;
  getAppInfo(): Promise<AppInfo>;
  engineHealth(): Promise<HealthResponse>;
  engineRestart(): Promise<HealthResponse>;
  listPlugins(): Promise<ListPluginsResponse>;
  invokePlugin(
    pluginId: string,
    action: string,
    params?: Record<string, unknown>,
    requestId?: string,
    timeoutMs?: number,
  ): Promise<Record<string, unknown>>;
  runDemoProgress(
    requestId: string,
    steps?: number,
    stepDelayMs?: number,
  ): Promise<Record<string, unknown>>;
  cancelRequest(requestId: string): Promise<{ request_id: string; cancelled: boolean }>;
  saveProjectFile(path: string, project: KthProject): Promise<void>;
  loadProjectFile(path: string): Promise<KthProject>;
  writeTextFile(path: string, content: string): Promise<void>;
  openLogsDir(): Promise<string>;
  pickOpenProjectPath(): Promise<string | null>;
  pickSaveProjectPath(defaultName?: string): Promise<string | null>;
  pickOpenFiles(filters: FileDialogFilter[], multiple?: boolean): Promise<string[]>;
  pickSaveFile(defaultName: string, filters: FileDialogFilter[]): Promise<string | null>;
  subscribeRpcProgress(handler: (event: RpcProgressParams) => void): Promise<() => void>;
}

export function isTauriRuntime(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window === "object" &&
    "__TAURI_INTERNALS__" in window
  );
}

const UNAVAILABLE_MESSAGE =
  "Ambiente desktop Tauri não detectado. Execute o Kenthy via aplicativo nativo.";

function createFallbackAdapter(): BridgeAdapter {
  return {
    isNative: () => false,
    getAppInfo: async () => ({
      name: "Kenthy",
      version: "0.1.0",
      tauri_version: "browser-preview",
      os: "web",
      arch: "unknown",
      data_dir: "",
      logs_dir: "",
      sidecar_running: false,
    }),
    engineHealth: async () => {
      throw new Error(UNAVAILABLE_MESSAGE);
    },
    engineRestart: async () => {
      throw new Error(UNAVAILABLE_MESSAGE);
    },
    listPlugins: async () => ({ plugins: [], plugin_errors: [] }),
    invokePlugin: async () => {
      throw new Error(UNAVAILABLE_MESSAGE);
    },
    runDemoProgress: async () => {
      throw new Error(UNAVAILABLE_MESSAGE);
    },
    cancelRequest: async (requestId) => ({ request_id: requestId, cancelled: false }),
    saveProjectFile: async () => {
      throw new Error(UNAVAILABLE_MESSAGE);
    },
    loadProjectFile: async () => {
      throw new Error(UNAVAILABLE_MESSAGE);
    },
    writeTextFile: async (path, content) => {
      if (typeof document !== "undefined" && typeof URL.createObjectURL === "function") {
        const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = path.split(/[\\/]/).pop() || "export.csv";
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
        URL.revokeObjectURL(url);
        return;
      }
      throw new Error(UNAVAILABLE_MESSAGE);
    },
    openLogsDir: async () => {
      throw new Error(UNAVAILABLE_MESSAGE);
    },
    pickOpenProjectPath: async () => null,
    pickSaveProjectPath: async () => null,
    pickOpenFiles: async () => [],
    pickSaveFile: async () => null,
    subscribeRpcProgress: async () => () => undefined,
  };
}

function createTauriAdapter(): BridgeAdapter {
  return {
    isNative: () => true,
    async getAppInfo() {
      const { invoke } = await import("@tauri-apps/api/core");
      return invoke<AppInfo>("get_app_info");
    },
    async engineHealth() {
      const { invoke } = await import("@tauri-apps/api/core");
      return invoke<HealthResponse>("engine_health");
    },
    async engineRestart() {
      const { invoke } = await import("@tauri-apps/api/core");
      return invoke<HealthResponse>("engine_restart");
    },
    async listPlugins() {
      const { invoke } = await import("@tauri-apps/api/core");
      return invoke<ListPluginsResponse>("list_plugins");
    },
    async invokePlugin(pluginId, action, params = {}, requestId, timeoutMs) {
      const { invoke } = await import("@tauri-apps/api/core");
      return invoke<Record<string, unknown>>("invoke_plugin", {
        pluginId,
        action,
        params,
        requestId,
        timeoutMs,
      });
    },
    async runDemoProgress(requestId, steps = 30, stepDelayMs = 120) {
      const { invoke } = await import("@tauri-apps/api/core");
      return invoke<Record<string, unknown>>("run_demo_progress", {
        requestId,
        steps,
        stepDelayMs,
      });
    },
    async cancelRequest(requestId) {
      const { invoke } = await import("@tauri-apps/api/core");
      return invoke<{ request_id: string; cancelled: boolean }>("cancel_request", {
        requestId,
      });
    },
    async saveProjectFile(path, project) {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("save_project_file", { path, project });
    },
    async loadProjectFile(path) {
      const { invoke } = await import("@tauri-apps/api/core");
      return invoke<KthProject>("load_project_file", { path });
    },
    async writeTextFile(path, content) {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("write_text_file", { path, content });
    },
    async openLogsDir() {
      const { invoke } = await import("@tauri-apps/api/core");
      return invoke<string>("open_logs_dir");
    },
    async pickOpenProjectPath() {
      const { open } = await import("@tauri-apps/plugin-dialog");
      const result = await open({
        multiple: false,
        directory: false,
        filters: [{ name: "Projeto Kenthy", extensions: ["kenthy", "kth"] }],
      });
      return typeof result === "string" ? result : null;
    },
    async pickSaveProjectPath(defaultName = "projeto.kenthy") {
      const { save } = await import("@tauri-apps/plugin-dialog");
      const result = await save({
        defaultPath: defaultName,
        filters: [{ name: "Projeto Kenthy", extensions: ["kenthy", "kth"] }],
      });
      return typeof result === "string" ? result : null;
    },
    async pickOpenFiles(filters, multiple = true) {
      const { open } = await import("@tauri-apps/plugin-dialog");
      const result = await open({
        multiple,
        directory: false,
        filters,
      });
      if (Array.isArray(result)) {
        return result.filter((item): item is string => typeof item === "string");
      }
      return typeof result === "string" ? [result] : [];
    },
    async pickSaveFile(defaultName, filters) {
      const { save } = await import("@tauri-apps/plugin-dialog");
      const result = await save({
        defaultPath: defaultName,
        filters,
      });
      return typeof result === "string" ? result : null;
    },
    async subscribeRpcProgress(handler) {
      const { listen } = await import("@tauri-apps/api/event");
      return listen<RpcProgressParams>(RPC_PROGRESS_EVENT, (event) => {
        handler(event.payload);
      });
    },
  };
}

let activeAdapter: BridgeAdapter | null = null;

export function getBridge(): BridgeAdapter {
  if (activeAdapter !== null) {
    return activeAdapter;
  }
  activeAdapter = isTauriRuntime() ? createTauriAdapter() : createFallbackAdapter();
  return activeAdapter;
}

export function setBridgeAdapter(adapter: BridgeAdapter): void {
  activeAdapter = adapter;
}

export function resetBridgeAdapter(): void {
  activeAdapter = null;
}
