import { PLOT_PALETTES, normalizePlotStyle, useWorkbenchStore } from "../core/store";
import type {
  PlotExportDpi,
  PlotExportFormat,
  PlotLegendLoc,
  PlotPaletteId,
  PlotPresetId,
} from "../core/types";

interface GlobalPlotStyleSectionProps {
  idPrefix?: string;
  showTitle?: boolean;
  title?: string;
  compact?: boolean;
}

export function GlobalPlotStyleSection({
  idPrefix = "global-plot",
  showTitle = true,
  title = "Estilo Global de Publicação",
  compact = false,
}: GlobalPlotStyleSectionProps) {
  const rawPlotStyle = useWorkbenchStore((s) => s.project.plot_style);
  const applyPlotPreset = useWorkbenchStore((s) => s.applyPlotPreset);
  const updatePlotStyle = useWorkbenchStore((s) => s.updatePlotStyle);

  const plotStyle = normalizePlotStyle(rawPlotStyle);
  const paletteColors = PLOT_PALETTES[plotStyle.palette];

  return (
    <div>
      {showTitle && <div className="inspector-section-title">{title}</div>}
      <div style={{ display: "flex", flexDirection: "column", gap: compact ? 7 : 8 }}>
        <div className="field">
          <label htmlFor={`${idPrefix}-preset`}>Preset OriginPro</label>
          <select
            id={`${idPrefix}-preset`}
            className="inspector-select"
            value={plotStyle.preset}
            onChange={(e) => applyPlotPreset(e.target.value as PlotPresetId)}
          >
            <option value="origin_publication">
              {compact ? "Publicação OriginPro" : "Publicação OriginPro (7.2×5.0 in)"}
            </option>
            <option value="presentation">
              {compact ? "Apresentação" : "Apresentação (8.6×5.4 in)"}
            </option>
            <option value="compact_paper">
              {compact ? "Artigo Compacto" : "Artigo Compacto (3.5×2.7 in)"}
            </option>
            <option value="acs_single">
              {compact ? "ACS 1 coluna" : "ACS 1 coluna (3.33×2.5 in)"}
            </option>
            <option value="acs_double">
              {compact ? "ACS 2 colunas" : "ACS 2 colunas (7.0×4.4 in)"}
            </option>
            <option value="nature_single">
              {compact ? "Nature 1 coluna" : "Nature 1 coluna (3.5×2.6 in)"}
            </option>
            <option value="abnt_thesis">
              {compact ? "ABNT Dissertação/Tese" : "ABNT Dissertação/Tese (6.3×4.2 in)"}
            </option>
          </select>
        </div>

        <div className="field">
          <label
            htmlFor={`${idPrefix}-palette`}
            style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}
          >
            <span>Paleta</span>
            <span className="style-swatches" aria-hidden="true">
              {paletteColors.slice(0, 5).map((hex) => (
                <span key={hex} className="style-swatch-dot" style={{ background: hex }} />
              ))}
            </span>
          </label>
          <select
            id={`${idPrefix}-palette`}
            className="inspector-select"
            value={plotStyle.palette}
            onChange={(e) => updatePlotStyle({ palette: e.target.value as PlotPaletteId })}
          >
            <option value="okabe_ito">
              {compact ? "Okabe-Ito" : "Okabe-Ito (Daltonismo seguro)"}
            </option>
            <option value="paul_tol">
              {compact ? "Paul Tol" : "Paul Tol (Daltonismo seguro)"}
            </option>
            <option value="classic_lab">Clássica Lab</option>
            <option value="grayscale_pub">
              {compact ? "Escala de cinza" : "Escala de cinza (Publicação P&B)"}
            </option>
          </select>
        </div>

        <div className="inspector-grid-2">
          <div className="field">
            <label htmlFor={`${idPrefix}-dpi`}>DPI</label>
            <select
              id={`${idPrefix}-dpi`}
              className="inspector-select"
              value={plotStyle.dpi}
              onChange={(e) => updatePlotStyle({ dpi: Number(e.target.value) as PlotExportDpi })}
            >
              <option value={150}>150 DPI</option>
              <option value={300}>300 DPI</option>
              <option value={600}>600 DPI</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor={`${idPrefix}-format`}>Formato</label>
            <select
              id={`${idPrefix}-format`}
              className="inspector-select"
              value={plotStyle.format}
              onChange={(e) => updatePlotStyle({ format: e.target.value as PlotExportFormat })}
            >
              <option value="PNG">PNG</option>
              <option value="SVG">SVG</option>
              <option value="PDF">PDF</option>
            </select>
          </div>
        </div>

        <div className="field">
          <label htmlFor={`${idPrefix}-legend`}>Legenda</label>
          <select
            id={`${idPrefix}-legend`}
            className="inspector-select"
            value={plotStyle.legend_loc === "none" ? "hidden" : plotStyle.legend_loc}
            onChange={(e) => updatePlotStyle({ legend_loc: e.target.value as PlotLegendLoc })}
          >
            <option value="best">Automática (best)</option>
            <option value="upper left">Superior esquerda</option>
            <option value="upper right">Superior direita</option>
            <option value="lower left">Inferior esquerda</option>
            <option value="lower right">Inferior direita</option>
            <option value="outside_right">Externa à direita</option>
            <option value="outside_top">Externa acima</option>
            <option value="outside_bottom">Externa abaixo</option>
            <option value="hidden">Oculta</option>
          </select>
        </div>

        <div className="inspector-grid-2">
          <label className="inspector-check">
            <input
              type="checkbox"
              checked={plotStyle.grid}
              onChange={(e) => updatePlotStyle({ grid: e.target.checked })}
            />
            <span>Grade</span>
          </label>
          <label className="inspector-check">
            <input
              type="checkbox"
              checked={plotStyle.ticks_in}
              onChange={(e) => updatePlotStyle({ ticks_in: e.target.checked })}
            />
            <span>{compact ? "Ticks int." : "Ticks internos"}</span>
          </label>
        </div>

        <label className="inspector-check">
          <input
            type="checkbox"
            checked={plotStyle.decimal_comma}
            onChange={(e) => updatePlotStyle({ decimal_comma: e.target.checked })}
          />
          <span>{compact ? "Vírgula dec." : "Vírgula decimal (ABNT)"}</span>
        </label>
      </div>
    </div>
  );
}
