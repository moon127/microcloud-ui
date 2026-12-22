import { api, ApiError, send, type StreamStart } from "../../api";

/** k3s clusters (D102): the backend's /api/kubernetes routes. */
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
  state: "creating" | "ready" | "failed" | "deleting" | "upgrading" | "growing" | "restoring";
  /** its workers (k3s agents, K5g); the rest of its nodes are servers */
  agent_names?: string[];
  step: string;
  error: string;
  note: string;
  kubeconfig_set: boolean;
  created_by: string;
  created_at: number;
  nodes_live?: LiveNode[];
  /** what it may be upgraded to: its minor's newest, the next minor's newest (K2) */
  upgrades?: string[];
  /** its web address (Traefik on a MicroCloud address, K4b): on, asked-for address ("": next free), its CA's domain ("": none) */
  web?: number;
  web_address?: string;
  ca_domain?: string;
  /** where its web objects got to ("" when in place), or why they failed */
  web_step?: string;
  web_error?: string;
  /** its settings applied and the CA made: its certificate can be downloaded */
  web_ready?: boolean;
  /** Let's Encrypt (K4b-2): its account, HTTP-01, DNS-01 through RFC2136 */
  acme_email?: string;
  acme_server?: "staging" | "production";
  acme_http?: number;
  dns_server?: string;
  dns_zone?: string;
  dns_key_name?: string;
  dns_key_alg?: "hmac-sha256" | "hmac-sha512" | "hmac-sha1";
  dns_key_secret_set?: boolean;
  /** its account: "" ready, else why not */
  acme_state?: string;
  /** DNS-01 in the MicroCloud's zone with a key made here; a Let's Encrypt wildcard (K4b-3) */
  dns_shared?: number;
  acme_wildcard?: number;
  /** its own health (D109): known k3s fixes applied, its charts failing */
  health?: ClusterHealth;
  /** the local LXD pool behind the `local` class (K5a); "": none */
  local_pool?: string;
  /** the subdomain it'd have in the MicroCloud's zone ("" without one) */
  dns_shared_zone?: string;
  /** what Traefik's default certificate covers (*.zone; "" none) */
  default_zone?: string;
}

export interface Options {
  /** why this LXD can't have clusters (too old), or empty */
  unsupported?: string;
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
  growing: "changing its nodes",
  restoring: "restoring etcd",
};

const base = "/api/kubernetes";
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

/** An OVN network and its own pools: inside its subnet, clear of its DHCP ranges (K4c). */
export interface OvnNetwork {
  project: string;
  name: string;
  error: string;
  subnet?: string;
  router?: string;
  /** NAT'd: its own pools aren't used (reachable from inside it only) */
  nat?: boolean;
  dhcp?: boolean;
  dhcp_ranges?: string;
  uplink?: string;
  /** where a pool could start: after its own address, clear of DHCP */
  suggest?: string | null;
  pools: Pool[];
}

export const fetchNetworks = () => api<OvnNetwork[]>(`${base}/networks`);
export const addNetworkPool = (project: string, network: string, body: { addresses: string; use: Pool["use"]; project: string }) =>
  send<{ id: number }>("POST", `${base}/networks/${encodeURIComponent(project)}/${encodeURIComponent(network)}/pools`, body);
export const upgradeCluster = (project: string, version: string) =>
  send<{ status: string }>("POST", `${p(project)}/cluster/upgrade`, { version });
export const kubeconfigUrl = (project: string) => `${p(project)}/cluster/kubeconfig`;
/** A worker, or two more servers (one to three), K5g. */
export const addNodes = (project: string, kind: "agent" | "servers") => send<{ status: string }>("POST", `${p(project)}/cluster/nodes`, { kind });
export const removeNode = (project: string, node: string) => send<{ status: string }>("DELETE", `${p(project)}/cluster/nodes/${encodeURIComponent(node)}`);

