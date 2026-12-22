import type { ScientificDataset } from "../../core/types";
import type { UvVisAnalysis } from "./types";
import { getDatasetValues } from "./state";

interface UvVisChartProps {
  datasets: ScientificDataset[];
  selectedId: string | null;
  palette: readonly string[];
  analysis: UvVisAnalysis | null;
}

function linePath(
  xValues: number[],
  yValues: number[],
  width: number,
  height: number,
  bounds: { xMin: number; xMax: number; yMin: number; yMax: number },
): string {
  const left = 58;
  const right = width - 18;
  const top = 16;
  const bottom = height - 46;
  return xValues
    .map((x, index) => {
      const y = yValues[index] ?? 0;
      const px = left + ((x - bounds.xMin) / (bounds.xMax - bounds.xMin)) * (right - left);
      const py = bottom - ((y - bounds.yMin) / (bounds.yMax - bounds.yMin)) * (bottom - top);
      return `${index === 0 ? "M" : "L"}${px.toFixed(2)},${py.toFixed(2)}`;
    })
    .join(" ");
}

function SpectrumPlot({
  datasets,
  selectedId,
  palette,
}: Pick<UvVisChartProps, "datasets" | "selectedId" | "palette">) {
  const rows = datasets.flatMap((dataset, index) => {
    const values = getDatasetValues(dataset);
    return values ? [{ dataset, values, color: palette[index % palette.length] ?? "#0072B2" }] : [];
  });
  if (rows.length === 0) return <div className="empty-hint">Nenhum espectro selecionável.</div>;
  const xAll = rows.flatMap((row) => row.values.wavelength);
  const yAll = rows.flatMap((row) => row.values.absorbance);
  const xMin = Math.min(...xAll);
  const xMax = Math.max(...xAll);
  const yMin = Math.min(0, ...yAll);
  const yMax = Math.max(...yAll) || 1;
  return (
    <svg viewBox="0 0 900 360" role="img" aria-label="Espectros UV-Vis: comprimento de onda em nm e absorbância em AU">
      <path d="M58 16V314H882" fill="none" stroke="currentColor" opacity="0.65" />
      {rows.map(({ dataset, values, color }) => (
        <path
          key={dataset.id}
          d={linePath(values.wavelength, values.absorbance, 900, 360, { xMin, xMax, yMin, yMax })}
          fill="none"
          stroke={color}
          strokeWidth={dataset.id === selectedId ? 2.6 : 1.4}
          opacity={dataset.id === selectedId ? 1 : 0.68}
        />
      ))}
      <text x="470" y="350" textAnchor="middle" fill="currentColor">Comprimento de onda (nm)</text>
      <text x="16" y="165" transform="rotate(-90 16 165)" textAnchor="middle" fill="currentColor">
        Absorbância (AU)
      </text>
      <text x="58" y="332" fill="currentColor" fontSize="11">{xMin.toFixed(0)}</text>
      <text x="882" y="332" textAnchor="end" fill="currentColor" fontSize="11">{xMax.toFixed(0)}</text>
      <text x="50" y="20" textAnchor="end" fill="currentColor" fontSize="11">{yMax.toFixed(2)}</text>
    </svg>
  );
}

function TaucPlot({
  analysis,
  method,
  color,
}: {
  analysis: UvVisAnalysis;
  method: "direct" | "indirect";
  color: string;
}) {
  const result = analysis.tauc[method];
  const xMin = Math.min(...result.photon_energy_ev);
  const xMax = Math.max(...result.photon_energy_ev);
  const yMax = Math.max(...result.tauc_y) || 1;
  const exponent = method === "direct" ? "²" : "¹ᐟ²";
  return (
    <svg viewBox="0 0 900 300" role="img" aria-label={`Tauc ${method}: energia do fóton em eV`}>
      <path d="M58 16V254H882" fill="none" stroke="currentColor" opacity="0.65" />
      <path
        d={linePath(result.photon_energy_ev, result.tauc_y, 900, 300, { xMin, xMax, yMin: 0, yMax })}
        fill="none"
        stroke={color}
        strokeWidth="2"
      />
      <text x="470" y="292" textAnchor="middle" fill="currentColor">Energia do fóton (eV)</text>
      <text x="16" y="130" transform="rotate(-90 16 130)" textAnchor="middle" fill="currentColor">
        (αhν){exponent} ({result.y_unit})
      </text>
      <text x="70" y="32" fill={color} fontSize="12">
        Tauc {method} · E₉ = {result.bandgap_ev?.toFixed(3) ?? "—"} eV
      </text>
    </svg>
  );
}

export function UvVisChart(props: UvVisChartProps) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <section className="section-card" aria-label="Espectros UV-Vis">
        <div className="section-header"><h2 className="section-title">Espectros UV-Vis</h2></div>
        <SpectrumPlot {...props} />
        <div style={{ display: "flex", flexWrap: "wrap", gap: 12, padding: "0 12px 10px" }}>
          {props.datasets.map((dataset, index) => (
            <span key={dataset.id} style={{ color: props.palette[index % props.palette.length] ?? "#0072B2" }}>
              ● {dataset.name}
            </span>
          ))}
        </div>
      </section>
      <section className="section-card" aria-label="Análise de Tauc">
        <div className="section-header">
          <h2 className="section-title">Tauc · {props.datasets.find((ds) => ds.id === props.selectedId)?.name ?? "—"}</h2>
        </div>
        {props.analysis ? (
          <div style={{ display: "grid", gridTemplateColumns: "1fr", gap: 8 }}>
            <TaucPlot analysis={props.analysis} method="direct" color={props.palette[0] ?? "#111111"} />
            <TaucPlot analysis={props.analysis} method="indirect" color={props.palette[1] ?? props.palette[0] ?? "#111111"} />
          </div>
        ) : (
          <div className="empty-hint">Aguardando análise do espectro ativo.</div>
        )}
      </section>
    </div>
  );
}
