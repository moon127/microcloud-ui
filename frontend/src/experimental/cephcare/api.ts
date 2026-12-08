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

/** One of Ceph's health checks, with our explanation when we know it (C1). */
export interface CephCheck {
  code: string;
  severity: "warning" | "error";
  /** Ceph's own words */
  summary: string;
  detail: string[];
  /** detail lines left out */
  more: number;
  muted: boolean;
  /** false: a check we have no words for; only Ceph's and the link */
  known: boolean;
  title: string;
  meaning: string;
  matters: string;
  todo: string;
  docs: string;
}

export interface CephPgState {
  state: string;
  count: number;
  words: { word: string; means: string }[];
  ok: boolean;
}

export interface CephCareHealth {
  error: string;
  status: string;
  checks: CephCheck[];
  now: {
    osds: { total: number; up: number; in: number };
    mons: { total: number; quorum: number };
    pgs: { total: number; states: CephPgState[] };
    recovery: {
      degraded_ratio: number;
      misplaced_ratio: number;
      recovering_bytes_per_sec: number;
      recovering_objects_per_sec: number;
    };
    progress: { id: string; message: string; progress: number }[];
  };
}

export const fetchCephCareHealth = () => api<CephCareHealth>("/api/experimental/cephcare/health");
