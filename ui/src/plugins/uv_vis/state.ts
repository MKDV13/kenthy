import type { KthProject, ScientificDataset } from "../../core/types";
import type { UvVisConfig } from "./types";

export const DEFAULT_UV_VIS_CONFIG: UvVisConfig = {
  thicknessCm: null,
  fitMinEv: null,
  fitMaxEv: null,
  peakProminenceAu: 0.01,
};

export function getUvVisDatasets(project: KthProject): ScientificDataset[] {
  return project.datasets.filter((dataset) => dataset.plugin_id === "uv_vis");
}

export function getUvVisConfig(project: KthProject): UvVisConfig {
  const raw = project.workspace_state.uv_vis;
  if (!raw || typeof raw !== "object") return { ...DEFAULT_UV_VIS_CONFIG };
  const state = raw as Partial<UvVisConfig>;
  return {
    thicknessCm:
      typeof state.thicknessCm === "number" && Number.isFinite(state.thicknessCm)
        ? state.thicknessCm
        : null,
    fitMinEv:
      typeof state.fitMinEv === "number" && Number.isFinite(state.fitMinEv)
        ? state.fitMinEv
        : null,
    fitMaxEv:
      typeof state.fitMaxEv === "number" && Number.isFinite(state.fitMaxEv)
        ? state.fitMaxEv
        : null,
    peakProminenceAu:
      typeof state.peakProminenceAu === "number" && Number.isFinite(state.peakProminenceAu)
        ? Math.max(0, state.peakProminenceAu)
        : DEFAULT_UV_VIS_CONFIG.peakProminenceAu,
  };
}

export function getDatasetValues(
  dataset: ScientificDataset,
): { wavelength: number[]; absorbance: number[] } | null {
  const wavelength = dataset.series.find((series) => series.name === "wavelength")?.values;
  const absorbance = dataset.series.find((series) => series.name === "absorbance")?.values;
  if (!wavelength || !absorbance || wavelength.length !== absorbance.length) return null;
  return { wavelength, absorbance };
}

export function updateUvVisConfig(
  project: KthProject,
  patch: Partial<UvVisConfig>,
): KthProject {
  return {
    ...project,
    workspace_state: {
      ...project.workspace_state,
      uv_vis: { ...getUvVisConfig(project), ...patch },
    },
  };
}
