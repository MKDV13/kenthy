import { Eye, EyeOff } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { PLOT_PALETTES } from "../../core/store";
import type { PlotPaletteId, ScientificDataset } from "../../core/types";
import {
  CURRENT_UNIT_SCALE,
  VOLTAGE_UNIT_SCALE,
  extractIvSeries,
  formatSci,
  getSeriesStyle,
} from "./state";
import type {
  IvLinearAnalysisResponse,
  IvOpvAnalysisResponse,
  IvPluginConfig,
  IvSeriesStyle,
} from "./types";

interface IvChartProps {
  datasets: ScientificDataset[];
  config: IvPluginConfig;
  paletteId?: PlotPaletteId;
  linearResults: Record<string, IvLinearAnalysisResponse>;
  opvResults: Record<string, IvOpvAnalysisResponse>;
  activeDatasetId: string | null;
  onSelectDataset: (datasetId: string) => void;
  onBrushRange: (vMin: number, vMax: number) => void;
  onToggleOutlier: (datasetId: string, pointIndex: number) => void;
  onUpdateSeriesStyle: (datasetId: string, patch: Partial<IvSeriesStyle>) => void;
}

interface PlotPoint {
  datasetId: string;
  pointIndex: number;
  x: number;
  y: number;
  rawV: number;
  rawI: number;
  masked: boolean;
  branch: string;
  color: string;
}

function niceTicks(min: number, max: number, count = 6): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [0, 1];
  const span = max - min;
  if (span <= 0) return [min - 1, min, min + 1];
  const rawStep = span / Math.max(2, count);
  const mag = 10 ** Math.floor(Math.log10(rawStep));
  const norm = rawStep / mag;
  const step = norm <= 1 ? mag : norm <= 2 ? 2 * mag : norm <= 5 ? 5 * mag : 10 * mag;
  const start = Math.ceil(min / step) * step;
  const ticks: number[] = [];
  for (let v = start; v <= max + step * 1e-6; v += step) {
    ticks.push(Math.abs(v) < step * 1e-9 ? 0 : v);
  }
  return ticks.length >= 2 ? ticks : [min, max];
}

function formatTick(val: number): string {
  const abs = Math.abs(val);
  if (abs === 0) return "0";
  if (abs >= 0.01 && abs < 1e4) {
    return Number(val.toPrecision(4)).toString();
  }
  return val.toExponential(1);
}

function padDomain(min: number, max: number, padFrac = 0.07): [number, number] {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [-1, 1];
  if (Math.abs(max - min) <= 1e-18) {
    const pad = Math.max(1, Math.abs(min) * 0.1);
    return [min - pad, max + pad];
  }
  const pad = (max - min) * padFrac;
  return [min - pad, max + pad];
}

