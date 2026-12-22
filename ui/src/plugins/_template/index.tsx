import type { PluginViewProps, UiPluginEntry } from "../registry";

export function PluginMainView({ manifest }: PluginViewProps) {
  return (
    <section aria-label={manifest.name}>
      <header className="section-header">
        <h2 className="section-title">{manifest.name}</h2>
      </header>
      <div className="empty-hint">
        Add technique-specific inputs, results, and plots here.
      </div>
    </section>
  );
}

export const templatePlugin: UiPluginEntry = {
  id: "template_example",
  MainView: PluginMainView,
};
