import type { KthProject, ScientificDataset } from "../../core/types";

export interface EisDatasetValues {
  frequency: number[];
  zReal: number[];
  zImag: number[];
  phase: number[] | null;
}

export function getEisDatasets(project: KthProject): ScientificDataset[] {
  return project.datasets.filter((dataset) => dataset.plugin_id === "eis");
}

export function getEisValues(dataset: ScientificDataset): EisDatasetValues | null {
  const frequency = dataset.series.find((series) => series.name === "frequency")?.values;
  const zReal = dataset.series.find((series) => series.name === "z_real")?.values;
  const zImag = dataset.series.find((series) => series.name === "z_imag")?.values;
  const phaseSeries = dataset.series.find((series) => series.name === "phase")?.values;
  if (
    !frequency ||
    !zReal ||
    !zImag ||
    frequency.length < 3 ||
    frequency.length !== zReal.length ||
    frequency.length !== zImag.length ||
    (phaseSeries && phaseSeries.length !== frequency.length)
  ) {
    return null;
  }
  return { frequency, zReal, zImag, phase: phaseSeries ?? null };
}