/** An etcd snapshot on the cluster's first server (K5l): its file, bytes, unix time */
export interface EtcdSnapshot {
  name: string;
  size: number;
  time: number;
  kind: "upgrade" | "manual" | "scheduled" | "other";
}
export const fetchEtcdSnapshots = (project: string) => api<{ node: string; snapshots: EtcdSnapshot[] }>(`${p(project)}/cluster/snapshots`);
export const takeEtcdSnapshot = (project: string) => send<{ snapshot: string }>("POST", `${p(project)}/cluster/snapshots`);
export const restoreEtcd = (project: string, snapshot: string) => send<{ status: string }>("POST", `${p(project)}/cluster/restore`, { snapshot });

/** A per-user kubeconfig (K5f): whose, as what, until when (the token isn't kept). */
export interface KubeconfigRow {
  username: string;
  role: "cluster-admin" | "view";
  issued_at: number;
  expires_at: number;
}
/** Everyone's (cluster admins) or one's own; and what one's own would be allowed. */
export const fetchKubeconfigs = (project: string) =>
  api<{ kubeconfigs: KubeconfigRow[]; role: "cluster-admin" | "view" | null }>(`${p(project)}/cluster/kubeconfigs`);
export const myKubeconfig = (project: string, days: number) =>
  send<{ kubeconfig: string; file: string }>("POST", `${p(project)}/cluster/kubeconfig/mine`, { days });
export const revokeKubeconfig = (project: string, username: string) =>
  send<{ status: string }>("DELETE", `${p(project)}/cluster/kubeconfigs/${encodeURIComponent(username)}`);

// --- apps and stacks (K3a) -------------------------------------------------------------

export interface Stack {
  name: string;
  /** made by microcloud-ui (Pod Security baseline): apps deploy only into these */
  managed: boolean;
  /** its claims: deleting the stack deletes them, and their LXD volumes */
  claims: string[];
  /** those no app uses: one an app can take (one app per claim) */
  free_claims?: string[];
  /** being deleted (its namespace is terminating) */
  terminating?: boolean;
}

export interface AppSummary {
  kind: "Deployment" | "StatefulSet" | "Job" | "CronJob";
  stack: string;
  name: string;
  images: string[];
  /** its containers' ports: what others in the stack reach it on */
  ports: number[];
  replicas: number;
  ready: number;
  updated: number;
  /** deployed by microcloud-ui; others are shown, read-only */
  managed: boolean;
  /** a job's (K5d): its run's state; a scheduled one's: scheduled, paused or running */
  state?: string;
  /** a scheduled job's cron schedule, time zone and last runs (K5d) */
  schedule?: string;
  time_zone?: string;
  last_run?: string;
  last_success?: string;
}

/** One run of a job (K5d). */
export interface RunRow {
  name: string;
  state: "running" | "succeeded" | "failed" | "suspended" | "waiting";
  /** why it failed */
  reason: string;
  started: string;
  finished: string;
  /** started by hand (Run now), not by its schedule */
  manual: boolean;
  failed_pods: number;
}

/** What the image's registry says of an app's image (K5d). */
export interface ImageUpdate {
  image: string;
  /** current; rebuilt (its tag names a newer image); unknown (no pod to compare); error */
  state: "current" | "rebuilt" | "unknown" | "error";
  running: string[];
  /** the digest its tag names now */
  latest: string;
  /** a newer version in its major, and a newer major ("" for none) */
  newer: string;
  newer_major: string;
  error: string;
  kind: string;
  pulls_always: boolean;
}

export interface PodRow {
  name: string;
  phase: string;
  reason: string;
  ready: boolean;
  restarts: number;
  node: string;
  containers: string[];
  started: string;
  /** the job run it's part of (K5d) */
  job?: string;
}

export interface EventRow {
  time: string;
  type: string;
  reason: string;
  object: string;
  message: string;
  count: number;
}

export interface EnvVar {
  name: string;
  value: string;
  /** a stack secret's key, instead of a value */
  from_secret: string;
}

