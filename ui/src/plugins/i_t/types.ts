import type { PluginManifest } from "../../core/types";

export interface ITimeAnalysis extends Record<string, unknown> {
  time_s: number[];
  current_a: number[];
  steps: Array<{ index: number; time_s: number; current_a: number }>;
  transients: Array<{
    start_index: number;
    end_index: number;
    start_time_s: number;
    end_time_s: number;
    best_model: string | null;
  }>;
  metrics: {
    point_count: number;
    duration_s: number;
    initial_current_a: number;
    final_current_a: number;
    mean_current_a: number;
    std_current_a: number;
    charge_c: number;
    step_count: number;
    transient_count: number;
  };
  units: { time: "s"; current: "A"; charge: "C" };
}

export const I_T_MANIFEST: PluginManifest = {
  id: "i_t",
  name: "Cronoamperometria i(t)",
  version: "1.0.0",
  icon: "activity",
  order: 30,
  description:
    "Importação, análise de degraus e transientes de corrente, ajustes de decaimento Cottrell/exponencial e exportação de séries temporais.",
  extensions: [".csv", ".txt", ".dat", ".asc"],
  actions: [
    {
      name: "parse_files",
      label: "Importar séries i(t)",
      description: "Lê colunas de tempo e corrente e converte os dados para segundos e ampères.",
      supports_progress: true,
      supports_cancel: true,
    },
    {
      name: "analyze_time_series",
      label: "Analisar série i(t)",
      description: "Detecta degraus e transientes, ajusta decaimentos aplicáveis e calcula métricas e carga.",
      supports_progress: true,
      supports_cancel: true,
    },
    {
      name: "export_figure",
      label: "Exportar figura i(t)",
      description: "Exporta curvas i(t), degraus e regiões transientes em PNG, SVG ou PDF.",
      supports_progress: true,
      supports_cancel: true,
    },
    {
      name: "batch_process",
      label: "Analisar séries em lote",
      description: "Analisa várias séries com isolamento de falhas, progresso e cancelamento cooperativo.",
      supports_progress: true,
      supports_cancel: true,
    },
  ],
  capabilities: { import: true, export: true, fit: true, batch: true, streaming: false },
};
