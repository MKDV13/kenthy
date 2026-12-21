import { beforeEach, describe, expect, it, vi } from "vitest";
import { resetBridgeAdapter, setBridgeAdapter, type BridgeAdapter } from "./bridge";
import { createEmptyProject, useWorkbenchStore } from "./store";
import type { RpcProgressParams } from "./types";

function makeMockBridge(overrides: Partial<BridgeAdapter> = {}): {
  adapter: BridgeAdapter;
  emitProgress: (event: RpcProgressParams) => void;
} {
  let progressHandler: ((event: RpcProgressParams) => void) | null = null;
  const adapter: BridgeAdapter = {
    isNative: () => true,
    getAppInfo: async () => ({
      name: "Kenthy",
      version: "0.1.0",
      tauri_version: "2.5.0",
      os: "windows",
      arch: "x86_64",
      data_dir: "C:\\data",
      logs_dir: "C:\\data\\logs",
      sidecar_running: true,
    }),
    engineHealth: async () => ({
      health: {
        status: "ok",
        engine_version: "0.1.0",
        python_version: "3.15.0",
        pid: 4242,
        uptime_ms: 150,
        plugins_loaded: 0,
        plugin_errors: [],
      },
      latency_ms: 4,
    }),
    engineRestart: async () => ({
      health: {
        status: "ok",
        engine_version: "0.1.0",
        python_version: "3.15.0",
        pid: 5151,
        uptime_ms: 10,
        plugins_loaded: 0,
        plugin_errors: [],
      },
      latency_ms: 7,
    }),
    listPlugins: async () => ({ plugins: [], plugin_errors: [] }),
    invokePlugin: async () => ({}),
    runDemoProgress: async () => ({ completed: true, elapsed_ms: 120 }),
    cancelRequest: async (requestId) => ({ request_id: requestId, cancelled: true }),
    saveProjectFile: async () => undefined,
    loadProjectFile: async () => createEmptyProject("Carregado"),
    writeTextFile: async () => undefined,
    openLogsDir: async () => "C:\\data\\logs",
    pickOpenProjectPath: async () => null,
    pickSaveProjectPath: async () => null,
    pickOpenFiles: async () => [],
    pickSaveFile: async () => null,
    subscribeRpcProgress: async (handler) => {
      progressHandler = handler;
      return () => {
        progressHandler = null;
      };
    },
    ...overrides,
  };
  return {
    adapter,
    emitProgress: (event) => progressHandler?.(event),
  };
}

