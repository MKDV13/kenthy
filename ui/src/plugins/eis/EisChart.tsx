import type { EisAnalysis, EisPlotMode } from "./types";

interface EisChartProps {
  analysis: EisAnalysis;
  mode: EisPlotMode;
  color: string;
}

const WIDTH = 760;
const HEIGHT = 460;
const PAD = { left: 86, right: 28, top: 24, bottom: 62 };

function paddedDomain(values: number[]): [number, number] {
  let min = Number.POSITIVE_INFINITY;
  let max = Number.NEGATIVE_INFINITY;
  for (const value of values) {
    min = Math.min(min, value);
    max = Math.max(max, value);
  }
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [0, 1];
  if (min === max) {
    const pad = Math.max(Math.abs(min) * 0.1, 1);
    return [min - pad, max + pad];
  }
  const pad = (max - min) * 0.08;
  return [min - pad, max + pad];
}

function formatTick(value: number): string {
  return value === 0 || (Math.abs(value) >= 0.01 && Math.abs(value) < 10000)
    ? Number(value.toPrecision(3)).toString()
    : value.toExponential(1);
}

function nyquistPath(analysis: EisAnalysis): string {
  const xDomain = paddedDomain(analysis.z_real_ohm);
  const yDomain = paddedDomain(analysis.neg_z_imag_ohm);
  const plotWidth = WIDTH - PAD.left - PAD.right;
  const plotHeight = HEIGHT - PAD.top - PAD.bottom;
  return analysis.z_real_ohm
    .map((value, index) => {
      const px = PAD.left + ((value - xDomain[0]) / (xDomain[1] - xDomain[0])) * plotWidth;
      const yValue = analysis.neg_z_imag_ohm[index] ?? 0;
      const py = HEIGHT - PAD.bottom - ((yValue - yDomain[0]) / (yDomain[1] - yDomain[0])) * plotHeight;
      return `${index === 0 ? "M" : "L"}${px.toFixed(2)},${py.toFixed(2)}`;
    })
    .join(" ");
}

function NyquistChart({ analysis, color }: Pick<EisChartProps, "analysis" | "color">) {
  const [xMin, xMax] = paddedDomain(analysis.z_real_ohm);
  const [yMin, yMax] = paddedDomain(analysis.neg_z_imag_ohm);
  const x = (value: number) =>
    PAD.left + ((value - xMin) / (xMax - xMin)) * (WIDTH - PAD.left - PAD.right);
  const y = (value: number) =>
    HEIGHT - PAD.bottom - ((value - yMin) / (yMax - yMin)) * (HEIGHT - PAD.top - PAD.bottom);

  return (
    <svg
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      role="img"
      aria-label="Diagrama de Nyquist: menos Z imaginária (Ω) versus Z real (Ω)"
      style={{ width: "100%", minHeight: 280 }}
    >
      {[0, 1, 2, 3, 4].map((tick) => {
        const xValue = xMin + (tick / 4) * (xMax - xMin);
        const yValue = yMin + (tick / 4) * (yMax - yMin);
        return (
          <g key={tick}>
            <line x1={x(xValue)} x2={x(xValue)} y1={PAD.top} y2={HEIGHT - PAD.bottom} stroke="#d8d8d8" />
            <line x1={PAD.left} x2={WIDTH - PAD.right} y1={y(yValue)} y2={y(yValue)} stroke="#d8d8d8" />
            <text x={x(xValue)} y={HEIGHT - PAD.bottom + 20} textAnchor="middle" fontSize="11" fill="currentColor">
              {formatTick(xValue)}
            </text>
            <text x={PAD.left - 10} y={y(yValue) + 4} textAnchor="end" fontSize="11" fill="currentColor">
              {formatTick(yValue)}
            </text>
          </g>
        );
      })}
      <rect
        x={PAD.left}
        y={PAD.top}
        width={WIDTH - PAD.left - PAD.right}
        height={HEIGHT - PAD.top - PAD.bottom}
        fill="none"
        stroke="currentColor"
      />
      <path d={nyquistPath(analysis)} fill="none" stroke={color} strokeWidth="2.4" />
      {analysis.z_real_ohm.map((value, index) => (
        <circle key={index} cx={x(value)} cy={y(analysis.neg_z_imag_ohm[index] ?? 0)} r="3" fill={color} />
      ))}
      <text x={(WIDTH + PAD.left - PAD.right) / 2} y={HEIGHT - 14} textAnchor="middle" fontSize="13" fill="currentColor">
        Z real (Ω)
      </text>
      <text
        x="18"
        y={HEIGHT / 2}
        textAnchor="middle"
        fontSize="13"
        fill="currentColor"
        transform={`rotate(-90 18 ${HEIGHT / 2})`}
      >
        −Z imaginária (Ω)
      </text>
    </svg>
  );
}