export function IvChart({
  datasets,
  config,
  paletteId = "okabe_ito",
  linearResults,
  opvResults,
  activeDatasetId,
  onSelectDataset,
  onBrushRange,
  onToggleOutlier,
  onUpdateSeriesStyle,
}: IvChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [size, setSize] = useState({ width: 760, height: 360 });
  const [brushPx, setBrushPx] = useState<{ startX: number; currentX: number } | null>(null);
  const [hoverPoint, setHoverPoint] = useState<PlotPoint | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const update = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 120 && rect.height > 120) {
        setSize({ width: Math.round(rect.width), height: Math.round(rect.height) });
      }
    };
    update();
    if (typeof ResizeObserver === "undefined") return;
    const obs = new ResizeObserver(update);
    obs.observe(el);
    return () => obs.disconnect();
  }, []);

  const isOpv = config.plotMode === "opv";
  const pad = { left: 72, right: isOpv ? 68 : 22, top: 20, bottom: 48 };
  const plotW = Math.max(100, size.width - pad.left - pad.right);
  const plotH = Math.max(100, size.height - pad.top - pad.bottom);

  const vScale = VOLTAGE_UNIT_SCALE[config.voltageUnit];
  const iScaleBase = CURRENT_UNIT_SCALE[config.currentUnit];
  const yScale =
    config.useCurrentDensity && config.areaCm2 > 0 ? iScaleBase / config.areaCm2 : iScaleBase;
  const iLabelUnit =
    config.useCurrentDensity && config.areaCm2 > 0
      ? `${config.currentUnit}/cm²`
      : config.currentUnit;

  const xLabel = `Tensão, V (${config.voltageUnit})`;
  const yLabel =
    config.plotMode === "semilog"
      ? `|${config.useCurrentDensity ? "J" : "I"}| (${iLabelUnit})`
      : config.plotMode === "didv"
        ? "Condutância Diferencial, dI/dV (S)"
        : config.plotMode === "opv"
          ? "Densidade de Corrente, J (mA/cm²)"
          : `${config.useCurrentDensity ? "Densidade de Corrente, J" : "Corrente, I"} (${iLabelUnit})`;

  const paletteColors = PLOT_PALETTES[paletteId] ?? PLOT_PALETTES.okabe_ito;
  const computed = useMemo(() => {
    const visible = datasets
      .map((ds, idx) => ({ ds, idx, style: getSeriesStyle(config, ds, idx, paletteId) }))
      .filter((entry) => entry.style.visible);

    const allX: number[] = [];
    const allY: number[] = [];
    const allP: number[] = [];
    const points: PlotPoint[] = [];

    for (const { ds, style } of visible) {
      const s = extractIvSeries(ds);
      if (config.plotMode === "opv") {
        const pv = opvResults[ds.id];
        if (!pv) continue;
        for (let k = 0; k < pv.curves.voltage_v.length; k++) {
          allX.push(pv.curves.voltage_v[k]! * vScale);
          allY.push(pv.curves.j_ma_cm2[k]!);
        }
        for (const p of pv.curves.q4_power_mw_cm2) {
          allP.push(p);
        }
        for (let k = 0; k < s.voltage.length; k++) {
          const vVal = s.voltage[k]!;
          const jVal = ((s.current[k]! / Math.max(1e-9, config.areaCm2)) * 1e3) * (config.invertCurrent ? -1 : 1);
          points.push({
            datasetId: ds.id,
            pointIndex: k,
            x: vVal * vScale,
            y: jVal,
            rawV: vVal,
            rawI: s.current[k]!,
            masked: Boolean(ds.outlier_mask[k]),
            branch: (s.sweepSign[k] ?? 1) >= 0 ? "Ida" : "Volta",
            color: style.color,
          });
        }
      } else if (config.plotMode === "semilog") {
        for (let k = 0; k < s.voltage.length; k++) {
          const absY = Math.abs(s.current[k]! * yScale);
          if (absY <= 1e-18 * yScale) continue;
          const x = s.voltage[k]! * vScale;
          const ly = Math.log10(absY);
          allX.push(x);
          allY.push(ly);
          points.push({
            datasetId: ds.id,
            pointIndex: k,
            x,
            y: ly,
            rawV: s.voltage[k]!,
            rawI: s.current[k]!,
            masked: Boolean(ds.outlier_mask[k]),
            branch: (s.sweepSign[k] ?? 1) >= 0 ? "Ida" : "Volta",
            color: style.color,
          });
        }
      } else if (config.plotMode === "didv") {
        const diff = linearResults[ds.id]?.didv;
        if (!diff) continue;
        for (let k = 0; k < diff.voltage_v.length; k++) {
          const g = diff.g_diff_s[k];
          if (g === null || g === undefined || !Number.isFinite(g)) continue;
          allX.push(diff.voltage_v[k]! * vScale);
          allY.push(g);
        }
      } else if (config.plotMode === "hysteresis") {
        const hist = linearResults[ds.id]?.hysteresis;
        if (hist?.available) {
          for (let k = 0; k < hist.v_grid_v.length; k++) {
            allX.push(hist.v_grid_v[k]! * vScale);
            allY.push(hist.i_forward_a[k]! * yScale, hist.i_reverse_a[k]! * yScale);
          }
        } else {
          for (let k = 0; k < s.voltage.length; k++) {
            allX.push(s.voltage[k]! * vScale);
            allY.push(s.current[k]! * yScale);
          }
        }
      } else {
        for (let k = 0; k < s.voltage.length; k++) {
          const x = s.voltage[k]! * vScale;
          const y = s.current[k]! * yScale;
          allX.push(x);
          allY.push(y);
          points.push({
            datasetId: ds.id,
            pointIndex: k,
            x,
            y,
            rawV: s.voltage[k]!,
            rawI: s.current[k]!,
            masked: Boolean(ds.outlier_mask[k]),
            branch: (s.sweepSign[k] ?? 1) >= 0 ? "Ida" : "Volta",
            color: style.color,
          });
        }
      }
    }

    const [xMin, xMax] = allX.length ? padDomain(Math.min(...allX), Math.max(...allX), 0.05) : [-1, 1];
    const [yMin, yMax] = allY.length ? padDomain(Math.min(...allY), Math.max(...allY), 0.08) : [-1, 1];
    const [pMin, pMax] = allP.length ? [0, Math.max(...allP) * 1.15 || 1] : [0, 1];
    return { visible, points, xMin, xMax, yMin, yMax, pMin, pMax };
  }, [datasets, config, paletteId, linearResults, opvResults, vScale, yScale]);

  const toPxX = (x: number) => pad.left + ((x - computed.xMin) / (computed.xMax - computed.xMin)) * plotW;
  const toPxY = (y: number) => pad.top + (1 - (y - computed.yMin) / (computed.yMax - computed.yMin)) * plotH;
  const toPxP = (p: number) => pad.top + (1 - (p - computed.pMin) / (computed.pMax - computed.pMin)) * plotH;
  const pxToX = (px: number) =>
    computed.xMin + ((Math.max(pad.left, Math.min(pad.left + plotW, px)) - pad.left) / plotW) * (computed.xMax - computed.xMin);

  const xTicks = niceTicks(computed.xMin, computed.xMax, 6);
  const yTicks = niceTicks(computed.yMin, computed.yMax, 5);
  const pTicks = isOpv ? niceTicks(computed.pMin, computed.pMax, 4) : [];

  const canInteractPoints =
    config.plotMode === "linear" || config.plotMode === "semilog" || config.plotMode === "opv";

  const handlePointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - rect.left;
    if (px < pad.left || px > pad.left + plotW) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    setBrushPx({ startX: px, currentX: px });
  };

  const handlePointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - rect.left;
    const py = e.clientY - rect.top;
    if (brushPx) {
      setBrushPx({ ...brushPx, currentX: px });
      return;
    }
    if (!canInteractPoints || computed.points.length === 0) {
      setHoverPoint(null);
      return;
    }
    let nearest: PlotPoint | null = null;
    let bestDist = 18;
    for (const pt of computed.points) {
      const dx = toPxX(pt.x) - px;
      const dy = toPxY(pt.y) - py;
      const d = Math.hypot(dx, dy);
      if (d < bestDist) {
        bestDist = d;
        nearest = pt;
      }
    }
    setHoverPoint(nearest);
  };

  const handlePointerUp = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!brushPx) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const endX = e.clientX - rect.left;
    const dragDist = Math.abs(endX - brushPx.startX);
    const startX = brushPx.startX;
    setBrushPx(null);

    if (dragDist >= 6) {
      const x1 = pxToX(startX) / vScale;
      const x2 = pxToX(endX) / vScale;
      const vMinRounded = Number(Math.min(x1, x2).toFixed(4));
      const vMaxRounded = Number(Math.max(x1, x2).toFixed(4));
      onBrushRange(vMinRounded, vMaxRounded);
    } else if (hoverPoint && canInteractPoints) {
      onToggleOutlier(hoverPoint.datasetId, hoverPoint.pointIndex);
    }
  };

  const activeWindowRect = useMemo(() => {
    if (config.vMin === null && config.vMax === null) return null;
    const x1 = toPxX((config.vMin !== null ? config.vMin * vScale : computed.xMin));
    const x2 = toPxX((config.vMax !== null ? config.vMax * vScale : computed.xMax));
    const left = Math.max(pad.left, Math.min(x1, x2));
    const right = Math.min(pad.left + plotW, Math.max(x1, x2));
    if (right <= left) return null;
    return { x: left, width: right - left };
  }, [config.vMin, config.vMax, vScale, computed.xMin, computed.xMax, plotW]);

  const clipId = "iv-plot-clip";

  return (
    <div className="iv-chart-card">
      <div className="iv-chart-head">
        <span>
          Arraste horizontalmente para selecionar janela <code className="mono">[Vmin, Vmax]</code>{" "}
          · Clique em um ponto para mascarar/desmascarar outlier
        </span>
        <span className="mono">
          {config.vMin !== null || config.vMax !== null
            ? `Janela: [${config.vMin !== null ? (config.vMin * vScale).toFixed(3) : "auto"}, ${config.vMax !== null ? (config.vMax * vScale).toFixed(3) : "auto"}] ${config.voltageUnit}`
            : `Janela: completa`}
        </span>
      </div>

      <div ref={containerRef} className="iv-chart-frame">
        <svg
          width={size.width}
          height={size.height}
          role="img"
          aria-label={`Gráfico I×V (${config.plotMode})`}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerLeave={() => {
            setHoverPoint(null);
            setBrushPx(null);
          }}
        >
          <defs>
            <clipPath id={clipId}>
              <rect x={pad.left} y={pad.top} width={plotW} height={plotH} />
            </clipPath>
          </defs>

          {/* Subtle grid */}
          {xTicks.map((t) => (
            <line
              key={`xg-${t}`}
              x1={toPxX(t)}
              x2={toPxX(t)}
              y1={pad.top}
              y2={pad.top + plotH}
              stroke="var(--border)"
              strokeWidth={0.7}
              strokeDasharray="3 3"
              opacity={0.55}
            />
          ))}
          {yTicks.map((t) => (
            <line
              key={`yg-${t}`}
              x1={pad.left}
              x2={pad.left + plotW}
              y1={toPxY(t)}
              y2={toPxY(t)}
              stroke="var(--border)"
              strokeWidth={0.7}
              strokeDasharray="3 3"
              opacity={0.55}
            />
          ))}

          {/* Active fit window highlight */}
          {activeWindowRect && config.plotMode === "linear" && (
            <rect
              x={activeWindowRect.x}
              y={pad.top}
              width={activeWindowRect.width}
              height={plotH}
              fill="var(--accent)"
              fillOpacity={0.08}
            />
          )}

          {/* Live brush drag band */}
          {brushPx && Math.abs(brushPx.currentX - brushPx.startX) >= 4 && (
            <rect
              x={Math.min(brushPx.startX, brushPx.currentX)}
              y={pad.top}
              width={Math.abs(brushPx.currentX - brushPx.startX)}
              height={plotH}
              fill="var(--accent)"
              fillOpacity={0.22}
              stroke="var(--accent)"
              strokeWidth={1}
            />
          )}

          {/* Zero axes inside clip */}
          <g clipPath={`url(#${clipId})`}>
            {config.plotMode !== "semilog" && computed.yMin < 0 && computed.yMax > 0 && (
              <line
                x1={pad.left}
                x2={pad.left + plotW}
                y1={toPxY(0)}
                y2={toPxY(0)}
                stroke="var(--text-muted)"
                strokeWidth={1}
                opacity={0.7}
              />
            )}
            {computed.xMin < 0 && computed.xMax > 0 && (
              <line
                x1={toPxX(0)}
                x2={toPxX(0)}
                y1={pad.top}
                y2={pad.top + plotH}
                stroke="var(--text-muted)"
                strokeWidth={1}
                opacity={0.7}
              />
            )}

            {/* Semilog ±V0 reference markers */}
            {config.plotMode === "semilog" && config.v0Rectification > 0 && (
              <>
                <line
                  x1={toPxX(config.v0Rectification * vScale)}
                  x2={toPxX(config.v0Rectification * vScale)}
                  y1={pad.top}
                  y2={pad.top + plotH}
                  stroke="var(--text-secondary)"
                  strokeDasharray="4 4"
                />
                <line
                  x1={toPxX(-config.v0Rectification * vScale)}
                  x2={toPxX(-config.v0Rectification * vScale)}
                  y1={pad.top}
                  y2={pad.top + plotH}
                  stroke="var(--text-secondary)"
                  strokeDasharray="4 4"
                />
              </>
            )}

            {/* Series rendering by mode */}
            {computed.visible.map(({ ds, style }) => {
              const s = extractIvSeries(ds);
              if (config.plotMode === "opv") {
                const pv = opvResults[ds.id];
                if (!pv) return null;
                const jPath = pv.curves.voltage_v
                  .map((v, k) => `${k === 0 ? "M" : "L"}${toPxX(v * vScale).toFixed(1)},${toPxY(pv.curves.j_ma_cm2[k]!).toFixed(1)}`)
                  .join(" ");
                const pPath = pv.curves.q4_voltage_v
                  .map((v, k) => `${k === 0 ? "M" : "L"}${toPxX(v * vScale).toFixed(1)},${toPxP(pv.curves.q4_power_mw_cm2[k]!).toFixed(1)}`)
                  .join(" ");
                const m = pv.metrics;
                return (
                  <g key={ds.id}>
                    {pv.valid_pv && m.v_mp_v !== null && m.j_mp_signed_ma_cm2 !== null && ds.id === activeDatasetId && (
                      <rect
                        x={toPxX(0)}
                        y={toPxY(0)}
                        width={Math.max(0, toPxX(m.v_mp_v * vScale) - toPxX(0))}
                        height={Math.max(0, toPxY(m.j_mp_signed_ma_cm2) - toPxY(0))}
                        fill={style.color}
                        fillOpacity={0.14}
                      />
                    )}
                    <path
                      d={jPath}
                      fill="none"
                      stroke={style.color}
                      strokeWidth={2}
                      strokeDasharray={pv.valid_pv ? undefined : "5 4"}
                    />
                    {pv.valid_pv && pPath && (
                      <path
                        d={pPath}
                        fill="none"
                        stroke={style.color}
                        strokeWidth={1.6}
                        strokeDasharray="3 3"
                        opacity={0.85}
                      />
                    )}
                    {pv.valid_pv && m.v_mp_v !== null && m.j_mp_signed_ma_cm2 !== null && (
                      <circle
                        cx={toPxX(m.v_mp_v * vScale)}
                        cy={toPxY(m.j_mp_signed_ma_cm2)}
                        r={5}
                        fill="#facc15"
                        stroke="#111827"
                        strokeWidth={1.2}
                      />
                    )}
                  </g>
                );
              }

              if (config.plotMode === "didv") {
                const diff = linearResults[ds.id]?.didv;
                if (!diff) return null;
                const d = diff.voltage_v
                  .map((v, k) => {
                    const g = diff.g_diff_s[k];
                    if (g === null || g === undefined || !Number.isFinite(g)) return "";
                    return `${toPxX(v * vScale).toFixed(1)},${toPxY(g).toFixed(1)}`;
                  })
                  .filter(Boolean)
                  .join(" ");
                return d ? (
                  <polyline key={ds.id} fill="none" stroke={style.color} strokeWidth={1.9} points={d} />
                ) : null;
              }

              if (config.plotMode === "hysteresis") {
                const hist = linearResults[ds.id]?.hysteresis;
                if (hist?.available) {
                  const fwdPts = hist.v_grid_v
                    .map((v, k) => `${toPxX(v * vScale).toFixed(1)},${toPxY(hist.i_forward_a[k]! * yScale).toFixed(1)}`);
                  const revPts = hist.v_grid_v
                    .map((v, k) => `${toPxX(v * vScale).toFixed(1)},${toPxY(hist.i_reverse_a[k]! * yScale).toFixed(1)}`);
                  const polyPts = [...fwdPts, ...revPts.slice().reverse()].join(" ");
                  return (
                    <g key={ds.id}>
                      <polygon points={polyPts} fill={style.color} fillOpacity={0.18} />
                      <polyline fill="none" stroke={style.color} strokeWidth={2} points={fwdPts.join(" ")} />
                      <polyline
                        fill="none"
                        stroke={paletteColors[1 % paletteColors.length]!}
                        strokeWidth={1.9}
                        strokeDasharray="6 4"
                        points={revPts.join(" ")}
                      />
                    </g>
                  );
                }
                const ptsStr = s.voltage
                  .map((v, k) => `${toPxX(v * vScale).toFixed(1)},${toPxY(s.current[k]! * yScale).toFixed(1)}`)
                  .join(" ");
                return <polyline key={ds.id} fill="none" stroke={style.color} strokeWidth={1.8} points={ptsStr} />;
              }

              if (config.plotMode === "semilog") {
                const semi = linearResults[ds.id]?.semilog;
                if (!semi || !semi.voltage_v.length) return null;
                const d = semi.voltage_v
                  .map((v, k) => {
                    const absY = semi.abs_current_a[k]! * yScale;
                    if (absY <= 0) return "";
                    return `${toPxX(v * vScale).toFixed(1)},${toPxY(Math.log10(absY)).toFixed(1)}`;
                  })
                  .filter(Boolean)
                  .join(" ");
                return d ? (
                  <polyline key={ds.id} fill="none" stroke={style.color} strokeWidth={1.8} points={d} />
                ) : null;
              }

              // Linear mode
              const activePts = s.voltage
                .map((v, k) => ({ v, i: s.current[k]!, m: ds.outlier_mask[k] }))
                .filter((p) => !p.m);
              const lineStr = activePts
                .map((p) => `${toPxX(p.v * vScale).toFixed(1)},${toPxY(p.i * yScale).toFixed(1)}`)
                .join(" ");
              const fit = linearResults[ds.id]?.ohmic.fit_curve;
              const fitStr =
                fit && fit.voltage_v.length >= 2
                  ? fit.voltage_v
                      .map((v, k) => `${toPxX(v * vScale).toFixed(1)},${toPxY(fit.current_fit_a[k]! * yScale).toFixed(1)}`)
                      .join(" ")
                  : "";
              return (
                <g key={ds.id}>
                  <polyline fill="none" stroke={style.color} strokeWidth={1.5} opacity={0.85} points={lineStr} />
                  {fitStr && (
                    <polyline
                      fill="none"
                      stroke="var(--text-primary)"
                      strokeWidth={2.0}
                      strokeDasharray="6 4"
                      points={fitStr}
                    />
                  )}
                </g>
              );
            })}

            {/* Data point markers & masked outliers */}
            {canInteractPoints &&
              computed.points.map((pt) => {
                const cx = toPxX(pt.x);
                const cy = toPxY(pt.y);
                const isHover =
                  hoverPoint?.datasetId === pt.datasetId && hoverPoint.pointIndex === pt.pointIndex;
                if (pt.masked) {
                  const r = isHover ? 5.5 : 4.2;
                  return (
                    <g key={`${pt.datasetId}-${pt.pointIndex}`}>
                      <line x1={cx - r} y1={cy - r} x2={cx + r} y2={cy + r} stroke="#ef4444" strokeWidth={1.8} />
                      <line x1={cx - r} y1={cy + r} x2={cx + r} y2={cy - r} stroke="#ef4444" strokeWidth={1.8} />
                    </g>
                  );
                }
                return (
                  <circle
                    key={`${pt.datasetId}-${pt.pointIndex}`}
                    cx={cx}
                    cy={cy}
                    r={isHover ? 5 : 2.6}
                    fill={isHover ? "var(--text-primary)" : pt.color}
                    stroke={isHover ? pt.color : "none"}
                    strokeWidth={isHover ? 1.8 : 0}
                  />
                );
              })}
          </g>

          {/* Plot border frame (OriginPro box) */}
          <rect
            x={pad.left}
            y={pad.top}
            width={plotW}
            height={plotH}
            fill="none"
            stroke="var(--border-strong)"
            strokeWidth={1.2}
          />

          {/* X ticks & label */}
          {xTicks.map((t) => {
            const x = toPxX(t);
            return (
              <g key={`xt-${t}`}>
                <line x1={x} x2={x} y1={pad.top + plotH} y2={pad.top + plotH - 5} stroke="var(--text-secondary)" />
                <text x={x} y={pad.top + plotH + 16} textAnchor="middle" fill="var(--text-secondary)" fontSize={10.5} className="mono">
                  {formatTick(t)}
                </text>
              </g>
            );
          })}
          <text x={pad.left + plotW / 2} y={size.height - 10} textAnchor="middle" fill="var(--text-primary)" fontSize={12} fontWeight={600}>
            {xLabel}
          </text>

          {/* Left Y ticks & label */}
          {yTicks.map((t) => {
            const y = toPxY(t);
            const label = config.plotMode === "semilog" ? `10^${Number(t.toFixed(1))}` : formatTick(t);
            return (
              <g key={`yt-${t}`}>
                <line x1={pad.left} x2={pad.left + 5} y1={y} y2={y} stroke="var(--text-secondary)" />
                <text x={pad.left - 8} y={y + 3.5} textAnchor="end" fill="var(--text-secondary)" fontSize={10.5} className="mono">
                  {label}
                </text>
              </g>
            );
          })}
          <text
            x={16}
            y={pad.top + plotH / 2}
            textAnchor="middle"
            fill="var(--text-primary)"
            fontSize={12}
            fontWeight={600}
            transform={`rotate(-90 16 ${pad.top + plotH / 2})`}
          >
            {yLabel}
          </text>

          {/* Right Y axis for OPV Power Density */}
          {isOpv && (
            <>
              {pTicks.map((t) => {
                const y = toPxP(t);
                return (
                  <g key={`pt-${t}`}>
                    <line x1={pad.left + plotW - 5} x2={pad.left + plotW} y1={y} y2={y} stroke="var(--text-secondary)" />
                    <text x={pad.left + plotW + 7} y={y + 3.5} textAnchor="start" fill="var(--text-secondary)" fontSize={10.5} className="mono">
                      {formatTick(t)}
                    </text>
                  </g>
                );
              })}
              <text
                x={size.width - 14}
                y={pad.top + plotH / 2}
                textAnchor="middle"
                fill="var(--text-secondary)"
                fontSize={11.5}
                fontWeight={600}
                transform={`rotate(90 ${size.width - 14} ${pad.top + plotH / 2})`}
              >
                Potência, P (mW/cm²)
              </text>
            </>
          )}
        </svg>

        {hoverPoint && (
          <div className="iv-tooltip mono">
            <div>
              V = {(hoverPoint.rawV * vScale).toFixed(3)} {config.voltageUnit} ({hoverPoint.branch})
            </div>
            <div>
              I = {formatSci(hoverPoint.rawI * iScaleBase, 3)} {config.currentUnit}
            </div>
            <div style={{ color: hoverPoint.masked ? "var(--danger)" : "var(--text-muted)" }}>
              {hoverPoint.masked ? "Outlier mascarado (clique p/ restaurar)" : "Clique p/ mascarar outlier"}
            </div>
          </div>
        )}
      </div>

      {/* Interactive series legend */}
      <div className="iv-legend" aria-label="Legenda das séries">
        {datasets.map((ds, idx) => {
          const style = getSeriesStyle(config, ds, idx, paletteId);
          const maskedCount = ds.outlier_mask.filter(Boolean).length;
          return (
            <div
              key={ds.id}
              className={`iv-legend-item ${ds.id === activeDatasetId ? "active" : ""} ${!style.visible ? "muted" : ""}`}
            >
              <input
                type="color"
                className="iv-swatch"
                value={style.color}
                aria-label={`Cor de ${ds.name}`}
                onChange={(e) => onUpdateSeriesStyle(ds.id, { color: e.target.value })}
              />
              <button
                type="button"
                className="iv-legend-btn"
                onClick={() => onSelectDataset(ds.id)}
                title="Selecionar série ativa"
              >
                <span>{style.label}</span>
                {maskedCount > 0 && (
                  <span className="mono" style={{ color: "var(--danger)" }}>
                    ({maskedCount}×)
                  </span>
                )}
              </button>
              <button
                type="button"
                className="iv-legend-btn"
                onClick={() => onUpdateSeriesStyle(ds.id, { visible: !style.visible })}
                aria-label={style.visible ? `Ocultar ${ds.name}` : `Mostrar ${ds.name}`}
                title={style.visible ? "Ocultar série" : "Mostrar série"}
              >
                {style.visible ? <Eye size={13} /> : <EyeOff size={13} />}
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
}
