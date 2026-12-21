import { Activity, AlertTriangle, FlaskConical, LayoutDashboard } from "lucide-react";
import { useWorkbenchStore } from "../core/store";

function renderPluginIcon(iconName: string) {
  if (iconName === "activity") {
    return <Activity size={18} />;
  }
  return <FlaskConical size={18} />;
}

export function PluginRail() {
  const plugins = useWorkbenchStore((s) => s.plugins);
  const pluginErrors = useWorkbenchStore((s) => s.pluginErrors);
  const activeViewId = useWorkbenchStore((s) => s.activeViewId);
  const setActiveView = useWorkbenchStore((s) => s.setActiveView);

  return (
    <nav className="plugin-rail" aria-label="Plugins">
      <button
        type="button"
        className={`rail-item ${activeViewId === "workbench" ? "active" : ""}`}
        onClick={() => setActiveView("workbench")}
        title="Diagnóstico do Workbench"
      >
        <LayoutDashboard size={18} />
        <span>Core</span>
      </button>

      {plugins.length > 0 && <div className="rail-divider" />}

      {plugins.map((plugin) => (
        <button
          key={plugin.id}
          type="button"
          className={`rail-item ${activeViewId === plugin.id ? "active" : ""}`}
          onClick={() => setActiveView(plugin.id)}
          title={`${plugin.name} v${plugin.version}`}
        >
          {renderPluginIcon(plugin.icon)}
          <span>{plugin.id.slice(0, 6)}</span>
        </button>
      ))}

      {pluginErrors.length > 0 && (
        <div
          className="rail-item"
          title={`${pluginErrors.length} erro(s) ao carregar plugin(s)`}
          style={{ color: "var(--warning)", marginTop: "auto" }}
        >
          <AlertTriangle size={17} />
          <span>{pluginErrors.length}</span>
        </div>
      )}
    </nav>
  );
}
