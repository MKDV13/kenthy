import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it } from "vitest";
import { createEmptyProject, useWorkbenchStore } from "../../core/store";
import { uiPluginRegistry } from "../registry";
import { EisChart } from "./EisChart";
import { EisMainView } from "./index";
import { getEisDatasets, getEisValues } from "./state";
import { EIS_MANIFEST, type EisAnalysis } from "./types";

describe("eis plugin", () => {
  beforeEach(() => {
    useWorkbenchStore.setState({
      project: createEmptyProject("Impedância"),
      past: [],
      future: [],
      isDirty: false,
    });
  });

  it("registers EIS routing and capabilities", () => {
    expect(uiPluginRegistry.has("eis")).toBe(true);
    expect(uiPluginRegistry.get("eis")?.fallbackManifest).toEqual(EIS_MANIFEST);
    expect(EIS_MANIFEST.order).toBe(40);
    expect(EIS_MANIFEST.extensions).toEqual([".csv", ".txt", ".dat", ".tsv", ".xls", ".asc"]);
    expect(EIS_MANIFEST.actions.map((action) => action.name)).toEqual([
      "parse_files",
      "analyze_spectrum",
      "export_figure",
      "batch_process",
    ]);
  });

  it("renders the empty EIS view from the registered entry", () => {
    const entry = uiPluginRegistry.get("eis");
    expect(entry).toBeDefined();
    const manifest = entry?.fallbackManifest;
    expect(manifest).toBeDefined();
    const markup = renderToStaticMarkup(
      createElement(EisMainView, { manifest: EIS_MANIFEST }),
    );
    expect(markup).toContain('aria-label="Impedância EIS"');
    expect(markup).toContain("Importe espectros .csv, .txt, .dat, .tsv, .xls ou .asc pelo Explorador.");
  });

  it("renders Nyquist and Bode axes with physical units", () => {
    const analysis: EisAnalysis = {
      frequency_hz: [1, 10, 100],
      z_real_ohm: [12, 7, 4],
      z_imag_ohm: [-3, -2, -1],
      neg_z_imag_ohm: [3, 2, 1],
      magnitude_ohm: [12.37, 7.28, 4.12],
      phase_deg: [-14, -16, -14],
      metrics: {
        point_count: 3,
        minimum_frequency_hz: 1,
        maximum_frequency_hz: 100,
        high_frequency_resistance_ohm: 4,
        low_frequency_resistance_ohm: 12,
        resistance_span_ohm: 8,
        maximum_impedance_ohm: 12.37,
        minimum_impedance_ohm: 4.12,
        minimum_phase_deg: -16,
        maximum_phase_deg: -14,
      },
      units: { frequency: "Hz", impedance: "Ω", phase: "°" },
    };
    const nyquist = renderToStaticMarkup(
      createElement(EisChart, { analysis, mode: "nyquist", color: "#0072B2" }),
    );
    const bode = renderToStaticMarkup(
      createElement(EisChart, { analysis, mode: "bode", color: "#0072B2" }),
    );
    expect(nyquist).toContain("Z real (Ω)");
    expect(nyquist).toContain("−Z imaginária (Ω)");
    expect(bode).toContain("Frequência (Hz, escala logarítmica)");
    expect(bode).toContain("Fase (°)");
  });

  it("extracts the normalized frequency and impedance series", () => {
    const dataset = {
      id: "eis-1",
      name: "sample",
      plugin_id: "eis",
      series: [
        { name: "frequency", label: "Frequência", unit: "Hz", values: [1, 10, 100] },
        { name: "z_real", label: "Z' real", unit: "Ω", values: [12, 7, 4] },
        { name: "z_imag", label: "Z'' imaginária", unit: "Ω", values: [-3, -2, -1] },
        { name: "phase", label: "Fase", unit: "°", values: [-14, -15, -14] },
      ],
      outlier_mask: [false, false, false],
      metadata: {},
      created_at: "2026-01-01T00:00:00Z",
    };
    const project = { ...createEmptyProject("Impedância"), datasets: [dataset] };
    expect(getEisDatasets(project)).toEqual([dataset]);
    expect(getEisValues(dataset)).toEqual({
      frequency: [1, 10, 100],
      zReal: [12, 7, 4],
      zImag: [-3, -2, -1],
      phase: [-14, -15, -14],
    });
    expect(getEisValues({ ...dataset, series: dataset.series.slice(0, 2) })).toBeNull();
  });

  it("routes all declared EIS extensions to eis when active", async () => {
    const { resolvePluginForFile } = await import("../../core/store");
    for (const ext of [".csv", ".txt", ".dat", ".tsv", ".xls", ".asc"]) {
      expect(resolvePluginForFile(`espectro${ext}`, [EIS_MANIFEST], "eis")?.id).toBe("eis");
    }
  });
});
