import type { PluginManifest } from "../../core/types";

export interface UvVisConfig {
  thicknessCm: number | null;
  fitMinEv: number | null;
  fitMaxEv: number | null;
  peakProminenceAu: number;
}

export interface UvVisTaucResult {
  photon_energy_ev: number[];
  tauc_y: number[];
  fit_energy_ev: number[];
  fit_y: number[];
  slope: number | null;
  intercept: number | null;
  bandgap_ev: number | null;
  y_unit: string;
}

export interface UvVisAnalysis extends Record<string, unknown> {
  wavelength_nm: number[];
  absorbance_au: number[];
  photon_energy_ev: number[];
  absorption_coefficient: number[];
  absorption_unit: string;
  peaks: Array<{
    wavelength_nm: number;
    absorbance_au: number;
    prominence_au: number;
  }>;
  tauc: {
    direct: UvVisTaucResult;
    indirect: UvVisTaucResult;
  };
  units: {
    wavelength: "nm";
    absorbance: "AU";
    photon_energy: "eV";
    bandgap: "eV";
    absorption_coefficient: string;
  };
}

export const UV_VIS_MANIFEST: PluginManifest = {
  id: "uv_vis",
  name: "Espectroscopia UV-Vis & Tauc",
  version: "1.0.0",
  icon: "sun",
  order: 20,
  description:
    "Importação de espectros UV-Vis, normalização de absorbância/transmitância, detecção de picos e estimativa de bandgap pelo método de Tauc direto e indireto.",
  extensions: [".csv", ".txt", ".dat", ".asc"],
  actions: [
    {
      name: "parse_files",
      label: "Importar espectros UV-Vis",
      description: "Lê espectros tabulares de comprimento de onda com absorbância e/ou transmitância.",
      supports_progress: true,
      supports_cancel: true,
    },
    {
      name: "analyze_spectrum",
      label: "Analisar espectro UV-Vis",
      description: "Normaliza o sinal, detecta picos e estima bandgaps Tauc direto e indireto em eV.",
      supports_progress: true,
      supports_cancel: true,
    },
    {
      name: "export_figure",
      label: "Exportar figura UV-Vis",
      description:
        "Exporta espectro e gráficos Tauc em PNG, SVG ou PDF com estilo global e resolução de publicação.",
      supports_progress: true,
      supports_cancel: true,
    },
    {
      name: "batch_process",
      label: "Análise UV-Vis em lote",
      description:
        "Analisa várias séries com isolamento de falhas, progresso e cancelamento cooperativo; exportação opcional de figuras.",
      supports_progress: true,
      supports_cancel: true,
    },
  ],
  capabilities: {
    import: true,
    export: true,
    fit: true,
    batch: true,
    streaming: false,
  },
};
