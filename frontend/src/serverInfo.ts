import { useEffect, useSyncExternalStore } from "react";
import { fetchHealth } from "./api";

/** What the server says about itself, from /api/health, loaded once per page:
 * - the name of this copy of the app (D100): in the header, on the sign-in page and in the
 *   tab's title, so two clouds open side by side can be told apart. Set on Settings;
 * - the experimental features switched on (D101), whose pages are shown only then;
 * - whether Kubernetes (beta) is on (D105): its menu entry and pages only then;
 * - whether Ceph maintenance (beta) is on (D111): the Ceph page's Maintenance tab;
 * - whether disaster recovery (beta) is on (D114): its page and the project section. */
export const DEFAULT_NAME = "microcloud-ui";

let current = DEFAULT_NAME;
let experimental: string[] = [];
let kubernetes = false;
let cephMaintenance = false;
let replication = false;
let version = "";
let loading: Promise<void> | null = null;
const listeners = new Set<() => void>();

export function setInstanceName(name: string) {
  current = name || DEFAULT_NAME;
  listeners.forEach((l) => l());
}

function load() {
  loading ??= fetchHealth()
    .then((h) => {
      experimental = h.experimental ?? [];
      kubernetes = !!h.kubernetes;
      cephMaintenance = !!h.ceph_maintenance;
      replication = !!h.replication;
      version = h.version ?? "";
      setInstanceName(h.name ?? DEFAULT_NAME);
    })
    .catch(() => undefined); // the default will do
  return loading;
}

/** For tests: forget what was loaded. */
export function resetInstanceName() {
  loading = null;
  experimental = [];
  kubernetes = false;
  cephMaintenance = false;
  replication = false;
  version = "";
  setInstanceName(DEFAULT_NAME);
}

/** The git ref of the running version's guide: its release tag, or main for a development
 *  build (or before the server has said), as the bundle's README links it (D115 review). */
export const docsRef = (v: string) => (!v || v.includes("dev") ? "main" : `v${v}`);

/** The guide's base URL for the version this server runs. */
export function useDocsBase(): string {
  const v = useSyncExternalStore(subscribe, () => version);
  useEffect(() => {
    void load();
  }, []);
  return `https://github.com/moon127/microcloud-ui/blob/${docsRef(v)}/docs/`;
}

/** "Home lab · microcloud-ui", or just "microcloud-ui" when it hasn't been named. */
export const heading = (name: string) => (name === DEFAULT_NAME ? DEFAULT_NAME : `${name} · ${DEFAULT_NAME}`);

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => {
    listeners.delete(l);
  };
};

export function useInstanceName(): string {
  const name = useSyncExternalStore(subscribe, () => current);
  useEffect(() => {
    void load();
  }, []);
  useEffect(() => {
    document.title = heading(name);
  }, [name]);
  return name;
}

/** The experimental features switched on in the config file (D101). */
export function useExperimental(): string[] {
  const on = useSyncExternalStore(subscribe, () => experimental);
  useEffect(() => {
    void load();
  }, []);
  return on;
}

/** Kubernetes (beta) switched on (D105). */
export function useKubernetes(): boolean {
  const on = useSyncExternalStore(subscribe, () => kubernetes);
  useEffect(() => {
    void load();
  }, []);
  return on;
}

/** Switched on or off on Settings: the menu follows at once (D105). */
export function setKubernetes(on: boolean) {
  kubernetes = on;
  listeners.forEach((l) => l());
}

/** Ceph maintenance (beta) switched on (D111). */
export function useCephMaintenance(): boolean {
  const on = useSyncExternalStore(subscribe, () => cephMaintenance);
  useEffect(() => {
    void load();
  }, []);
  return on;
}

/** Switched on or off on Settings: the tab follows at once (D111). */
export function setCephMaintenance(on: boolean) {
  cephMaintenance = on;
  listeners.forEach((l) => l());
}

/** Disaster recovery (beta) switched on (D114). */
export function useReplication(): boolean {
  const on = useSyncExternalStore(subscribe, () => replication);
  useEffect(() => {
    void load();
  }, []);
  return on;
}

/** Switched on or off on Settings: the menu follows at once (D114). */
export function setReplication(on: boolean) {
  replication = on;
  listeners.forEach((l) => l());
}
