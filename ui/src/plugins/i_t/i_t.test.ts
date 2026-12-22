import { beforeEach, describe, expect, it } from "vitest";
import { createEmptyProject, PLOT_PALETTES, useWorkbenchStore } from "../../core/store";
import { resolvePluginForFile } from "../../core/store";
import { uiPluginRegistry } from "../registry";
import { getITimeDatasets, getITimeValues } from "./state";
import { I_T_MANIFEST } from "./types";

describe("i_t plugin", () => {
  beforeEach(() => {
    useWorkbenchStore.setState({
      project: createEmptyProject("Cronoamperometria"),
      past: [],
      future: [],
      isDirty: false,
    });
  });

  it("registers its extensions, export action and batch support", () => {
    expect(uiPluginRegistry.has("i_t")).toBe(true);
    expect(uiPluginRegistry.get("i_t")?.fallbackManifest?.order).toBe(30);
    expect(I_T_MANIFEST.extensions).toEqual([".csv", ".txt", ".dat", ".asc"]);
    expect(I_T_MANIFEST.capabilities.export).toBe(true);
    expect(I_T_MANIFEST.actions.map((action) => action.name)).toContain("batch_process");
    for (const extension of I_T_MANIFEST.extensions) {
      expect(resolvePluginForFile(`sample${extension}`, [I_T_MANIFEST], "workbench")?.id).toBe("i_t");
    }
  });

  it("reads series in SI units and uses shared selection and undo/redo", () => {
    const dataset = {
      id: "it-1",
      name: "chrono",
      plugin_id: "i_t",
      series: [
        { name: "time", label: "Tempo", unit: "s", values: [0, 1, 2, 3] },
        { name: "current", label: "Corrente", unit: "A", values: [0.01, 0.006, 0.004, 0.003] },
      ],
      outlier_mask: [false, false, false, false],
      metadata: {},
      created_at: "2026-01-01T00:00:00Z",
    };
    useWorkbenchStore.setState({
      project: { ...createEmptyProject("Cronoamperometria"), datasets: [dataset] },
    });
    expect(getITimeDatasets(useWorkbenchStore.getState().project)).toHaveLength(1);
    expect(getITimeValues(dataset)).toEqual({
      time: [0, 1, 2, 3],
      current: [0.01, 0.006, 0.004, 0.003],
    });
    expect(PLOT_PALETTES.okabe_ito).toContain("#0072B2");

    useWorkbenchStore.getState().selectDataset("it-1");
    expect(useWorkbenchStore.getState().activeViewId).toBe("i_t");
    expect(useWorkbenchStore.getState().past).toHaveLength(0);
    useWorkbenchStore.getState().renameDataset("it-1", "renamed");
    expect(useWorkbenchStore.getState().past).toHaveLength(1);
    useWorkbenchStore.getState().undo();
    expect(useWorkbenchStore.getState().project.datasets[0]?.name).toBe("chrono");
    useWorkbenchStore.getState().redo();
    expect(useWorkbenchStore.getState().project.datasets[0]?.name).toBe("renamed");
    useWorkbenchStore.getState().removeDataset("it-1");
    useWorkbenchStore.getState().undo();
    expect(useWorkbenchStore.getState().project.datasets[0]?.id).toBe("it-1");
  });
});
