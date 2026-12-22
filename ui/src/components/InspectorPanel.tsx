import { Copy } from "lucide-react";
import { useWorkbenchStore } from "../core/store";
import { uiPluginRegistry } from "../plugins/registry";
import { GlobalPlotStyleSection } from "./GlobalPlotStyleSection";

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

        <GlobalPlotStyleSection idPrefix="global-plot" />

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