export interface AppForm {
  name: string;
  image: string;
  replicas: number;
  env: EnvVar[];
  secret_env: string[];
  /** public: on a MicroCloud address too, not only inside the cluster (K4a) */
  /** host: a web address's host name through the cluster's Traefik (K4b) */
  ports: { port: number; protocol: "TCP" | "UDP"; name: string; public?: boolean; host?: string }[];
  /** claim: an existing claim in the stack, instead of a new volume (K3b) */
  volume: {
    size_gib: number;
    mount_path: string;
    storage_class: "ceph" | "cephfs" | "local";
    claim: string;
    /** a claim whose files started it, still mounted for that (D116) */
    seed?: string;
    /** "uid[:gid]" its top folder is made over to, for an image's own user (D116) */
    owner?: string;
  } | null;
  cpu: string;
  memory: string;
  command: string[];
  args: string[];
  /** restart: also restart the app when it fails (a liveness probe); templates' are off */
  check: { kind: "http" | "tcp"; port: number; path: string; restart?: boolean } | null;
  /** config files, mounted read-only (K3b) */
  files?: { path: string; content: string }[];
  /** other claims of the stack, mounted too (network shares, kept claims; K5c) */
  mounts?: { claim: string; mount_path: string; read_only: boolean }[];
  /** the template that made it, "<id>@<version>" (K5c) */
  template?: string;
  /** "": by the tag (latest or none: always) */
  pull?: "" | "always" | "if-not-present";
  /** a private registry's host; its credentials are write-only */
  registry?: string;
  /** its public ports' address, in a services pool; "": the next free one (K4a) */
  address?: string;
  /** a StatefulSet: each replica its own volume and name (K5a) */
  kind?: "deployment" | "statefulset" | "job" | "cronjob";
  /** a scheduled job's (K5d): cron schedule, IANA time zone ("": UTC), overlapping runs, paused */
  schedule?: string;
  time_zone?: string;
  concurrency?: "forbid" | "allow" | "replace";
  suspend?: boolean;
  /** a job's: a failed run tried again this many times; stopped after this many minutes (0: never) */
  retries?: number;
  timeout_minutes?: number;
  /** its host names' HTTPS (K4b): "" none, the cluster's CA, an uploaded certificate, Let's Encrypt (K4b-2), the cluster's wildcard (K4b-3) */
  tls?: "" | "cluster" | "upload" | "letsencrypt" | "default";
}

export interface AppDetail extends AppSummary {
  form: AppForm | null;
  /** its volume a network share: what it mounts (K5c) */
  share?: string;
  /** the secret values' names (values are never read back) */
  secret_keys_set: string[];
  pods: PodRow[];
  events: EventRow[];
  /** its public ports' Service and address (K4a); {} without any */
  public?: { service?: string; address?: string; ports?: string[]; error?: string };
  /** its host names (K4b) */
  web?: { host: string; port: number; https: boolean }[];
  /** its certificate from cert-manager: "" ready, else why not (K4b-2) */
  certificate?: string;
  /** what to look at for that reason (K4b-4) */
  certificate_hint?: string;
  /** a job's runs, newest first (K5d); null for an app that serves */
  runs?: RunRow[] | null;
  /** its image's last update check (K5d); null: not checked yet */
  update?: ImageUpdate | null;
  /** its claims (D112) */
  volumes?: AppVolume[];
  /** whether their use is kept over time (metric collection on) */
  history?: boolean;
  /** the claim alert's warning and critical levels (%), as Settings has them */
  claim_levels?: number[];
}

/** The last check of a cluster's apps' images (K5d), by "stack/app". */
export interface Updates {
  /** when (s); 0: not yet */
  at: number;
  apps: Record<string, ImageUpdate>;
  error: string;
}

/** A cluster's Services on MicroCloud addresses, as the controller last found them (K4a). */
export interface Addresses {
  /** when it last looked (s); 0: not yet */
  at: number;
  /** why it couldn't look */
  error: string;
  services: { namespace: string; name: string; ports: string[]; address: string; error: string }[];
  /** the services pools' next free address, or why there's none */
  next: string | null;
  why: string;
}

