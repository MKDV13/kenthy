import { Copy } from "lucide-react";
import {
  PLOT_PALETTES,
  normalizePlotStyle,
  useWorkbenchStore,
} from "../core/store";
import type { PlotExportFormat, PlotPaletteId, PlotPresetId } from "../core/types";
import { uiPluginRegistry } from "../plugins/registry";

interface InspectorPanelProps {
  width: number;
}

export function InspectorPanel({ width }: InspectorPanelProps) {
  const activeViewId = useWorkbenchStore((s) => s.activeViewId);
  const plugins = useWorkbenchStore((s) => s.plugins);
  const project = useWorkbenchStore((s) => s.project);
  const projectPath = useWorkbenchStore((s) => s.projectPath);
  const engineStatus = useWorkbenchStore((s) => s.engineStatus);
  const engineHealth = useWorkbenchStore((s) => s.engineHealth);
  const appInfo = useWorkbenchStore((s) => s.appInfo);
  const updateProject = useWorkbenchStore((s) => s.updateProject);
  const applyPlotPreset = useWorkbenchStore((s) => s.applyPlotPreset);
  const updatePlotStyle = useWorkbenchStore((s) => s.updatePlotStyle);
  const pushToast = useWorkbenchStore((s) => s.pushToast);
  const pastLen = useWorkbenchStore((s) => s.past.length);
  const futureLen = useWorkbenchStore((s) => s.future.length);

  if (activeViewId !== "workbench") {
    const manifest = plugins.find((p) => p.id === activeViewId);
    const entry = uiPluginRegistry.get(activeViewId);
    if (manifest && entry?.InspectorView) {
      const PluginInspector = entry.InspectorView;
      return (
        <aside className="panel" style={{ width }} aria-label="Inspetor">
          <div className="panel-header">
            <span>Inspetor · {manifest.id}</span>
            <span className="mono">v{manifest.version}</span>
          </div>
          <div className="panel-body">
            <PluginInspector manifest={manifest} />
          </div>
        </aside>
      );
    }
  }

  const plotStyle = normalizePlotStyle(project.plot_style);
  const paletteColors = PLOT_PALETTES[plotStyle.palette];

  const handleCopyPath = async (label: string, value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      pushToast("success", `${label} copiado.`);
    } catch {
      pushToast("warning", "Clipboard indisponível neste ambiente.");
    }
  };

  return (
    <aside className="panel" style={{ width }} aria-label="Inspetor">
      <div className="panel-header">
        <span>Inspetor</span>
        <span className="mono">v{project.schema_version}</span>
      </div>
      <div className="panel-body">
        <div className="field">
          <label htmlFor="project-name-input">Nome do Projeto (suporta Undo/Redo)</label>
          <input
            id="project-name-input"
            type="text"
            value={project.name}
            onChange={(e) => {
              const value = e.target.value;
              updateProject((draft) => ({ ...draft, name: value }));
            }}
          />
        </div>

        <div>
          <div className="inspector-section-title">Estilo Global de Publicação</div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div className="field">
              <label htmlFor="global-plot-preset">Preset OriginPro</label>
              <select
                id="global-plot-preset"
                className="inspector-select"
                value={plotStyle.preset}
                onChange={(e) => applyPlotPreset(e.target.value as PlotPresetId)}
              >
                <option value="origin_publication">Publicação OriginPro (7.2×5.0 in)</option>
                <option value="presentation">Apresentação (8.6×5.4 in)</option>
                <option value="compact_paper">Artigo Compacto (3.5×2.7 in)</option>
              </select>
            </div>

            <div className="field">
              <label
                htmlFor="global-plot-palette"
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
                id="global-plot-palette"
                className="inspector-select"
                value={plotStyle.palette}
                onChange={(e) => updatePlotStyle({ palette: e.target.value as PlotPaletteId })}
              >
                <option value="okabe_ito">Okabe-Ito (Daltonismo seguro)</option>
                <option value="paul_tol">Paul Tol (Daltonismo seguro)</option>
                <option value="classic_lab">Clássica Lab</option>
              </select>
            </div>

            <div className="inspector-grid-2">
              <div className="field">
                <label htmlFor="global-plot-dpi">DPI</label>
                <select
                  id="global-plot-dpi"
                  className="inspector-select"
                  value={plotStyle.dpi}
                  onChange={(e) => updatePlotStyle({ dpi: Number(e.target.value) as 150 | 300 | 600 })}
                >
                  <option value={150}>150 DPI</option>
                  <option value={300}>300 DPI</option>
                  <option value={600}>600 DPI</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="global-plot-format">Formato</label>
                <select
                  id="global-plot-format"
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
                <span>Ticks internos</span>
              </label>
            </div>
          </div>
        </div>

        <div>
          <div className="inspector-section-title">Arquivo .kenthy</div>
          <div className="kv-list">
            <div className="kv-row">
              <span className="kv-key">Caminho</span>
              {projectPath ? (
                <div className="kv-path-wrap">
                  <span className="kv-path mono" title={projectPath}>
                    {projectPath}
                  </span>
                  <button
                    type="button"
                    className="btn-copy-inline"
                    title="Copiar caminho do projeto"
                    aria-label="Copiar caminho do projeto"
                    onClick={() => void handleCopyPath("Caminho do projeto", projectPath)}
                  >
                    <Copy size={11} />
                  </button>
                </div>
              ) : (
                <span className="kv-val mono">Não salvo</span>
              )}
            </div>
            <div className="kv-row">
              <span className="kv-key">Schema</span>
              <span className="kv-val mono">{project.schema_version}</span>
            </div>
            <div className="kv-row">
              <span className="kv-key">Datasets</span>
              <span className="kv-val mono">{project.datasets.length}</span>
            </div>
            <div className="kv-row">
              <span className="kv-key">Histórico</span>
              <span className="kv-val mono">
                undo:{pastLen} / redo:{futureLen}
              </span>
            </div>
          </div>
        </div>

        <div>
          <div className="inspector-section-title">Resumo do Motor</div>
          <div className="kv-list">
            <div className="kv-row">
              <span className="kv-key">Status</span>
              <span className="kv-val mono">{engineStatus}</span>
            </div>
            <div className="kv-row">
              <span className="kv-key">Transporte</span>
              <span className="kv-val mono">stdin/stdout NDJSON</span>
            </div>
            <div className="kv-row">
              <span className="kv-key">Python</span>
              <span className="kv-val mono">{engineHealth?.python_version ?? "—"}</span>
            </div>
            <div className="kv-row">
              <span className="kv-key">PID</span>
              <span className="kv-val mono">{engineHealth?.pid ?? "—"}</span>
            </div>
            <div className="kv-row">
              <span className="kv-key">Logs</span>
              {appInfo?.logs_dir ? (
                <div className="kv-path-wrap">
                  <span className="kv-path mono" title={appInfo.logs_dir}>
                    {appInfo.logs_dir}
                  </span>
                  <button
                    type="button"
                    className="btn-copy-inline"
                    title="Copiar caminho da pasta de logs"
                    aria-label="Copiar caminho da pasta de logs"
                    onClick={() => void handleCopyPath("Caminho dos logs", appInfo.logs_dir)}
                  >
                    <Copy size={11} />
                  </button>
                </div>
              ) : (
                <span className="kv-val mono">—</span>
              )}
            </div>
          </div>
        </div>
      </div>
    </aside>
  );
}
