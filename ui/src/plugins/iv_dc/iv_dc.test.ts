import { beforeEach, describe, expect, it } from "vitest";
import { PLOT_PALETTES, createEmptyProject, useWorkbenchStore } from "../../core/store";
import { uiPluginRegistry } from "../registry";
import { buildDemoOhmicCsv, computeLinearPreview, parseCsvPreview } from "./previewFallback";
import {
  DEFAULT_IV_CONFIG,
  buildIvCsvExport,
  getIvConfig,
  getIvDatasets,
  getSeriesStyle,
  patchIvConfig,
} from "./state";
import { IV_DC_MANIFEST } from "./types";

describe("iv_dc plugin", () => {
  beforeEach(() => {
    useWorkbenchStore.setState({
      project: createEmptyProject("Teste IV"),
      past: [],
      future: [],
      isDirty: false,
    });
  });

  it("registers cleanly in the singleton uiPluginRegistry", () => {
    expect(uiPluginRegistry.has("iv_dc")).toBe(true);
    expect(uiPluginRegistry.get("iv_dc")?.fallbackManifest?.order).toBe(10);
    expect(IV_DC_MANIFEST.actions.some((a) => a.name === "batch_process")).toBe(true);
  });

  it("drops redundant exportDpi/exportFormat and syncs colors with global palette", () => {
    expect("exportDpi" in DEFAULT_IV_CONFIG).toBe(false);
    expect("exportFormat" in DEFAULT_IV_CONFIG).toBe(false);

    const legacy = createEmptyProject("Legacy");
    legacy.workspace_state.iv_dc = { exportDpi: 600, exportFormat: "PDF" };
    const cfg = getIvConfig(legacy);
    expect("exportDpi" in cfg).toBe(false);
    expect("exportFormat" in cfg).toBe(false);

    const ds = parseCsvPreview("Sample.csv", buildDemoOhmicCsv());
    expect(getSeriesStyle(cfg, ds, 0, "okabe_ito").color).toBe(PLOT_PALETTES.okabe_ito[0]);
    expect(getSeriesStyle(cfg, ds, 0, "paul_tol").color).toBe(PLOT_PALETTES.paul_tol[0]);
    expect(getSeriesStyle(cfg, ds, 1, "classic_lab").color).toBe(PLOT_PALETTES.classic_lab[1]);

    const overrideCfg = {
      ...cfg,
      seriesStyles: { [ds.id]: { color: "#abcdef", visible: true } },
    };
    expect(getSeriesStyle(overrideCfg, ds, 0, "paul_tol").color).toBe("#abcdef");

    // 1 click on global DPI/format creates exactly 1 Undo entry
    useWorkbenchStore.getState().updatePlotStyle({ dpi: 600 });
    expect(useWorkbenchStore.getState().past).toHaveLength(1);
    useWorkbenchStore.getState().updatePlotStyle({ format: "SVG" });
    expect(useWorkbenchStore.getState().past).toHaveLength(2);
  });

  it("persists datasets, style overrides, and inspector state in the project archive", () => {
    const ds = parseCsvPreview("P3HT.csv", buildDemoOhmicCsv());
    const store = useWorkbenchStore.getState();

    store.updateProject((draft) => {
      const next = patchIvConfig(draft, {
        plotMode: "linear",
        vMin: -1.0,
        vMax: 1.0,
        areaCm2: 0.25,
        activeDatasetId: ds.id,
        seriesStyles: {
          [ds.id]: { color: "#123456", visible: false, label: "Amostra de controle" },
        },
      });
      return {
        ...next,
        plot_style: {
          ...next.plot_style!,
          preset: "presentation",
          palette: "classic_lab",
          grid: true,
        },
        datasets: [...next.datasets, ds],
      };
    });

    // Mask point #19 (the outlier)
    useWorkbenchStore.getState().updateProject((draft) => ({
      ...draft,
      datasets: draft.datasets.map((item) => {
        if (item.id !== ds.id) return item;
        const mask = item.outlier_mask.slice();
        mask[19] = true;
        return { ...item, outlier_mask: mask };
      }),
    }));

    const serialized = JSON.stringify(useWorkbenchStore.getState().project);
    const reloaded = JSON.parse(serialized);
    expect(reloaded.active_plugin).toBe("iv_dc");
    const cfg = getIvConfig(reloaded);
    expect(cfg.vMin).toBe(-1.0);
    expect(cfg.vMax).toBe(1.0);
    expect(cfg.areaCm2).toBe(0.25);
    expect(cfg.seriesStyles[ds.id]).toEqual({
      color: "#123456",
      visible: false,
      label: "Amostra de controle",
    });
    expect(reloaded.plot_style.preset).toBe("presentation");
    expect(reloaded.plot_style.palette).toBe("classic_lab");
    expect(reloaded.plot_style.grid).toBe(true);
    expect(getIvDatasets(reloaded)[0]?.outlier_mask[19]).toBe(true);

    // Undo restores unmasked outlier
    useWorkbenchStore.getState().undo();
    expect(useWorkbenchStore.getState().project.datasets[0]?.outlier_mask[19]).toBe(false);

    // Redo re-applies masked outlier
    useWorkbenchStore.getState().redo();
    expect(useWorkbenchStore.getState().project.datasets[0]?.outlier_mask[19]).toBe(true);
  });

  it("exports CSV with explicit physical units", () => {
    const ds = parseCsvPreview("P3HT.csv", buildDemoOhmicCsv());
    const cfg = getIvConfig(createEmptyProject());
    const lin = computeLinearPreview(
      ds.series[0]!.values,
      ds.series[1]!.values,
      ds.outlier_mask,
      ds.series[3]!.values,
      cfg,
    );
    const csv = buildIvCsvExport([ds], cfg, { [ds.id]: lin }, {});
    expect(csv).toContain("R (Ohm)");
    expect(csv).toContain("G (S)");
    expect(csv).toContain("Sigma (S/m)");
    expect(csv).toContain("P3HT");
  });
});
