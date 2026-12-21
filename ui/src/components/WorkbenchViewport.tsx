import { Activity, CheckCircle2, Play, ShieldCheck, Square, Terminal } from "lucide-react";
import { useWorkbenchStore } from "../core/store";
import { uiPluginRegistry } from "../plugins/registry";

const CORE_SCHEMAS = [
  { name: "schemas/rpc.schema.json", role: "Envelope JSON-RPC 2.0 NDJSON" },
  { name: "schemas/plugin.schema.json", role: "Manifesto declarativo de plugins" },
  { name: "schemas/dataset.schema.json", role: "Dataset científico e projeto .kenthy" },
];

function formatUptime(ms: number | undefined): string {
  if (ms === undefined) return "—";
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(1)} s`;
}

export function WorkbenchViewport() {
  const activeViewId = useWorkbenchStore((s) => s.activeViewId);
  const appInfo = useWorkbenchStore((s) => s.appInfo);
  const engineStatus = useWorkbenchStore((s) => s.engineStatus);
  const engineHealth = useWorkbenchStore((s) => s.engineHealth);
  const engineLatencyMs = useWorkbenchStore((s) => s.engineLatencyMs);
  const engineError = useWorkbenchStore((s) => s.engineError);
  const plugins = useWorkbenchStore((s) => s.plugins);
  const pluginErrors = useWorkbenchStore((s) => s.pluginErrors);
  const tasks = useWorkbenchStore((s) => s.tasks);
  const lastDemoOutcome = useWorkbenchStore((s) => s.lastDemoOutcome);

  const startDemoProgress = useWorkbenchStore((s) => s.startDemoProgress);
  const cancelTask = useWorkbenchStore((s) => s.cancelTask);

  if (activeViewId !== "workbench") {
    const manifest = plugins.find((p) => p.id === activeViewId);
    const uiEntry = uiPluginRegistry.get(activeViewId);
    if (manifest && uiEntry) {
      const MainView = uiEntry.MainView;
      return (
        <main className="viewport">
          <div className="viewport-scroll">
            <MainView manifest={manifest} />
          </div>
        </main>
      );
    }
  }

  const activeTask = Object.values(tasks)[0];

  return (
    <main className="viewport" aria-label="Viewport Central">
      <div className="viewport-scroll">
        <section className="hero-card">
          <div>
            <h1 className="hero-title">Kenthy Workbench — Fase 0</h1>
            <p className="hero-subtitle">
              Fundação desktop políglota para Ciência de Materiais: Tauri v2 (Rust),
              React/TypeScript e sidecar Python isolado.
            </p>
          </div>
          <div className="transport-badge mono">
            <Terminal size={13} />
            <span>NDJSON · stdin/stdout (0 portas TCP)</span>
          </div>
        </section>

        <section className="cards-grid" aria-label="Telemetria do Sistema">
          <article className="metric-card">
            <span className="metric-label">Desktop Shell</span>
            <span className="metric-value mono">
              v{appInfo?.version ?? "0.1.0"}
            </span>
            <span className="metric-sub mono">
              Tauri {appInfo?.tauri_version ?? "—"} · {appInfo?.os ?? "—"}/{appInfo?.arch ?? "—"}
            </span>
          </article>

          <article className="metric-card">
            <span className="metric-label">Motor Python</span>
            <span className="metric-value mono">
              {engineHealth ? `v${engineHealth.engine_version}` : engineStatus}
            </span>
            <span className="metric-sub mono">
              {engineHealth
                ? `Python ${engineHealth.python_version} · PID ${engineHealth.pid}`
                : engineError ?? "Aguardando system.health"}
            </span>
          </article>

          <article className="metric-card">
            <span className="metric-label">Latência & Uptime</span>
            <span className="metric-value mono">
              {engineLatencyMs !== null ? `${engineLatencyMs} ms` : "—"}
            </span>
            <span className="metric-sub mono">
              Uptime: {formatUptime(engineHealth?.uptime_ms)}
            </span>
          </article>

          <article className="metric-card">
            <span className="metric-label">Plugins</span>
            <span className="metric-value mono">{plugins.length}</span>
            <span className="metric-sub mono">
              Erros isolados: {pluginErrors.length}
            </span>
          </article>
        </section>

        <section className="section-card">
          <div className="section-header">
            <h2 className="section-title">
              <Activity size={16} />
              <span>Verificação ao Vivo: Streaming & Cancelamento</span>
            </h2>
            <div style={{ display: "flex", gap: 8 }}>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => void startDemoProgress(30, 140)}
                disabled={engineStatus !== "connected" || Boolean(activeTask)}
              >
                <Play size={13} />
                <span>Testar Streaming & Cancelamento</span>
              </button>
              {activeTask && (
                <button
                  type="button"
                  className="btn btn-danger"
                  onClick={() => void cancelTask(activeTask.requestId)}
                  disabled={activeTask.cancelling}
                >
                  <Square size={12} />
                  <span>{activeTask.cancelling ? "Cancelando..." : "Cancelar"}</span>
                </button>
              )}
            </div>
          </div>

          <div className="progress-track" role="progressbar" aria-valuenow={activeTask?.percent ?? 0} aria-valuemin={0} aria-valuemax={100}>
            <div
              className="progress-fill"
              style={{ width: `${activeTask?.percent ?? (lastDemoOutcome?.status === "completed" ? 100 : 0)}%` }}
            />
          </div>

          <div className="progress-meta mono">
            <span>
              {activeTask
                ? `${activeTask.message} (${activeTask.stage ?? "running"})`
                : "Pronto para executar system.demo_progress e testar system.cancel em tempo real."}
            </span>
            <span>{activeTask ? `${Math.round(activeTask.percent)}%` : "0%"}</span>
          </div>

          {lastDemoOutcome && (
            <div className={`outcome-banner ${lastDemoOutcome.status}`} data-testid="demo-outcome">
              {lastDemoOutcome.message}
            </div>
          )}
        </section>

        <section className="section-card">
          <div className="section-header">
            <h2 className="section-title">
              <ShieldCheck size={16} />
              <span>Contratos JSON Schema (Draft 2020-12)</span>
            </h2>
            <span className="mono" style={{ fontSize: 11, color: "var(--success)" }}>
              Fonte única de verdade
            </span>
          </div>

          <div className="schema-list">
            {CORE_SCHEMAS.map((schema) => (
              <div key={schema.name} className="schema-item">
                <div>
                  <div className="mono" style={{ fontWeight: 600 }}>
                    {schema.name}
                  </div>
                  <div style={{ fontSize: 11, color: "var(--text-secondary)" }}>
                    {schema.role}
                  </div>
                </div>
                <CheckCircle2 size={15} style={{ color: "var(--success)", flexShrink: 0 }} />
              </div>
            ))}
          </div>
        </section>

        <section className="section-card">
          <div className="section-header">
            <h2 className="section-title">Plugins Descobertos</h2>
            <span className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
              engine/plugins/&lt;slug&gt;/
            </span>
          </div>

          {plugins.length === 0 ? (
            <div className="empty-hint" style={{ textAlign: "left", padding: 0 }}>
              Nenhum plugin de técnica ativo na Fase 0. O molde documentado em{" "}
              <code className="mono">engine/plugins/_template/</code> é ignorado em runtime por
              iniciar com <code className="mono">_</code>.
            </div>
          ) : (
            <div className="schema-list">
              {plugins.map((plugin) => (
                <div key={plugin.id} className="schema-item">
                  <div>
                    <div style={{ fontWeight: 600 }}>{plugin.name}</div>
                    <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                      {plugin.id} · v{plugin.version}
                    </div>
                  </div>
                  <span className="mono" style={{ fontSize: 11, color: "var(--text-secondary)" }}>
                    {plugin.actions.length} ação(ões)
                  </span>
                </div>
              ))}
            </div>
          )}

          {pluginErrors.length > 0 && (
            <div className="outcome-banner error">
              {pluginErrors.map((err) => (
                <div key={err.plugin_dir} className="mono">
                  [{err.plugin_dir}] {err.error}
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </main>
  );
}
