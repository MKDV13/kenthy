import type { KthProject, ScientificDataset } from "../../core/types";

export interface ITimeDatasetValues {
  time: number[];
  current: number[];
}

export function getITimeDatasets(project: KthProject): ScientificDataset[] {
  return project.datasets.filter((dataset) => dataset.plugin_id === "i_t");
}

export function getITimeValues(dataset: ScientificDataset): ITimeDatasetValues | null {
  const time = dataset.series.find((series) => series.name === "time")?.values;
  const current = dataset.series.find((series) => series.name === "current")?.values;
  if (!time || !current || time.length !== current.length || time.length < 4) return null;
  return { time, current };
}
