import { useEffect, useSyncExternalStore } from "react";
import { fetchHealth } from "./api";

/** The name of this copy of the app (D100): in the header, on the sign-in page and in
 * the tab's title, so two clouds open side by side can be told apart. Set on Settings. */
export const DEFAULT_NAME = "microcloud-ui";

let current = DEFAULT_NAME;
let loading: Promise<void> | null = null;
const listeners = new Set<() => void>();

export function setInstanceName(name: string) {
  current = name || DEFAULT_NAME;
  listeners.forEach((l) => l());
}

function load() {
  loading ??= fetchHealth()
    .then((h) => setInstanceName(h.name ?? DEFAULT_NAME))
    .catch(() => undefined); // the default will do
  return loading;
}

/** For tests: forget what was loaded. */
export function resetInstanceName() {
  loading = null;
  setInstanceName(DEFAULT_NAME);
}

/** "Home lab · microcloud-ui", or just "microcloud-ui" when it hasn't been named. */
export const heading = (name: string) => (name === DEFAULT_NAME ? DEFAULT_NAME : `${name} · ${DEFAULT_NAME}`);

export function useInstanceName(): string {
  const name = useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => current,
  );
  useEffect(() => {
    void load();
  }, []);
  useEffect(() => {
    document.title = heading(name);
  }, [name]);
  return name;
}
