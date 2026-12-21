export function formatWorkbenchError(error: unknown): string {
  const message = error instanceof Error ? error.message : String(error);
  const normalized = message.toLowerCase();

  if (
    normalized.includes("permission denied") ||
    normalized.includes("access is denied") ||
    normalized.includes("os error 5")
  ) {
    return `Permissão negada. Verifique o acesso ao arquivo ou pasta. Detalhes: ${message}`;
  }
  if (
    normalized.includes("timeout") ||
    normalized.includes("timed out") ||
    normalized.includes("tempo limite")
  ) {
    return `A operação excedeu o tempo limite. Tente novamente. Detalhes: ${message}`;
  }
  if (
    normalized.includes("schema_version") ||
    normalized.includes("unsupported schema") ||
    normalized.includes("invalid project") ||
    normalized.includes("invalid archive") ||
    normalized.includes("invalid zip") ||
    normalized.includes("cannot find the file") ||
    normalized.includes("file not found") ||
    normalized.includes("project.json") ||
    normalized.includes("not found") ||
    normalized.includes("no such file") ||
    normalized.includes("os error 2")
  ) {
    return `Projeto ausente, inválido ou incompatível. Detalhes: ${message}`;
  }
  if (
    normalized.includes("export") ||
    normalized.includes("formato inválido") ||
    normalized.includes("dpi inválido")
  ) {
    return `Falha na exportação. Verifique formato, DPI e destino. Detalhes: ${message}`;
  }
  return message;
}
