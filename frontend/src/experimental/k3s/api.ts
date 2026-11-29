import { api, send } from "../../api";

/** k3s clusters (D102): the backend's /api/experimental/k3s routes. */
export interface LiveNode {
  name: string;
  status: string;
  location: string | null;
  address: string;
  ready: "yes" | "no" | "";
  version: string;
  roles: string;
}

export interface Cluster {
  project: string;
  name: string;
  nodes: number;
  cpu: number;
  memory_gib: number;
  disk_gib: number;
  pool: string;
  network: string;
  version: string;
  dns: string[];
  api_address: string;
  state: "creating" | "ready" | "failed" | "deleting" | "upgrading";
  step: string;
  error: string;
  note: string;
  kubeconfig_set: boolean;
  created_by: string;
  created_at: number;
  nodes_live?: LiveNode[];
  /** what it may be upgraded to: its minor's newest, the next minor's newest (K2) */
  upgrades?: string[];
}

export interface Options {
  restricted: boolean;
  pools: { name: string; driver: string }[];
  /** next_address: what "auto" would take now, or null and next_note says why */
  networks: { name: string; type: string; next_address?: string | null; next_note?: string }[];
  members: number;
  presets: Record<string, { cpu: number; memory_gib: number; disk_gib: number }>;
  has_cluster: boolean;
}

export interface NewCluster {
  name: string;
  nodes: 1 | 3;
  preset: "small" | "medium" | "large" | "custom";
  cpu?: number;
  memory_gib?: number;
  disk_gib?: number;
  pool: string;
  network: string;
  version: string;
  dns: string[];
  api_address: string;
}

/** A load balancer address pool on an uplink (cluster admins). */
export interface Pool {
  id: number;
  uplink: string;
  first: string;
  last: string;
  use: "api" | "services";
  project: string;
  created_by: string;
  next: string | null;
  error: string;
}

export interface Uplink {
  name: string;
  missing: boolean;
  error: string;
  gateway?: string;
  subnet?: string;
  ovn_ranges?: string;
  routes?: string;
  bgp?: boolean;
  pools: Pool[];
}

/** api_address until the cluster's job picks one from the uplink's pools */
export const AUTO = "auto";

export const STATE: Record<Cluster["state"], string> = {
  creating: "being made",
  ready: "ready",
  failed: "failed",
  deleting: "being deleted",
  upgrading: "being upgraded",
};

const base = "/api/experimental/k3s";
const p = (project: string) => `${base}/projects/${encodeURIComponent(project)}`;

export const fetchClusters = () => api<Cluster[]>(`${base}/clusters`);
export const fetchVersions = () => api<{ default: string; channels: Record<string, string> }>(`${base}/versions`);
export const fetchOptions = (project: string) => api<Options>(`${p(project)}/options`);
export const fetchCluster = (project: string) => api<{ cluster: Cluster | null }>(`${p(project)}/cluster`);
export const createCluster = (project: string, body: NewCluster) =>
  send<{ cluster: Cluster }>("POST", `${p(project)}/cluster`, body);
export const deleteCluster = (project: string, keepVolumes: boolean) =>
  send<{ status: string }>("DELETE", `${p(project)}/cluster?keep_volumes=${keepVolumes}`);
export const fetchUplinks = () => api<Uplink[]>(`${base}/uplinks`);
export const addPool = (uplink: string, body: { addresses: string; use: Pool["use"]; project: string }) =>
  send<{ id: number }>("POST", `${base}/uplinks/${encodeURIComponent(uplink)}/pools`, body);
export const deletePool = (id: number) => send<{ status: string }>("DELETE", `${base}/pools/${id}`);
export const upgradeCluster = (project: string, version: string) =>
  send<{ status: string }>("POST", `${p(project)}/cluster/upgrade`, { version });
export const kubeconfigUrl = (project: string) => `${p(project)}/cluster/kubeconfig`;
