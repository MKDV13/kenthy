import type { ITimeAnalysis } from "./types";

interface ITimeChartProps {
  datasets: Array<{ id: string; name: string; time: number[]; current: number[] }>;
  selectedId: string | null;
  palette: readonly string[];
  analysis: ITimeAnalysis | null;
}

const WIDTH = 760;
const HEIGHT = 420;
const MARGIN = { top: 22, right: 24, bottom: 58, left: 82 };

export function ITimeChart({ datasets, selectedId, palette, analysis }: ITimeChartProps) {
  const selected = datasets.find((dataset) => dataset.id === selectedId) ?? datasets[0];
  if (!selected) return null;
  const times = datasets.flatMap((dataset) => dataset.time);
  const currents = datasets.flatMap((dataset) => dataset.current);
  const xMin = Math.min(...times);
  const xMax = Math.max(...times);
  const yMin = Math.min(...currents);
  const yMax = Math.max(...currents);
  const xSpan = xMax - xMin || 1;
  const ySpan = yMax - yMin || 1;
  const x = (value: number) => MARGIN.left + ((value - xMin) / xSpan) * (WIDTH - MARGIN.left - MARGIN.right);
  const y = (value: number) => HEIGHT - MARGIN.bottom - ((value - yMin) / ySpan) * (HEIGHT - MARGIN.top - MARGIN.bottom);
  const path = (time: number[], current: number[]) =>
    time.map((value, index) => `${index === 0 ? "M" : "L"}${x(value).toFixed(2)},${y(current[index] ?? 0).toFixed(2)}`).join(" ");

  return (
    <section className="section-card" aria-label="Curva corrente versus tempo" style={{ padding: 8 }}>
      <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label="Gráfico de corrente (A) em função do tempo (s)" style={{ width: "100%", minHeight: 280 }}>
        <rect x={MARGIN.left} y={MARGIN.top} width={WIDTH - MARGIN.left - MARGIN.right} height={HEIGHT - MARGIN.top - MARGIN.bottom} fill="white" stroke="#222" />
        {[0, 1, 2, 3, 4].map((tick) => {
          const value = yMin + (tick / 4) * ySpan;
          return (
            <g key={`y-${tick}`}>
              <line x1={MARGIN.left} x2={WIDTH - MARGIN.right} y1={y(value)} y2={y(value)} stroke="#d8d8d8" />
              <text x={MARGIN.left - 8} y={y(value) + 4} textAnchor="end" fontSize="11" fill="#222">{value.toExponential(2)}</text>
            </g>
          );
        })}
        {[0, 1, 2, 3, 4].map((tick) => {
          const value = xMin + (tick / 4) * xSpan;
          return (
            <g key={`x-${tick}`}>
              <line x1={x(value)} x2={x(value)} y1={MARGIN.top} y2={HEIGHT - MARGIN.bottom} stroke="#eee" />
              <text x={x(value)} y={HEIGHT - MARGIN.bottom + 18} textAnchor="middle" fontSize="11" fill="#222">{value.toPrecision(3)}</text>
            </g>
          );
        })}
        {selectedId === selected.id && analysis?.transients.map((transient, index) => (
          <rect
            key={`transient-${index}`}
            x={x(transient.start_time_s)}
            y={MARGIN.top}
            width={Math.max(1, x(transient.end_time_s) - x(transient.start_time_s))}
            height={HEIGHT - MARGIN.top - MARGIN.bottom}
            fill={palette[0] ?? "#0072B2"}
            opacity={0.1}
          />
        ))}
        {datasets.map((dataset, index) => (
          <path key={dataset.id} d={path(dataset.time, dataset.current)} fill="none" stroke={palette[index % palette.length] ?? "#0072B2"} strokeWidth={selectedId === dataset.id ? 2.2 : 1.3} opacity={selectedId && selectedId !== dataset.id ? 0.55 : 1} />
        ))}
        {selectedId === selected.id && analysis?.steps.map((step) => (
          <line key={`step-${step.index}`} x1={x(step.time_s)} x2={x(step.time_s)} y1={MARGIN.top} y2={HEIGHT - MARGIN.bottom} stroke={palette[0] ?? "#0072B2"} strokeDasharray="5 4" strokeWidth="1" />
        ))}
        <text x={(WIDTH + MARGIN.left - MARGIN.right) / 2} y={HEIGHT - 12} textAnchor="middle" fontSize="13" fill="#111">Tempo (s)</text>
        <text x="18" y={HEIGHT / 2} textAnchor="middle" fontSize="13" fill="#111" transform={`rotate(-90 18 ${HEIGHT / 2})`}>Corrente (A)</text>
      </svg>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 12, padding: "0 12px 8px", fontSize: 11 }}>
        {datasets.map((dataset, index) => (
          <span key={dataset.id} style={{ color: palette[index % palette.length] ?? "#0072B2" }}>{dataset.name}</span>
        ))}
        {analysis && <span style={{ color: "var(--text-muted)" }}>Regiões sombreadas: transientes · tracejado: degraus</span>}
      </div>
    </section>
  );
}
