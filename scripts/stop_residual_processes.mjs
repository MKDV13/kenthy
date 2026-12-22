/**
 * Stop residual Kenthy or sidecar processes launched from this repository's
 * `src-tauri/` directory so Windows bundle patching does not fail with os error 32.
 *
 * Strictly scoped to executables inside `<repoRoot>\src-tauri\` and fails open
 * if CIM process inspection is unavailable in a restricted shell.
 */

import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "..");
const targetPrefix = path.join(repoRoot, "src-tauri") + path.sep;

function psSingleQuote(value) {
  return value.replace(/'/g, "''");
}

function main() {
  if (process.platform !== "win32") {
    return;
  }

  const escapedPrefix = psSingleQuote(targetPrefix);
  const psScript = [
    "$ErrorActionPreference = 'Stop'",
    `$prefix = '${escapedPrefix}'.ToLowerInvariant()`,
    "$procs = Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.ToLowerInvariant().StartsWith($prefix) -and ($_.Name -ieq 'kenthy.exe' -or $_.Name -ilike 'kenthy-engine*.exe') }",
    "if ($procs) { foreach ($p in $procs) { Write-Output \"Stopping residual process $($p.Name) (pid=$($p.ProcessId))\"; Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }; $deadline = (Get-Date).AddSeconds(3); while ((Get-Date) -lt $deadline) { $alive = $procs | Where-Object { Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }; if (-not $alive) { break }; Start-Sleep -Milliseconds 100 } }",
  ].join("; ");

  const result = spawnSync(
    "powershell.exe",
    ["-NoProfile", "-NonInteractive", "-Command", psScript],
    { encoding: "utf8", windowsHide: true },
  );

  if (result.stdout && result.stdout.trim()) {
    process.stderr.write(`${result.stdout.trim()}\n`);
  }
  if (result.status !== 0) {
    const detail = (result.stderr || "").trim();
    process.stderr.write(
      `[stop_residual_processes] Warning: could not inspect residual processes${detail ? `: ${detail}` : ""}\n`,
    );
  }
}

main();
