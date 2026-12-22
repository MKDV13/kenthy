import { X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { getBridge } from "./core/bridge";
import { useWorkbenchStore } from "./core/store";
import { ExplorerPanel } from "./components/ExplorerPanel";
import { InspectorPanel } from "./components/InspectorPanel";
import { PluginRail } from "./components/PluginRail";
import { StatusBar } from "./components/StatusBar";
import { Topbar } from "./components/Topbar";
import { WorkbenchViewport } from "./components/WorkbenchViewport";
import { EXPORT_FIGURE_EVENT, handleWorkbenchShortcut } from "./core/shortcuts";

type DragTarget = "left" | "right" | null;

export function App() {
  const initialize = useWorkbenchStore((s) => s.initialize);
  const undo = useWorkbenchStore((s) => s.undo);
  const redo = useWorkbenchStore((s) => s.redo);
  const openProject = useWorkbenchStore((s) => s.openProject);
  const saveProject = useWorkbenchStore((s) => s.saveProject);
  const pushToast = useWorkbenchStore((s) => s.pushToast);
  const leftWidth = useWorkbenchStore((s) => s.leftWidth);
  const rightWidth = useWorkbenchStore((s) => s.rightWidth);
  const setPanelWidths = useWorkbenchStore((s) => s.setPanelWidths);
  const toasts = useWorkbenchStore((s) => s.toasts);
  const dismissToast = useWorkbenchStore((s) => s.dismissToast);

  const [dragTarget, setDragTarget] = useState<DragTarget>(null);
  const dragStartRef = useRef<{ x: number; left: number; right: number }>({
    x: 0,
    left: leftWidth,
    right: rightWidth,
  });

  useEffect(() => {
    void initialize();
  }, [initialize]);

  useEffect(() => {
    const bridge = getBridge();
    if (!bridge.isNative()) return;

    let unlisten: (() => void) | undefined;
    let disposed = false;
    void import("@tauri-apps/api/event").then(({ listen }) =>
      listen("kenthy://window-close-requested", async () => {
        const { isDirty } = useWorkbenchStore.getState();
        if (
          isDirty &&
          !globalThis.confirm(
            "Existem alterações não salvas no projeto atual. Deseja descartá-las e fechar o Kenthy?",
          )
        ) {
          return;
        }
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("confirm_close_window");
      }).then((stopListening) => {
        if (disposed) stopListening();
        else unlisten = stopListening;
      }),
    );

    return () => {
      disposed = true;
      unlisten?.();
    };
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      handleWorkbenchShortcut(event, {
        save: () => void saveProject(false),
        open: () => void openProject(),
        exportFigure: () => {
          const state = useWorkbenchStore.getState();
          const activeManifest = state.plugins.find((p) => p.id === state.activeViewId);
          if (!activeManifest || !activeManifest.capabilities.export) {
            pushToast(
              "warning",
              "Ctrl+E está disponível em plugins com suporte à exportação de figuras.",
            );
            return;
          }
          window.dispatchEvent(new Event(EXPORT_FIGURE_EVENT));
        },
        undo,
        redo,
        escape: () => {
          const latestToast = useWorkbenchStore.getState().toasts.at(-1);
          if (!latestToast) return false;
          dismissToast(latestToast.id);
          return true;
        },
      });
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [undo, redo, openProject, saveProject, dismissToast, pushToast]);

  useEffect(() => {
    if (!dragTarget) return;

    const onPointerMove = (event: PointerEvent) => {
      const delta = event.clientX - dragStartRef.current.x;
      if (dragTarget === "left") {
        setPanelWidths(dragStartRef.current.left + delta, dragStartRef.current.right);
      } else {
        setPanelWidths(dragStartRef.current.left, dragStartRef.current.right - delta);
      }
    };

    const onPointerUp = () => setDragTarget(null);

    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
    return () => {
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
    };
  }, [dragTarget, setPanelWidths]);

  const startResize = (target: "left" | "right", clientX: number) => {
    dragStartRef.current = { x: clientX, left: leftWidth, right: rightWidth };
    setDragTarget(target);
  };

  return (
    <div className="workbench-shell">
      <Topbar />

      <div className="workbench-body">
        <PluginRail />
        <ExplorerPanel width={leftWidth} />
        <div
          className={`split-handle ${dragTarget === "left" ? "dragging" : ""}`}
          role="separator"
          aria-orientation="vertical"
          aria-label="Redimensionar Explorador"
          onPointerDown={(e) => startResize("left", e.clientX)}
        />
        <WorkbenchViewport />
        <div
          className={`split-handle ${dragTarget === "right" ? "dragging" : ""}`}
          role="separator"
          aria-orientation="vertical"
          aria-label="Redimensionar Inspetor"
          onPointerDown={(e) => startResize("right", e.clientX)}
        />
        <InspectorPanel width={rightWidth} />
      </div>

      <StatusBar />

      {toasts.length > 0 && (
        <div className="toast-stack" aria-live="polite">
          {toasts.map((toast) => (
            <div
              key={toast.id}
              className={`toast ${toast.level}`}
              role={toast.level === "error" ? "alert" : "status"}
            >
              <span>{toast.message}</span>
              <button
                type="button"
                className="btn btn-icon"
                style={{ width: 22, height: 22, border: "none", background: "transparent" }}
                onClick={() => dismissToast(toast.id)}
                aria-label="Fechar notificação"
              >
                <X size={13} />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
