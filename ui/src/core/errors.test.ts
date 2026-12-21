import { describe, expect, it } from "vitest";
import { formatWorkbenchError } from "./errors";

describe("formatWorkbenchError", () => {
  it("explains common native and RPC failures while preserving details", () => {
    expect(formatWorkbenchError(new Error("Access is denied (os error 5)"))).toContain(
      "Permissão negada",
    );
    expect(formatWorkbenchError("request timeout")).toContain("tempo limite");
    expect(formatWorkbenchError("Unsupported schema_version '2.0.0'")).toContain(
      "incompatível",
    );
    expect(formatWorkbenchError("invalid zip archive")).toContain("incompatível");
    expect(formatWorkbenchError("Falha ao exportar figura: DPI inválido")).toContain(
      "Falha na exportação",
    );
  });
});
