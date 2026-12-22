import { AlertTriangle, FileSpreadsheet, Sparkles, UploadCloud } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { getBridge } from "../../core/bridge";
import { formatWorkbenchError } from "../../core/errors";
import { normalizePlotStyle, useWorkbenchStore } from "../../core/store";
import type { ScientificDataset } from "../../core/types";
import type { PluginViewProps, UiPluginEntry } from "../registry";
import { IvChart } from "./IvChart";
import { IvInspectorView } from "./IvInspector";
import "./iv_dc.css";
import {
  buildDemoOhmicCsv,
  buildDemoOpvCsvPair,
  computeLinearPreview,
  computeOpvPreview,
  parseCsvPreview,
} from "./previewFallback";
import {
  extractIvSeries,
  formatFixed,
  formatOhms,
  formatSci,
  getIvConfig,
  getIvDatasets,
  patchIvConfig,
  useIvRuntimeStore,
} from "./state";
import {
  IV_DC_MANIFEST,
  type IvLinearAnalysisResponse,
  type IvOpvAnalysisResponse,
  type IvPlotMode,
  type IvSeriesStyle,
} from "./types";

const PLOT_TABS: Array<{ id: IvPlotMode; label: string }> = [
  { id: "linear", label: "Linear (I×V)" },
  { id: "semilog", label: "Semi-log (|I|×V)" },
  { id: "didv", label: "dI/dV" },
  { id: "hysteresis", label: "Histerese" },
  { id: "opv", label: "OPV (J×V / P×V)" },
];

function arrayBufferToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

