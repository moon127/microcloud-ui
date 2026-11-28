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
  state: "creating" | "ready" | "failed" | "deleting";
  step: string;
  error: string;
  note: string;
  kubeconfig_set: boolean;
  created_by: string;
  created_at: number;
  nodes_live?: LiveNode[];
}

export interface Options {
  restricted: boolean;
  pools: { name: string; driver: string }[];
  networks: { name: string; type: string }[];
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

export const STATE: Record<Cluster["state"], string> = {
  creating: "being made",
  ready: "ready",
  failed: "failed",
  deleting: "being deleted",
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
export const kubeconfigUrl = (project: string) => `${p(project)}/cluster/kubeconfig`;
