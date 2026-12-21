import { describe, expect, it } from "vitest";
import { UiPluginRegistry } from "./registry";

describe("UiPluginRegistry", () => {
  it("registers, retrieves, lists, and unregisters plugin UI entries", () => {
    const registry = new UiPluginRegistry();
    const DummyView = () => null;

    registry.register({ id: "uvvis", MainView: DummyView });
    registry.register({ id: "eis", MainView: DummyView });

    expect(registry.has("uvvis")).toBe(true);
    expect(registry.listIds()).toEqual(["eis", "uvvis"]);
    expect(registry.get("uvvis")?.MainView).toBe(DummyView);

    registry.unregister("uvvis");
    expect(registry.has("uvvis")).toBe(false);
    expect(registry.listIds()).toEqual(["eis"]);
  });
});