export const fetchAddresses = (project: string) => api<Addresses>(`${p(project)}/addresses`);
export const setWeb = (project: string, body: { enabled: boolean; address: string; ca_domain: string }) =>
  send<{ status: string }>("PUT", `${p(project)}/cluster/web`, body);
/** The local LXD pools for the cluster's `local` class (cluster admins; K5a). */
export const fetchStorage = (project: string) => api<{ local_pool: string; choices: string[] }>(`${p(project)}/cluster/storage`);
export const setStorage = (project: string, local_pool: string) => send<{ status: string }>("PUT", `${p(project)}/cluster/storage`, { local_pool });
/** A claim (K5b): its size, what uses it, its LXD volume. */
export interface ClaimRow {
  namespace: string;
  name: string;
  /** in a stack the app made: changes allowed */
  managed: boolean;
  class: string;
  access: string[];
  phase: string;
  size_gib: number;
  capacity_gib: number;
  growing: boolean;
  /** why growing it failed (a full pool, the project's disk limit) */
  error: string;
  used_by: string[];
  volume: string;
  /** a network share (K5c): "nfs" or "smb", and what it mounts */
  share?: "" | "nfs" | "smb";
  source?: string;
  /** made from the cluster's share of this name (K5c part 3) */
  cluster_share?: string;
  /** how full it is (D112), from the nodes: null when no running pod mounts it */
  size_bytes?: number;
  used_bytes?: number | null;
  used_pct?: number | null;
  mounted?: boolean;
  /** a raw block device: never measured */
  block?: boolean;
}
/** One of an app's claims (D112): where it's mounted, and when it may fill. */
export interface AppVolume extends ClaimRow {
  mounts: { container: string; path: string; read_only: boolean; device?: boolean }[];
  /** days until full at last week's rate; null: not growing, or too little history */
  full_in_days?: number | null;
}
export interface SnapshotRow {
  namespace: string;
  name: string;
  /** in a stack the app made: changes allowed */
  managed: boolean;
  claim: string;
  ready: boolean;
  deleting: boolean;
  size_gib: number;
  created: string;
  error: string;
}
export interface Volumes {
  /** each kind of share in use: is its CSI driver registered yet (K5c) */
  share_drivers?: Partial<Record<"nfs" | "smb", boolean>>;
  claims: ClaimRow[];
  snapshots: SnapshotRow[];
  snapshots_supported: boolean;
  /** the claim alert's warning and critical levels (%), as Settings has them (D112) */
  claim_levels?: number[];
}
const sp = (project: string, stack: string) => `${p(project)}/stacks/${encodeURIComponent(stack)}`;
export const fetchVolumes = (project: string) => api<Volumes>(`${p(project)}/storage`);
/** A shell in one of an app's pods (D112), or in a debug container beside it: a stream
 *  the terminal attaches to, as an instance's. */
export const startPodShell = (
  project: string,
  stack: string,
  app: string,
  pod: string,
  opts: { container: string; cols: number; rows: number; debug: boolean; debug_image: string },
) =>
  send<StreamStart & { container: string }>(
    "POST",
    `${p(project)}/apps/${encodeURIComponent(stack)}/${encodeURIComponent(app)}/pods/${encodeURIComponent(pod)}/shell`,
    opts,
  );
export const growClaim = (project: string, stack: string, claim: string, size_gib: number) =>
  send<{ status: string }>("POST", `${sp(project, stack)}/claims/${encodeURIComponent(claim)}/grow`, { size_gib });
export const snapshotClaim = (project: string, stack: string, claim: string, name: string) =>
  send<{ status: string }>("POST", `${sp(project, stack)}/claims/${encodeURIComponent(claim)}/snapshots`, { name });
export const deleteClaim = (project: string, stack: string, claim: string) =>
  send<{ status: string }>("DELETE", `${sp(project, stack)}/claims/${encodeURIComponent(claim)}`);
export const restoreSnapshot = (project: string, stack: string, snapshot: string, claim: string) =>
  send<{ status: string }>("POST", `${sp(project, stack)}/snapshots/${encodeURIComponent(snapshot)}/restore`, { claim });
