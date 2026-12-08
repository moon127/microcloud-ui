import { api } from "../../api";

/** Ceph care (experimental, D110): what the server needs to run ceph, and whether it has it. */
export interface CephCareStatus {
  /** "ceph", or "ceph (replaced for development)": the command line itself isn't shown */
  command: string;
  keyring: { path: string; ok: boolean; client: string; problem: string };
  client_version: string;
  mons: number;
  connected: boolean;
  error: string;
  cluster: { fsid: string; health: string; versions: string[] } | null;
}

export const fetchCephCareStatus = () => api<CephCareStatus>("/api/experimental/cephcare/status");