describe("useWorkbenchStore", () => {
  beforeEach(() => {
    resetBridgeAdapter();
    useWorkbenchStore.setState({
      theme: "dark",
      appInfo: null,
      engineStatus: "connecting",
      engineHealth: null,
      engineLatencyMs: null,
      engineError: null,
      plugins: [],
      pluginErrors: [],
      activeViewId: "workbench",
      project: createEmptyProject("Inicial"),
      projectPath: null,
      isDirty: false,
      past: [],
      future: [],
      tasks: {},
      lastDemoOutcome: null,
      toasts: [],
    });
  });

  it("supports structured undo/redo history for project updates", () => {
    const store = useWorkbenchStore.getState();
    store.updateProject((draft) => ({ ...draft, name: "Amostra A" }));
    store.updateProject((draft) => ({ ...draft, name: "Amostra B" }));

    expect(useWorkbenchStore.getState().project.name).toBe("Amostra B");
    expect(useWorkbenchStore.getState().canUndo()).toBe(true);
    expect(useWorkbenchStore.getState().canRedo()).toBe(false);

    useWorkbenchStore.getState().undo();
    expect(useWorkbenchStore.getState().project.name).toBe("Amostra A");
    expect(useWorkbenchStore.getState().canRedo()).toBe(true);

    useWorkbenchStore.getState().redo();
    expect(useWorkbenchStore.getState().project.name).toBe("Amostra B");
  });

  it("persists the selected plugin view and resets it when opening a project without one", async () => {
    useWorkbenchStore.getState().setActiveView("iv_dc");
    expect(useWorkbenchStore.getState().project.active_plugin).toBe("iv_dc");
    expect(useWorkbenchStore.getState().isDirty).toBe(true);

    const { adapter } = makeMockBridge({
      pickOpenProjectPath: async () => "C:\\tmp\\workbench.kenthy",
      loadProjectFile: async () => createEmptyProject("Sem plugin ativo"),
    });
    setBridgeAdapter(adapter);
    await useWorkbenchStore.getState().openProject();

    expect(useWorkbenchStore.getState().activeViewId).toBe("workbench");
    expect(useWorkbenchStore.getState().project.active_plugin).toBeNull();
    expect(useWorkbenchStore.getState().isDirty).toBe(false);
  });

  it("stores and dismisses user-facing error notifications", () => {
    const store = useWorkbenchStore.getState();
    store.pushToast("error", "Projeto ausente ou incompatível.");
    const toast = useWorkbenchStore.getState().toasts[0];
    expect(toast?.level).toBe("error");
    expect(toast?.message).toContain("incompatível");

    store.dismissToast(toast!.id);
    expect(useWorkbenchStore.getState().toasts).toHaveLength(0);
  });

  it("initializes engine health and restarts cleanly", async () => {
    const { adapter } = makeMockBridge();
    setBridgeAdapter(adapter);

    await useWorkbenchStore.getState().initialize();
    expect(useWorkbenchStore.getState().engineStatus).toBe("connected");
    expect(useWorkbenchStore.getState().engineHealth?.pid).toBe(4242);
    expect(useWorkbenchStore.getState().engineLatencyMs).toBe(4);

    await useWorkbenchStore.getState().restartEngine();
    expect(useWorkbenchStore.getState().engineHealth?.pid).toBe(5151);
  });

  it("tracks streaming progress and cooperative cancellation", async () => {
    const cancelSpy = vi.fn(async (requestId: string) => ({
      request_id: requestId,
      cancelled: true,
    }));
    let rejectDemo: ((err: Error) => void) | null = null;
    const { adapter, emitProgress } = makeMockBridge({
      cancelRequest: cancelSpy,
      runDemoProgress: () =>
        new Promise((_resolve, reject) => {
          rejectDemo = reject;
        }),
    });
    setBridgeAdapter(adapter);

    await useWorkbenchStore.getState().initialize();
    const pendingPromise = useWorkbenchStore.getState().startDemoProgress(10, 50);

    const activeId = Object.keys(useWorkbenchStore.getState().tasks)[0];
    expect(activeId).toBeDefined();

    emitProgress({
      request_id: activeId!,
      percent: 40,
      message: "Step 4/10",
      stage: "running",
    });
    expect(useWorkbenchStore.getState().tasks[activeId!]?.percent).toBe(40);

    await useWorkbenchStore.getState().cancelTask(activeId!);
    expect(cancelSpy).toHaveBeenCalledWith(activeId);

    rejectDemo!(new Error("JSON-RPC error (-32001): cancelled"));
    await pendingPromise;

    expect(Object.keys(useWorkbenchStore.getState().tasks)).toHaveLength(0);
    expect(useWorkbenchStore.getState().lastDemoOutcome?.status).toBe("cancelled");
  });

  it("applies global plot style presets and updates with Undo/Redo and .kenthy compat", async () => {
    const store = useWorkbenchStore.getState();
    store.applyPlotPreset("compact_paper");
    expect(useWorkbenchStore.getState().project.plot_style?.preset).toBe("compact_paper");
    expect(useWorkbenchStore.getState().project.plot_style?.dpi).toBe(600);
    expect(useWorkbenchStore.getState().project.plot_style?.format).toBe("SVG");
    expect(useWorkbenchStore.getState().isDirty).toBe(true);

    useWorkbenchStore.getState().updatePlotStyle({ palette: "classic_lab", grid: true });
    expect(useWorkbenchStore.getState().project.plot_style?.palette).toBe("classic_lab");
    expect(useWorkbenchStore.getState().project.plot_style?.grid).toBe(true);

    useWorkbenchStore.getState().undo();
    expect(useWorkbenchStore.getState().project.plot_style?.palette).toBe("paul_tol");
    expect(useWorkbenchStore.getState().project.plot_style?.grid).toBe(false);

    useWorkbenchStore.getState().redo();
    expect(useWorkbenchStore.getState().project.plot_style?.palette).toBe("classic_lab");

    // Simulate opening a Phase 1 .kth file without plot_style
    const legacy = createEmptyProject("Legado Fase 1");
    delete legacy.plot_style;
    const savedPayloads: Array<{ path: string; plotStyle: unknown }> = [];
    let selectedSaveName: string | undefined;
    const { adapter } = makeMockBridge({
      pickOpenProjectPath: async () => "C:\\tmp\\legacy.kth",
      loadProjectFile: async () => legacy,
      pickSaveProjectPath: async (defaultName) => {
        selectedSaveName = defaultName;
        return "C:\\tmp\\saved.kenthy";
      },
      saveProjectFile: async (path, proj) => {
        savedPayloads.push({ path, plotStyle: proj.plot_style });
      },
    });
    setBridgeAdapter(adapter);

    await useWorkbenchStore.getState().openProject();
    expect(useWorkbenchStore.getState().project.plot_style?.preset).toBe("origin_publication");

    await useWorkbenchStore.getState().saveProject(true);
    expect(savedPayloads).toHaveLength(1);
    expect(savedPayloads[0]?.plotStyle).toBeDefined();
    expect(selectedSaveName).toMatch(/\.kenthy$/);
  });
});