/** A network share as a claim (K5c; cluster admins). */
export interface NewShare {
  name: string;
  kind: "nfs" | "smb";
  server: string;
  path: string;
  read_only: boolean;
  nfs_version: "4.2" | "4.1" | "4.0" | "3";
  uid: number;
  gid: number;
  username: string;
  password: string;
  domain: string;
}
export const addShare = (project: string, stack: string, body: NewShare) => send<{ status: string }>("POST", `${sp(project, stack)}/shares`, body);
export const setShareCredentials = (project: string, stack: string, claim: string, body: { username: string; password: string; domain: string }) =>
  send<{ status: string }>("PUT", `${sp(project, stack)}/shares/${encodeURIComponent(claim)}/credentials`, body);
/** One of the cluster's network shares (K5c part 3): defined once, each stack using it gets
 * its own claim of the same name. */
export interface ClusterShare {
  name: string;
  kind: "nfs" | "smb";
  server: string;
  path: string;
  source: string;
  read_only: boolean;
  nfs_version: string;
  uid: number;
  gid: number;
  username: string;
  domain: string;
  password_set: boolean;
  /** the stacks that have it; null when the cluster can't be asked */
  stacks: string[] | null;
}
export const fetchClusterShares = (project: string) => api<ClusterShare[]>(`${p(project)}/shares`);
export const addClusterShare = (project: string, body: NewShare) => send<{ status: string }>("POST", `${p(project)}/shares`, body);
export const setClusterShareCredentials = (project: string, share: string, body: { username: string; password: string; domain: string }) =>
  send<{ status: string; not_updated: string[] }>("PUT", `${p(project)}/shares/${encodeURIComponent(share)}/credentials`, body);
export const deleteClusterShare = (project: string, share: string) => send<{ status: string }>("DELETE", `${p(project)}/shares/${encodeURIComponent(share)}`);
export const addShareToStack = (project: string, share: string, stack: string) =>
  send<{ status: "added" | "there" }>("POST", `${p(project)}/shares/${encodeURIComponent(share)}/stacks/${encodeURIComponent(stack)}`);
export const deleteSnapshot = (project: string, stack: string, snapshot: string) =>
  send<{ status: string }>("DELETE", `${sp(project, stack)}/snapshots/${encodeURIComponent(snapshot)}`);
/** An app template (K5c): a ready-made stack of apps and the questions it asks. */
export interface TemplateQuestion {
  id: string;
  kind: "text" | "password" | "host" | "size" | "share" | "bool" | "address" | "agree";
  label: string;
  default: string | number | boolean | null;
  required: boolean;
  help: string;
  /** asked only when this bool question is ticked */
  when?: string;
  /** an agree question's licence (D116) */
  link?: string;
}
export interface TemplateCard {
  id: string;
  name: string;
  version: number;
  summary: string;
  /** its group in the gallery (D116) */
  category: string;
  category_name: string;
  /** what's been tried: on its card */
  tested: "end-to-end" | "deployed" | "untried";
  /** who maintains its images, when it isn't the project itself ("" for official ones) */
  community: string;
  /** its icon's file under /template-icons/ ("": its first letter) */
  icon?: string;
  /** its category is hidden on Settings */
  hidden?: boolean;
  notes: string;
  /** a host name needs HTTPS */
  https?: boolean;
  apps: { name: string; image: string; when: string }[];
  questions: TemplateQuestion[];
}
export type Answers = Record<string, string | number | boolean | null>;
export interface TemplatePreview {
  apps: {
    name: string;
    image: string;
    /** its MicroCloud address: the next free one, chosen now, if left empty (D116) */
    address?: string;
    ports: { port: number; protocol: string; public: boolean; host: string }[];
    volume: { size_gib: number; mount_path: string; storage_class: string; claim: string; seed?: string } | null;
    mounts: { claim: string; mount_path: string; read_only: boolean }[];
    secret_values: string[];
  }[];
  secrets: string[];
  /** the cluster's shares it adds to the stack first (K5c part 3) */
  shares?: string[];
}
export const fetchTemplates = (project: string) => api<TemplateCard[]>(`${p(project)}/templates`);
export const previewTemplate = (project: string, id: string, stack: string, answers: Answers) =>
  send<TemplatePreview>("POST", `${p(project)}/templates/${encodeURIComponent(id)}/preview`, { stack, answers });
