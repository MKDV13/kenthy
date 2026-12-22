import { Check, Database, Pencil, Trash2, UploadCloud, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getBridge } from "../core/bridge";
import { formatWorkbenchError } from "../core/errors";
import {
  getActiveDatasetId,
  resolvePluginForFile,
  useWorkbenchStore,
} from "../core/store";
import type { PluginManifest, ScientificDataset } from "../core/types";

interface ExplorerPanelProps {
  width: number;
}

interface ImportPayloadFile {
  name: string;
  content_base64?: string;
  path?: string;
}

function arrayBufferToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

function findImportAction(manifest: PluginManifest): string | null {
  if (manifest.actions.some((a) => a.name === "parse_files")) {
    return "parse_files";
  }
  return (
    manifest.actions.find(
      (a) => a.name.startsWith("parse") || a.name.startsWith("import"),
    )?.name ?? null
  );
}

export function ExplorerPanel({ width }: ExplorerPanelProps) {
  const project = useWorkbenchStore((s) => s.project);
  const plugins = useWorkbenchStore((s) => s.plugins);
  const activeViewId = useWorkbenchStore((s) => s.activeViewId);
  const updateProject = useWorkbenchStore((s) => s.updateProject);
  const selectDataset = useWorkbenchStore((s) => s.selectDataset);
  const renameDataset = useWorkbenchStore((s) => s.renameDataset);
  const removeDataset = useWorkbenchStore((s) => s.removeDataset);
  const setActiveView = useWorkbenchStore((s) => s.setActiveView);
  const invokePluginTask = useWorkbenchStore((s) => s.invokePluginTask);
  const pushToast = useWorkbenchStore((s) => s.pushToast);

  const panelRef = useRef<HTMLElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [isDragOver, setIsDragOver] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftName, setDraftName] = useState("");

  const datasets = project.datasets;
  const activeDatasetId = getActiveDatasetId(
    project,
    activeViewId === "workbench" ? null : activeViewId,
  );

  const importPlugins = useMemo(
    () => plugins.filter((p) => p.capabilities.import && p.extensions.length > 0),
    [plugins],
  );

  const supportedExtensions = useMemo(() => {
    const unique = new Set<string>();
    for (const plugin of importPlugins) {
      for (const ext of plugin.extensions) {
        unique.add(ext.toLowerCase());
      }
    }
    return Array.from(unique);
  }, [importPlugins]);

  const routeAndImportFiles = useCallback(
    async (files: ImportPayloadFile[]) => {
      if (files.length === 0) return;
      const state = useWorkbenchStore.getState();
      const availablePlugins = state.plugins;
      const currentView = state.activeViewId;
      const groups = new Map<string, { manifest: PluginManifest; items: ImportPayloadFile[] }>();
      const unsupported: string[] = [];

      for (const file of files) {
        const target = resolvePluginForFile(file.name, availablePlugins, currentView);
        if (!target) {
          unsupported.push(file.name);
          continue;
        }
        const entry = groups.get(target.id);
        if (entry) {
          entry.items.push(file);
        } else {
          groups.set(target.id, { manifest: target, items: [file] });
        }
      }

      if (unsupported.length > 0) {
        pushToast(
          "warning",
          `Extensão não suportada: ${unsupported.slice(0, 3).join(", ")}${unsupported.length > 3 ? "…" : ""}`,
        );
      }

      if (groups.size === 0) return;

      const bridge = getBridge();
      if (!bridge.isNative()) {
        pushToast(
          "warning",
          "Importação pelo Explorador requer o motor Python (Tauri) conectado.",
        );
        return;
      }

      for (const { manifest, items } of groups.values()) {
        const action = findImportAction(manifest);
        if (!action) {
          pushToast("warning", `Plugin "${manifest.name}" não expõe ação de importação.`);
          continue;
        }
        try {
          const res = await invokePluginTask(
            manifest.id,
            action,
            { files: items },
            {
              label: `Importar (${manifest.name})`,
              initialMessage: `Importando ${items.length} arquivo(s) via ${manifest.id}...`,
            },
          );
          const parsed = Array.isArray(res.datasets) ? (res.datasets as ScientificDataset[]) : [];
          const errs = Array.isArray(res.errors)
            ? (res.errors as Array<{ file?: string; error?: string }>)
            : [];
          if (parsed.length > 0) {
            const firstId = parsed[0]!.id;
            updateProject((draft) => {
              const existingPluginState = draft.workspace_state[manifest.id];
              const pluginObj =
                existingPluginState && typeof existingPluginState === "object"
                  ? { ...(existingPluginState as Record<string, unknown>) }
                  : {};
              return {
                ...draft,
                active_plugin: manifest.id,
                datasets: [...draft.datasets, ...parsed],
                workspace_state: {
                  ...draft.workspace_state,
                  active_dataset_id: firstId,
                  [manifest.id]: {
                    ...pluginObj,
                    activeDatasetId: firstId,
                  },
                },
              };
            });
            setActiveView(manifest.id);
            pushToast(
              "success",
              `${parsed.length} série(s) importada(s) em ${manifest.name}.`,
            );
          }
          if (errs.length > 0) {
            pushToast("warning", `Falha em ${errs.length} arquivo(s): ${errs[0]?.error ?? ""}`);
          }
        } catch (error) {
          const msg = formatWorkbenchError(error);
          const cancelled = msg.includes("-32001") || msg.toLowerCase().includes("cancel");
          pushToast(
            cancelled ? "warning" : "error",
            cancelled
              ? "Importação cancelada pelo usuário."
              : `Erro ao importar via ${manifest.id}: ${msg}`,
          );
        }
      }
    },
    [invokePluginTask, pushToast, setActiveView, updateProject],
  );

  const handleBrowserFiles = async (fileList: FileList) => {
    const rawFiles = Array.from(fileList);
    if (rawFiles.length === 0) return;
    const payload = await Promise.all(
      rawFiles.map(async (file) => ({
        name: file.name,
        content_base64: arrayBufferToBase64(await file.arrayBuffer()),
      })),
    );
    await routeAndImportFiles(payload);
  };

  const handlePickFiles = async () => {
    const bridge = getBridge();
    if (bridge.isNative()) {
      const filters =
        supportedExtensions.length > 0
          ? [
              {
                name: "Dados científicos",
                extensions: supportedExtensions.map((ext) => ext.replace(/^\./, "")),
              },
            ]
          : [];
      const paths = await bridge.pickOpenFiles(filters, true);
      if (paths.length === 0) return;
      await routeAndImportFiles(
        paths.map((p) => ({ name: p.split(/[\\/]/).pop() || p, path: p })),
      );
      return;
    }
    fileInputRef.current?.click();
  };

  // Native Tauri drag-and-drop routing scoped to the ExplorerPanel bounds.
  useEffect(() => {
    const bridge = getBridge();
    if (!bridge.isNative()) return;

    let disposed = false;
    let unlisten: (() => void) | null = null;

    const isInsidePanel = (x: number, y: number): boolean => {
      const el = panelRef.current;
      if (!el) return false;
      const dpr = window.devicePixelRatio || 1;
      const rect = el.getBoundingClientRect();
      const cssX = x / dpr;
      const cssY = y / dpr;
      return cssX >= rect.left && cssX <= rect.right && cssY >= rect.top && cssY <= rect.bottom;
    };

    void import("@tauri-apps/api/webview")
      .then(({ getCurrentWebview }) =>
        getCurrentWebview().onDragDropEvent((event) => {
          if (disposed) return;
          const payload = event.payload;
          if (payload.type === "over" || payload.type === "enter") {
            setIsDragOver(isInsidePanel(payload.position.x, payload.position.y));
          } else if (payload.type === "leave") {
            setIsDragOver(false);
          } else if (payload.type === "drop") {
            setIsDragOver(false);
            const inside = isInsidePanel(payload.position.x, payload.position.y);
            const isWorkbench = useWorkbenchStore.getState().activeViewId === "workbench";
            if (!inside && !isWorkbench) return;
            const paths = payload.paths ?? [];
            if (paths.length === 0) return;
            void routeAndImportFiles(
              paths.map((p) => ({ name: p.split(/[\\/]/).pop() || p, path: p })),
            );
          }
        }),
      )
      .then((fn) => {
        if (disposed) {
          fn();
        } else {
          unlisten = fn;
        }
      })
      .catch(() => {
        // Ignore if native webview drag-drop listener is unavailable.
      });

    return () => {
      disposed = true;
      if (unlisten) unlisten();
    };
  }, [routeAndImportFiles]);

  const startRename = (datasetId: string, currentName: string) => {
    setEditingId(datasetId);
    setDraftName(currentName);
  };

  const commitRename = () => {
    if (editingId) {
      renameDataset(editingId, draftName);
      setEditingId(null);
      setDraftName("");
    }
  };

  const cancelRename = () => {
    setEditingId(null);
    setDraftName("");
  };

  return (
    <aside ref={panelRef} className="panel" style={{ width }} aria-label="Explorador">
      <div className="panel-header">
        <span>Explorador</span>
        <span className="mono">{datasets.length}</span>
      </div>
      <div className="panel-body">
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept={supportedExtensions.join(",")}
          style={{ display: "none" }}
          onChange={(e) => {
            if (e.target.files && e.target.files.length > 0) {
              void handleBrowserFiles(e.target.files);
              e.target.value = "";
            }
          }}
        />

        <div
          className={`dropzone ${isDragOver ? "drag-over" : ""}`}
          role="button"
          tabIndex={0}
          style={{ cursor: "pointer" }}
          onClick={() => void handlePickFiles()}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              void handlePickFiles();
            }
          }}
          onDragOver={(e) => {
            e.preventDefault();
            setIsDragOver(true);
          }}
          onDragLeave={() => setIsDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setIsDragOver(false);
            if (e.dataTransfer.files.length > 0) {
              void handleBrowserFiles(e.dataTransfer.files);
            }
          }}
        >
          <UploadCloud size={22} />
          <strong>Importar ou soltar arquivos</strong>
          <span style={{ fontSize: 11 }}>
            {supportedExtensions.length > 0
              ? `Roteado por extensão (${supportedExtensions.join(", ")})`
              : "Clique para selecionar arquivos de dados."}
          </span>
        </div>

        <div className="dataset-list">
          {datasets.length === 0 ? (
            <div className="empty-hint">
              Nenhuma série carregada neste projeto `.kenthy`.
            </div>
          ) : (
            datasets.map((ds) => {
              const maskedCount = ds.outlier_mask.filter(Boolean).length;
              const nPoints = ds.series[0]?.values.length ?? 0;
              const isSelected = ds.id === activeDatasetId;
              const isEditing = editingId === ds.id;
              return (
                <div
                  key={ds.id}
                  className="dataset-row"
                  style={
                    isSelected
                      ? {
                          borderColor: "var(--accent)",
                          background: "var(--accent-soft)",
                        }
                      : undefined
                  }
                >
                  {isEditing ? (
                    <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
                      <input
                        type="text"
                        value={draftName}
                        autoFocus
                        aria-label="Novo nome da série"
                        style={{
                          flex: 1,
                          minWidth: 0,
                          height: 24,
                          padding: "0 6px",
                          fontSize: 12,
                          borderRadius: 4,
                          border: "1px solid var(--accent)",
                          background: "var(--bg-input)",
                          color: "var(--text-primary)",
                        }}
                        onChange={(e) => setDraftName(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            commitRename();
                          } else if (e.key === "Escape") {
                            e.preventDefault();
                            cancelRename();
                          }
                        }}
                        onBlur={commitRename}
                      />
                      <button
                        type="button"
                        className="btn-copy-inline"
                        title="Confirmar nome"
                        aria-label="Confirmar nome"
                        onMouseDown={(e) => e.preventDefault()}
                        onClick={commitRename}
                      >
                        <Check size={11} />
                      </button>
                      <button
                        type="button"
                        className="btn-copy-inline"
                        title="Cancelar renomeação"
                        aria-label="Cancelar renomeação"
                        onMouseDown={(e) => e.preventDefault()}
                        onClick={cancelRename}
                      >
                        <X size={11} />
                      </button>
                    </div>
                  ) : (
                    <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
                      <button
                        type="button"
                        style={{
                          flex: 1,
                          minWidth: 0,
                          display: "flex",
                          flexDirection: "column",
                          gap: 2,
                          textAlign: "left",
                          cursor: "pointer",
                          color: "inherit",
                          background: "transparent",
                          border: "none",
                          padding: 0,
                        }}
                        onClick={() => selectDataset(ds.id)}
                        title={`Selecionar série no plugin ${ds.plugin_id}`}
                      >
                        <div style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 600, minWidth: 0 }}>
                          <Database size={13} style={{ flexShrink: 0 }} />
                          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                            {ds.name}
                          </span>
                        </div>
                        <span className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                          {ds.plugin_id} · {nPoints} pts{maskedCount > 0 ? ` · ${maskedCount} out.` : ""}
                        </span>
                      </button>
                      <button
                        type="button"
                        className="btn-copy-inline"
                        title="Renomear série"
                        aria-label={`Renomear ${ds.name}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          startRename(ds.id, ds.name);
                        }}
                      >
                        <Pencil size={11} />
                      </button>
                      <button
                        type="button"
                        className="btn-copy-inline"
                        title="Remover série"
                        aria-label={`Remover ${ds.name}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          removeDataset(ds.id);
                        }}
                      >
                        <Trash2 size={11} />
                      </button>
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>
    </aside>
  );
}
