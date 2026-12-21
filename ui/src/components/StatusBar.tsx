import { X } from "lucide-react";
import { useWorkbenchStore } from "../core/store";

export function StatusBar() {
  const engineStatus = useWorkbenchStore((s) => s.engineStatus);
  const pluginsCount = useWorkbenchStore((s) => s.plugins.length);
  const pluginErrorsCount = useWorkbenchStore((s) => s.pluginErrors.length);
  const tasks = useWorkbenchStore((s) => s.tasks);
  const cancelTask = useWorkbenchStore((s) => s.cancelTask);

  const activeTask = Object.values(tasks)[0];

  return (
    <footer className="statusbar">
      <div className="statusbar-group">
        <span className="mono">
          Motor: <strong>{engineStatus}</strong>
        </span>
        {activeTask && (
          <div className="status-progress">
            <div className="status-progress-bar">
              <div
                className="status-progress-fill"
                style={{ width: `${activeTask.percent}%` }}
              />
            </div>
            <span className="mono">{Math.round(activeTask.percent)}%</span>
            <button
              type="button"
              className="link-btn"
              onClick={() => void cancelTask(activeTask.requestId)}
              disabled={activeTask.cancelling}
            >
              <X size={12} />
              <span>{activeTask.cancelling ? "Cancelando" : "Cancelar"}</span>
            </button>
          </div>
        )}
      </div>

      <div className="statusbar-group mono">
        <span>Plugins: {pluginsCount}</span>
        {pluginErrorsCount > 0 && (
          <span style={{ color: "var(--warning)" }}>Erros: {pluginErrorsCount}</span>
        )}
        <span>Kenthy 0.1.0</span>
      </div>
    </footer>
  );
}
