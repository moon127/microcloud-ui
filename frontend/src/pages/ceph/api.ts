import { api, send } from "../../api";

/** Ceph maintenance (beta, D110, D111): what the server needs to run ceph, and whether it has it. */
export interface CephCareStatus {
  /** "ceph", or "ceph (replaced for development)": the command line itself isn't shown */
  command: string;
  /** the rights the read-only key should have, for its set-up command */
  caps: string;
  keyring: { path: string; ok: boolean; client: string; problem: string };
  client_version: string;
  mons: number;
  connected: boolean;
  error: string;
  cluster: { fsid: string; health: string; versions: string[] } | null;
}

export const fetchCephCareStatus = () => api<CephCareStatus>("/api/ceph/maintenance/status");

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

export const fetchCephCareHealth = () => api<CephCareHealth>("/api/ceph/maintenance/health");

/** One plain-words finding about space and balance (C2). */
export interface CephFinding {
  /** the fullest disk: ok well under nearfull, info close to it, warning from it, critical
   *  from backfillfull */
  level: "ok" | "info" | "warning" | "critical";
  kind: string;
  title: string;
  text: string;
  osd?: string;
}

export interface CephDisk {
  id: number;
  name: string;
  total: number;
  used: number;
  ratio: number;
  /** how full it would be with the data spread by size */
  fair_ratio: number;
  up: boolean;
  in: boolean;
  reweight: number;
  weight: number;
  pgs: number;
  /** the main pool's PGs on it, and its share of them by size */
  pool_pgs: number;
  fair_pgs: number;
  device_class: string;
  /** how full the disks taking its data would be if it failed; null: nowhere to go */
  if_fails: number | null;
  /** the disk that would end up fullest taking it */
  fails_to: string;
}

/** A suggestion with the commands to run on a member (C3): never run by the app. */
export interface CephSuggestion {
  kind: string;
  title: string;
  why: string;
  effect: string;
  /** what to check first; may hold `commands` */
  before: string;
  commands: string[];
  undo: string[];
  note: string;
  osd?: string;
  /** the server finds it again by this to run it (C4) */
  id: string;
  /** one the page can run, with the actions' key */
  runnable: boolean;
}

export interface CephCareCapacity {
  error: string;
  ratios: { nearfull: number; backfillfull: number; full: number };
  raw: { total: number; used: number };
  layout: { pool: string; copies: number; erasure: boolean; domain: string; buckets: number; one_each: boolean };
  headroom: { to_nearfull: number; first: string; to_full: number; pool: string };
  unusable: { host: string; bytes: number }[];
  findings: CephFinding[];
  /** a member's name, or "" for disks outside any member */
  hosts: { name: string; total: number; used: number; osds: CephDisk[] }[];
  pools: {
    name: string;
    app: string;
    copies: number;
    min_copies: number;
    erasure: boolean;
    stored: number;
    used: number;
    max_avail: number;
    quota: number;
    pgs: number;
    pg_ideal: number;
    autoscale: string;
    pg_bytes: number;
  }[];
  balancer: { known: boolean; active: boolean; mode: string; deviation: number; result: string };
  suggestions: CephSuggestion[];
}

export const fetchCephCareCapacity = () => api<CephCareCapacity>("/api/ceph/maintenance/capacity");

/** One action Ceph maintenance ran (C4), with its undo. */
export interface CephAction {
  id: number;
  at: number;
  username: string;
  kind: string;
  title: string;
  commands: string[];
  undo: string[];
  results: { line: string; ok: boolean; said: string }[];
  ok: boolean;
  undone_at: number | null;
  undone_by: string | null;
  undo_results: { line: string; ok: boolean; said: string }[] | null;
}

export interface CephCareActions {
  /** the actions' key: actions are allowed only when it's there */
  key: { path: string; ok: boolean; client: string; problem: string };
  /** the rights that key should have */
  caps: string;
  history: CephAction[];
}

export const fetchCephCareActions = () => api<CephCareActions>("/api/ceph/maintenance/actions");
export const runCephCareAction = (id: string) =>
  api<CephAction>("/api/ceph/maintenance/actions", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id }) });
export const undoCephCareAction = (n: number) => api<CephAction>(`/api/ceph/maintenance/actions/${n}/undo`, { method: "POST" });

/** Ceph's side of a member's maintenance (D115, U1.1): its disks and noout on them. */
export interface MemberCeph {
  host: string;
  /** a Ceph host of that name */
  known: boolean;
  osds: number[];
  noout: boolean;
  /** noout on the whole cluster, set by hand */
  cluster_noout: boolean;
  commands: { set: string; unset: string };
  /** the actions' key is in place: an admin may set it from the page */
  can_run: boolean;
  /** why it couldn't tell */
  error: string;
}

export const fetchMemberCeph = (host: string) =>
  api<MemberCeph>(`/api/ceph/maintenance/members/${encodeURIComponent(host)}`);

export const setNoout = (host: string, on: boolean) =>
  send<{ host: string; noout: boolean }>("POST", `/api/ceph/maintenance/members/${encodeURIComponent(host)}/noout`, { on });
