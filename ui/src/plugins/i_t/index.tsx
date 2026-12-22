import { useEffect, useMemo, useState } from "react";
import { getActiveDatasetId, normalizePlotStyle, PLOT_PALETTES, useWorkbenchStore } from "../../core/store";
import type { ScientificDataset } from "../../core/types";
import type { PluginViewProps, UiPluginEntry } from "../registry";
import { ITimeChart } from "./ITChart";
import { ITimeInspectorView } from "./ITInspector";
import { getITimeDatasets, getITimeValues } from "./state";
import type { ITimeAnalysis } from "./types";
import { I_T_MANIFEST } from "./types";

export function ITimeMainView({ manifest }: PluginViewProps) {
  const project = useWorkbenchStore((state) => state.project);
  const selectDataset = useWorkbenchStore((state) => state.selectDataset);
  const invokePluginTask = useWorkbenchStore((state) => state.invokePluginTask);
  const datasets = useMemo(() => getITimeDatasets(project), [project.datasets]);
  const selectedId = getActiveDatasetId(project, "i_t");
  const selected = datasets.find((dataset) => dataset.id === selectedId) ?? datasets[0] ?? null;
  const values = useMemo(() => selected ? getITimeValues(selected) : null, [selected]);
  const style = normalizePlotStyle(project.plot_style);
  const [analysis, setAnalysis] = useState<ITimeAnalysis | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    if (!selected || !values) {
      setAnalysis(null);
      setError(null);
      return () => { current = false; };
    }
    void invokePluginTask<ITimeAnalysis>(
      manifest.id,
      "analyze_time_series",
      { time_s: values.time, current_a: values.current },
      { label: "Análise i(t)", initialMessage: `Analisando ${selected.name}...` },
    ).then((result) => {
      if (current) {
        setAnalysis(result);
        setError(null);
      }
    }).catch((reason: unknown) => {
      if (current) setError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => { current = false; };
  }, [invokePluginTask, manifest.id, selected, values]);

  if (!datasets.length) {
    return (
      <div aria-label={manifest.name} className="section-card" style={{ margin: 16 }}>
        <h2 className="section-title">{manifest.name}</h2>
        <p className="empty-hint">Importe arquivos .csv, .txt, .dat ou .asc pelo Explorador.</p>
      </div>
    );
  }

  return (
    <div aria-label={manifest.name} style={{ display: "flex", flexDirection: "column", gap: 12, padding: 12 }}>
      {error && <div className="outcome-banner error" role="alert">{error}</div>}
      {selected && datasets.length > 1 && (
        <div className="field" style={{ maxWidth: 360 }}>
          <label htmlFor="i-t-active-series">Série ativa</label>
          <select id="i-t-active-series" value={selected.id} onChange={(event) => selectDataset(event.target.value)}>
            {datasets.map((dataset: ScientificDataset) => <option key={dataset.id} value={dataset.id}>{dataset.name}</option>)}
          </select>
        </div>
      )}
      {analysis && (
        <div className="section-card" aria-label="Métricas da série i(t)" style={{ display: "flex", flexWrap: "wrap", gap: 18, padding: 12 }}>
          <span>Pontos: {analysis.metrics.point_count}</span>
          <span>Duração: {analysis.metrics.duration_s.toPrecision(4)} s</span>
          <span>Corrente média: {analysis.metrics.mean_current_a.toExponential(3)} A</span>
          <span>Carga: {analysis.metrics.charge_c.toExponential(3)} C</span>
          <span>Degraus: {analysis.metrics.step_count}</span>
          <span>Transientes: {analysis.metrics.transient_count}</span>
        </div>
      )}
      <ITimeChart
        datasets={datasets.flatMap((dataset) => {
          const seriesValues = getITimeValues(dataset);
          return seriesValues ? [{ id: dataset.id, name: dataset.name, time: seriesValues.time, current: seriesValues.current }] : [];
        })}
        selectedId={selected?.id ?? null}
        palette={PLOT_PALETTES[style.palette]}
        analysis={analysis}
      />
    </div>
  );
}

export const iTimePlugin: UiPluginEntry = {
  id: "i_t",
  MainView: ITimeMainView,
  InspectorView: ITimeInspectorView,
  fallbackManifest: I_T_MANIFEST,
};