export const deployTemplate = (project: string, id: string, stack: string, answers: Answers) =>
  send<{ deployed: string[]; failed: { app: string; error: string } | null; shares?: string[] }>("POST", `${p(project)}/templates/${encodeURIComponent(id)}/deploy`, {
    stack,
    answers,
  });
export const caUrl = (project: string) => `${p(project)}/cluster/ca.crt`;
export interface AcmeSettings {
  email: string;
  server: "staging" | "production";
  http: boolean;
  dns_server: string;
  dns_zone: string;
  dns_key_name: string;
  dns_key_alg: "hmac-sha256" | "hmac-sha512" | "hmac-sha1";
  /** write-only; empty keeps the one set */
  dns_key_secret: string;
  /** the MicroCloud's zone, a key made here (K4b-3) */
  shared: boolean;
  /** a Let's Encrypt wildcard for the zone, Traefik's default */
  wildcard: boolean;
}
export const bindUrl = (project: string) => `${p(project)}/cluster/bind`;

/** A certificate cert-manager looks after, and what it's waiting on (K4b-4). */
export interface CertRow {
  namespace: string;
  name: string;
  names: string[];
  issuer: string;
  ready: boolean;
  expires: string;
  since: string;
  reason: string;
  hint: string;
  /** made again after a retry (by its Ingress, or the app): a retry is offered */
  retry: boolean;
}
export const fetchCertificates = (project: string) => api<CertRow[]>(`${p(project)}/certificates`);
export const retryCertificate = (project: string, ns: string, name: string) =>
  send<{ status: string; removed: string[] }>("POST", `${p(project)}/certificates/${encodeURIComponent(ns)}/${encodeURIComponent(name)}/retry`);
export interface KeyTest {
  ok: boolean;
  zone: string;
  step: string;
  says: string;
  hint: string;
}
export const testDnsKey = (project: string) => send<KeyTest>("POST", `${p(project)}/cluster/acme/test`);
/** The MicroCloud's DNS zone for clusters' DNS-01 (cluster admins; K4b-3). */
export interface DnsDefault {
  server: string;
  zone: string;
  alg: "hmac-sha256" | "hmac-sha512" | "hmac-sha1";
}
export const fetchDns = () => api<{ dns: DnsDefault | null }>(`${base}/dns`);
export const setDns = (body: DnsDefault) => send<{ status: string }>("PUT", `${base}/dns`, body);
export const setAcme = (project: string, body: AcmeSettings) => send<{ status: string }>("PUT", `${p(project)}/cluster/acme`, body);

/** What the deploy form sends: secret_env holds the values, once. */
export interface NewApp extends Omit<AppForm, "secret_env"> {
  stack: string;
  /** names and values; an empty value keeps the one set (when editing) */
  secret_env: Record<string, string>;
  registry_username?: string;
  registry_password?: string;
  /** an uploaded certificate and key (write-only; empty keeps the set) */
  tls_cert?: string;
  tls_key?: string;
}

const a = (project: string) => `${p(project)}/apps`;
const s = (project: string, stack: string) => `${p(project)}/stacks/${encodeURIComponent(stack)}`;
const one = (project: string, stack: string, app: string) => `${a(project)}/${encodeURIComponent(stack)}/${encodeURIComponent(app)}`;

export const fetchStacks = (project: string) => api<Stack[]>(`${p(project)}/stacks`);
export const fetchApps = (project: string) => api<AppSummary[]>(a(project));
export const fetchApp = (project: string, stack: string, app: string) => api<AppDetail>(one(project, stack, app));
export const deployApp = (project: string, body: NewApp) => send<{ status: string }>("POST", a(project), body);
export const editApp = (project: string, stack: string, app: string, body: NewApp) =>
  send<{ status: string; notes: string[] }>("PUT", one(project, stack, app), body);
