import type { PluginManifest } from "../../core/types";

export type EisPlotMode = "nyquist" | "bode";

export interface EisAnalysis extends Record<string, unknown> {
  frequency_hz: number[];
  z_real_ohm: number[];
  z_imag_ohm: number[];
  neg_z_imag_ohm: number[];
  magnitude_ohm: number[];
  phase_deg: number[];
  metrics: {
    point_count: number;
    minimum_frequency_hz: number;
    maximum_frequency_hz: number;
    high_frequency_resistance_ohm: number;
    low_frequency_resistance_ohm: number;
    resistance_span_ohm: number;
    maximum_impedance_ohm: number;
    minimum_impedance_ohm: number;
    minimum_phase_deg: number;
    maximum_phase_deg: number;
  };
  units: {
    frequency: "Hz";
    impedance: "Ω";
    phase: "°";
  };
}

export const EIS_MANIFEST: PluginManifest = {
  id: "eis",
  name: "Impedância EIS",
  version: "1.0.0",
  icon: "activity",
  order: 40,
  description:
    "Importação, análise e visualização de espectroscopia de impedância eletroquímica em Nyquist e Bode.",
  extensions: [".csv", ".txt", ".dat", ".tsv", ".xls", ".asc"],
  actions: [
    {
      name: "parse_files",
      label: "Importar espectros EIS",
      description:
        "Lê tabelas de frequência, impedância real e imaginária e normaliza unidades para Hz, Ω e graus.",
      supports_progress: true,
      supports_cancel: true,
    },
    {
      name: "analyze_spectrum",
      label: "Analisar espectro EIS",
      description:
        "Normaliza espectros e calcula módulo, fase e métricas básicas de impedância.",
      supports_progress: true,
      supports_cancel: true,
    },
    {
      name: "export_figure",
      label: "Exportar Nyquist e Bode",
      description:
        "Exporta gráficos Nyquist e Bode com eixos e unidades explícitas em PNG, SVG ou PDF.",
      supports_progress: true,
      supports_cancel: true,
    },
    {
      name: "batch_process",
      label: "Processar lote EIS",
      description:
        "Analisa múltiplos espectros com progresso, isolamento de falhas e cancelamento cooperativo.",
      supports_progress: true,
      supports_cancel: true,
    },
  ],
  capabilities: {
    import: true,
    export: true,
    fit: false,
    batch: true,
    streaming: true,
  },
};
