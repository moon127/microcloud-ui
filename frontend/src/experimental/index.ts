import type { ComponentType, LazyExoticComponent } from "react";
import cephcare from "./cephcare"; // experimental: cephcare

/** An experimental feature's pages (D101). Each lives in its own folder,
 * src/experimental/<name>/, whose index exports one of these; nothing outside that folder
 * imports from it but this list, so scripts/experimental.py can take it out whole. Its
 * pages are loaded only when it's switched on ([experimental] features in the config). */
export interface ExperimentalFeature {
  name: string;
  title: string;
  /** a link in the main menu, marked experimental */
  nav?: { to: string; label: string; who?: "cluster" | "admin" };
  /** its pages, lazily loaded: React.lazy(() => import("./Page")) */
  routes: { path: string; page: LazyExoticComponent<ComponentType> }[];
}

// one line per feature, each marked so scripts/experimental.py can take it out
export const FEATURES: ExperimentalFeature[] = [
  // example, // experimental: example
  cephcare, // experimental: cephcare
];

/** The listed features the server has switched on. */
export const featuresOn = (names: string[], all: ExperimentalFeature[] = FEATURES) =>
  all.filter((f) => names.includes(f.name));
