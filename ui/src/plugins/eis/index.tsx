import { useEffect, useMemo, useState } from "react";
import { getActiveDatasetId, normalizePlotStyle, PLOT_PALETTES, useWorkbenchStore } from "../../core/store";
import type { ScientificDataset } from "../../core/types";
import type { PluginViewProps, UiPluginEntry } from "../registry";
import { EisChart } from "./EisChart";
import { getEisDatasets, getEisValues } from "./state";
import type { EisAnalysis, EisPlotMode } from "./types";
import { EIS_MANIFEST } from "./types";

const PLOT_MODES: Array<{ id: EisPlotMode; label: string }> = [
  { id: "nyquist", label: "Nyquist" },
  { id: "bode", label: "Bode" },
];

export function EisMainView({ manifest }: PluginViewProps) {
  const project = useWorkbenchStore((state) => state.project);
  const selectDataset = useWorkbenchStore((state) => state.selectDataset);
  const invokePluginTask = useWorkbenchStore((state) => state.invokePluginTask);
  const datasets = useMemo(() => getEisDatasets(project), [project.datasets]);
  const selectedId = getActiveDatasetId(project, "eis");
  const selected = datasets.find((dataset) => dataset.id === selectedId) ?? datasets[0] ?? null;
  const values = useMemo(() => selected ? getEisValues(selected) : null, [selected]);
  const plotStyle = normalizePlotStyle(project.plot_style);
  const [mode, setMode] = useState<EisPlotMode>("nyquist");
  const [analysis, setAnalysis] = useState<EisAnalysis | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isAnalyzing, setIsAnalyzing] = useState(false);

  useEffect(() => {
    let current = true;
    if (!selected || !values) {
      setAnalysis(null);
      setError(null);
      setIsAnalyzing(false);
      return () => { current = false; };
    }
    setAnalysis(null);
    setError(null);
    setIsAnalyzing(true);
    void invokePluginTask<EisAnalysis>(
      manifest.id,
      "analyze_spectrum",
      {
        frequency_hz: values.frequency,
        z_real_ohm: values.zReal,
        z_imag_ohm: values.zImag,
        ...(values.phase ? { phase_deg: values.phase } : {}),
      },
      { label: "Análise EIS", initialMessage: `Analisando ${selected.name}...` },
    ).then((result) => {
      if (current) {
        setAnalysis(result);
        setError(null);
        setIsAnalyzing(false);
      }
    }).catch((reason: unknown) => {
      if (current) {
        setError(reason instanceof Error ? reason.message : String(reason));
        setIsAnalyzing(false);
      }
    });
    return () => { current = false; };
  }, [invokePluginTask, manifest.id, selected, values]);

  if (datasets.length === 0) {
    return (
      <div aria-label={manifest.name} className="section-card" style={{ margin: 16 }}>
        <h2 className="section-title">{manifest.name}</h2>
        <p className="empty-hint">Importe espectros .csv, .txt, .dat, .tsv, .xls ou .asc pelo Explorador.</p>
      </div>
    );
  }

  if (!selected || !values) {
    return (
      <div aria-label={manifest.name} className="section-card" style={{ margin: 16 }}>
        <h2 className="section-title">{manifest.name}</h2>
        <p className="empty-hint">O espectro selecionado não contém frequência, Z' e Z'' alinhados.</p>
      </div>
    );
  }

  const metrics = analysis?.metrics;
  return (
    <div aria-label={manifest.name} style={{ display: "flex", flexDirection: "column", gap: 12, padding: 12 }}>
      {error && <div className="outcome-banner error" role="alert">{error}</div>}
      {isAnalyzing && <p className="empty-hint" role="status">Analisando espectro EIS...</p>}
      {datasets.length > 1 && (
        <div className="field" style={{ maxWidth: 360 }}>
          <label htmlFor="eis-active-spectrum">Espectro ativo</label>
          <select
            id="eis-active-spectrum"
            value={selected.id}
            onChange={(event) => selectDataset(event.target.value)}
          >
            {datasets.map((dataset: ScientificDataset) => (
              <option key={dataset.id} value={dataset.id}>{dataset.name}</option>
            ))}
          </select>
        </div>
      )}
      <div role="tablist" aria-label="Tipo de gráfico EIS" style={{ display: "flex", gap: 8 }}>
        {PLOT_MODES.map((plotMode) => (
          <button
            key={plotMode.id}
            type="button"
            role="tab"
            aria-selected={mode === plotMode.id}
            onClick={() => setMode(plotMode.id)}
          >
            {plotMode.label}
          </button>
        ))}
      </div>
      {metrics && (
        <section aria-label="Métricas do espectro EIS" className="section-card" style={{ display: "flex", flexWrap: "wrap", gap: 18, padding: 12 }}>
          <span>Pontos: {metrics.point_count}</span>
          <span>R alta frequência: {metrics.high_frequency_resistance_ohm.toExponential(3)} Ω</span>
          <span>R baixa frequência: {metrics.low_frequency_resistance_ohm.toExponential(3)} Ω</span>
          <span>|Z| máximo: {metrics.maximum_impedance_ohm.toExponential(3)} Ω</span>
          <span>Fase: {metrics.minimum_phase_deg.toFixed(2)}° a {metrics.maximum_phase_deg.toFixed(2)}°</span>
        </section>
      )}
      {analysis && (
        <EisChart
          analysis={analysis}
          mode={mode}
          color={PLOT_PALETTES[plotStyle.palette][0] ?? "#0072B2"}
        />
      )}
    </div>
  );
}

export const eisPlugin: UiPluginEntry = {
  id: "eis",
  MainView: EisMainView,
  fallbackManifest: EIS_MANIFEST,
};