export const setImage = (project: string, stack: string, app: string, image: string) =>
  send<{ status: string }>("POST", `${one(project, stack, app)}/image`, { image });
export const fetchYaml = (project: string, stack: string, app: string) => api<Record<string, unknown>>(`${one(project, stack, app)}/yaml`);
export const putYaml = (project: string, stack: string, app: string, obj: unknown) =>
  send<{ status: string }>("PUT", `${one(project, stack, app)}/yaml`, obj);
export const restartApp = (project: string, stack: string, app: string) => send<{ status: string }>("POST", `${one(project, stack, app)}/restart`);
export const runJob = (project: string, stack: string, app: string) =>
  send<{ status: string; run: string }>("POST", `${one(project, stack, app)}/run`);
export const pauseJob = (project: string, stack: string, app: string, paused: boolean) =>
  send<{ status: string }>("POST", `${one(project, stack, app)}/pause`, { paused });
export const fetchUpdates = (project: string) => api<Updates>(`${p(project)}/updates`);

/** Kubernetes' view of a node's room (K5k): cores and bytes */
export interface NodeRoom {
  name: string;
  ready: boolean;
  schedulable: boolean;
  cpu: number;
  memory: number;
  pods_max: number;
  cpu_requests: number;
  cpu_limits: number;
  memory_requests: number;
  memory_limits: number;
  pods: number;
  /** pods with a container that has no memory limit */
  unlimited: number;
}
export interface Capacity {
  nodes: NodeRoom[];
  total: Omit<NodeRoom, "name" | "ready" | "schedulable">;
  pending: { namespace: string; name: string; why: string }[];
  /** unplaceable pods outside the app's stacks: counted, not named */
  pending_elsewhere: number;
  pending_more: number;
}
export const fetchCapacity = (project: string) => api<Capacity>(`${p(project)}/capacity`);

/** What a pod uses now (K5m); a namespace's total outside the app's stacks (pod "") */
export interface PodUsage {
  namespace: string;
  pod: string;
  app: string;
  node: string;
  pods: number;
  cpu: number;
  memory: number;
  cpu_request: number;
  cpu_limit: number;
  memory_request: number;
  memory_limit: number;
  restarts: number;
  near_memory_limit: boolean;
  over_cpu_request: boolean;
}
export interface PodUsageList {
  available: boolean;
  why: string;
  rows: PodUsage[];
  more: number;
  /** their use over time kept (metric collection on) */
  history?: boolean;
}
export const fetchPodUsage = (project: string, stack = "", app = "") => {
  const q = new URLSearchParams();
  if (stack) q.set("stack", stack);
  if (app) q.set("app", app);
  const qs = q.toString();
  return api<PodUsageList>(`${p(project)}/pod-usage${qs ? `?${qs}` : ""}`);
};
export const checkUpdates = (project: string) => send<Updates>("POST", `${p(project)}/updates/check`);

/** ``image`` pinned to ``digest``, its tag kept to read: a fixed tag's new build. */
export const withDigest = (image: string, digest: string) => `${image.split("@")[0]}@${digest}`;

/** ``image`` with another tag (its registry and repository kept; a pinned digest dropped). */
export function withTag(image: string, tag: string): string {
  const bare = image.split("@")[0];
  const slash = bare.lastIndexOf("/");
  const colon = bare.lastIndexOf(":");
  return `${colon > slash ? bare.slice(0, colon) : bare}:${tag}`;
}

export const scaleApp = (project: string, stack: string, app: string, replicas: number) =>
  send<{ status: string }>("POST", `${one(project, stack, app)}/scale`, { replicas });
export const deleteApp = (project: string, stack: string, app: string, keepVolume: boolean) =>
  send<{ status: string }>("DELETE", `${one(project, stack, app)}?keep_volume=${keepVolume}`);
