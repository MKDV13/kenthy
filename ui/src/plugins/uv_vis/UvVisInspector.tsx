import { useEffect, useRef } from "react";
import { GlobalPlotStyleSection } from "../../components/GlobalPlotStyleSection";
import { getBridge } from "../../core/bridge";
import { formatWorkbenchError } from "../../core/errors";
import { EXPORT_FIGURE_EVENT } from "../../core/shortcuts";
import { normalizePlotStyle, PLOT_PALETTES as GLOBAL_PALETTES, useWorkbenchStore } from "../../core/store";
import type { PlotPaletteId } from "../../core/types";
import type { PluginViewProps } from "../registry";
import { getDatasetValues, getUvVisConfig, getUvVisDatasets, updateUvVisConfig } from "./state";
import type { UvVisConfig } from "./types";

function optionalNumber(value: string): number | null {
  return value === "" ? null : Number(value);
}

export function UvVisInspectorView(_props: PluginViewProps) {
  const project = useWorkbenchStore((state) => state.project);
  const updateProject = useWorkbenchStore((state) => state.updateProject);
  const invokePluginTask = useWorkbenchStore((state) => state.invokePluginTask);
  const pushToast = useWorkbenchStore((state) => state.pushToast);
  const config = getUvVisConfig(project);
  const datasets = getUvVisDatasets(project);
  const plotStyle = normalizePlotStyle(project.plot_style);
  const updateConfig = (patch: Partial<UvVisConfig>) => {
    updateProject((draft) => updateUvVisConfig(draft, patch));
  };

  const handleExport = async () => {
    if (datasets.length === 0) return;
    const bridge = getBridge();
    if (!bridge.isNative()) {
      pushToast("warning", "Exportação de figura UV-Vis requer o sidecar Tauri ativo.");
      return;
    }
    const extension = plotStyle.format.toLowerCase();
    try {
      const outputPath = await bridge.pickSaveFile(`uv_vis_${plotStyle.dpi}dpi.${extension}`, [
        { name: plotStyle.format, extensions: [extension] },
      ]);
      if (!outputPath) return;
      await invokePluginTask(
        "uv_vis",
        "export_figure",
        {
          format: plotStyle.format,
          dpi: plotStyle.dpi,
          plot_style: plotStyle,
          output_path: outputPath,
          overwrite: true,
          series: datasets.flatMap((dataset, index) => {
            const values = getDatasetValues(dataset);
            return values
              ? [{
                  label: dataset.name,
                  wavelength_nm: values.wavelength,
                  absorbance_au: values.absorbance,
                  color: plotPaletteColor(project.plot_style?.palette, index),
                  ...analysisOptions(config),
                }]
              : [];
          }),
        },
        { label: "Exportar UV-Vis", initialMessage: `Renderizando ${plotStyle.format} (${plotStyle.dpi} DPI)...` },
      );
      pushToast("success", `Figura UV-Vis ${plotStyle.format} (${plotStyle.dpi} DPI) exportada.`);
    } catch (reason) {
      const message = formatWorkbenchError(reason);
      const cancelled = message.includes("-32001") || message.toLowerCase().includes("cancel");
      pushToast(cancelled ? "warning" : "error", cancelled ? "Exportação UV-Vis cancelada." : `Falha na exportação: ${message}`);
    }
  };

  const exportRef = useRef(handleExport);
  exportRef.current = handleExport;
  useEffect(() => {
    const onExport = () => void exportRef.current();
    window.addEventListener(EXPORT_FIGURE_EVENT, onExport);
    return () => window.removeEventListener(EXPORT_FIGURE_EVENT, onExport);
  }, []);

  const handleBatch = async () => {
    if (!datasets.length) return;
    try {
      const result = await invokePluginTask<{
        summary?: { succeeded?: number; failed?: number };
        errors?: Array<{ error?: string }>;
      }>(
        "uv_vis",
        "batch_process",
        {
          items: datasets.flatMap((dataset) => {
            const values = getDatasetValues(dataset);
            return values
              ? [{ name: dataset.name, wavelength_nm: values.wavelength, absorbance_au: values.absorbance, options: analysisOptions(config) }]
              : [];
          }),
        },
        { label: "Lote UV-Vis", initialMessage: `Analisando ${datasets.length} espectro(s)...` },
      );
      const failed = result.summary?.failed ?? 0;
      pushToast(
        failed ? "warning" : "success",
        `Lote UV-Vis: ${result.summary?.succeeded ?? 0} concluído(s), ${failed} falha(s).${failed ? ` ${result.errors?.[0]?.error ?? ""}` : ""}`,
      );
    } catch (reason) {
      const message = formatWorkbenchError(reason);
      const cancelled = message.includes("-32001") || message.toLowerCase().includes("cancel");
      pushToast(cancelled ? "warning" : "error", cancelled ? "Lote UV-Vis cancelado." : `Falha no lote UV-Vis: ${message}`);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <section className="inspector-section">
        <div className="inspector-section-title">Modelo de Tauc</div>
        <div className="field">
          <label htmlFor="uv-vis-thickness">Espessura da amostra (cm, opcional)</label>
          <input
            id="uv-vis-thickness"
            type="number"
            min="0"
            step="0.0001"
            value={config.thicknessCm ?? ""}
            onChange={(event) => updateConfig({ thicknessCm: optionalNumber(event.target.value) })}
          />
        </div>
        <div className="inspector-grid-2">
          <div className="field">
            <label htmlFor="uv-vis-fit-min">Energia mínima de ajuste (eV)</label>
            <input id="uv-vis-fit-min" type="number" step="0.05" value={config.fitMinEv ?? ""} onChange={(event) => updateConfig({ fitMinEv: optionalNumber(event.target.value) })} />
          </div>
          <div className="field">
            <label htmlFor="uv-vis-fit-max">Energia máxima de ajuste (eV)</label>
            <input id="uv-vis-fit-max" type="number" step="0.05" value={config.fitMaxEv ?? ""} onChange={(event) => updateConfig({ fitMaxEv: optionalNumber(event.target.value) })} />
          </div>
        </div>
        <div className="field">
          <label htmlFor="uv-vis-prominence">Proeminência mínima de pico (AU)</label>
          <input id="uv-vis-prominence" type="number" min="0" step="0.01" value={config.peakProminenceAu} onChange={(event) => updateConfig({ peakProminenceAu: Math.max(0, Number(event.target.value) || 0) })} />
        </div>
      </section>

      <section className="inspector-section">
        <div className="inspector-section-title">Estilo global de publicação</div>
        <GlobalPlotStyleSection idPrefix="uv-vis-plot" compact showTitle={false} />
        <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 8 }}>
          Sem espessura, α é aproximado pela absorbância em unidades arbitrárias.
        </div>
        <div style={{ display: "flex", gap: 6, marginTop: 10 }}>
          <button type="button" className="btn btn-primary" onClick={() => void handleExport()} disabled={datasets.length === 0}>
            Exportar espectros + Tauc
          </button>
          <button type="button" className="btn" onClick={() => void handleBatch()} disabled={datasets.length === 0}>
            Analisar lote
          </button>
        </div>
      </section>
    </div>
  );
}

function analysisOptions(config: UvVisConfig): Record<string, number | null> {
  return {
    thickness_cm: config.thicknessCm,
    fit_min_ev: config.fitMinEv,
    fit_max_ev: config.fitMaxEv,
    peak_prominence_au: config.peakProminenceAu,
  };
}

function plotPaletteColor(palette: PlotPaletteId | undefined, index: number): string {
  const colors = GLOBAL_PALETTES[palette ?? "okabe_ito"];
  return colors[index % colors.length]!;
}
