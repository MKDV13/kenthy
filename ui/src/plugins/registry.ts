import type { ComponentType } from "react";
import type { PluginManifest } from "../core/types";
import { eisPlugin } from "./eis";
import { ivDcPlugin } from "./iv_dc";
import { iTimePlugin } from "./i_t";
import { uvVisPlugin } from "./uv_vis";

export interface PluginViewProps {
  manifest: PluginManifest;
}

export interface UiPluginEntry {
  id: string;
  MainView: ComponentType<PluginViewProps>;
  InspectorView?: ComponentType<PluginViewProps>;
  fallbackManifest?: PluginManifest;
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

  listFallbackManifests(): PluginManifest[] {
    return Array.from(this.entries.values())
      .map((entry) => entry.fallbackManifest)
      .filter((m): m is PluginManifest => m !== undefined)
      .sort((a, b) => a.order - b.order || a.id.localeCompare(b.id));
  }

  clear(): void {
    this.entries.clear();
  }
}

export const uiPluginRegistry = new UiPluginRegistry();
uiPluginRegistry.register(ivDcPlugin);
uiPluginRegistry.register(uvVisPlugin);
uiPluginRegistry.register(iTimePlugin);
uiPluginRegistry.register(eisPlugin);
