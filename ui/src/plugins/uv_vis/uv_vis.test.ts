import { beforeEach, describe, expect, it } from "vitest";
import { createEmptyProject, PLOT_PALETTES, useWorkbenchStore } from "../../core/store";
import { resolvePluginForFile } from "../../core/store";
import { uiPluginRegistry } from "../registry";
import { DEFAULT_UV_VIS_CONFIG, getUvVisConfig, updateUvVisConfig } from "./state";
import { UV_VIS_MANIFEST } from "./types";

describe("uv_vis plugin", () => {
  beforeEach(() => {
    useWorkbenchStore.setState({
      project: createEmptyProject("UV-Vis"),
      past: [],
      future: [],
      isDirty: false,
    });
  });

  it("registers the manifest for extension routing, export, and batch", () => {
    expect(uiPluginRegistry.has("uv_vis")).toBe(true);
    expect(uiPluginRegistry.get("uv_vis")?.fallbackManifest?.order).toBe(20);
    expect(UV_VIS_MANIFEST.extensions).toEqual([".csv", ".txt", ".dat", ".asc"]);
    expect(UV_VIS_MANIFEST.capabilities.export).toBe(true);
    expect(UV_VIS_MANIFEST.actions.map((action) => action.name)).toContain("batch_process");
    expect(resolvePluginForFile("sample.asc", [UV_VIS_MANIFEST], "workbench")?.id).toBe("uv_vis");
  });

  it("persists Tauc options without defining a separate style palette", () => {
    const current = createEmptyProject("UV-Vis");
    const updated = updateUvVisConfig(current, { thicknessCm: 0.01, fitMinEv: 2.1 });
    expect(getUvVisConfig(updated)).toEqual({
      ...DEFAULT_UV_VIS_CONFIG,
      thicknessCm: 0.01,
      fitMinEv: 2.1,
    });
    expect(PLOT_PALETTES.okabe_ito).toContain("#0072B2");
    expect("palette" in DEFAULT_UV_VIS_CONFIG).toBe(false);
  });

  it("uses shared dataset selection and rename/remove undo-redo history", () => {
    const project = createEmptyProject("UV-Vis");
    const dataset = {
      id: "uv-1",
      name: "sample",
      plugin_id: "uv_vis",
      series: [{ name: "wavelength", label: "Wavelength", unit: "nm", values: [300, 350, 400] }],
      outlier_mask: [false, false, false],
      metadata: {},
      created_at: "2026-01-01T00:00:00Z",
    };
    useWorkbenchStore.setState({ project: { ...project, datasets: [dataset] } });
    const store = useWorkbenchStore.getState();

    store.selectDataset("uv-1");
    expect(useWorkbenchStore.getState().activeViewId).toBe("uv_vis");
    expect(useWorkbenchStore.getState().past).toHaveLength(0);

    useWorkbenchStore.getState().renameDataset("uv-1", "renamed");
    expect(useWorkbenchStore.getState().past).toHaveLength(1);
    useWorkbenchStore.getState().undo();
    expect(useWorkbenchStore.getState().project.datasets[0]?.name).toBe("sample");
    useWorkbenchStore.getState().redo();
    expect(useWorkbenchStore.getState().project.datasets[0]?.name).toBe("renamed");

    useWorkbenchStore.getState().removeDataset("uv-1");
    expect(useWorkbenchStore.getState().project.datasets).toHaveLength(0);
    useWorkbenchStore.getState().undo();
    expect(useWorkbenchStore.getState().project.datasets[0]?.id).toBe("uv-1");
  });
});
