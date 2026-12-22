import { Copy, Download, FolderDown, ImageDown, RotateCcw } from "lucide-react";
import { useEffect, useRef } from "react";
import { GlobalPlotStyleSection } from "../../components/GlobalPlotStyleSection";
import { getBridge } from "../../core/bridge";
import { formatWorkbenchError } from "../../core/errors";
import { EXPORT_FIGURE_EVENT } from "../../core/shortcuts";
import { normalizePlotStyle, useWorkbenchStore } from "../../core/store";
import type { PluginViewProps } from "../registry";
import {
  buildIvCsvExport,
  formatFixed,
  formatOhms,
  formatSci,
  getIvConfig,
  getIvDatasets,
  patchIvConfig,
  useIvRuntimeStore,
} from "./state";
import type {
  IvBranchFilter,
  IvCurrentUnit,
  IvLegendLoc,
  IvPluginConfig,
  IvVoltageUnit,
} from "./types";

export function IvInspectorView(_props: PluginViewProps) {
  const project = useWorkbenchStore((s) => s.project);
  const updateProject = useWorkbenchStore((s) => s.updateProject);
  const invokePluginTask = useWorkbenchStore((s) => s.invokePluginTask);
  const pushToast = useWorkbenchStore((s) => s.pushToast);

  const linearResults = useIvRuntimeStore((s) => s.linearResults);
  const opvResults = useIvRuntimeStore((s) => s.opvResults);

  const config = getIvConfig(project);
  const plotStyle = normalizePlotStyle(project.plot_style);
  const datasets = getIvDatasets(project);
  const activeDs =
    datasets.find((d) => d.id === config.activeDatasetId) ?? datasets[0] ?? null;
  const maskedCount = activeDs ? activeDs.outlier_mask.filter(Boolean).length : 0;

  const updateCfg = (patch: Partial<IvPluginConfig>) => {
    updateProject((draft) => patchIvConfig(draft, patch));
  };

  const handleResetMask = () => {
    if (!activeDs) return;
    updateProject((draft) => ({
      ...draft,
      datasets: draft.datasets.map((ds) =>
        ds.id === activeDs.id ? { ...ds, outlier_mask: ds.outlier_mask.map(() => false) } : ds,
      ),
    }));
  };

  const handleCopyCsv = async () => {
    if (datasets.length === 0) return;
    const csv = buildIvCsvExport(datasets, config, linearResults, opvResults);
    try {
      await navigator.clipboard.writeText(csv);
      pushToast("success", "Tabela de métricas copiada (CSV).");
    } catch {
      pushToast("warning", "Clipboard indisponível neste ambiente.");
    }
  };

  const handleExportCsv = async () => {
    if (datasets.length === 0) return;
    const csv = buildIvCsvExport(datasets, config, linearResults, opvResults);
    const bridge = getBridge();
    const defaultName = `iv_dc_${config.analysisMode}_metrics.csv`;
    try {
      const target = bridge.isNative()
        ? await bridge.pickSaveFile(defaultName, [{ name: "CSV", extensions: ["csv"] }])
        : defaultName;
      if (!target) return;
      await bridge.writeTextFile(target, csv);
      pushToast("success", `CSV exportado: ${target}`);
    } catch (err) {
      pushToast("error", `Erro ao exportar CSV: ${formatWorkbenchError(err)}`);
    }
  };

  const handleExportFigure = async () => {
    if (datasets.length === 0) return;
    const bridge = getBridge();
    if (!bridge.isNative()) {
      pushToast("warning", "Exportação Matplotlib 150–600 DPI requer o sidecar Tauri ativo.");
      return;
    }
    const ext = plotStyle.format.toLowerCase();
    const modeMap: Record<IvPluginConfig["plotMode"], string> = {
      linear: "linear",
      semilog: "semilog",
      didv: "didv",
      hysteresis: "hysteresis",
      opv: "opv_combined",
    };

    const defaultName = `iv_dc_${config.plotMode}_${plotStyle.dpi}dpi.${ext}`;
    try {
      const target = await bridge.pickSaveFile(defaultName, [
        { name: plotStyle.format, extensions: [ext] },
      ]);
      if (!target) return;
      const visible = datasets.filter((d) => config.seriesStyles[d.id]?.visible ?? true);
      if (visible.length === 0) {
        pushToast("warning", "Nenhuma série visível para exportar.");
        return;
      }
      await invokePluginTask(
        "iv_dc",
        "export_figure",
        {
          mode: modeMap[config.plotMode],
          format: plotStyle.format,
          dpi: plotStyle.dpi,
          plot_style: plotStyle,
          output_path: target,
          overwrite: true,
          options: {
            voltage_unit: config.voltageUnit,
            current_unit: config.currentUnit,
            use_density: config.useCurrentDensity,
            area_cm2: config.areaCm2,
            irradiance_mw_cm2: config.irradianceMwCm2,
            invert_current: config.invertCurrent,
            v_min: config.vMin,
            v_max: config.vMax,
            branch: config.branch,
            include_intercept: config.includeIntercept,
            v0_rectification: config.v0Rectification,
            didv_smooth_window: config.didvSmoothWindow,
            legend_loc: config.legendLoc,
            grid: plotStyle.grid,
          },
          series: visible.map((ds) => {
            const byName = new Map(ds.series.map((s) => [s.name, s.values]));
            return {
              label: config.seriesStyles[ds.id]?.label || ds.name,
              color: config.seriesStyles[ds.id]?.color,
              voltage: byName.get("voltage") ?? [],
              current: byName.get("current") ?? [],
              sweep_sign: byName.get("sweep_sign"),
              outlier_mask: ds.outlier_mask,
            };
          }),
        },
        {
          label: "Exportar Figura",
          initialMessage: `Renderizando ${plotStyle.format} (${plotStyle.dpi} DPI)...`,
        },
      );
      pushToast("success", `Figura ${plotStyle.format} (${plotStyle.dpi} DPI) salva.`);
    } catch (err) {
      const msg = formatWorkbenchError(err);
      const cancelled = msg.includes("-32001") || msg.toLowerCase().includes("cancel");
      pushToast(
        cancelled ? "warning" : "error",
        cancelled ? "Exportação cancelada pelo usuário." : `Erro ao exportar figura: ${msg}`,
      );
    }
  };

  const handleBatchExport = async () => {
    if (datasets.length === 0) return;
    const bridge = getBridge();
    if (!bridge.isNative()) {
      pushToast("warning", "Processamento em lote requer o sidecar Tauri ativo.");
      return;
    }
    const visible = datasets.filter((d) => config.seriesStyles[d.id]?.visible ?? true);
    if (visible.length === 0) {
      pushToast("warning", "Nenhuma série visível para processar em lote.");
      return;
    }
    const ext = plotStyle.format.toLowerCase();
    const modeMap: Record<IvPluginConfig["plotMode"], string> = {
      linear: "linear",
      semilog: "semilog",
      didv: "didv",
      hysteresis: "hysteresis",
      opv: "opv_combined",
    };

    try {
      const samplePath = await bridge.pickSaveFile(`lote_iv_dc.${ext}`, [
        { name: `${plotStyle.format} (diretório de saída)`, extensions: [ext] },
      ]);
      if (!samplePath) return;
      const sepIdx = Math.max(samplePath.lastIndexOf("\\"), samplePath.lastIndexOf("/"));
      const exportDir = sepIdx >= 0 ? samplePath.slice(0, sepIdx) : samplePath;
      if (!exportDir) {
        pushToast("warning", "Diretório de saída inválido.");
        return;
      }

      const items = visible.map((ds) => {
        const byName = new Map(ds.series.map((s) => [s.name, s.values]));
        return {
          id: ds.id,
          label: config.seriesStyles[ds.id]?.label || ds.name,
          color: config.seriesStyles[ds.id]?.color,
          voltage: byName.get("voltage") ?? [],
          current: byName.get("current") ?? [],
          sweep_sign: byName.get("sweep_sign"),
          outlier_mask: ds.outlier_mask,
          input_is_j: Boolean(ds.metadata.input_is_current_density),
          input_j_unit:
            typeof ds.metadata.input_j_unit === "string"
              ? ds.metadata.input_j_unit
              : "mA/cm²",
        };
      });

      const res = await invokePluginTask<{
        summary?: { total?: number; succeeded?: number; failed?: number };
        errors?: Array<{ item?: string; error?: string }>;
      }>(
        "iv_dc",
        "batch_process",
        {
          items,
          mode: config.analysisMode === "opv" ? "opv" : "linear",
          export_dir: exportDir,
          figure_mode: modeMap[config.plotMode],
          format: plotStyle.format,
          dpi: plotStyle.dpi,
          plot_style: plotStyle,
          overwrite: false,
          analysis_options: {
            v_min: config.vMin,
            v_max: config.vMax,
            branch: config.branch,
            include_intercept: config.includeIntercept,
            geom_factor: config.geomFactor,
            area_cm2: config.areaCm2,
            irradiance: config.irradianceMwCm2,
            invert_current: config.invertCurrent,
            v0_rectification: config.v0Rectification,
            didv_smooth_window: config.didvSmoothWindow,
          },
          figure_options: {
            voltage_unit: config.voltageUnit,
            current_unit: config.currentUnit,
            use_density: config.useCurrentDensity,
            area_cm2: config.areaCm2,
            irradiance_mw_cm2: config.irradianceMwCm2,
            invert_current: config.invertCurrent,
            v_min: config.vMin,
            v_max: config.vMax,
            branch: config.branch,
            include_intercept: config.includeIntercept,
            v0_rectification: config.v0Rectification,
            didv_smooth_window: config.didvSmoothWindow,
            legend_loc: config.legendLoc,
            grid: plotStyle.grid,
          },
        },
        {
          label: "Lote I×V",
          initialMessage: `Processando lote de ${items.length} série(s)...`,
        },
      );

      const ok = res.summary?.succeeded ?? 0;
      const fail = res.summary?.failed ?? 0;
      if (fail > 0) {
        const firstErr = res.errors?.[0]?.error ?? "";
        pushToast("warning", `Lote concluído: ${ok} ok, ${fail} falha(s). ${firstErr}`);
      } else {
        pushToast("success", `Lote concluído: ${ok} figura(s) salva(s) em ${exportDir}`);
      }
    } catch (err) {
      const msg = formatWorkbenchError(err);
      const cancelled = msg.includes("-32001") || msg.toLowerCase().includes("cancel");
      pushToast(
        cancelled ? "warning" : "error",
        cancelled ? "Lote cancelado pelo usuário." : `Erro no lote I×V: ${msg}`,
      );
    }
  };

  const exportFigureRef = useRef(handleExportFigure);
  exportFigureRef.current = handleExportFigure;

  useEffect(() => {
    const handleExportRequest = () => {
      void exportFigureRef.current();
    };
    window.addEventListener(EXPORT_FIGURE_EVENT, handleExportRequest);
    return () => window.removeEventListener(EXPORT_FIGURE_EVENT, handleExportRequest);
  }, []);

  const activeLin = activeDs ? linearResults[activeDs.id] : undefined;
  const activeOpv = activeDs ? opvResults[activeDs.id] : undefined;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      {/* Mode switch */}
      <div className="iv-inspector-section">
        <span className="iv-inspector-title">Modo de Análise</span>
        <div className="iv-segmented" role="tablist" aria-label="Modo de análise I×V">
          <button
            type="button"
            className={config.analysisMode === "ohmic" ? "active" : ""}
            onClick={() => updateCfg({ analysisMode: "ohmic", plotMode: config.plotMode === "opv" ? "linear" : config.plotMode })}
          >
            Ôhmico / DC
          </button>
          <button
            type="button"
            className={config.analysisMode === "opv" ? "active" : ""}
            onClick={() => updateCfg({ analysisMode: "opv", plotMode: "opv" })}
          >
            OPV (J×V)
          </button>
        </div>
      </div>

      {/* Units */}
      <div className="iv-inspector-section">
        <span className="iv-inspector-title">Unidades</span>
        <div className="iv-grid-2">
          <div className="field">
            <label htmlFor="iv-v-unit">Tensão</label>
            <select
              id="iv-v-unit"
              className="iv-select"
              value={config.voltageUnit}
              onChange={(e) => updateCfg({ voltageUnit: e.target.value as IvVoltageUnit })}
            >
              <option value="V">V</option>
              <option value="mV">mV</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="iv-i-unit">Corrente</label>
            <select
              id="iv-i-unit"
              className="iv-select"
              value={config.currentUnit}
              onChange={(e) => updateCfg({ currentUnit: e.target.value as IvCurrentUnit })}
            >
              <option value="A">A</option>
              <option value="mA">mA</option>
              <option value="µA">µA</option>
              <option value="nA">nA</option>
            </select>
          </div>
        </div>
        {config.analysisMode === "ohmic" && (
          <label className="iv-check-row">
            <input
              type="checkbox"
              checked={config.useCurrentDensity}
              onChange={(e) => updateCfg({ useCurrentDensity: e.target.checked })}
            />
            <span>Exibir densidade J ({config.currentUnit}/cm²)</span>
          </label>
        )}
      </div>

      {/* Brush window */}
      <div className="iv-inspector-section">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <span className="iv-inspector-title">Janela de Ajuste (V)</span>
          <button
            type="button"
            className="btn"
            style={{ height: 22, padding: "0 6px", fontSize: 10 }}
            onClick={() => updateCfg({ vMin: null, vMax: null })}
          >
            <RotateCcw size={11} />
            <span>Reset</span>
          </button>
        </div>
        <div className="iv-grid-2">
          <div className="field">
            <label htmlFor="iv-vmin">V min (V)</label>
            <input
              id="iv-vmin"
              type="number"
              step="0.05"
              value={config.vMin ?? ""}
              placeholder="auto"
              onChange={(e) =>
                updateCfg({ vMin: e.target.value === "" ? null : Number(e.target.value) })
              }
            />
          </div>
          <div className="field">
            <label htmlFor="iv-vmax">V max (V)</label>
            <input
              id="iv-vmax"
              type="number"
              step="0.05"
              value={config.vMax ?? ""}
              placeholder="auto"
              onChange={(e) =>
                updateCfg({ vMax: e.target.value === "" ? null : Number(e.target.value) })
              }
            />
          </div>
        </div>
        <div className="field">
          <label htmlFor="iv-branch">Ramo da varredura</label>
          <select
            id="iv-branch"
            className="iv-select"
            value={config.branch}
            onChange={(e) => updateCfg({ branch: e.target.value as IvBranchFilter })}
          >
            <option value="all">Ida + Volta</option>
            <option value="forward">Somente Ida (ΔV &gt; 0)</option>
            <option value="reverse">Somente Volta (ΔV &lt; 0)</option>
          </select>
        </div>
      </div>

      {/* Mode-specific parameters */}
      {config.analysisMode === "opv" ? (
        <div className="iv-inspector-section">
          <span className="iv-inspector-title">Parâmetros OPV</span>
          <div className="iv-grid-2">
            <div className="field">
              <label htmlFor="iv-area">Área ativa (cm²)</label>
              <input
                id="iv-area"
                type="number"
                step="0.01"
                min="0.0001"
                value={config.areaCm2}
                onChange={(e) => updateCfg({ areaCm2: Math.max(1e-6, Number(e.target.value) || 0.1) })}
              />
            </div>
            <div className="field">
              <label htmlFor="iv-irr" title="Irradiância incidente (mW/cm²)">Irrad. (mW/cm²)</label>
              <input
                id="iv-irr"
                type="number"
                step="1"
                min="0.1"
                value={config.irradianceMwCm2}
                onChange={(e) =>
                  updateCfg({ irradianceMwCm2: Math.max(0.1, Number(e.target.value) || 100) })
                }
              />
            </div>
          </div>
          <label className="iv-check-row">
            <input
              type="checkbox"
              checked={config.invertCurrent}
              onChange={(e) => updateCfg({ invertCurrent: e.target.checked })}
            />
            <span>Inverter sinal da corrente (I → −I)</span>
          </label>
        </div>
      ) : (
        <div className="iv-inspector-section">
          <span className="iv-inspector-title">Parâmetros Ôhmicos</span>
          <label className="iv-check-row">
            <input
              type="checkbox"
              checked={config.includeIntercept}
              onChange={(e) => updateCfg({ includeIntercept: e.target.checked })}
            />
            <span>Incluir intercepto linear (I₀)</span>
          </label>
          <div className="iv-grid-2">
            <div className="field">
              <label htmlFor="iv-k">Fator k (m⁻¹)</label>
              <input
                id="iv-k"
                type="number"
                step="0.1"
                min="0"
                value={config.geomFactor}
                onChange={(e) => updateCfg({ geomFactor: Math.max(0, Number(e.target.value) || 0) })}
              />
            </div>
            <div className="field">
              <label htmlFor="iv-v0">V₀ retif. (V)</label>
              <input
                id="iv-v0"
                type="number"
                step="0.1"
                min="0.05"
                value={config.v0Rectification}
                onChange={(e) =>
                  updateCfg({ v0Rectification: Math.max(0.05, Number(e.target.value) || 1.0) })
                }
              />
            </div>
          </div>
          <div className="field">
            <label htmlFor="iv-savgol">Suavização dI/dV (janela SavGol)</label>
            <input
              id="iv-savgol"
              type="number"
              step="2"
              min="0"
              max="31"
              value={config.didvSmoothWindow}
              onChange={(e) => updateCfg({ didvSmoothWindow: Math.max(0, Number(e.target.value) || 0) })}
            />
          </div>
        </div>
      )}

      {/* Active metrics summary */}
      {activeDs && (
        <div className="iv-inspector-section">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span className="iv-inspector-title">Resumo · {activeDs.name}</span>
            {maskedCount > 0 && (
              <button
                type="button"
                className="btn"
                style={{ height: 22, padding: "0 6px", fontSize: 10, color: "var(--danger)" }}
                onClick={handleResetMask}
              >
                Limpar {maskedCount} outlier(s)
              </button>
            )}
          </div>
          {config.analysisMode === "opv" && activeOpv ? (
            <div className="kv-list mono">
              <div className="kv-row">
                <span className="kv-key">Condição</span>
                <span className="kv-val">{activeOpv.condition}</span>
              </div>
              <div className="kv-row">
                <span className="kv-key">Jsc (mA/cm²)</span>
                <span className="kv-val">{formatFixed(activeOpv.metrics.j_sc_ma_cm2, 2)}</span>
              </div>
              <div className="kv-row">
                <span className="kv-key">Voc (V)</span>
                <span className="kv-val">{formatFixed(activeOpv.metrics.v_oc_v, 3)}</span>
              </div>
              <div className="kv-row">
                <span className="kv-key">FF (%)</span>
                <span className="kv-val">{formatFixed(activeOpv.metrics.ff_pct, 1)}</span>
              </div>
              <div className="kv-row">
                <span className="kv-key">PCE (%)</span>
                <span className="kv-val">{formatFixed(activeOpv.metrics.pce_pct, 2)}</span>
              </div>
              <div className="kv-row">
                <span className="kv-key">Rs (Ω·cm²)</span>
                <span className="kv-val">{formatFixed(activeOpv.metrics.r_s_ohm_cm2, 1)}</span>
              </div>
              <div className="kv-row">
                <span className="kv-key">Rsh (Ω·cm²)</span>
                <span className="kv-val">{formatFixed(activeOpv.metrics.r_sh_ohm_cm2, 1)}</span>
              </div>
            </div>
          ) : activeLin ? (
            <div className="kv-list mono">
              <div className="kv-row">
                <span className="kv-key">R</span>
                <span className="kv-val">{formatOhms(activeLin.ohmic.r_ohms)}</span>
              </div>
              <div className="kv-row">
                <span className="kv-key">G (S)</span>
                <span className="kv-val">{formatSci(activeLin.ohmic.conductance_s, 3)}</span>
              </div>
              <div className="kv-row">
                <span className="kv-key">R²</span>
                <span className="kv-val">{formatFixed(activeLin.ohmic.r2, 5)}</span>
              </div>
              <div className="kv-row">
                <span className="kv-key">σ (S/m)</span>
                <span className="kv-val">{formatSci(activeLin.ohmic.sigma_sm, 3)}</span>
              </div>
              <div className="kv-row">
                <span className="kv-key">Histerese (W)</span>
                <span className="kv-val">{formatSci(activeLin.hysteresis.area_histerese_w, 3)}</span>
              </div>
              <div className="kv-row">
                <span className="kv-key">Pontos / Out.</span>
                <span className="kv-val">
                  {activeLin.ohmic.n_points} / {activeLin.ohmic.n_masked_excluded}
                </span>
              </div>
            </div>
          ) : null}
        </div>
      )}

      {/* Export section (linked to global OriginPro publication style) */}
      <div className="iv-inspector-section" style={{ borderBottom: "none", paddingBottom: 0 }}>
        <span className="iv-inspector-title">Estilo Global &amp; Exportação</span>
        <GlobalPlotStyleSection idPrefix="iv-plot" compact showTitle={false} />
        <div className="field">
          <label htmlFor="iv-leg">Legenda na figura</label>
          <select
            id="iv-leg"
            className="iv-select"
            value={config.legendLoc}
            onChange={(e) => updateCfg({ legendLoc: e.target.value as IvLegendLoc })}
          >
            <option value="best">Automática (best)</option>
            <option value="upper left">Superior esquerda</option>
            <option value="lower right">Inferior direita</option>
            <option value="outside_right">Externa à direita</option>
            <option value="none">Ocultar legenda</option>
          </select>
        </div>
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => void handleExportFigure()}
          disabled={datasets.length === 0}
          title="Exportar figura em alta resolução (Ctrl+E)"
        >
          <ImageDown size={14} />
          <span>
            Exportar {plotStyle.format} ({plotStyle.dpi} DPI)
          </span>
        </button>
        <button
          type="button"
          className="btn"
          onClick={() => void handleBatchExport()}
          disabled={datasets.length === 0}
          title="Processar e exportar todas as séries visíveis em lote (não sobrescreve arquivos existentes)"
        >
          <FolderDown size={14} />
          <span>Lote de Figuras ({plotStyle.format})</span>
        </button>
        <div className="iv-grid-2">
          <button type="button" className="btn" onClick={() => void handleCopyCsv()} disabled={datasets.length === 0}>
            <Copy size={13} />
            <span>Copiar CSV</span>
          </button>
          <button type="button" className="btn" onClick={() => void handleExportCsv()} disabled={datasets.length === 0}>
            <Download size={13} />
            <span>Salvar CSV</span>
          </button>
        </div>
      </div>
    </div>
  );
}
