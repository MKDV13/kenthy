import { describe, expect, it, vi } from "vitest";
import { handleWorkbenchShortcut } from "./shortcuts";

function keyboardEvent(
  values: Partial<KeyboardEvent> & Pick<KeyboardEvent, "key">,
): KeyboardEvent {
  return {
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    shiftKey: false,
    target: null,
    preventDefault: vi.fn(),
    ...values,
  } as KeyboardEvent;
}

function actions() {
  return {
    save: vi.fn(),
    open: vi.fn(),
    exportFigure: vi.fn(),
    undo: vi.fn(),
    redo: vi.fn(),
    escape: vi.fn(() => true),
  };
}

describe("workbench keyboard shortcuts", () => {
  it("does not intercept save/open/export while editing form controls", () => {
    const commands = actions();
    for (const key of ["s", "o", "e"]) {
      const event = keyboardEvent({
        key,
        ctrlKey: true,
        target: { tagName: "INPUT" } as HTMLElement,
      });
      expect(handleWorkbenchShortcut(event, commands)).toBe(false);
      expect(event.preventDefault).not.toHaveBeenCalled();
    }
    expect(commands.save).not.toHaveBeenCalled();
    expect(commands.open).not.toHaveBeenCalled();
    expect(commands.exportFigure).not.toHaveBeenCalled();
  });

  it("supports the platform modifier and dismisses with Escape", () => {
    const commands = actions();
    const exportEvent = keyboardEvent({ key: "e", metaKey: true });
    expect(handleWorkbenchShortcut(exportEvent, commands)).toBe(true);
    expect(commands.exportFigure).toHaveBeenCalledOnce();
    expect(exportEvent.preventDefault).toHaveBeenCalledOnce();

    const escapeEvent = keyboardEvent({ key: "Escape" });
    expect(handleWorkbenchShortcut(escapeEvent, commands)).toBe(true);
    expect(commands.escape).toHaveBeenCalledOnce();
    expect(escapeEvent.preventDefault).toHaveBeenCalledOnce();
  });

  it("leaves Escape alone when there is nothing to dismiss", () => {
    const commands = actions();
    commands.escape.mockReturnValue(false);
    const event = keyboardEvent({ key: "Escape" });
    expect(handleWorkbenchShortcut(event, commands)).toBe(false);
    expect(event.preventDefault).not.toHaveBeenCalled();
  });
});
