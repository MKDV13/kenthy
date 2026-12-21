import { useWorkbenchStore } from "../core/store";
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
          <div
            style={{
              fontSize: 11,
              fontWeight: 700,
              color: "var(--text-secondary)",
              textTransform: "uppercase",
              letterSpacing: "0.05em",
              marginBottom: 8,
            }}
          >
            Arquivo .kth
          </div>
          <div className="kv-list">
            <div className="kv-row">
              <span className="kv-key">Caminho</span>
              <span className="kv-val mono">{projectPath ?? "Não salvo"}</span>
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
          <div
            style={{
              fontSize: 11,
              fontWeight: 700,
              color: "var(--text-secondary)",
              textTransform: "uppercase",
              letterSpacing: "0.05em",
              marginBottom: 8,
            }}
          >
            Resumo do Motor
          </div>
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
              <span className="kv-val mono">{appInfo?.logs_dir || "—"}</span>
            </div>
          </div>
        </div>
      </div>
    </aside>
  );
}
