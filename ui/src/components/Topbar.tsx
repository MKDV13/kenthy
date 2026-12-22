import {
  Atom,
  FilePlus2,
  FolderOpen,
  Moon,
  Redo2,
  RotateCw,
  Save,
  ScrollText,
  Sun,
  Upload,
  Undo2,
} from "lucide-react";
import { getBridge } from "../core/bridge";
import { useWorkbenchStore } from "../core/store";

export function Topbar() {
  const theme = useWorkbenchStore((s) => s.theme);
  const projectName = useWorkbenchStore((s) => s.project.name);
  const isDirty = useWorkbenchStore((s) => s.isDirty);
  const engineStatus = useWorkbenchStore((s) => s.engineStatus);
  const engineLatencyMs = useWorkbenchStore((s) => s.engineLatencyMs);
  const pastLen = useWorkbenchStore((s) => s.past.length);
  const futureLen = useWorkbenchStore((s) => s.future.length);

  const toggleTheme = useWorkbenchStore((s) => s.toggleTheme);
  const newProject = useWorkbenchStore((s) => s.newProject);
  const openProject = useWorkbenchStore((s) => s.openProject);
  const saveProject = useWorkbenchStore((s) => s.saveProject);
  const restartEngine = useWorkbenchStore((s) => s.restartEngine);
  const openLogs = useWorkbenchStore((s) => s.openLogs);
  const pushToast = useWorkbenchStore((s) => s.pushToast);
  const undo = useWorkbenchStore((s) => s.undo);
  const redo = useWorkbenchStore((s) => s.redo);

  const checkForUpdates = async () => {
    try {
      const { check } = await import("@tauri-apps/plugin-updater");
      const update = await check();
      if (!update) {
        pushToast("info", "O Kenthy já está atualizado.");
        return;
      }
      if (!globalThis.confirm(`Instalar a atualização ${update.version} do Kenthy?`)) {
        await update.close();
        return;
      }

      pushToast("info", `Baixando a atualização ${update.version}...`);
      await update.downloadAndInstall();
      const { relaunch } = await import("@tauri-apps/plugin-process");
      await relaunch();
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      pushToast("error", `Falha ao verificar ou instalar atualização: ${message}`);
    }
  };

  const statusLabel =
    engineStatus === "connected"
      ? `Sidecar OK${engineLatencyMs !== null ? ` · ${engineLatencyMs} ms` : ""}`
      : engineStatus === "connecting"
        ? "Conectando..."
        : "Sidecar Offline";

  return (
    <header className="topbar">
      <div className="topbar-left">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            <Atom size={16} />
          </span>
          <span>Kenthy</span>
        </div>

        <div className="project-badge" title={projectName}>
          {isDirty && <span className="dirty-dot" title="Alterações não salvas" />}
          <span>{projectName}</span>
        </div>

        <div className="divider-v" />

        <button className="btn" type="button" onClick={() => newProject()} title="Novo projeto">
          <FilePlus2 size={14} />
          <span>Novo</span>
        </button>
        <button
          className="btn"
          type="button"
          onClick={() => void openProject()}
          title="Abrir projeto .kenthy (Ctrl+O)"
        >
          <FolderOpen size={14} />
          <span>Abrir</span>
        </button>
        <button
          className="btn"
          type="button"
          onClick={() => void saveProject(false)}
          title="Salvar projeto .kenthy (Ctrl+S)"
        >
          <Save size={14} />
          <span>Salvar .kenthy</span>
        </button>

        <div className="divider-v" />

        <button
          className="btn btn-icon"
          type="button"
          onClick={undo}
          disabled={pastLen === 0}
          title="Desfazer (Ctrl+Z)"
          aria-label="Desfazer"
        >
          <Undo2 size={14} />
        </button>
        <button
          className="btn btn-icon"
          type="button"
          onClick={redo}
          disabled={futureLen === 0}
          title="Refazer (Ctrl+Y / Ctrl+Shift+Z)"
          aria-label="Refazer"
        >
          <Redo2 size={14} />
        </button>
      </div>

      <div className="topbar-right">
        <div className={`status-pill ${engineStatus}`} data-testid="sidecar-status-pill">
          <span className="status-dot" />
          <span className="mono">{statusLabel}</span>
        </div>

        <button
          className="btn"
          type="button"
          onClick={() => void restartEngine()}
          disabled={engineStatus === "connecting"}
          title="Reiniciar motor Python"
        >
          <RotateCw size={13} />
          <span>Reiniciar motor</span>
        </button>

        {getBridge().isNative() && (
          <button
            className="btn"
            type="button"
            onClick={() => void checkForUpdates()}
            title="Verificar atualizações"
          >
            <Upload size={13} />
            <span>Atualizações</span>
          </button>
        )}

        <button
          className="btn btn-icon"
          type="button"
          onClick={() => void openLogs()}
          title="Abrir pasta de logs"
          aria-label="Abrir pasta de logs"
        >
          <ScrollText size={14} />
        </button>

        <button
          className="btn btn-icon"
          type="button"
          onClick={toggleTheme}
          title={theme === "dark" ? "Mudar para tema claro" : "Mudar para tema escuro"}
          aria-label="Alternar tema"
        >
          {theme === "dark" ? <Sun size={14} /> : <Moon size={14} />}
        </button>
      </div>
    </header>
  );
}
