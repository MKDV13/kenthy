import { useEffect, useRef } from "react";
import { GlobalPlotStyleSection } from "../../components/GlobalPlotStyleSection";
import { getBridge } from "../../core/bridge";
import { formatWorkbenchError } from "../../core/errors";
import { EXPORT_FIGURE_EVENT } from "../../core/shortcuts";
import { normalizePlotStyle, PLOT_PALETTES, useWorkbenchStore } from "../../core/store";
import type { PluginViewProps } from "../registry";
import { getITimeDatasets, getITimeValues } from "./state";

export function ITimeInspectorView(_props: PluginViewProps) {
  const project = useWorkbenchStore((state) => state.project);
  const invokePluginTask = useWorkbenchStore((state) => state.invokePluginTask);
  const pushToast = useWorkbenchStore((state) => state.pushToast);
  const datasets = getITimeDatasets(project);
  const style = normalizePlotStyle(project.plot_style);

  const exportFigure = async () => {
    if (!datasets.length) return;
    const bridge = getBridge();
    if (!bridge.isNative()) {
      pushToast("warning", "Exportação de figura i(t) requer o sidecar Tauri ativo.");
      return;
    }
    const extension = style.format.toLowerCase();
    try {
      const outputPath = await bridge.pickSaveFile(`i_t_${style.dpi}dpi.${extension}`, [
        { name: style.format, extensions: [extension] },
      ]);
      if (!outputPath) return;
      await invokePluginTask(
        "i_t",
        "export_figure",
        {
          format: style.format,
          dpi: style.dpi,
          plot_style: style,
          output_path: outputPath,
          series: datasets.flatMap((dataset, index) => {
            const values = getITimeValues(dataset);
            const colors = PLOT_PALETTES[style.palette];
            return values ? [{
              label: dataset.name,
              time_s: values.time,
              current_a: values.current,
              color: colors[index % colors.length],
            }] : [];
          }),
        },
        { label: "Exportar i(t)", initialMessage: `Renderizando ${style.format} (${style.dpi} DPI)...` },
      );
      pushToast("success", `Figura i(t) ${style.format} (${style.dpi} DPI) exportada.`);
    } catch (reason) {
      const message = formatWorkbenchError(reason);
      const cancelled = message.includes("-32001") || message.toLowerCase().includes("cancel");
      pushToast(cancelled ? "warning" : "error", cancelled ? "Exportação i(t) cancelada." : `Falha na exportação: ${message}`);
    }
  };

  const exportRef = useRef(exportFigure);
  exportRef.current = exportFigure;
  useEffect(() => {
    const onExport = () => void exportRef.current();
    window.addEventListener(EXPORT_FIGURE_EVENT, onExport);
    return () => window.removeEventListener(EXPORT_FIGURE_EVENT, onExport);
  }, []);

  const runBatch = async () => {
    if (!datasets.length) return;
    try {
      const result = await invokePluginTask<{
        summary?: { succeeded?: number; failed?: number };
        errors?: Array<{ error?: string }>;
      }>(
        "i_t",
        "batch_process",
        {
          items: datasets.flatMap((dataset) => {
            const values = getITimeValues(dataset);
            return values ? [{ name: dataset.name, time_s: values.time, current_a: values.current }] : [];
          }),
        },
        { label: "Lote i(t)", initialMessage: `Analisando ${datasets.length} série(s)...` },
      );
      const failed = result.summary?.failed ?? 0;
      pushToast(
        failed ? "warning" : "success",
        `Lote i(t): ${result.summary?.succeeded ?? 0} concluído(s), ${failed} falha(s).${failed ? ` ${result.errors?.[0]?.error ?? ""}` : ""}`,
      );
    } catch (reason) {
      const message = formatWorkbenchError(reason);
      const cancelled = message.includes("-32001") || message.toLowerCase().includes("cancel");
      pushToast(cancelled ? "warning" : "error", cancelled ? "Lote i(t) cancelado." : `Falha no lote i(t): ${message}`);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <section className="inspector-section">
        <div className="inspector-section-title">Estilo global de publicação</div>
        <GlobalPlotStyleSection idPrefix="i-t-plot" compact showTitle={false} />
        <div style={{ display: "flex", gap: 6, marginTop: 10 }}>
          <button type="button" className="btn btn-primary" onClick={() => void exportFigure()} disabled={!datasets.length} title="Exportar figura em alta resolução (Ctrl+E)">
            Exportar figura i(t)
          </button>
          <button type="button" className="btn" onClick={() => void runBatch()} disabled={!datasets.length}>
            Analisar lote
          </button>
        </div>
      </section>
    </div>
  );
}
