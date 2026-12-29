import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetBridgeAdapter, setBridgeAdapter, type BridgeAdapter } from "./bridge";
import { createEmptyProject, resolvePluginForFile, useWorkbenchStore } from "./store";
import type { PluginManifest, RpcProgressParams } from "./types";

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

  afterEach(() => {
    vi.unstubAllGlobals();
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

  it("changes active view without dirtying project or pushing undo history", async () => {
    useWorkbenchStore.getState().setActiveView("iv_dc");
    expect(useWorkbenchStore.getState().project.active_plugin).toBe("iv_dc");
    expect(useWorkbenchStore.getState().isDirty).toBe(false);
    expect(useWorkbenchStore.getState().canUndo()).toBe(false);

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

  it("tracks plugin tasks with real progress, cancellation, and cleanup", async () => {
    const cancelSpy = vi.fn(async (requestId: string) => ({
      request_id: requestId,
      cancelled: true,
    }));
    let rejectTask: ((err: Error) => void) | null = null;
    const { adapter, emitProgress } = makeMockBridge({
      cancelRequest: cancelSpy,
      invokePlugin: () =>
        new Promise((_resolve, reject) => {
          rejectTask = reject;
        }),
    });
    setBridgeAdapter(adapter);
    await useWorkbenchStore.getState().initialize();

    const taskPromise = useWorkbenchStore
      .getState()
      .invokePluginTask("iv_dc", "batch_process", { items: [] }, { label: "Lote I×V" });
    const reqId = Object.keys(useWorkbenchStore.getState().tasks)[0];
    expect(reqId).toBeDefined();
    expect(useWorkbenchStore.getState().tasks[reqId!]?.label).toBe("Lote I×V");

    emitProgress({ request_id: reqId!, percent: 55, message: "Item 2/4", stage: "batch" });
    expect(useWorkbenchStore.getState().tasks[reqId!]?.percent).toBe(55);

    await useWorkbenchStore.getState().cancelTask(reqId!);
    expect(cancelSpy).toHaveBeenCalledWith(reqId);

    rejectTask!(new Error("JSON-RPC error (-32001): cancelled"));
    await expect(taskPromise).rejects.toThrow("-32001");
    expect(Object.keys(useWorkbenchStore.getState().tasks)).toHaveLength(0);
  });

  it("supports dataset selection, rename, and removal with undo/redo", () => {
    const ds = {
      id: "ds-1",
      name: "Curva A",
      plugin_id: "iv_dc",
      source_file: "a.csv",
      series: [{ name: "voltage", label: "V", unit: "V", values: [0, 1] }],
      outlier_mask: [false, false],
      metadata: {},
      created_at: new Date().toISOString(),
    };
    useWorkbenchStore.getState().updateProject((draft) => ({
      ...draft,
      datasets: [ds],
      workspace_state: {
        ...draft.workspace_state,
        iv_dc: { seriesStyles: { "ds-1": { visible: true, label: "Curva A" } } },
      },
    }));
    useWorkbenchStore.setState({ isDirty: false });

    useWorkbenchStore.getState().selectDataset("ds-1");
    expect(useWorkbenchStore.getState().activeViewId).toBe("iv_dc");
    expect(useWorkbenchStore.getState().isDirty).toBe(false);

    useWorkbenchStore.getState().renameDataset("ds-1", "Curva Renomeada");
    expect(useWorkbenchStore.getState().project.datasets[0]?.name).toBe("Curva Renomeada");
    expect(useWorkbenchStore.getState().isDirty).toBe(true);

    useWorkbenchStore.getState().undo();
    expect(useWorkbenchStore.getState().project.datasets[0]?.name).toBe("Curva A");

    useWorkbenchStore.getState().removeDataset("ds-1");
    expect(useWorkbenchStore.getState().project.datasets).toHaveLength(0);

    useWorkbenchStore.getState().undo();
    expect(useWorkbenchStore.getState().project.datasets).toHaveLength(1);
  });

  it("routes files to active plugin first or by manifest extensions", () => {
    const plugins: PluginManifest[] = [
      {
        id: "alpha",
        name: "Alpha",
        version: "1.0.0",
        icon: "activity",
        order: 1,
        description: "Alpha plugin",
        extensions: [".csv", ".txt"],
        actions: [{ name: "parse_files", label: "Import", description: "Import" }],
        capabilities: { import: true, export: true, fit: true, batch: true },
      },
      {
        id: "beta",
        name: "Beta",
        version: "1.0.0",
        icon: "layers",
        order: 2,
        description: "Beta plugin",
        extensions: [".txt", ".xy"],
        actions: [{ name: "parse_files", label: "Import", description: "Import" }],
        capabilities: { import: true, export: false, fit: true, batch: false },
      },
    ];

    expect(resolvePluginForFile("dados.txt", plugins, "beta")?.id).toBe("beta");
    expect(resolvePluginForFile("dados.txt", plugins, "workbench")?.id).toBe("alpha");
    expect(resolvePluginForFile("difracao.xy", plugins, "alpha")?.id).toBe("beta");
    expect(resolvePluginForFile("imagem.png", plugins, "workbench")).toBeNull();
  });

  it("asks confirmation before discarding unsaved changes on new/open project", async () => {
    const confirmMock = vi.fn(() => false);
    vi.stubGlobal("confirm", confirmMock);

    useWorkbenchStore.getState().updateProject((draft) => ({ ...draft, name: "Editado" }));
    expect(useWorkbenchStore.getState().isDirty).toBe(true);

    useWorkbenchStore.getState().newProject("Outro");
    expect(confirmMock).toHaveBeenCalledTimes(1);
    expect(useWorkbenchStore.getState().project.name).toBe("Editado");

    const { adapter } = makeMockBridge({
      pickOpenProjectPath: async () => "C:\\tmp\\other.kenthy",
    });
    setBridgeAdapter(adapter);
    await useWorkbenchStore.getState().openProject();
    expect(confirmMock).toHaveBeenCalledTimes(2);
    expect(useWorkbenchStore.getState().project.name).toBe("Editado");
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

    // Simulate opening a Phase 1 .kenthy file without plot_style
    const legacy = createEmptyProject("Legado Fase 1");
    delete legacy.plot_style;
    const savedPayloads: Array<{ path: string; plotStyle: unknown }> = [];
    let selectedSaveName: string | undefined;
    const { adapter } = makeMockBridge({
      pickOpenProjectPath: async () => "C:\\tmp\\legacy.kenthy",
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
    expect(useWorkbenchStore.getState().project.plot_style?.decimal_comma).toBe(false);
    expect(useWorkbenchStore.getState().project.plot_style?.legend_loc).toBe("best");

    useWorkbenchStore.getState().applyPlotPreset("abnt_thesis");
    expect(useWorkbenchStore.getState().project.plot_style?.preset).toBe("abnt_thesis");
    expect(useWorkbenchStore.getState().project.plot_style?.decimal_comma).toBe(true);
    expect(useWorkbenchStore.getState().project.plot_style?.legend_loc).toBe("outside_top");

    useWorkbenchStore.getState().applyPlotPreset("acs_single");
    expect(useWorkbenchStore.getState().project.plot_style?.figure_width_in).toBe(3.33);
    expect(useWorkbenchStore.getState().project.plot_style?.dpi).toBe(600);

    useWorkbenchStore.getState().updatePlotStyle({
      palette: "grayscale_pub",
      legend_loc: "outside_bottom",
    });
    expect(useWorkbenchStore.getState().project.plot_style?.palette).toBe("grayscale_pub");
    expect(useWorkbenchStore.getState().project.plot_style?.legend_loc).toBe("outside_bottom");

    useWorkbenchStore.getState().updatePlotStyle({ legend_loc: "hidden" });
    expect(useWorkbenchStore.getState().project.plot_style?.legend_loc).toBe("hidden");

    await useWorkbenchStore.getState().saveProject(true);
    expect(savedPayloads).toHaveLength(1);
    expect(savedPayloads[0]?.plotStyle).toBeDefined();
    expect(selectedSaveName).toMatch(/\.kenthy$/);
  });
});