function BodeChart({ analysis, color }: Pick<EisChartProps, "analysis" | "color">) {
  const logFrequency = analysis.frequency_hz.map(Math.log10);
  const [xMin, xMax] = paddedDomain(logFrequency);
  const [magnitudeMin, magnitudeMax] = paddedDomain(analysis.magnitude_ohm);
  const [phaseMin, phaseMax] = paddedDomain(analysis.phase_deg);
  const plotWidth = WIDTH - PAD.left - PAD.right;
  const panelHeight = (HEIGHT - PAD.top - PAD.bottom - 42) / 2;
  const x = (value: number) => PAD.left + ((Math.log10(value) - xMin) / (xMax - xMin)) * plotWidth;
  const y = (value: number, min: number, max: number, top: number) =>
    top + panelHeight - ((value - min) / (max - min)) * panelHeight;
  const path = (values: number[], min: number, max: number, top: number) =>
    values
      .map((value, index) => `${index === 0 ? "M" : "L"}${x(analysis.frequency_hz[index] ?? 1).toFixed(2)},${y(value, min, max, top).toFixed(2)}`)
      .join(" ");
  const magnitudeTop = PAD.top;
  const phaseTop = PAD.top + panelHeight + 42;
  const ticks = Array.from({ length: 5 }, (_, index) => xMin + ((xMax - xMin) * index) / 4);

  return (
    <svg
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      role="img"
      aria-label="Gráficos de Bode: módulo e fase da impedância versus frequência"
      style={{ width: "100%", minHeight: 280 }}
    >
      {[
        { values: analysis.magnitude_ohm, min: magnitudeMin, max: magnitudeMax, top: magnitudeTop, label: "|Z| (Ω)" },
        { values: analysis.phase_deg, min: phaseMin, max: phaseMax, top: phaseTop, label: "Fase (°)" },
      ].map((panel) => (
        <g key={panel.label}>
          {[0, 1, 2, 3, 4].map((tick) => {
            const value = panel.min + (tick / 4) * (panel.max - panel.min);
            const yValue = y(value, panel.min, panel.max, panel.top);
            return (
              <g key={tick}>
                <line x1={PAD.left} x2={WIDTH - PAD.right} y1={yValue} y2={yValue} stroke="#d8d8d8" />
                <text x={PAD.left - 10} y={yValue + 4} textAnchor="end" fontSize="11" fill="currentColor">{formatTick(value)}</text>
              </g>
            );
          })}
          <rect x={PAD.left} y={panel.top} width={plotWidth} height={panelHeight} fill="none" stroke="currentColor" />
          <path d={path(panel.values, panel.min, panel.max, panel.top)} fill="none" stroke={color} strokeWidth="2.2" />
          <text x={PAD.left - 12} y={panel.top + panelHeight / 2} textAnchor="middle" fontSize="12" fill="currentColor" transform={`rotate(-90 ${PAD.left - 12} ${panel.top + panelHeight / 2})`}>
            {panel.label}
          </text>
          {ticks.map((tick, index) => (
            <g key={index}>
              <line x1={PAD.left + (index / 4) * plotWidth} x2={PAD.left + (index / 4) * plotWidth} y1={panel.top} y2={panel.top + panelHeight} stroke="#eee" />
              {panel.top === phaseTop && (
                <text x={PAD.left + (index / 4) * plotWidth} y={panel.top + panelHeight + 17} textAnchor="middle" fontSize="11" fill="currentColor">
                  {formatTick(10 ** tick)}
                </text>
              )}
            </g>
          ))}
        </g>
      ))}
      <text x={(WIDTH + PAD.left - PAD.right) / 2} y={HEIGHT - 12} textAnchor="middle" fontSize="13" fill="currentColor">
        Frequência (Hz, escala logarítmica)
      </text>
    </svg>
  );
}

export function EisChart({ analysis, mode, color }: EisChartProps) {
  return (
    <section className="section-card" aria-label={mode === "nyquist" ? "Diagrama de Nyquist" : "Diagramas de Bode"} style={{ padding: 8 }}>
      {mode === "nyquist" ? (
        <NyquistChart analysis={analysis} color={color} />
      ) : (
        <BodeChart analysis={analysis} color={color} />
      )}
    </section>
  );
}
