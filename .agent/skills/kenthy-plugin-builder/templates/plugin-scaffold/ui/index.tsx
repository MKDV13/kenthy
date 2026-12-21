import { useState } from "react";
import { getBridge } from "../../core/bridge";
import type { PluginViewProps, UiPluginEntry } from "../registry";

interface SampleMetricsResult {
  metrics: {
    count: number;
    mean_y: number;
    peak_x: number;
    peak_y: number;
  };
  units: {
    x: string;
    y: string;
  };
}

function isSampleMetricsResult(value: Record<string, unknown>): value is Record<string, unknown> & SampleMetricsResult {
  const metrics = value.metrics;
  const units = value.units;
  if (typeof metrics !== "object" || metrics === null) return false;
  if (typeof units !== "object" || units === null) return false;
  const m = metrics as Record<string, unknown>;
  return (
    typeof m.count === "number" &&
    typeof m.mean_y === "number" &&
    typeof m.peak_x === "number" &&
    typeof m.peak_y === "number"
  );
}

export function SampleTechniqueMainView({ manifest }: PluginViewProps) {
  const [result, setResult] = useState<SampleMetricsResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);

  const handleRun = async () => {
    setRunning(true);
    setError(null);
    try {
      const response = await getBridge().invokePlugin(manifest.id, "analyze", {
        x: [400, 450, 500, 550, 600],
        y: [0.12, 0.48, 0.91, 0.34, 0.08],
        x_unit: "nm",
        y_unit: "a.u.",
      });
      if (isSampleMetricsResult(response)) {
        setResult(response);
      } else {
        setError("Resposta inesperada do motor Python.");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRunning(false);
    }
  };

  return (
    <section aria-label={manifest.name}>
      <header className="section-header">
        <h2 className="section-title">{manifest.name}</h2>
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => void handleRun()}
          disabled={running}
        >
          {running ? "Processando..." : "Executar Análise"}
        </button>
      </header>

      {error && (
        <div className="outcome-banner error mono" role="alert">
          {error}
        </div>
      )}

      {result && (
        <div className="kv-list mono" aria-label="Métricas calculadas">
          <div className="kv-row">
            <span className="kv-key">Pontos (n)</span>
            <span className="kv-val">{result.metrics.count}</span>
          </div>
          <div className="kv-row">
            <span className="kv-key">Média Y ({result.units.y})</span>
            <span className="kv-val">{result.metrics.mean_y.toFixed(4)}</span>
          </div>
          <div className="kv-row">
            <span className="kv-key">Posição de pico X ({result.units.x})</span>
            <span className="kv-val">{result.metrics.peak_x.toFixed(2)}</span>
          </div>
          <div className="kv-row">
            <span className="kv-key">Intensidade de pico Y ({result.units.y})</span>
            <span className="kv-val">{result.metrics.peak_y.toFixed(4)}</span>
          </div>
        </div>
      )}
    </section>
  );
}

export function SampleTechniqueInspectorView({ manifest }: PluginViewProps) {
  return (
    <div className="kv-list mono" aria-label={`Parâmetros — ${manifest.name}`}>
      <div className="kv-row">
        <span className="kv-key">Plugin</span>
        <span className="kv-val">{manifest.id}</span>
      </div>
      <div className="kv-row">
        <span className="kv-key">Versão</span>
        <span className="kv-val">{manifest.version}</span>
      </div>
      <div className="kv-row">
        <span className="kv-key">Extensões</span>
        <span className="kv-val">{manifest.extensions.join(", ")}</span>
      </div>
    </div>
  );
}

export const sampleTechniquePlugin: UiPluginEntry = {
  id: "sample_technique",
  MainView: SampleTechniqueMainView,
  InspectorView: SampleTechniqueInspectorView,
};