export const logsUrl = (project: string, stack: string, app: string, pod: string, container: string, follow = false) =>
  `${one(project, stack, app)}/pods/${encodeURIComponent(pod)}/logs${follow ? "/follow" : ""}?container=${encodeURIComponent(container)}`;
export const fetchStackSecrets = (project: string, stack: string) => api<{ keys: string[] }>(`${s(project, stack)}/secrets`);
export const setStackSecrets = (project: string, stack: string, values: Record<string, string>) =>
  send<{ status: string }>("PUT", `${s(project, stack)}/secrets`, { values });
export const deleteStack = (project: string, stack: string, withApps: boolean, withVolumes: boolean) =>
  send<{ status: string }>("DELETE", `${s(project, stack)}?with_apps=${withApps}&with_volumes=${withVolumes}`);

// --- Helm (K5e) -------------------------------------------------------------------------

/** A k3s HelmChart: the chart a release came from; mine: installed here (changeable). */
export interface HelmChartRow {
  name: string;
  namespace: string;
  stack: string;
  chart: string;
  repo: string;
  version: string;
  mine: boolean;
  job: string;
  deleting: boolean;
}

/** A Helm release, as Helm keeps it in the cluster (its values never listed). */
export interface HelmRelease {
  name: string;
  namespace: string;
  revision: number;
  /** deployed, failed, pending-*, uninstalling; installing or deleting before Helm has it */
  status: string;
  chart: string;
  chart_version: string;
  app_version: string;
  updated: string;
  description: string;
  helmchart: HelmChartRow | null;
}

/** A chart installed here, as a cluster admin sees it: its values and its last Job. */
export interface HelmDetail extends HelmChartRow {
  values: string | null;
  state: string;
  reason: string;
  log: string;
}

export interface ChartIn {
  name: string;
  stack: string;
  chart: string;
  repo: string;
  version: string;
  values: string;
}

const h = (project: string) => `${p(project)}/helm`;
export const fetchHelm = (project: string) => api<{ releases: HelmRelease[] }>(h(project));
export const fetchHelmDetail = (project: string, release: string) => api<HelmDetail>(`${h(project)}/${encodeURIComponent(release)}`);
export const installChart = (project: string, body: ChartIn) => send<{ status: string }>("POST", h(project), body);
export const upgradeChart = (project: string, body: ChartIn) => send<{ status: string }>("PUT", `${h(project)}/${encodeURIComponent(body.name)}`, body);
export const uninstallChart = (project: string, release: string) => send<{ status: string }>("DELETE", `${h(project)}/${encodeURIComponent(release)}`);
export const fetchChartVersions = (project: string, repo: string, chart: string) =>
  api<{ versions: string[] }>(`${p(project)}/helm-versions?repo=${encodeURIComponent(repo)}&chart=${encodeURIComponent(chart)}`);

// --- Compose files (K3c) ---------------------------------------------------------------

/** One service of a Compose file, as a deploy form to check (nothing deployed yet). */
export interface ComposeService {
  service: string;
  name: string;
  form: Omit<NewApp, "stack">;
  notes: string[];
  /** why it can't be deployed here, or "" */
  refused: string;
  /** the apps it depends on (deployed first) */
  after: string[];
  /** variables whose names look secret (made secret values to start) */
  secret_like: string[];
  /** variables with no value in the file (one is needed) */
  unset: string[];
}

export const readCompose = (project: string, text: string) => send<{ services: ComposeService[] }>("POST", `${p(project)}/compose`, { text });

export async function detailOf(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
  } catch {
    // not JSON
  }
  return `HTTP ${res.status}`;
}

export async function fetchText(url: string): Promise<string> {
  const res = await fetch(url, { credentials: "same-origin" });
  if (!res.ok) throw new ApiError(res.status, await detailOf(res));
  return res.text();
}


/** A cluster's own health (D109). */
export interface ClusterHealth {
  fixes: { chart: string; fix: string; title: string; link: string }[];
  failing: { chart: string; namespace: string; status: string; revision: number; since: number; attempts: number }[];
  error: string;
}
