import { beforeEach, describe, expect, it } from "vitest";
import { getBridge, isTauriRuntime, resetBridgeAdapter } from "./bridge";

describe("bridge", () => {
  beforeEach(() => {
    resetBridgeAdapter();
  });

  it("detects non-Tauri runtime cleanly in Vitest", () => {
    expect(isTauriRuntime()).toBe(false);
    expect(getBridge().isNative()).toBe(false);
  });

  it("degrades safely without crashing when invoked outside Tauri", async () => {
    const bridge = getBridge();
    const info = await bridge.getAppInfo();
    expect(info.name).toBe("Kenthy");
    expect(info.sidecar_running).toBe(false);

    const plugins = await bridge.listPlugins();
    expect(plugins).toEqual({ plugins: [], plugin_errors: [] });

    await expect(bridge.engineHealth()).rejects.toThrow(/Tauri/);
    const unlisten = await bridge.subscribeRpcProgress(() => undefined);
    expect(typeof unlisten).toBe("function");
    unlisten();
  });
});
