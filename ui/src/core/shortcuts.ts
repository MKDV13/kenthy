export const EXPORT_FIGURE_EVENT = "kenthy:export-figure";

export interface WorkbenchShortcutActions {
  save: () => void;
  open: () => void;
  exportFigure: () => void;
  undo: () => void;
  redo: () => void;
  escape: () => boolean;
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!target || typeof target !== "object") return false;
  const element = target as HTMLElement;
  const tag = element.tagName?.toLowerCase();
  return (
    tag === "input" ||
    tag === "textarea" ||
    tag === "select" ||
    element.isContentEditable === true
  );
}

export function handleWorkbenchShortcut(
  event: KeyboardEvent,
  actions: WorkbenchShortcutActions,
): boolean {
  const key = event.key.toLowerCase();
  if (key === "escape") {
    if (!actions.escape()) return false;
    event.preventDefault();
    return true;
  }

  if (isEditableTarget(event.target)) return false;

  if (event.ctrlKey || event.metaKey) {
    if (event.altKey) return false;
    if (key === "s") actions.save();
    else if (key === "o") actions.open();
    else if (key === "e") actions.exportFigure();
    else if (key === "z" && event.shiftKey) actions.redo();
    else if (key === "z") actions.undo();
    else if (key === "y") actions.redo();
    else return false;
    event.preventDefault();
    return true;
  }

  return false;
}
