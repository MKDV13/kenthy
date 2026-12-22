import { useEffect, useMemo, useState } from "react";
import { getActiveDatasetId, normalizePlotStyle, PLOT_PALETTES, useWorkbenchStore } from "../../core/store";
import type { ScientificDataset } from "../../core/types";
import type { PluginViewProps, UiPluginEntry } from "../registry";
import { UvVisChart } from "./UvVisChart";
import { getDatasetValues, getUvVisConfig, getUvVisDatasets } from "./state";
import type { UvVisAnalysis } from "./types";
import { UV_VIS_MANIFEST } from "./types";
import { UvVisInspectorView } from "./UvVisInspector";

export function UvVisMainView({ manifest }: PluginViewProps) {
  const project = useWorkbenchStore((state) => state.project);
  const selectDataset = useWorkbenchStore((state) => state.selectDataset);
  const invokePluginTask = useWorkbenchStore((state) => state.invokePluginTask);
  const datasets = useMemo(() => getUvVisDatasets(project), [project.datasets]);
  const config = getUvVisConfig(project);
  const selectedId = getActiveDatasetId(project, "uv_vis");
  const activeDataset = datasets.find((dataset) => dataset.id === selectedId) ?? datasets[0] ?? null;
  const plotStyle = normalizePlotStyle(project.plot_style);
  const [analysis, setAnalysis] = useState<UvVisAnalysis | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    const values = activeDataset ? getDatasetValues(activeDataset) : null;
    if (!activeDataset || !values) {
      setAnalysis(null);
      setError(null);
      return () => {
        current = false;
      };
    }
    void invokePluginTask<UvVisAnalysis>(
      manifest.id,
      "analyze_spectrum",
      {
        wavelength_nm: values.wavelength,
        absorbance_au: values.absorbance,
        peak_prominence_au: config.peakProminenceAu,
        thickness_cm: config.thicknessCm,
        fit_min_ev: config.fitMinEv,
        fit_max_ev: config.fitMaxEv,
      },
      { label: "Análise UV-Vis", initialMessage: `Analisando ${activeDataset.name}...` },
    ).then((result) => {
      if (current) {
        setAnalysis(result);
        setError(null);
      }
    }).catch((reason: unknown) => {
      if (current) setError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => {
      current = false;
    };
  }, [
    activeDataset,
    config.fitMaxEv,
    config.fitMinEv,
    config.peakProminenceAu,
    config.thicknessCm,
    invokePluginTask,
    manifest.id,
  ]);

  if (datasets.length === 0) {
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
      {activeDataset && datasets.length > 1 && (
        <div className="field" style={{ maxWidth: 360 }}>
          <label htmlFor="uv-vis-active-series">Série ativa</label>
          <select
            id="uv-vis-active-series"
            value={activeDataset.id}
            onChange={(event) => selectDataset(event.target.value)}
          >
            {datasets.map((dataset: ScientificDataset) => (
              <option key={dataset.id} value={dataset.id}>{dataset.name}</option>
            ))}
          </select>
        </div>
      )}
      {analysis && (
        <section className="section-card" aria-label="Bandgaps estimados" style={{ padding: 12 }}>
          <strong>Bandgap estimado</strong>
          <span style={{ marginLeft: 16 }}>Direto (eV): {analysis.tauc.direct.bandgap_ev?.toFixed(3) ?? "—"}</span>
          <span style={{ marginLeft: 16 }}>Indireto (eV): {analysis.tauc.indirect.bandgap_ev?.toFixed(3) ?? "—"}</span>
          <span style={{ marginLeft: 16 }}>Picos: {analysis.peaks.length}</span>
        </section>
      )}
      <UvVisChart
        datasets={datasets}
        selectedId={activeDataset?.id ?? null}
        palette={PLOT_PALETTES[plotStyle.palette]}
        analysis={analysis}
      />
    </div>
  );
}

export const uvVisPlugin: UiPluginEntry = {
  id: "uv_vis",
  MainView: UvVisMainView,
  InspectorView: UvVisInspectorView,
  fallbackManifest: UV_VIS_MANIFEST,
};
