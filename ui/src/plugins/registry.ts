import type { ComponentType } from "react";
import type { PluginManifest } from "../core/types";

export interface PluginViewProps {
  manifest: PluginManifest;
}

export interface UiPluginEntry {
  id: string;
  MainView: ComponentType<PluginViewProps>;
  InspectorView?: ComponentType<PluginViewProps>;
}

/**
 * Isolated registry mapping plugin IDs to their self-contained UI modules.
 * Future scientific technique plugins register strictly their own entry from
 * `ui/src/plugins/<slug>/`, avoiding any cross-plugin imports.
 */
export class UiPluginRegistry {
  private readonly entries = new Map<string, UiPluginEntry>();

  register(entry: UiPluginEntry): void {
    this.entries.set(entry.id, entry);
  }

  unregister(pluginId: string): void {
    this.entries.delete(pluginId);
  }

  get(pluginId: string): UiPluginEntry | undefined {
    return this.entries.get(pluginId);
  }

  has(pluginId: string): boolean {
    return this.entries.has(pluginId);
  }

  listIds(): string[] {
    return Array.from(this.entries.keys()).sort();
  }

  clear(): void {
    this.entries.clear();
  }
}

export const uiPluginRegistry = new UiPluginRegistry();
