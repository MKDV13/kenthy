import {
  Activity,
  AlertTriangle,
  Atom,
  BarChart3,
  Flame,
  FlaskConical,
  Gauge,
  Layers,
  LayoutDashboard,
  Microscope,
  Radio,
  ScanLine,
  Sparkles,
  Sun,
  Thermometer,
  Waves,
  Zap,
} from "lucide-react";
import type { ComponentType } from "react";
import { useWorkbenchStore } from "../core/store";
import type { PluginManifest } from "../core/types";

const PLUGIN_ICON_MAP: Record<string, ComponentType<{ size?: number }>> = {
  activity: Activity,
  atom: Atom,
  "bar-chart-3": BarChart3,
  chart: BarChart3,
  flame: Flame,
  "flask-conical": FlaskConical,
  flask: FlaskConical,
  gauge: Gauge,
  layers: Layers,
  microscope: Microscope,
  radio: Radio,
  "scan-line": ScanLine,
  sparkles: Sparkles,
  sun: Sun,
  thermometer: Thermometer,
  waves: Waves,
  zap: Zap,
};

function renderPluginIcon(iconName: string) {
  const Icon = PLUGIN_ICON_MAP[iconName.toLowerCase()] ?? FlaskConical;
  return <Icon size={18} />;
}

function formatPluginShortLabel(plugin: PluginManifest): string {
  const parts = plugin.id.split(/[_-]+/).filter(Boolean);
  if (parts.length === 0) {
    return plugin.name.slice(0, 6);
  }
  const formatted = parts
    .map((part) => (part.length <= 3 ? part.toUpperCase() : part[0]!.toUpperCase() + part.slice(1)))
    .join(" ");
  if (formatted.length <= 8) {
    return formatted;
  }
  return parts[0]!.length <= 6
    ? (parts[0]!.length <= 3 ? parts[0]!.toUpperCase() : parts[0]![0]!.toUpperCase() + parts[0]!.slice(1))
    : `${parts[0]!.slice(0, 5)}…`;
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
          <span
            style={{
              maxWidth: 42,
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
            }}
          >
            {formatPluginShortLabel(plugin)}
          </span>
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
