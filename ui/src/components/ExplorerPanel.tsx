import { Database, UploadCloud } from "lucide-react";
import { useState } from "react";
import { useWorkbenchStore } from "../core/store";

interface ExplorerPanelProps {
  width: number;
}

export function ExplorerPanel({ width }: ExplorerPanelProps) {
  const datasets = useWorkbenchStore((s) => s.project.datasets);
  const setActiveView = useWorkbenchStore((s) => s.setActiveView);
  const pushToast = useWorkbenchStore((s) => s.pushToast);
  const [isDragOver, setIsDragOver] = useState(false);

  return (
    <aside className="panel" style={{ width }} aria-label="Explorador">
      <div className="panel-header">
        <span>Explorador</span>
        <span className="mono">{datasets.length}</span>
      </div>
      <div className="panel-body">
        <div
          className={`dropzone ${isDragOver ? "drag-over" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setIsDragOver(true);
          }}
          onDragLeave={() => setIsDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setIsDragOver(false);
            const count = e.dataTransfer.files.length;
            pushToast(
              "info",
              count > 0
                ? `${count} arquivo(s) recebido(s). Importadores científicos chegam com os plugins na Fase 1+.`
                : "Zona de importação pronta para plugins científicos.",
            );
          }}
        >
          <UploadCloud size={22} />
          <strong>Solte arquivos de dados</strong>
          <span style={{ fontSize: 11 }}>
            Importação direta será habilitada por cada plugin isolado (Fase 1+).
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
              return (
                <button
                  key={ds.id}
                  type="button"
                  className="dataset-row"
                  style={{ width: "100%", textAlign: "left", cursor: "pointer", color: "inherit" }}
                  onClick={() => setActiveView(ds.plugin_id)}
                  title={`Abrir no plugin ${ds.plugin_id}`}
                >
                  <div style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 600 }}>
                    <Database size={13} />
                    <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {ds.name}
                    </span>
                  </div>
                  <span className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                    {ds.plugin_id} · {nPoints} pts{maskedCount > 0 ? ` · ${maskedCount} out.` : ""}
                  </span>
                </button>
              );
            })
          )}
        </div>
      </div>
    </aside>
  );
}