export function IvDcMainView({ manifest }: PluginViewProps) {
  const project = useWorkbenchStore((s) => s.project);
  const updateProject = useWorkbenchStore((s) => s.updateProject);
  const invokePluginTask = useWorkbenchStore((s) => s.invokePluginTask);
  const pushToast = useWorkbenchStore((s) => s.pushToast);

  const linearResults = useIvRuntimeStore((s) => s.linearResults);
  const opvResults = useIvRuntimeStore((s) => s.opvResults);
  const analyzing = useIvRuntimeStore((s) => s.analyzing);
  const analysisError = useIvRuntimeStore((s) => s.error);
  const setLinearResults = useIvRuntimeStore((s) => s.setLinearResults);
  const setOpvResults = useIvRuntimeStore((s) => s.setOpvResults);
  const setAnalyzing = useIvRuntimeStore((s) => s.setAnalyzing);
  const setError = useIvRuntimeStore((s) => s.setError);

  const [isDragOver, setIsDragOver] = useState(false);
  const reqSeqRef = useRef(0);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const config = useMemo(() => getIvConfig(project), [project]);
  const plotStyle = useMemo(() => normalizePlotStyle(project.plot_style), [project.plot_style]);
  const datasets = useMemo(() => getIvDatasets(project), [project.datasets]);
  const activeDs =
    datasets.find((d) => d.id === config.activeDatasetId) ?? datasets[0] ?? null;

  const appendDatasets = (added: ScientificDataset[], switchMode?: "ohmic" | "opv") => {
    if (!added.length) return;
    updateProject((draft) => {
      const next = patchIvConfig(draft, {
        activeDatasetId: added[0]!.id,
        vMin: null,
        vMax: null,
        ...(switchMode
          ? {
              analysisMode: switchMode,
              plotMode: switchMode === "opv" ? "opv" : "linear",
            }
          : {}),
      });
      return {
        ...next,
        datasets: [...next.datasets, ...added],
      };
    });
  };

  const ingestViaRpcOrPreview = async (
    payloadFiles: Array<{ name: string; content_base64?: string; content_text?: string; path?: string }>,
    switchMode?: "ohmic" | "opv",
  ) => {
    const bridge = getBridge();
    try {
      if (bridge.isNative()) {
        const res = await invokePluginTask(
          manifest.id,
          "parse_files",
          { files: payloadFiles },
          {
            label: "Importar I×V",
            initialMessage: `Lendo ${payloadFiles.length} arquivo(s) I×V...`,
          },
        );
        const parsed = Array.isArray(res.datasets) ? (res.datasets as ScientificDataset[]) : [];
        const errs = Array.isArray(res.errors) ? (res.errors as Array<{ file: string; error: string }>) : [];
        appendDatasets(parsed, switchMode);
        if (parsed.length > 0) {
          pushToast("success", `${parsed.length} curva(s) I×V importada(s).`);
        }
        if (errs.length > 0) {
          pushToast("warning", `Falha em ${errs.length} arquivo(s): ${errs[0]?.error ?? ""}`);
        }
      } else {
        const parsed = payloadFiles
          .filter((f) => f.content_text !== undefined)
          .map((f) => parseCsvPreview(f.name, f.content_text!));
        appendDatasets(parsed, switchMode);
        if (parsed.length > 0) {
          pushToast("info", `${parsed.length} curva(s) carregada(s) em modo preview web.`);
        }
      }
    } catch (err) {
      const msg = formatWorkbenchError(err);
      const cancelled = msg.includes("-32001") || msg.toLowerCase().includes("cancel");
      pushToast(
        cancelled ? "warning" : "error",
        cancelled ? "Importação I×V cancelada pelo usuário." : `Erro ao importar arquivos I×V: ${msg}`,
      );
    }
  };

  const handlePickFiles = async () => {
    const bridge = getBridge();
    if (bridge.isNative()) {
      const paths = await bridge.pickOpenFiles([
        { name: "Curvas I×V", extensions: ["csv", "txt", "dat", "tsv", "xls"] },
      ]);
      if (paths.length === 0) return;
      await ingestViaRpcOrPreview(paths.map((p) => ({ name: p.split(/[\\/]/).pop() || p, path: p })));
      return;
    }
    fileInputRef.current?.click();
  };

  const handleDropFiles = async (fileList: FileList) => {
    const files = Array.from(fileList);
    if (!files.length) return;
    const bridge = getBridge();
    const payload = await Promise.all(
      files.map(async (file) => {
        if (bridge.isNative()) {
          const buf = await file.arrayBuffer();
          return { name: file.name, content_base64: arrayBufferToBase64(buf) };
        }
        return { name: file.name, content_text: await file.text() };
      }),
    );
    await ingestViaRpcOrPreview(payload);
  };

  const handleLoadDemoOhmic = async () => {
    await ingestViaRpcOrPreview(
      [{ name: "P3HT_dc_demo.csv", content_text: buildDemoOhmicCsv() }],
      "ohmic",
    );
  };

  const handleLoadDemoOpv = async () => {
    const { lightCsv, darkCsv } = buildDemoOpvCsvPair();
    await ingestViaRpcOrPreview(
      [
        { name: "OPV_AM15G_light.csv", content_text: lightCsv },
        { name: "OPV_dark.csv", content_text: darkCsv },
      ],
      "opv",
    );
  };

  // Debounced analysis invocation against the Python sidecar (or browser preview fallback).
  useEffect(() => {
    if (datasets.length === 0) {
      const runtime = useIvRuntimeStore.getState();
      if (
        Object.keys(runtime.linearResults).length > 0 ||
        Object.keys(runtime.opvResults).length > 0 ||
        runtime.error !== null ||
        runtime.analyzing
      ) {
        runtime.reset();
      }
      return;
    }

    const seq = ++reqSeqRef.current;
    const timer = window.setTimeout(async () => {
      const bridge = getBridge();
      setAnalyzing(true);
      try {
        if (config.analysisMode === "opv") {
          const nextOpv: Record<string, IvOpvAnalysisResponse> = {};
          await Promise.all(
            datasets.map(async (ds) => {
              const s = extractIvSeries(ds);
              if (bridge.isNative()) {
                const opvRes = await bridge.invokePlugin(manifest.id, "analyze_opv", {
                  voltage: s.voltage,
                  current: s.current,
                  sweep_sign: s.sweepSign,
                  outlier_mask: ds.outlier_mask,
                  v_min: config.vMin,
                  v_max: config.vMax,
                  branch: config.branch,
                  area_cm2: config.areaCm2,
                  irradiance: config.irradianceMwCm2,
                  input_is_j: s.inputIsJ,
                  input_j_unit: s.inputJUnit,
                  invert_current: config.invertCurrent,
                });
                nextOpv[ds.id] = opvRes as unknown as IvOpvAnalysisResponse;
              } else {
                nextOpv[ds.id] = computeOpvPreview(s.voltage, s.current, ds.outlier_mask, config);
              }
            }),
          );
          if (reqSeqRef.current === seq) {
            setOpvResults(nextOpv);
          }
        } else {
          const nextLin: Record<string, IvLinearAnalysisResponse> = {};
          await Promise.all(
            datasets.map(async (ds) => {
              const s = extractIvSeries(ds);
              if (bridge.isNative()) {
                const linRes = await bridge.invokePlugin(manifest.id, "analyze_linear", {
                  voltage: s.voltage,
                  current: s.current,
                  sweep_sign: s.sweepSign,
                  outlier_mask: ds.outlier_mask,
                  v_min: config.vMin,
                  v_max: config.vMax,
                  branch: config.branch,
                  include_intercept: config.includeIntercept,
                  geom_factor: config.geomFactor,
                  area_cm2: config.areaCm2,
                  v0_rectification: config.v0Rectification,
                  didv_smooth_window: config.didvSmoothWindow,
                });
                nextLin[ds.id] = linRes as unknown as IvLinearAnalysisResponse;
              } else {
                nextLin[ds.id] = computeLinearPreview(
                  s.voltage,
                  s.current,
                  ds.outlier_mask,
                  s.sweepSign,
                  config,
                );
              }
            }),
          );
          if (reqSeqRef.current === seq) {
            setLinearResults(nextLin);
          }
        }
      } catch (err) {
        if (reqSeqRef.current === seq) {
          setError(err instanceof Error ? err.message : String(err));
        }
      } finally {
        if (reqSeqRef.current === seq) {
          setAnalyzing(false);
        }
      }
    }, 120);

    return () => window.clearTimeout(timer);
  }, [
    manifest.id,
    datasets,
    config.analysisMode,
    config.vMin,
    config.vMax,
    config.branch,
    config.includeIntercept,
    config.geomFactor,
    config.areaCm2,
    config.irradianceMwCm2,
    config.invertCurrent,
    config.v0Rectification,
    config.didvSmoothWindow,
    setLinearResults,
    setOpvResults,
    setAnalyzing,
    setError,
  ]);

  const handleToggleOutlier = (datasetId: string, pointIndex: number) => {
    updateProject((draft) => ({
      ...draft,
      datasets: draft.datasets.map((ds) => {
        if (ds.id !== datasetId) return ds;
        const mask = ds.outlier_mask.slice();
        if (pointIndex < 0 || pointIndex >= mask.length) return ds;
        mask[pointIndex] = !mask[pointIndex];
        return { ...ds, outlier_mask: mask };
      }),
    }));
  };

  const handleUpdateSeriesStyle = (datasetId: string, patch: Partial<IvSeriesStyle>) => {
    updateProject((draft) => {
      const cfg = getIvConfig(draft);
      const existing = cfg.seriesStyles[datasetId] ?? { visible: true };
      return patchIvConfig(draft, {
        seriesStyles: {
          ...cfg.seriesStyles,
          [datasetId]: { ...existing, ...patch },
        },
      });
    });
  };

  const allWarnings = datasets.flatMap((ds) => extractIvSeries(ds).warnings);

  return (
    <div
      className="iv-root"
      aria-label={manifest.name}
      onDragOver={(e) => {
        e.preventDefault();
        setIsDragOver(true);
      }}
      onDragLeave={() => setIsDragOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setIsDragOver(false);
        if (e.dataTransfer.files.length > 0) {
          void handleDropFiles(e.dataTransfer.files);
        }
      }}
    >
      <input
        ref={fileInputRef}
        type="file"
        multiple
        accept=".csv,.txt,.dat,.tsv,.xls"
        style={{ display: "none" }}
        onChange={(e) => {
          if (e.target.files && e.target.files.length > 0) {
            void handleDropFiles(e.target.files);
            e.target.value = "";
          }
        }}
      />

      <div className="iv-toolbar">
        <div className="iv-tabs" role="tablist" aria-label="Modos de gráfico I×V">
          {PLOT_TABS.map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={config.plotMode === tab.id}
              className={`iv-tab ${config.plotMode === tab.id ? "active" : ""}`}
              onClick={() =>
                updateProject((draft) =>
                  patchIvConfig(draft, {
                    plotMode: tab.id,
                    analysisMode: tab.id === "opv" ? "opv" : "ohmic",
                  }),
                )
              }
            >
              {tab.label}
            </button>
          ))}
        </div>

        <div className="iv-actions">
          <button type="button" className="btn btn-primary" onClick={() => void handlePickFiles()}>
            <FileSpreadsheet size={13} />
            <span>Importar Arquivos</span>
          </button>
          <button type="button" className="btn" onClick={() => void handleLoadDemoOhmic()}>
            <Sparkles size={13} />
            <span>Demo I×V</span>
          </button>
          <button type="button" className="btn" onClick={() => void handleLoadDemoOpv()}>
            <Sparkles size={13} />
            <span>Demo OPV</span>
          </button>
        </div>
      </div>

      {analysisError && (
        <div className="outcome-banner error mono" role="alert">
          {analysisError}
        </div>
      )}

      {allWarnings.length > 0 && (
        <div className="iv-warn-box" role="status">
          <div style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 600 }}>
            <AlertTriangle size={13} />
            <span>{allWarnings[0]}</span>
          </div>
        </div>
      )}

      {datasets.length === 0 ? (
        <div className={`iv-drop-empty ${isDragOver ? "drag-over" : ""}`}>
          <UploadCloud size={28} />
          <div style={{ fontWeight: 700, color: "var(--text-primary)" }}>
            Curvas I×V DC &amp; OPV
          </div>
          <div style={{ fontSize: 12 }}>
            Arraste arquivos <code className="mono">.csv</code>, <code className="mono">.txt</code>,{" "}
            <code className="mono">.dat</code>, <code className="mono">.tsv</code> ou{" "}
            <code className="mono">.xls</code> (Keithley 4200), ou carregue uma curva de demonstração.
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            <button type="button" className="btn btn-primary" onClick={() => void handleLoadDemoOhmic()}>
              Carregar Demo I×V
            </button>
            <button type="button" className="btn" onClick={() => void handleLoadDemoOpv()}>
              Carregar Demo OPV
            </button>
          </div>
        </div>
      ) : (
        <>
          <IvChart
            datasets={datasets}
            config={config}
            paletteId={plotStyle.palette}
            linearResults={linearResults}
            opvResults={opvResults}
            activeDatasetId={activeDs?.id ?? null}
            onSelectDataset={(datasetId) =>
              updateProject((draft) => patchIvConfig(draft, { activeDatasetId: datasetId }))
            }
            onBrushRange={(vMin, vMax) =>
              updateProject((draft) => patchIvConfig(draft, { vMin, vMax }))
            }
            onToggleOutlier={handleToggleOutlier}
            onUpdateSeriesStyle={handleUpdateSeriesStyle}
          />

          <div className="iv-table-card" aria-label="Tabela de métricas I×V">
            <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6, fontSize: 11, color: "var(--text-secondary)" }}>
              <strong>
                {config.analysisMode === "opv"
                  ? `Métricas Fotovoltaicas (A = ${config.areaCm2} cm², P_in = ${config.irradianceMwCm2} mW/cm²)`
                  : `Métricas Ôhmicas / Elétricas (k = ${config.geomFactor} m⁻¹)`}
              </strong>
              <span className="mono">{analyzing ? "Recalculando..." : `${datasets.length} série(s)`}</span>
            </div>

            {config.analysisMode === "opv" ? (
              <table className="iv-table iv-table-opv mono">
                <thead>
                  <tr>
                    <th>Série</th>
                    <th>
                      Jsc
                      <span className="iv-th-unit">mA/cm²</span>
                    </th>
                    <th>
                      Voc
                      <span className="iv-th-unit">V</span>
                    </th>
                    <th>
                      Vmp
                      <span className="iv-th-unit">V</span>
                    </th>
                    <th>
                      Jmp
                      <span className="iv-th-unit">mA/cm²</span>
                    </th>
                    <th>
                      Pmax
                      <span className="iv-th-unit">mW/cm²</span>
                    </th>
                    <th>
                      FF
                      <span className="iv-th-unit">%</span>
                    </th>
                    <th>
                      PCE
                      <span className="iv-th-unit">%</span>
                    </th>
                    <th>
                      Rs
                      <span className="iv-th-unit">Ω·cm²</span>
                    </th>
                    <th>
                      Rsh
                      <span className="iv-th-unit">Ω·cm²</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {datasets.map((ds) => {
                    const pv = opvResults[ds.id];
                    const m = pv?.metrics;
                    const condLabel = pv?.valid_pv
                      ? "PV"
                      : pv?.condition.toLowerCase().includes("escuro")
                        ? "Escuro"
                        : pv
                          ? "Parcial"
                          : "—";
                    const condClass = pv?.valid_pv
                      ? "pv"
                      : pv?.condition.toLowerCase().includes("escuro")
                        ? "dark"
                        : "partial";
                    return (
                      <tr
                        key={ds.id}
                        className={ds.id === activeDs?.id ? "active-row" : ""}
                        onClick={() => updateProject((draft) => patchIvConfig(draft, { activeDatasetId: ds.id }))}
                      >
                        <td>
                          <div className="iv-series-cell">
                            <span className="iv-series-name" title={ds.name}>
                              {ds.name}
                            </span>
                            {pv && (
                              <span className={`iv-cond-badge ${condClass}`} title={pv.condition}>
                                {condLabel}
                              </span>
                            )}
                          </div>
                        </td>
                        <td>{formatFixed(m?.j_sc_ma_cm2, 2)}</td>
                        <td>{formatFixed(m?.v_oc_v, 3)}</td>
                        <td>{formatFixed(m?.v_mp_v, 3)}</td>
                        <td>{formatFixed(m?.j_mp_ma_cm2, 2)}</td>
                        <td>{formatFixed(m?.p_max_mw_cm2, 2)}</td>
                        <td>{formatFixed(m?.ff_pct, 1)}</td>
                        <td style={{ color: pv?.valid_pv ? "var(--success)" : undefined, fontWeight: pv?.valid_pv ? 700 : 400 }}>
                          {formatFixed(m?.pce_pct, 2)}
                        </td>
                        <td>{formatFixed(m?.r_s_ohm_cm2, 1)}</td>
                        <td>{formatFixed(m?.r_sh_ohm_cm2, 1)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            ) : (
              <table className="iv-table mono">
                <thead>
                  <tr>
                    <th>Série</th>
                    <th className="col-left">Ramo</th>
                    <th>R</th>
                    <th>G (S)</th>
                    <th>R²</th>
                    <th>Intercepto (A)</th>
                    <th>σ (S/m)</th>
                    <th>Histerese (W)</th>
                    <th>RR</th>
                    <th>Pts / Out.</th>
                  </tr>
                </thead>
                <tbody>
                  {datasets.map((ds) => {
                    const lin = linearResults[ds.id];
                    const o = lin?.ohmic;
                    const rr = lin?.rectification;
                    return (
                      <tr
                        key={ds.id}
                        className={ds.id === activeDs?.id ? "active-row" : ""}
                        onClick={() => updateProject((draft) => patchIvConfig(draft, { activeDatasetId: ds.id }))}
                      >
                        <td style={{ fontWeight: 600 }}>{ds.name}</td>
                        <td className="col-left">{config.branch === "all" ? "Ida+Volta" : config.branch === "forward" ? "Ida" : "Volta"}</td>
                        <td>{formatOhms(o?.r_ohms)}</td>
                        <td>{formatSci(o?.conductance_s, 3)}</td>
                        <td>{formatFixed(o?.r2, 5)}</td>
                        <td>{formatSci(o?.intercept_a, 2)}</td>
                        <td>{formatSci(o?.sigma_sm, 3)}</td>
                        <td>{formatSci(lin?.hysteresis.area_histerese_w, 2)}</td>
                        <td>
                          {rr?.is_infinite ? "∞" : rr?.available ? formatSci(rr.ratio, 2) : "—"}
                        </td>
                        <td>
                          {o ? `${o.n_points} / ${o.n_masked_excluded}` : "—"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}
    </div>
  );
}

export const ivDcPlugin: UiPluginEntry = {
  id: "iv_dc",
  MainView: IvDcMainView,
  InspectorView: IvInspectorView,
  fallbackManifest: IV_DC_MANIFEST,
};
