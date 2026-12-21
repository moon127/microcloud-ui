export interface Health {
  status: string;
  version: string;
  lxd_configured?: boolean;
  /** this copy's name (D100) */
  name?: string;
  /** the experimental features switched on (D101) */
  experimental?: string[];
  /** Kubernetes (beta) switched on (D105) */
  kubernetes?: boolean;
  /** Ceph maintenance (beta) switched on (D111) */
  ceph_maintenance?: boolean;
  /** Disaster recovery (beta) switched on (D114) */
  replication?: boolean;
}

/** Global role; "project": none, access only through ``grants`` (D81). */
export type Role = "admin" | "viewer" | "project";
export type ProjectRole = "viewer" | "operator" | "admin";

export interface User {
  username: string;
  role: Role;
  /** project -> role, for "project" users */
  grants?: Record<string, ProjectRole>;
  /** projects whose admin grant also allows host paths and USB devices (D86) */
  host_devices?: string[];
  /** the one local cluster admin that can't be removed or demoted in the app (D99) */
  break_glass?: boolean;
  two_factor?: boolean;
  /** signs in through this OIDC provider (D98); null: a local account */
  provider?: string | null;
}

// --- alerts (Phase 8a, D91) -----------------------------------------------------------

export type AlertSeverity = "info" | "warning" | "critical";

export interface AlertRow {
  id: number;
  key: string;
  rule: string;
  severity: AlertSeverity;
  title: string;
  detail: string;
  subject: string;
  /** the page that shows it, if any */
  link: string;
  project: string | null;
  fired_at: number;
  last_seen: number;
  resolved_at: number | null;
  ack_by: string | null;
  ack_at: number | null;
  data: Record<string, unknown>;
}

export const fetchAlerts = (state: "active" | "history" = "active", limit = 200) =>
  api<AlertRow[]>(`/api/alerts?state=${state}&limit=${limit}`);
export const ackAlert = (id: number) => send<AlertRow>("POST", `/api/alerts/${id}/ack`);

export interface AlertRuleInfo {
  name: string;
  description: string;
  /** the threshold it uses, if any (cert_days is in days, replication in times the schedule, the rest in %) */
  threshold: string | null;
  for_seconds: number;
}

export interface AlertSettingsView {
  rules: AlertRuleInfo[];
  thresholds: Record<string, [number, number]>;
  default_thresholds: Record<string, [number, number]>;
  thresholds_saved: boolean;
  disabled: string[];
  disabled_saved: boolean;
  enabled: boolean;
  interval_seconds: number;
  retention_days: number;
}

export interface AlertSettingsChange {
  thresholds?: Record<string, [number, number]>;
  reset_thresholds?: boolean;
  disabled?: string[];
  reset_disabled?: boolean;
}

/** Every rule's name and what it watches: for anyone signed in (a channel's rule picker, D115 U3.16). */
export const fetchAlertRules = () => api<{ name: string; description: string }[]>("/api/alerts/rules");
export const fetchAlertSettings = () => api<AlertSettingsView>("/api/settings/alerts");
export const updateAlertSettings = (change: AlertSettingsChange) =>
  send<AlertSettingsView>("PUT", "/api/settings/alerts", change);

/** Where alerts are sent (D94): a cluster channel, or a project's. */
export type NotifyKind = "slack" | "discord" | "teams" | "webhook" | "telegram" | "ntfy" | "smtp";
export interface NotifyKindSpec {
  label: string;
  config: string[];
  /** write-only: the API says only whether each is set */
  secrets: string[];
  required: string[];
  defaults: Record<string, string>;
  /** settings picked from a list */
  choices?: Record<string, string[]>;
  /** settings shown only when another one has one of these values */
  when?: Record<string, { field: string; values: string[] }>;
}
export interface NotifyChannel {
  id: number;
  name: string;
  kind: NotifyKind;
  project: string | null;
  enabled: boolean;
  min_severity: "info" | "warning" | "critical";
  config: Record<string, string>;
  secrets_set: string[];
  reminder_hours: number;
  exclude_rules: string[];
  projects: string[];
  created_by: string;
  created_at: number;
  last: { status: string; error: string | null; created_at: number; sent_at: number | null } | null;
}
export interface NotifyChannelIn {
  name: string;
  kind: NotifyKind;
  enabled: boolean;
  min_severity: "info" | "warning" | "critical";
  config: Record<string, string>;
  /** left out: keep what's saved; "": remove it */
  secrets: Record<string, string>;
  reminder_hours: number;
  exclude_rules: string[];
  projects: string[];
}
export interface NotifyDelivery {
  id: number;
  status: "pending" | "sending" | "sent" | "failed";
  attempts: number;
  created_at: number;
  sent_at: number | null;
  error: string | null;
  events: { event: string; severity: string; title: string }[];
}
const notifyBase = (project?: string) => (project ? `/api/projects/${encodeURIComponent(project)}/notify` : "/api/notify");
export const fetchNotifyKinds = () => api<Record<NotifyKind, NotifyKindSpec>>("/api/notify/kinds");
export const fetchChannels = (project?: string) => api<NotifyChannel[]>(`${notifyBase(project)}/channels`);
export const addChannel = (project: string | undefined, body: NotifyChannelIn) =>
  send<NotifyChannel>("POST", `${notifyBase(project)}/channels`, body);
export const updateChannel = (project: string | undefined, id: number, body: NotifyChannelIn) =>
  send<NotifyChannel>("PUT", `${notifyBase(project)}/channels/${id}`, body);
export const deleteChannel = (project: string | undefined, id: number) =>
  send<void>("DELETE", `${notifyBase(project)}/channels/${id}`);
export const testChannel = (project: string | undefined, id: number) =>
  send<{ ok: boolean; error?: string }>("POST", `${notifyBase(project)}/channels/${id}/test`);
export const fetchDeliveries = (project: string | undefined, id: number) =>
  api<NotifyDelivery[]>(`${notifyBase(project)}/channels/${id}/deliveries`);
/** Signing in to a Google mailbox (D96): where to send the browser, then the callback's
 * code and state, finished as the signed-in user. */
export const startSignIn = (project: string | undefined, id: number) =>
  send<{ url: string }>("POST", `${notifyBase(project)}/channels/${id}/sign-in`);
export const finishSignIn = (state: string, code: string) =>
  send<{ channel: string; path: string }>("POST", "/api/notify/oauth/finish", { state, code });
export const fetchOAuthInfo = () => api<{ redirect_uri: string; warning: string | null }>("/api/notify/oauth");
export const findTelegramChats = (project: string | undefined, who: { token?: string; channel_id?: number }) =>
  send<{ id: string; type: string; name: string }[]>("POST", `${notifyBase(project)}/telegram-chats`, who);

// --- settings a cluster admin changes in the app (D87) --------------------------------

export type SettingSource = "app" | "config" | "default";

export interface BrowserStatus {
  project: string;
  exists?: boolean;
  /** carries the app's marker, so the app may remove it */
  ours?: boolean;
  helpers?: {
    name: string;
    member: string;
    status: string;
    /** the image it was made from, as LXD describes it */
    image?: string;
    created_at?: number | null;
    /** to be made again from the current image when next used (D97) */
    stale?: boolean;
  }[];
  /** browse_image, and how many days a helper is kept before it's made again */
  image?: string;
  refresh_days?: number;
  /** browse_image isn't a numbered Alpine release, or isn't the default the checks watch */
  image_warning?: string | null;
  error?: string;
}

export interface HostDeviceSettings {
  hidden_paths: string[];
  hidden_source: SettingSource;
  default_hidden: string[];
  config_hidden: string[] | null;
  browse: boolean;
  browse_source: SettingSource;
  config_browse: boolean;
  browse_idle_minutes: number;
  browse_refresh_days: number;
  /** null without LXD */
  browser: BrowserStatus | null;
}

export interface HostDeviceSettingsChange {
  hidden_paths?: string[];
  reset_hidden?: boolean;
  browse?: boolean;
  reset_browse?: boolean;
}

export const fetchHostDeviceSettings = () => api<HostDeviceSettings>("/api/settings/host-devices");
export const updateHostDeviceSettings = (change: HostDeviceSettingsChange) =>
  send<HostDeviceSettings>("PUT", "/api/settings/host-devices", change);
/** Delete the browser helpers and their images now; made again when next used (D97). */
export const rebuildBrowserHelpers = () => send<HostDeviceSettings>("POST", "/api/settings/host-devices/browser/rebuild");

// --- users and project grants (cluster admins; AU-2, D81) -------------------------------
export const fetchUsers = () => api<User[]>("/api/users");
const userPath = (u: string) => `/api/users/${encodeURIComponent(u)}`;
export const createUser = (
  username: string,
  password: string,
  role: Role,
  grants?: Record<string, { role: ProjectRole; host_devices?: boolean }>,
) => send<User>("POST", "/api/users", { username, password, role, ...(grants ? { grants } : {}) });
export const updateUser = (username: string, change: { role?: Role; password?: string } & StepUp) =>
  send<User>("PATCH", userPath(username), change);
export const deleteUser = (username: string) => send<void>("DELETE", userPath(username));
export const setGrant = (username: string, project: string, role: ProjectRole, hostDevices = false) =>
  send<User>("PUT", `${userPath(username)}/grants/${encodeURIComponent(project)}`, {
    role,
    ...(hostDevices ? { host_devices: true } : {}),
  });
export const removeGrant = (username: string, project: string) =>
  send<User>("DELETE", `${userPath(username)}/grants/${encodeURIComponent(project)}`);

/** One audit log entry (AU-3): who changed what, and LXD's operation for it. */
export interface AuditEntry {
  id: number;
  ts: number; // Unix seconds
  username: string | null;
  action: string;
  target: string | null;
  ok: boolean;
  detail: Record<string, unknown> | null;
  operation_id: string | null;
}
/** Newest first; ``before`` an id pages back. Project users get their projects' entries. */
export const fetchAudit = (limit = 100, before?: number) =>
  api<AuditEntry[]>(`/api/audit?limit=${limit}${before !== undefined ? `&before=${before}` : ""}`);

export interface Me {
  user: User;
  csrf: string;
  /** signed in, but two-factor is required and not set up: only that is allowed (D99) */
  needs_2fa?: boolean;
}
/** The password was right; a code from the authenticator app is needed too (D99). */
export interface SecondStep {
  second_factor: true;
  ticket: string;
  /** how the code can be given: an app's code, a security key, a recovery code */
  methods?: ("totp" | "key" | "recovery")[];
}
/** One of your own second factors: a code, or a security key's answer (D99). */
export type Proof = { code: string } | { key: Record<string, unknown> };

export interface ServerInfo {
  version: string;
  clustered: boolean;
  server_name: string;
  auth: string;
  auth_method: string | null;
  endpoint: string;
  features: Record<string, boolean>;
}

export interface ScrapeStatus {
  member: string;
  url: string;
  port: number | null;
  ok: boolean;
  error: string | null;
  fell_back: boolean;
  samples: number;
}

export interface MemberLive {
  name: string;
  url: string;
  status: string;
  roles: string[];
  failure_domain: string;
  message: string;
  architecture: string;
  scrape: ScrapeStatus;
  daemon: Partial<Record<"uptime_seconds" | "goroutines" | "warnings" | "api_requests_ongoing" | "operations", number>>;
  instances: number;
}

export interface InstanceLive {
  member: string;
  project: string;
  name: string;
  type: string;
  cpu_percent: number | null;
  cpus: number | null;
  memory_total: number | null;
  memory_used: number | null;
  memory_rss: number | null;
  memory_cached: number | null;
  memory_swap: number | null;
  oom_kills: number | null;
  disk_read_bps: number | null;
  disk_write_bps: number | null;
  disk_read_iops: number | null;
  disk_write_iops: number | null;
  net_rx_bps: number | null;
  net_tx_bps: number | null;
  procs: number | null;
  rootfs_size: number | null;
  rootfs_used: number | null;
  /** "/" normally; another mountpoint when the VM agent didn't report "/" (D62). */
  rootfs_mountpoint: string | null;
}

export interface LiveMetrics {
  scraped_at: number | null;
  interval_seconds: number;
  members: MemberLive[];
  instances: InstanceLive[];
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

let csrfToken: string | null = null;

export function setCsrf(token: string | null): void {
  csrfToken = token;
}

const SAFE = new Set(["GET", "HEAD", "OPTIONS"]);

export async function api<T>(path: string, init: RequestInit = {}, fetchFn: typeof fetch = fetch): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (init.body !== undefined) headers.set("Content-Type", "application/json");
  if (!SAFE.has(method) && csrfToken) headers.set("X-CSRF-Token", csrfToken);
  const res = await fetchFn(path, { ...init, method, headers, credentials: "same-origin" });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
      // a refused request's fields (FastAPI's 422): say which and why, not "HTTP 422"
      else if (Array.isArray(body.detail) && body.detail.length && body.detail.every((d) => d && typeof d === "object" && "msg" in d))
        detail = body.detail
          .map((d: { loc?: unknown[]; msg?: string }) => {
            const where = (d.loc ?? []).filter((l) => l !== "body").join(".");
            return where ? `${where}: ${d.msg || "invalid"}` : d.msg || "invalid";
          })
          .join("; ");
    } catch {
      // not JSON: keep the status text
    }
    throw new ApiError(res.status, detail);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export async function fetchHealth(fetchFn: typeof fetch = fetch): Promise<Health> {
  return api<Health>("/api/health", {}, fetchFn);
}

export async function fetchMe(): Promise<Me> {
  const me = await api<Me>("/api/auth/me");
  setCsrf(me.csrf);
  return me;
}

export async function login(username: string, password: string): Promise<Me | SecondStep> {
  const r = await api<Me | SecondStep>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
  if ("csrf" in r) setCsrf(r.csrf);
  return r;
}

export async function loginSecond(ticket: string, proof: string | Proof): Promise<Me> {
  const me = await api<Me>("/api/auth/login/second", {
    method: "POST",
    body: JSON.stringify({ ticket, ...(typeof proof === "string" ? { code: proof } : proof) }),
  });
  setCsrf(me.csrf);
  return me;
}

// --- one's own two-factor and password (D99) ---------------------------------------------

export interface TwoFactorStatus {
  enabled: boolean;
  recovery_left: number;
  required: boolean;
  /** an authenticator app is set up */
  totp?: boolean;
  keys?: SecurityKey[];
}
export interface SecurityKey {
  id: number;
  name: string;
  created_at: number;
  last_used_at: number | null;
}
export const fetchTwoFactor = () => api<TwoFactorStatus>("/api/auth/2fa");
export const setupTwoFactor = () => send<{ secret: string; uri: string }>("POST", "/api/auth/2fa/setup");
/** ``current``: replacing an app, a code from the old one (or a recovery code). */
export const confirmTwoFactor = (code: string, current?: string | Proof) =>
  send<{ recovery_codes: string[] }>(
    "POST",
    "/api/auth/2fa/confirm",
    !current ? { code } : typeof current === "string" ? { code, current } : "key" in current ? { code, current_key: current.key } : { code, current: current.code },
  );
const proofBody = (p: string | Proof) => (typeof p === "string" ? { code: p } : p);
export const newRecoveryCodes = (proof: string | Proof) =>
  send<{ recovery_codes: string[] }>("POST", "/api/auth/2fa/recovery-codes", proofBody(proof));
export const removeTwoFactor = (proof: string | Proof) => send<void>("POST", "/api/auth/2fa/remove", proofBody(proof));
// security keys and passkeys (D99 step 2)
type Options = Record<string, unknown>;
export const loginKeyOptions = (ticket: string) => send<Options>("POST", "/api/auth/login/key", { ticket });
/** With two-factor on already: the password and a current second factor (D99). */
export const keyOptions = (password?: string, proof?: Proof) =>
  send<Options>("POST", "/api/auth/2fa/keys/options", { password, ...(proof ?? {}) });
export const addKey = (credential: Options, name: string) =>
  send<{ recovery_codes: string[] | null }>("POST", "/api/auth/2fa/keys", { credential, name });
export const keyAssertOptions = () => send<Options>("POST", "/api/auth/2fa/keys/assert");
export const removeKey = (id: number, password: string, proof: Proof) =>
  send<void>("POST", `/api/auth/2fa/keys/${id}/remove`, { password, ...proof });
export const removeApp = (proof: string | Proof) => send<void>("POST", "/api/auth/2fa/totp/remove", proofBody(proof));
export const changeMyPassword = (current: string, password: string) =>
  send<void>("POST", "/api/auth/password", { current, password });
/** A cluster admin's own password, and code if they have two-factor, asked again (D99). */
export interface StepUp {
  confirm_password?: string;
  confirm_code?: string;
  confirm_key?: Record<string, unknown>;
}
export const resetTwoFactor = (username: string, step: StepUp) =>
  send<void>("POST", `/api/users/${encodeURIComponent(username)}/2fa/reset`, step);
export type Require2fa = "off" | "admins" | "all";
export interface SignInSettings {
  require_2fa: Require2fa;
  break_glass: string | null;
  without_2fa: string[];
  /** with OIDC (D98): password sign-in off for all but break-glass and these */
  password_signin?: "on" | "off";
  password_users?: string[];
}
export interface GeneralSettings {
  name: string;
  default: string;
}
export const fetchGeneralSettings = () => api<GeneralSettings>("/api/settings/general");

/** Kubernetes (beta) on or off (D105); the projects with a cluster (it can't go off then) */
export interface KubernetesSetting {
  enabled: boolean;
  clusters: string[];
  /** the app templates' categories, in the gallery's order; an admin hides some (D116) */
  categories?: TemplateCategory[];
}
export interface TemplateCategory {
  id: string;
  name: string;
  hidden: boolean;
  templates: number;
}
export const fetchKubernetesSetting = () => api<KubernetesSetting>("/api/settings/kubernetes");
export const updateKubernetesSetting = (enabled: boolean) => send<KubernetesSetting>("PUT", "/api/settings/kubernetes", { enabled });
export const updateTemplateCategories = (hidden: string[]) =>
  send<KubernetesSetting>("PUT", "/api/settings/kubernetes/template-categories", { hidden });
/** Ceph maintenance (beta, D111): on or off, and why it can't go off now, if it can't. */
export interface CephMaintenanceSetting {
  enabled: boolean;
  locked: string;
}
export const fetchCephMaintenanceSetting = () => api<CephMaintenanceSetting>("/api/settings/ceph-maintenance");
export const updateCephMaintenanceSetting = (enabled: boolean) =>
  send<CephMaintenanceSetting>("PUT", "/api/settings/ceph-maintenance", { enabled });
/** Disaster recovery (beta, D114): ``supported`` is null when LXD couldn't be asked. */
export interface ReplicationSetting {
  enabled: boolean;
  supported: boolean | null;
}
export const fetchReplicationSetting = () => api<ReplicationSetting>("/api/settings/replication");
export const updateReplicationSetting = (enabled: boolean) =>
  send<ReplicationSetting>("PUT", "/api/settings/replication", { enabled });

export interface ReplicationLink {
  name: string;
  description: string;
  type: string;
  addresses: string[];
  projects: string[];
  replicators: number;
}
export interface Replicator {
  name: string;
  link: string;
  schedule: string;
  /** seconds between runs at most; null: no schedule or one that can't be read */
  interval: number | null;
  last_run_at: number | null;
  last_run_status: string;
  failed: boolean;
  /** LXD's warning for a failed run, e.g. "Replication of 1 out of 2 instances failed" */
  warning: string;
  last_success_at: number | null;
  oldest_snapshot_at: number | null;
}
export interface ReplicationCheck {
  kind: string;
  name: string;
  instances: string[];
  text: string;
  /** would stop a takeover or a failback (the alert's "not ready" says the same) */
  blocking: boolean;
}
export type ReplicationState = "ok" | "failing" | "never" | "manual" | "unprotected" | "standby" | "unread" | "none";
export interface ProjectReplication {
  project: string;
  role: "leader" | "standby" | "";
  link: string;
  replicators: Replicator[];
  state: ReplicationState;
  last_good: number | null;
  age: number | null;
  interval: number | null;
  /** on a standby: how many instances have been copied here */
  copies: number | null;
  checks: ReplicationCheck[];
  /** how late its copies are against the alert's thresholds as set */
  late?: "warning" | "critical" | null;
  /** the other side, from its microcloud-ui (when the link was made in the app) */
  /** ``running``: null when the other side doesn't say (an older microcloud-ui) */
  peer?: {
    link: string;
    /** "" when it doesn't answer (``unreachable``) */
    role: "leader" | "standby" | "" | "absent" | "none";
    running?: number | null;
    unreachable?: boolean;
  };
  /** on a leader: its instances that aren't on the standby, and what the standby lacks */
  missing?: { instance: string; reasons: string[] }[];
  supported?: boolean;
}
export interface ReplicationView {
  supported: boolean;
  links: ReplicationLink[];
  projects: ProjectReplication[];
  /** each linked microcloud-ui: whether it answered */
  peers?: Record<string, { state: "ok" | "error"; error: string }>;
  /** projects a linked microcloud-ui protects towards this one, not here yet */
  offers?: ReplicationOffer[];
  read_at: number;
}
export interface ReplicationOffer {
  link: string;
  project: string;
  role: string;
}
export interface ReplicationPairing {
  link: string;
  peer_url: string;
  pinned: boolean;
  state: "pending" | "active";
  created_at: number;
  created_by: string;
}
export interface ReplicationLinkRow {
  name: string;
  type: string;
  pairing: ReplicationPairing | null;
}
export const fetchReplicationLinks = () => api<ReplicationLinkRow[]>("/api/replication/links");
export const createReplicationLink = (name: string) =>
  send<{ link: string; code: string; expires_at: string }>("POST", "/api/replication/links", { name });
export const joinReplicationLink = (name: string, code: string) =>
  send<{ link: string; peer_url: string; other_name: string }>("POST", "/api/replication/links/join", { name, code });
export const deleteReplicationLink = (name: string) =>
  send<{ link: string }>("DELETE", `/api/replication/links/${encodeURIComponent(name)}`);
const rp = (project: string, what: string) => `/api/replication/projects/${encodeURIComponent(project)}/${what}`;
export const protectProject = (project: string, link: string, schedule: string, restrict = false) =>
  send<{ project: string; replicator: string }>("POST", rp(project, "protect"), { link, schedule, restrict });
export const activateProject = (project: string) => send<Started>("POST", rp(project, "activate"));
export const copyProjectNow = (project: string) => send<Started>("POST", rp(project, "copy"));
export const setReplicationSchedule = (project: string, replicator: string, schedule: string) =>
  send<{ schedule: string }>("PUT", rp(project, "schedule"), { replicator, schedule });
export const unprotectProject = (project: string) => send<{ project: string }>("POST", rp(project, "unprotect"));
/** How old a standby's copy is, from its own snapshots (D115, U1.2). */
export interface CopyAge {
  as_of: number | null;
  age: number | null;
  instances: number;
  /** instances with no snapshot here: never copied, or their snapshots expired */
  unknown: string[];
}
export const fetchCopyAge = (project: string) =>
  api<CopyAge>(`/api/replication/projects/${encodeURIComponent(project)}/copy-age`);
export const takeOver = (project: string, start: boolean, force: boolean) =>
  send<{ project: string; warning: string }>("POST", rp(project, "take-over"), { start, force });
export const standDown = (project: string, lastCopy: boolean, forceStop: boolean, copiedBack = false) =>
  send<{ project: string; copied: boolean }>("POST", rp(project, "stand-down"), {
    last_copy: lastCopy,
    force_stop: forceStop,
    copied_back: copiedBack,
  });
export const stopForHandBack = (project: string, forceStop = false) =>
  send<{ project: string }>("POST", rp(project, "stop-for-hand-back"), { force_stop: forceStop });
export const copyBack = (project: string) => send<Started>("POST", rp(project, "copy-back"));
export const acceptOffer = (link: string, project: string) =>
  send<{ project: string; problems: string[] }>("POST", "/api/replication/offers/accept", { link, project });
export const fetchReplication = () => api<ReplicationView>("/api/replication");
export const fetchProjectReplication = (project: string) =>
  api<ProjectReplication>(`/api/replication/projects/${encodeURIComponent(project)}`);

export const updateGeneralSettings = (name: string) => send<GeneralSettings>("PUT", "/api/settings/general", { name });

export const fetchSignInSettings = () => api<SignInSettings>("/api/settings/sign-in");
export const updateSignInSettings = (
  change: Require2fa | { require_2fa?: Require2fa; password_signin?: "on" | "off"; password_users?: string[] },
) => send<SignInSettings>("PUT", "/api/settings/sign-in", typeof change === "string" ? { require_2fa: change } : change);

// --- OIDC sign-in (D98) ------------------------------------------------------------------

export type ProviderKind = "google" | "entra" | "generic";
export const fetchSignInProviders = () => api<{ id: number; name: string; kind: ProviderKind }[]>("/api/auth/providers");
/** Whether no account exists yet: the sign-in page then says how the first admin is made (D115). */
export const fetchSetup = () => api<{ first_run: boolean }>("/api/auth/setup");
export interface OidcProvider {
  id: number;
  name: string;
  kind: ProviderKind;
  enabled: boolean;
  client_id: string;
  issuer: string;
  tenant: string;
  domains: string[];
  emails: string[];
  anyone: boolean;
  secret_set: boolean;
  users: number;
  /** its own callback address: <redirect_uri><slug> */
  slug: string;
}
export interface OidcProviderIn {
  name: string;
  kind: ProviderKind;
  client_id: string;
  /** left out on an edit: keep the saved one */
  client_secret?: string;
  issuer?: string;
  tenant?: string;
  domains: string[];
  emails: string[];
  anyone: boolean;
  enabled: boolean;
  /** a new provider's callback address part (made in the form) */
  slug?: string;
}
export const fetchOidcProviders = () =>
  api<{ redirect_uri: string; warning?: string | null; providers: OidcProvider[] }>("/api/settings/sign-in/providers");
export const saveOidcProvider = (id: number | null, body: OidcProviderIn) =>
  id === null
    ? send<OidcProvider>("POST", "/api/settings/sign-in/providers", body)
    : send<OidcProvider>("PUT", `/api/settings/sign-in/providers/${id}`, body);
export const deleteOidcProvider = (id: number) => send<void>("DELETE", `/api/settings/sign-in/providers/${id}`);

export async function logout(): Promise<void> {
  await api<void>("/api/auth/logout", { method: "POST" });
  setCsrf(null);
}

export const fetchServer = () => api<ServerInfo>("/api/server");
export const fetchLiveMetrics = () => api<LiveMetrics>("/api/metrics/live");

// --- Phase 2: history ------------------------------------------------------

export type Point = [number, number];
export type Labels = Record<string, string>;

export interface Series {
  labels: Labels;
  points: Point[];
}

export interface QueryResult {
  name: string;
  kind: "counter" | "gauge";
  resolution: number;
  fn: "value" | "rate" | "max";
  start: number;
  end: number;
  series: Series[];
}

export interface MetricQuery {
  name: string;
  match?: Labels;
  fn?: "value" | "rate" | "max";
  by?: string[];
  range: number;
}

export function queryMetric(q: MetricQuery): Promise<QueryResult> {
  const p = new URLSearchParams({ name: q.name, range: String(q.range) });
  if (q.fn) p.set("fn", q.fn);
  for (const [k, v] of Object.entries(q.match ?? {})) p.append("match", `${k}=${v}`);
  for (const b of q.by ?? []) p.append("by", b);
  return api<QueryResult>(`/api/metrics/query?${p}`);
}

export type TopMetric = "cpu" | "memory" | "net" | "disk";

export interface TopResult {
  metric: TopMetric;
  unit: "percent" | "bytes" | "bytes_per_second";
  rows: { project: string; name: string; value: number }[];
}

export function fetchTop(metric: TopMetric, range: number, limit = 10): Promise<TopResult> {
  return api<TopResult>(`/api/metrics/top?metric=${metric}&range=${range}&limit=${limit}`);
}

export interface Instance {
  project: string;
  name: string;
  type: string;
  status: string;
  location: string;
  description: string;
  profiles?: string[];
  nics: Record<string, string>;
  /** migration.stateful (a running VM then live-migrates), cluster.evacuate ("" = auto) */
  stateful?: boolean;
  evacuate?: string;
  /** volatile.evacuate.origin: the member it was evacuated from */
  evacuated_from?: string;
}

/** ``fresh``: skip the backend's short cache (progress views). */
export const fetchInstances = (fresh = false) => api<Instance[]>(fresh ? "/api/instances?fresh=true" : "/api/instances");

export interface Snapshot {
  name: string;
  created_at: string;
  expires_at?: string;
  stateful: boolean;
}

/** The full LXD instance, as GET /1.0/instances/{name}?recursion=1 returns it. */
export interface InstanceFull {
  project: string;
  name: string;
  type: string;
  status: string;
  location: string;
  description: string;
  architecture?: string;
  ephemeral?: boolean;
  stateful?: boolean;
  profiles: string[];
  config: Record<string, string>;
  devices: Record<string, Record<string, string>>;
  expanded_config?: Record<string, string>;
  expanded_devices?: Record<string, Record<string, string>>;
  created_at?: string;
  last_used_at?: string;
  snapshots?: Snapshot[] | null;
  /** LXD's live state: processes is -1 for a running VM whose agent isn't answering */
  state?: {
    processes?: number;
    network?: Record<string, { addresses?: { family: string; address: string; scope: string }[] }> | null;
  } | null;
}

const inst = (project: string, name: string) =>
  `/api/instances/${encodeURIComponent(project)}/${encodeURIComponent(name)}`;

export function fetchInstance(project: string, name: string): Promise<InstanceFull> {
  return api<InstanceFull>(inst(project, name));
}

export type StateAction = "start" | "stop" | "restart" | "freeze" | "unfreeze";

export const changeState = (project: string, name: string, action: StateAction, force = false) =>
  send<Started>("PUT", `${inst(project, name)}/state`, { action, force });

export const deleteInstance = (project: string, name: string, force = false) =>
  send<Started>("DELETE", `${inst(project, name)}${force ? "?force=true" : ""}`);

export interface InstanceUpdate {
  description: string;
  config: Record<string, string>;
  devices: Record<string, Record<string, string>>;
  profiles: string[];
  ephemeral: boolean;
  stateful: boolean;
  architecture?: string;
}

export const updateInstance = (project: string, name: string, body: InstanceUpdate) =>
  send<Started>("PUT", inst(project, name), body);
export const patchInstanceConfig = (project: string, name: string, config: Record<string, string>) =>
  send<Started>("PATCH", `${inst(project, name)}/config`, { config });
// --- host paths and USB devices (D86) ---------------------------------------------------

/** A USB device on the instance's member, from LXD's /1.0/resources. */
export interface HostUsb {
  vendor_id: string;
  product_id: string;
  vendor: string;
  product: string;
  serial: string;
  busnum: number | null;
  devnum: number | null;
  /** a mass-storage interface */
  storage: boolean;
  drivers: string[];
}

/** A USB disk on the member, with its /dev/disk/by-id paths. */
export interface HostUsbDisk {
  id: string;
  model: string;
  size: number;
  source: string;
  partitions: { id: string; size: number; source: string }[];
}

/** A filesystem mounted on the member, from its node_exporter (D87). */
export interface HostMount {
  path: string;
  fstype: string;
  size: number;
}

export interface HostInventory {
  /** "" off a cluster */
  member: string;
  usb: HostUsb[];
  disks: HostUsbDisk[];
  /** the member's mounted filesystems, without hidden ones (D87) */
  mounts?: HostMount[];
  /** the folder browser is on */
  browse?: boolean;
  /** folders hidden from this user (empty for a cluster admin) */
  hidden?: string[];
  /** the project's restricted.devices.disk.paths, for a project admin */
  allowed?: string[];
}

/** One entry of a folder on the member, through the folder browser (D87). */
export interface HostEntry {
  name: string;
  type: "dir" | "file" | "link" | "other";
  size: number;
  mtime: number;
  /** another filesystem is mounted here */
  mount?: string;
}

export interface HostFolder {
  member: string;
  path: string;
  entries: HostEntry[];
}

export type NewHostDevice =
  | {
      kind: "path";
      name: string;
      source: string;
      path?: string;
      readonly: boolean;
      shift?: boolean;
      /** the path exists on every member: cluster.evacuate=migrate */
      everywhere?: boolean;
    }
  | { kind: "usb"; name: string; vendorid: string; productid: string; serial?: string; busnum?: number; devnum?: number };

export const fetchHostInventory = (project: string, name: string) =>
  api<HostInventory>(`${inst(project, name)}/host-devices`);
export const fetchHostFolder = (project: string, name: string, path: string) =>
  api<HostFolder>(`${inst(project, name)}/host-files?path=${encodeURIComponent(path)}`);
export const addHostDevice = (project: string, name: string, body: NewHostDevice) =>
  send<Started>("POST", `${inst(project, name)}/host-devices`, body);
export const removeHostDevice = (project: string, name: string, device: string) =>
  send<Started>("DELETE", `${inst(project, name)}/host-devices/${encodeURIComponent(device)}`);

export const renameInstance = (project: string, name: string, to: string) =>
  send<Started>("POST", `${inst(project, name)}/rename`, { name: to });
export const moveInstance = (
  project: string,
  name: string,
  opts: { target?: string; pool?: string; project?: string; live?: boolean; instance_only?: boolean },
) =>
  send<Started>("POST", `${inst(project, name)}/move`, opts);
export const copyInstance = (
  project: string,
  name: string,
  opts: { name: string; snapshot?: string; target?: string; start?: boolean; instance_only?: boolean },
) => send<Started>("POST", `${inst(project, name)}/copy`, opts);
export const createSnapshot = (
  project: string,
  name: string,
  opts: { name: string; stateful?: boolean; expires_at?: string; disk_volumes_mode?: "root" | "all-exclusive" },
) => send<Started>("POST", `${inst(project, name)}/snapshots`, opts);
export const renameSnapshot = (project: string, name: string, snap: string, to: string) =>
  send<Started>("POST", `${inst(project, name)}/snapshots/${encodeURIComponent(snap)}/rename`, { name: to });
export const deleteSnapshot = (project: string, name: string, snap: string) =>
  send<Started>("DELETE", `${inst(project, name)}/snapshots/${encodeURIComponent(snap)}`);
/** ``volumes``: also restore the exclusively attached volumes from their snapshots (LXD 6.6+). */
export const restoreSnapshot = (project: string, name: string, snap: string, volumes = false) =>
  send<Started>(
    "POST",
    `${inst(project, name)}/snapshots/${encodeURIComponent(snap)}/restore`,
    volumes ? { disk_volumes_mode: "all-exclusive" } : {},
  );
export const publishInstance = (project: string, name: string, opts: { alias?: string; snapshot?: string }) =>
  send<Started>("POST", `${inst(project, name)}/publish`, opts);

// --- Phase 7a: backups (IN-13) ------------------------------------------------------

export interface Backup {
  name: string;
  created_at: string;
  expires_at?: string;
  instance_only?: boolean;
  volume_only?: boolean;
  optimized_storage?: boolean;
}

export type Compression = "gzip" | "zstd" | "xz" | "bzip2" | "none";

export interface NewBackup {
  name: string;
  expires_at?: string;
  /** leave out snapshots: instance_only for an instance, volume_only for a volume */
  instance_only?: boolean;
  volume_only?: boolean;
  optimized_storage: boolean;
  compression_algorithm?: Compression;
}

const backups = (project: string, name: string) => `${inst(project, name)}/backups`;
export const fetchBackups = (project: string, name: string) => api<Backup[]>(backups(project, name));
export const createBackup = (project: string, name: string, body: NewBackup) =>
  send<Started>("POST", backups(project, name), body);
export const renameBackup = (project: string, name: string, backup: string, to: string) =>
  send<Started>("POST", `${backups(project, name)}/${encodeURIComponent(backup)}/rename`, { name: to });
export const deleteBackup = (project: string, name: string, backup: string) =>
  send<Started>("DELETE", `${backups(project, name)}/${encodeURIComponent(backup)}`);
/** A same-origin link the browser can download (the session cookie authorises it). */
export const backupExportUrl = (project: string, name: string, backup: string) =>
  `${backups(project, name)}/${encodeURIComponent(backup)}/export`;

/** POST a file as the raw request body, reporting how much is sent (fetch can't). */
export function uploadWithProgress(url: string, file: Blob, onProgress?: (fraction: number) => void): Promise<Started> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    if (csrfToken) xhr.setRequestHeader("X-CSRF-Token", csrfToken);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && e.total > 0) onProgress?.(e.loaded / e.total);
    };
    xhr.onload = () => {
      let body: { detail?: unknown } = {};
      try {
        body = JSON.parse(xhr.responseText) as { detail?: unknown };
      } catch {
        // not JSON: keep the status
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body as Started);
      else reject(new ApiError(xhr.status, typeof body.detail === "string" ? body.detail : `HTTP ${xhr.status}`));
    };
    xhr.onerror = () => reject(new ApiError(0, "the upload was interrupted"));
    xhr.send(file);
  });
}

/** Create an instance from a backup tarball; ``name`` and ``pool`` override the backup's. */
export const importBackup = (
  file: Blob,
  target: { project: string; name?: string; pool?: string },
  onProgress?: (fraction: number) => void,
) => {
  const q = new URLSearchParams(Object.entries(target).filter((e): e is [string, string] => !!e[1]));
  return uploadWithProgress(`/api/instances/import?${q}`, file, onProgress);
};

export const fetchLogs = (project: string, name: string) => api<string[]>(`${inst(project, name)}/logs`);

export async function fetchLog(project: string, name: string, file: string): Promise<string> {
  const res = await fetch(`${inst(project, name)}/logs/${encodeURIComponent(file)}`, { credentials: "same-origin" });
  if (!res.ok) throw new ApiError(res.status, `HTTP ${res.status}`);
  return res.text();
}

export interface StoragePool {
  name: string;
  driver: string;
  status: string;
  description: string;
  config?: Record<string, string>;
  /** how many objects use it */
  used_by?: number;
  locations?: string[];
  /** each member's space, as the collector last read it (global roles; D115 U2.9) */
  space?: Record<string, { used: number; total: number }>;
}

export const fetchStoragePools = () => api<StoragePool[]>("/api/storage-pools");

export interface Member {
  name: string;
  url: string;
  status: string;
  roles: string[];
  failure_domain: string;
  message: string;
  architecture: string;
  /** LXD cluster groups (older servers and fixtures may leave it out) */
  groups?: string[];
}

export const fetchMembers = () => api<Member[]>("/api/cluster/members");

// Subset of LXD's /1.0/resources that the member page shows.
export interface Resources {
  cpu: {
    total: number;
    architecture?: string;
    sockets?: { name?: string; vendor?: string; cores?: { threads?: unknown[] }[] }[];
  };
  memory: { total: number; used?: number };
  gpu?: { total: number; cards?: { product?: string; vendor?: string; driver?: string }[] };
  network?: {
    cards?: {
      product?: string;
      vendor?: string;
      driver?: string;
      ports?: { id: string; link_detected?: boolean; link_speed?: number }[];
    }[];
  };
  storage?: { disks?: { id: string; model?: string; type?: string; size: number }[] };
  system?: { vendor?: string; product?: string };
}

export function fetchMemberResources(name: string): Promise<Resources> {
  return api<Resources>(`/api/cluster/members/${encodeURIComponent(name)}/resources`);
}

export interface NetworkTraffic {
  start: number;
  end: number;
  resolution: number;
  rx: Series[];
  tx: Series[];
}

export function fetchNetworkTraffic(range: number): Promise<NetworkTraffic> {
  return api<NetworkTraffic>(`/api/metrics/network-traffic?range=${range}`);
}

// --- Phase 3: operations, warnings, projects, member state ---------------------

export interface Operation {
  id: string;
  class?: string;
  description: string;
  created_at: string;
  updated_at?: string;
  status: string;
  status_code?: number;
  resources?: Record<string, string[]> | null;
  metadata?: Record<string, unknown> | null;
  may_cancel?: boolean;
  err?: string;
  location?: string;
  project?: string;
  /** LXD 6.8+: a bulk operation's own operations (recursion=2) */
  children?: Operation[];
  child_count?: number;
}

/** Response of every mutating call: an LXD operation (async) or plain metadata. */
export interface Started {
  operation: Operation | null;
  metadata: unknown;
  /** done, with something to say (e.g. LXD reported an error but did it) */
  warning?: string;
}

export function send<T>(method: string, path: string, body?: unknown): Promise<T> {
  return api<T>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) });
}

export const fetchOperations = () => api<Operation[]>("/api/operations");
export const waitOperation = (id: string, wait = 30) =>
  api<Operation>(`/api/operations/${encodeURIComponent(id)}?wait=${wait}`);
/** LXD's progress note for a running operation ("rootfs: 45% (12.3MB/s)", "Unpack: 80%"), if any. */
export function operationProgress(op: Operation): string | null {
  const notes = Object.entries(op.metadata ?? {})
    .filter(([k]) => k.endsWith("progress"))
    .map(([, v]) => {
      if (typeof v === "string") return v;
      if (v && typeof v === "object") {
        const { stage, percent, speed } = v as Record<string, unknown>;
        return [stage, percent != null && `${percent}%`, speed && `(${speed})`].filter(Boolean).join(" ");
      }
      return "";
    })
    .filter(Boolean);
  return notes.length ? notes.join(" · ") : null;
}
export const cancelOperation = (id: string) => send<void>("DELETE", `/api/operations/${encodeURIComponent(id)}`);

export interface LxdWarning {
  uuid: string;
  project?: string;
  type: string;
  status: string;
  severity: string;
  count: number;
  first_seen_at?: string;
  last_seen_at: string;
  last_message: string;
  entity_url?: string;
  location?: string;
}

export const fetchWarnings = () => api<LxdWarning[]>("/api/warnings");
export const setWarningStatus = (uuid: string, status: "new" | "acknowledged") =>
  send<Started>("PUT", `/api/warnings/${encodeURIComponent(uuid)}`, { status });
export const deleteWarning = (uuid: string) => send<void>("DELETE", `/api/warnings/${encodeURIComponent(uuid)}`);

export type EvacuationMode = "migrate" | "live-migrate" | "stop";
export const evacuateMember = (name: string, mode?: EvacuationMode, force = false) =>
  send<Started>("POST", `/api/cluster/members/${encodeURIComponent(name)}/evacuate`, {
    ...(mode ? { mode } : {}),
    ...(force ? { force } : {}),
  });
export const restoreMember = (name: string) =>
  send<Started>("POST", `/api/cluster/members/${encodeURIComponent(name)}/restore`, {});

export interface Project {
  name: string;
  description: string;
  config: Record<string, string>;
  used_by: string[];
}

export const fetchProjects = () => api<Project[]>("/api/projects");

// --- Phase 3c: create instance -------------------------------------------------

export interface LocalImage {
  fingerprint: string;
  aliases: string[];
  description: string;
  type: string;
  architecture: string;
  size: number;
  created_at: string;
  uploaded_at: string;
  last_used_at: string;
  cached: boolean;
  public: boolean;
  auto_update: boolean;
  properties: Record<string, string>;
  project: string;
}

export interface RemoteImage {
  alias: string;
  aliases: string[];
  os: string;
  release: string;
  release_title: string;
  variant: string;
  arch: string;
  container: boolean;
  vm: boolean;
  version: string;
}

export interface Profile {
  name: string;
  description: string;
  config: Record<string, string>;
  devices: Record<string, Record<string, string>>;
  used_by: string[];
  project: string;
}

export interface Network {
  name: string;
  type: string;
  managed: boolean;
  description: string;
  status: string;
  config: Record<string, string>;
  /** how many objects use it */
  used_by?: number;
  locations?: string[];
}

const q = (project: string) => `?project=${encodeURIComponent(project)}`;
export const fetchLocalImages = (project: string) => api<LocalImage[]>(`/api/images${q(project)}`);
/** "images"/"ubuntu" on LXD 5.21; any image registry on LXD 6.10+ (image_registries). */
export const fetchRemoteImages = (remote: string) => api<RemoteImage[]>(`/api/images/remote/${encodeURIComponent(remote)}`);

/** LXD 6.10+: image servers kept by LXD itself; built-in ones can't be deleted. */
export interface ImageRegistry {
  name: string;
  description: string;
  protocol: string;
  builtin: boolean;
  public: boolean;
  config: Record<string, string>;
}
export const fetchImageRegistries = () => api<ImageRegistry[]>("/api/image-registries");
export const createImageRegistry = (body: { name: string; url: string; description: string }) =>
  send<Started>("POST", "/api/image-registries", body);
export const deleteImageRegistry = (name: string) => send<Started>("DELETE", `/api/image-registries/${encodeURIComponent(name)}`);
export const fetchProfiles = (project: string) => api<Profile[]>(`/api/profiles${q(project)}`);

/** LXD 6.6+ (instance_placement_groups): spread or pack instances across members. */
export interface PlacementGroup {
  name: string;
  description: string;
  project: string;
  config: { policy?: "spread" | "compact"; rigor?: "strict" | "permissive" } & Record<string, string>;
  used_by: string[];
}
export interface PlacementGroupBody {
  description: string;
  policy: "spread" | "compact";
  rigor: "strict" | "permissive";
}
export const fetchPlacementGroups = (project: string) => api<PlacementGroup[]>(`/api/placement-groups${q(project)}`);
const pgPath = (project: string, name: string) =>
  `/api/placement-groups/${encodeURIComponent(project)}/${encodeURIComponent(name)}`;
export const createPlacementGroup = (project: string, name: string, body: PlacementGroupBody) =>
  send<Started>("POST", "/api/placement-groups", { name, project, ...body });
export const updatePlacementGroup = (project: string, name: string, body: PlacementGroupBody) =>
  send<Started>("PUT", pgPath(project, name), body);
export const deletePlacementGroup = (project: string, name: string) => send<Started>("DELETE", pgPath(project, name));
export const fetchNetworks = (project: string, target?: string) =>
  api<Network[]>(`/api/networks${q(project)}${target ? `&target=${encodeURIComponent(target)}` : ""}`);

export interface NewInstance {
  name: string;
  type: "container" | "virtual-machine";
  project: string;
  target?: string;
  /** remote: "local", "images"/"ubuntu" (LXD 5.21) or an image registry (LXD 6.10+);
   * none: an empty VM (to install from an ISO) */
  image?: { remote: string; alias?: string; fingerprint?: string };
  description: string;
  profiles: string[];
  config: Record<string, string>;
  devices: Record<string, Record<string, string>>;
  start: boolean;
}

export const createInstance = (body: NewInstance) => send<Started>("POST", "/api/instances", body);

// --- Phase 3d: consoles ---------------------------------------------------------

export interface StreamStart {
  id: string;
  kind: "exec" | "console" | "vga" | "pod-shell";
  operation?: string;
}

export const startExec = (project: string, name: string, size: { cols: number; rows: number }) =>
  send<StreamStart>("POST", `${inst(project, name)}/exec`, size);
export const startConsole = (
  project: string,
  name: string,
  opts: { type: "console" | "vga"; cols?: number; rows?: number },
) => send<StreamStart>("POST", `${inst(project, name)}/console`, opts);

export async function fetchConsoleLog(project: string, name: string): Promise<string> {
  const res = await fetch(`${inst(project, name)}/console-log`, { credentials: "same-origin" });
  const text = await res.text();
  if (!res.ok) throw new ApiError(res.status, text || `HTTP ${res.status}`);
  return text;
}

export const clearConsoleLog = (project: string, name: string) =>
  send<Started>("DELETE", `${inst(project, name)}/console-log`);

/** The browser websocket for a started terminal/console stream. */
export function streamUrl(id: string): string {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}/api/streams/${encodeURIComponent(id)}`;
}

// --- Phase 3e: file browser ---------------------------------------------------------

export interface FileMeta {
  type: "file" | "directory" | "symlink" | "unknown" | string;
  mode?: string;
  uid?: string;
  gid?: string;
  modified?: string;
  size?: number | null;
}

export interface FileEntry extends FileMeta {
  name: string;
}

export interface FileView extends FileMeta {
  path: string;
  entries?: FileEntry[];
  truncated?: boolean;
  target?: string;
  resolved?: string;
}

const files = (project: string, name: string) => `${inst(project, name)}/files`;
const withPath = (path: string) => `?path=${encodeURIComponent(path)}`;

export const browseFiles = (project: string, name: string, path: string) =>
  api<FileView>(`${files(project, name)}${withPath(path)}`);

/** A same-origin link the browser can download (the session cookie authorises it). */
export const downloadUrl = (project: string, name: string, path: string) =>
  `${files(project, name)}/download${withPath(path)}`;

export async function uploadFile(project: string, name: string, path: string, file: Blob, mode = "0644"): Promise<Started> {
  const res = await fetch(`${files(project, name)}/upload${withPath(path)}&mode=${mode}`, {
    method: "POST",
    body: file,
    credentials: "same-origin",
    headers: { "Content-Type": "application/octet-stream", ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}) },
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
    throw new ApiError(res.status, typeof body.detail === "string" ? body.detail : `HTTP ${res.status}`);
  }
  return (await res.json()) as Started;
}

export const makeDirectory = (project: string, name: string, path: string) =>
  send<Started>("POST", `${files(project, name)}/mkdir${withPath(path)}`);
export const deleteFile = (project: string, name: string, path: string) =>
  send<Started>("DELETE", `${files(project, name)}${withPath(path)}`);

// --- Phase 3f: profiles, images, projects -------------------------------------------

const pq = (project: string, name: string) => `${encodeURIComponent(project)}/${encodeURIComponent(name)}`;

export interface ProfileFull extends Profile {
  name: string;
}

export const fetchProfile = (project: string, name: string) => api<ProfileFull>(`/api/profiles/${pq(project, name)}`);
export const createProfile = (
  project: string,
  name: string,
  body: { description: string; config: Record<string, string>; devices: Record<string, Record<string, string>> },
) => send<Started>("POST", "/api/profiles", { project, name, ...body });
export const updateProfile = (
  project: string,
  name: string,
  body: { description: string; config: Record<string, string>; devices: Record<string, Record<string, string>> },
) => send<Started>("PUT", `/api/profiles/${pq(project, name)}`, body);
export const renameProfile = (project: string, name: string, to: string) =>
  send<Started>("POST", `/api/profiles/${pq(project, name)}/rename`, { name: to });
export const deleteProfile = (project: string, name: string) => send<Started>("DELETE", `/api/profiles/${pq(project, name)}`);

export const updateImage = (
  project: string,
  fingerprint: string,
  body: { properties: Record<string, string>; public: boolean; auto_update: boolean },
) => send<Started>("PUT", `/api/images/${pq(project, fingerprint)}`, body);
export const deleteImage = (project: string, fingerprint: string) =>
  send<Started>("DELETE", `/api/images/${pq(project, fingerprint)}`);
export const addImageAlias = (project: string, fingerprint: string, alias: string) =>
  send<Started>("POST", `/api/images/${pq(project, fingerprint)}/aliases`, { name: alias });
export const deleteImageAlias = (project: string, alias: string) =>
  send<Started>("DELETE", `/api/images/${encodeURIComponent(project)}/aliases/${alias.split("/").map(encodeURIComponent).join("/")}`);
export const importImage = (body: {
  project: string;
  remote: "images" | "ubuntu";
  alias: string;
  local_alias?: string;
  auto_update: boolean;
  vm: boolean;
}) => send<Started>("POST", "/api/images/import", body);

export async function uploadImage(project: string, file: File, alias?: string): Promise<Started> {
  const q = new URLSearchParams({ project, filename: file.name, ...(alias ? { alias } : {}) });
  const res = await fetch(`/api/images/upload?${q}`, {
    method: "POST",
    body: file,
    credentials: "same-origin",
    headers: { "Content-Type": "application/octet-stream", ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}) },
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
    throw new ApiError(res.status, typeof body.detail === "string" ? body.detail : `HTTP ${res.status}`);
  }
  return (await res.json()) as Started;
}

export const fetchProject = (name: string) => api<Project>(`/api/projects/${encodeURIComponent(name)}`);
export const createProject = (name: string, body: { description: string; config: Record<string, string> }) =>
  send<Started>("POST", "/api/projects", { name, ...body });
export const updateProject = (name: string, body: { description: string; config: Record<string, string> }) =>
  send<Started>("PUT", `/api/projects/${encodeURIComponent(name)}`, body);
export const renameProject = (name: string, to: string) =>
  send<Started>("POST", `/api/projects/${encodeURIComponent(name)}/rename`, { name: to });
export const deleteProject = (name: string) => send<Started>("DELETE", `/api/projects/${encodeURIComponent(name)}`);

// --- Phase 4a: networks ----------------------------------------------------------

export type NetworkType = "bridge" | "ovn" | "physical" | "macvlan";

export interface NetworkDetail {
  name: string;
  type: string;
  managed: boolean;
  description: string;
  status: string;
  config: Record<string, string>;
  used_by: string[] | null;
  locations: string[] | null;
  project?: string;
}

export interface NetworkState {
  addresses: { address: string; family: string; netmask: string; scope: string }[] | null;
  counters?: { bytes_received: number; bytes_sent: number; packets_received: number; packets_sent: number } | null;
  hwaddr: string;
  mtu: number;
  state: string;
  type: string;
  ovn?: { chassis?: string } | null;
  vlan?: { lower_device: string; vid: number } | null;
  bond?: { mode?: string; lower_devices?: string[] } | null;
  bridge?: { upper_devices?: string[] } | null;
}

export interface NetworkMember {
  member: string;
  config: Record<string, string>;
  error?: string;
}

export interface NetworkLease {
  hostname: string;
  hwaddr: string;
  address: string;
  type: string;
  location: string;
  project: string;
}

export interface NetworkAllocation {
  addresses: string;
  used_by: string;
  type: string;
  nat: boolean;
  hwaddr: string;
  network: string;
}

export interface NewNetwork {
  name: string;
  type: NetworkType;
  project: string;
  description: string;
  config: Record<string, string>;
  /** member name -> that member's own keys (parent, bridge.external_interfaces) */
  members: Record<string, Record<string, string>>;
}

const net = (project: string, name: string) => `/api/networks/${encodeURIComponent(project)}/${encodeURIComponent(name)}`;
const tq = (target?: string) => (target ? `?target=${encodeURIComponent(target)}` : "");

export const fetchNetwork = (project: string, name: string, target?: string) =>
  api<NetworkDetail>(`${net(project, name)}${tq(target)}`);
export const fetchNetworkState = (project: string, name: string, target?: string) =>
  api<NetworkState>(`${net(project, name)}/state${tq(target)}`);
export const fetchNetworkMembers = (project: string, name: string) => api<NetworkMember[]>(`${net(project, name)}/members`);
export const fetchNetworkLeases = (project: string, name: string) => api<NetworkLease[]>(`${net(project, name)}/leases`);
export const fetchNetworkAllocations = (project: string) => api<NetworkAllocation[]>(`/api/network-allocations${q(project)}`);
export const createNetwork = (body: NewNetwork) => send<Started>("POST", "/api/networks", body);
export const updateNetwork = (
  project: string,
  name: string,
  body: { description?: string; config: Record<string, string> },
  target?: string,
) => send<Started>("PUT", `${net(project, name)}${tq(target)}`, body);
export const deleteNetwork = (project: string, name: string) => send<Started>("DELETE", net(project, name));

// --- Phase 4b: network ACLs and forwards -------------------------------------------

export interface AclRule {
  action: "allow" | "allow-stateless" | "drop" | "reject";
  state: "enabled" | "disabled" | "logged";
  description: string;
  source: string;
  destination: string;
  protocol: "" | "tcp" | "udp" | "icmp4" | "icmp6";
  source_port: string;
  destination_port: string;
  icmp_type: string;
  icmp_code: string;
}

export interface NetworkAcl {
  name: string;
  description: string;
  ingress: AclRule[] | null;
  egress: AclRule[] | null;
  config: Record<string, string>;
  used_by: string[] | null;
  project?: string;
}

export interface AclBody {
  description: string;
  ingress: AclRule[];
  egress: AclRule[];
  config: Record<string, string>;
}

const acl = (project: string, name: string) => `/api/network-acls/${encodeURIComponent(project)}/${encodeURIComponent(name)}`;
export const fetchAcls = (project: string) => api<NetworkAcl[]>(`/api/network-acls${q(project)}`);
export const fetchAcl = (project: string, name: string) => api<NetworkAcl>(acl(project, name));
export const createAcl = (project: string, name: string, body: AclBody) =>
  send<Started>("POST", "/api/network-acls", { name, project, ...body });
export const updateAcl = (project: string, name: string, body: AclBody) => send<Started>("PUT", acl(project, name), body);
export const renameAcl = (project: string, name: string, to: string) => send<Started>("POST", `${acl(project, name)}/rename`, { name: to });
export const deleteAcl = (project: string, name: string) => send<Started>("DELETE", acl(project, name));

export interface ForwardPort {
  protocol: "tcp" | "udp";
  listen_port: string;
  target_address: string;
  target_port: string;
  description: string;
}

export interface NetworkForward {
  listen_address: string;
  description: string;
  config: Record<string, string>;
  ports: ForwardPort[] | null;
  location?: string;
}

export interface ForwardBody {
  description: string;
  config: Record<string, string>;
  ports: ForwardPort[];
}

const fwd = (project: string, network: string, listen?: string) =>
  `${net(project, network)}/forwards${listen ? `/${encodeURIComponent(listen)}` : ""}`;
// --- Phase 10a: OVN network peers (NW-7) ------------------------------------------

export interface NetworkPeer {
  name: string;
  description: string;
  target_project: string;
  target_network: string;
  /** Pending until the other network peers back, then Created */
  status: string;
  config: Record<string, string>;
  used_by?: string[] | null;
}

const peers = (project: string, network: string) => `${net(project, network)}/peers`;
export const fetchPeers = (project: string, network: string) => api<NetworkPeer[]>(peers(project, network));
export const createPeer = (
  project: string,
  network: string,
  body: { name: string; description: string; target_project: string; target_network: string },
) => send<Started>("POST", peers(project, network), body);
export const updatePeer = (project: string, network: string, name: string, body: { description: string; config: Record<string, string> }) =>
  send<Started>("PUT", `${peers(project, network)}/${encodeURIComponent(name)}`, body);
export const deletePeer = (project: string, network: string, name: string) =>
  send<Started>("DELETE", `${peers(project, network)}/${encodeURIComponent(name)}`);

export const fetchForwards = (project: string, network: string) => api<NetworkForward[]>(fwd(project, network));
export const createForward = (project: string, network: string, body: ForwardBody & { listen_address: string }, target?: string) =>
  send<Started>("POST", `${fwd(project, network)}${tq(target)}`, body);
export const updateForward = (project: string, network: string, listen: string, body: ForwardBody, target?: string) =>
  send<Started>("PUT", `${fwd(project, network, listen)}${tq(target)}`, body);
export const deleteForward = (project: string, network: string, listen: string, target?: string) =>
  send<Started>("DELETE", `${fwd(project, network, listen)}${tq(target)}`);

// --- Phase 5b: OVN load balancers and pools ----------------------------------------

export interface LbBackend {
  name: string;
  target_address: string;
  target_port: string;
  description: string;
}
/** A port sends to named backends, or (LXD 6.9+) to a pool. */
export interface LbPort {
  protocol: "tcp" | "udp";
  listen_port: string;
  target_backend?: string[];
  target_pool?: string;
  description: string;
}
export interface LoadBalancer {
  listen_address: string;
  description: string;
  config: Record<string, string>;
  backends: LbBackend[];
  ports: LbPort[];
  location?: string;
}
export type LbBody = Omit<LoadBalancer, "listen_address" | "location">;
export interface LbPool {
  name: string;
  description: string;
  /** protocol, target_port; healthcheck, healthcheck.interval (LXD 6.10+) */
  config: Record<string, string>;
  instances: { name: string }[];
  used_by?: string[];
}
export interface PoolTarget {
  name: string;
  address: string;
  port: string;
  listen_address: string;
  listen_port: string;
  status: string;
}
export interface PoolBody {
  description: string;
  protocol: "tcp" | "udp";
  target_port: string;
  instances: string[];
  healthcheck: boolean;
  healthcheck_interval?: number;
}
const lbs = (project: string, network: string, listen?: string) =>
  `${net(project, network)}/load-balancers${listen ? `/${encodeURIComponent(listen)}` : ""}`;
const lbPools = (project: string, network: string, name?: string) =>
  `${net(project, network)}/load-balancer-pools${name ? `/${encodeURIComponent(name)}` : ""}`;
export const fetchLoadBalancers = (project: string, network: string) => api<LoadBalancer[]>(lbs(project, network));
/** ``listen_address`` "0.0.0.0" or "::" asks LXD to allocate one from the uplink. */
export const createLoadBalancer = (project: string, network: string, body: LbBody & { listen_address: string }) =>
  send<Started>("POST", lbs(project, network), body);
export const updateLoadBalancer = (project: string, network: string, listen: string, body: LbBody) =>
  send<Started>("PUT", lbs(project, network, listen), body);
export const deleteLoadBalancer = (project: string, network: string, listen: string) =>
  send<Started>("DELETE", lbs(project, network, listen));
export const fetchLbPools = (project: string, network: string) => api<LbPool[]>(lbPools(project, network));
export const fetchLbPoolState = (project: string, network: string, name: string) =>
  api<{ targets: PoolTarget[] | null }>(`${lbPools(project, network, name)}/state`);
export const createLbPool = (project: string, network: string, name: string, body: PoolBody) =>
  send<Started>("POST", lbPools(project, network), { name, ...body });
export const updateLbPool = (project: string, network: string, name: string, body: PoolBody) =>
  send<Started>("PUT", lbPools(project, network, name), body);
export const deleteLbPool = (project: string, network: string, name: string) =>
  send<Started>("DELETE", lbPools(project, network, name));

// --- Phase 4c: storage pools ------------------------------------------------------

export type PoolDriver = "dir" | "zfs" | "btrfs" | "lvm" | "ceph" | "cephfs";

export interface PoolDetail {
  name: string;
  driver: string;
  description: string;
  status: string;
  config: Record<string, string>;
  used_by: string[] | null;
  locations: string[] | null;
}

export interface PoolResources {
  /** CephFS pools report no ``used`` */
  space: { used?: number; total: number };
  inodes?: { used: number; total: number };
}

export interface PoolMember {
  member: string;
  config: Record<string, string>;
  status?: string;
  resources?: PoolResources;
  error?: string;
}

export interface NewPool {
  name: string;
  driver: PoolDriver;
  description: string;
  config: Record<string, string>;
  members: Record<string, Record<string, string>>;
}

const pool = (name: string) => `/api/storage-pools/${encodeURIComponent(name)}`;
export const fetchPool = (name: string) => api<PoolDetail>(pool(name));
export const fetchPoolMembers = (name: string) => api<PoolMember[]>(`${pool(name)}/members`);
export const createPool = (body: NewPool) => send<Started>("POST", "/api/storage-pools", body);
export const updatePool = (name: string, body: { description?: string; config: Record<string, string> }, target?: string) =>
  send<Started>("PUT", `${pool(name)}${tq(target)}`, body);
export const deletePool = (name: string) => send<Started>("DELETE", pool(name));

// --- Phase 4d: custom volumes -------------------------------------------------------

export interface Volume {
  name: string;
  type: string;
  content_type: "filesystem" | "block" | "iso" | string;
  description: string;
  config: Record<string, string>;
  location: string;
  used_by: string[] | null;
  project?: string;
  pool: string;
  created_at?: string;
  /** the Kubernetes claim a csi- volume holds (D112), when Kubernetes knows it */
  kubernetes?: VolumeClaim | null;
}

/** A Kubernetes claim, as the volume it's kept on knows it (D112). */
export interface VolumeClaim {
  project: string;
  namespace: string;
  claim: string;
  apps: string[];
  managed: boolean;
}

export interface VolumeDetail extends Volume {
  state: { usage?: { used: number; total?: number } | null } | null;
}

export interface VolumeSnapshot {
  name: string;
  description: string;
  created_at: string;
  expires_at?: string | null;
  config: Record<string, string>;
}

export interface NewVolume {
  name: string;
  pool: string;
  project: string;
  content_type: "filesystem" | "block";
  description: string;
  config: Record<string, string>;
  target?: string;
}

/** Volumes on local pools in a cluster live on one member; LXD wants it back as ``target``. */
export const volumeTarget = (v: { location?: string }) => (v.location && v.location !== "none" ? v.location : undefined);

const vol = (project: string, pool: string, name: string) =>
  `/api/volumes/${encodeURIComponent(project)}/${encodeURIComponent(pool)}/${encodeURIComponent(name)}`;
export const fetchVolumes = (project: string) => api<Volume[]>(`/api/volumes${q(project)}`);
export const fetchVolume = (project: string, pool: string, name: string, target?: string) =>
  api<VolumeDetail>(`${vol(project, pool, name)}${tq(target)}`);
export const fetchVolumeSnapshots = (project: string, pool: string, name: string, target?: string) =>
  api<VolumeSnapshot[]>(`${vol(project, pool, name)}/snapshots${tq(target)}`);
export const createVolume = (body: NewVolume) => send<Started>("POST", "/api/volumes", body);
export const updateVolume = (
  project: string,
  pool: string,
  name: string,
  body: { description: string; config: Record<string, string> },
  target?: string,
) => send<Started>("PUT", `${vol(project, pool, name)}${tq(target)}`, body);
export const renameVolume = (project: string, pool: string, name: string, to: string, target?: string) =>
  send<Started>("POST", `${vol(project, pool, name)}/rename${tq(target)}`, { name: to });
export const deleteVolume = (project: string, pool: string, name: string, target?: string) =>
  send<Started>("DELETE", `${vol(project, pool, name)}${tq(target)}`);
export const createVolumeSnapshot = (
  project: string,
  pool: string,
  name: string,
  body: { name: string; expires_at?: string },
  target?: string,
) => send<Started>("POST", `${vol(project, pool, name)}/snapshots${tq(target)}`, body);
const vsnap = (project: string, pool: string, name: string, snap: string) =>
  `${vol(project, pool, name)}/snapshots/${encodeURIComponent(snap)}`;
export const renameVolumeSnapshot = (project: string, pool: string, name: string, snap: string, to: string, target?: string) =>
  send<Started>("POST", `${vsnap(project, pool, name, snap)}/rename${tq(target)}`, { name: to });
export const restoreVolumeSnapshot = (project: string, pool: string, name: string, snap: string, target?: string) =>
  send<Started>("POST", `${vsnap(project, pool, name, snap)}/restore${tq(target)}`);
export const deleteVolumeSnapshot = (project: string, pool: string, name: string, snap: string, target?: string) =>
  send<Started>("DELETE", `${vsnap(project, pool, name, snap)}${tq(target)}`);
const vbackups = (project: string, pool: string, name: string) => `${vol(project, pool, name)}/backups`;
const vbackup = (project: string, pool: string, name: string, backup: string) =>
  `${vbackups(project, pool, name)}/${encodeURIComponent(backup)}`;
/** Copy a custom volume to a pool, member (``target``, local pools) or project (Phase 10a). */
export const copyVolume = (
  project: string,
  pool: string,
  name: string,
  body: { name: string; pool: string; project?: string; target?: string; volume_only: boolean },
  srcTarget?: string,
) => send<Started>("POST", `${vol(project, pool, name)}/copy${tq(srcTarget)}`, body);
/** Move a (detached) custom volume to another pool or project, maybe renaming it. */
export const moveVolume = (
  project: string,
  pool: string,
  name: string,
  body: { name?: string; pool?: string; project?: string },
  srcTarget?: string,
) => send<Started>("POST", `${vol(project, pool, name)}/move${tq(srcTarget)}`, body);
export const fetchVolumeBackups = (project: string, pool: string, name: string, target?: string) =>
  api<Backup[]>(`${vbackups(project, pool, name)}${tq(target)}`);
export const createVolumeBackup = (project: string, pool: string, name: string, body: NewBackup, target?: string) =>
  send<Started>("POST", `${vbackups(project, pool, name)}${tq(target)}`, body);
export const renameVolumeBackup = (project: string, pool: string, name: string, backup: string, to: string, target?: string) =>
  send<Started>("POST", `${vbackup(project, pool, name, backup)}/rename${tq(target)}`, { name: to });
export const deleteVolumeBackup = (project: string, pool: string, name: string, backup: string, target?: string) =>
  send<Started>("DELETE", `${vbackup(project, pool, name, backup)}${tq(target)}`);
export const volumeBackupExportUrl = (project: string, pool: string, name: string, backup: string, target?: string) =>
  `${vbackup(project, pool, name, backup)}/export${tq(target)}`;
/** Create a custom volume from a backup tarball; ``name`` overrides the backup's. */
export const importVolumeBackup = (
  file: Blob,
  dest: { project: string; pool: string; name?: string; target?: string },
  onProgress?: (fraction: number) => void,
) => {
  const q = new URLSearchParams(Object.entries(dest).filter((e): e is [string, string] => !!e[1]));
  return uploadWithProgress(`/api/volumes/import?${q}`, file, onProgress);
};
/** Upload an ISO image as a custom volume (content type iso) to attach to VMs. */
export const uploadIso = (
  file: Blob,
  dest: { project: string; pool: string; name: string; target?: string },
  onProgress?: (fraction: number) => void,
) => {
  const q = new URLSearchParams(Object.entries(dest).filter((e): e is [string, string] => !!e[1]));
  return uploadWithProgress(`/api/volumes/iso?${q}`, file, onProgress);
};
export const attachVolume = (
  project: string,
  pool: string,
  name: string,
  body: { instance: string; device: string; path?: string; boot_priority?: number },
) =>
  send<Started>("POST", `${vol(project, pool, name)}/attach`, body);
export const detachVolume = (project: string, pool: string, name: string, body: { instance: string; device: string }) =>
  send<Started>("POST", `${vol(project, pool, name)}/detach`, body);

// --- Phase 4e: Ceph dashboard ----------------------------------------------------------

export interface CephOsd {
  id: number;
  host?: string;
  device_class?: string;
  up?: boolean;
  in?: boolean;
  weight?: number;
  pgs?: number;
  size?: number;
  used?: number;
  apply_latency_ms?: number;
  commit_latency_ms?: number;
}

export interface CephPool {
  id: number;
  name?: string;
  type?: string;
  description?: string;
  stored?: number;
  stored_raw?: number;
  max_avail?: number;
  /** 0..1 */
  percent_used?: number;
  objects?: number;
  pgs?: number;
}

export interface CephMon {
  name: string;
  in_quorum: boolean;
  host?: string;
  rank?: number | null;
  address?: string;
  /** the LXD member the monitor runs on, when it's one */
  member?: string | null;
  /** the filesystem holding its data, from the host's node_exporter; null without one.
   * ``free_percent`` in whole percent and ``state`` as Ceph counts them (MON_DISK_LOW, _CRIT) */
  disk?: { mountpoint: string; size: number; avail: number; free_percent: number; state: "ok" | "low" | "critical" } | null;
}

export interface CephState {
  enabled: boolean;
  ok?: boolean;
  error?: string;
  mgr?: string;
  scraped_at?: number;
  health?: { status: string; checks: { name: string; severity: string }[] };
  version?: string | null;
  mons?: CephMon[];
  mgrs?: { name: string; active: boolean }[];
  osds?: CephOsd[];
  /** false: the mgr leaves out OSD perf counters (Ceph Tentacle's default) */
  perf_counters?: boolean;
  /** when an OSD is nearly full / full (fractions); ``default``: Ceph's, as the mgr doesn't say */
  full_ratios?: { nearfull: number; full: number; default: boolean };
  pgs?: { total: number; states: Record<string, number> };
  capacity?: { total: number | null; used_raw: number | null };
  pools?: CephPool[];
}

export type RbdMetric = "read_bytes" | "write_bytes" | "read_ops" | "write_ops" | "read_latency" | "write_latency";

export interface RbdOwner {
  kind: "instance" | "volume" | "image" | "other";
  type?: string;
  project?: string;
  name?: string;
  block?: boolean;
  deleted?: boolean;
}

export interface RbdRow {
  pool: string;
  image: string;
  value: number;
  owner: RbdOwner;
}

export const fetchCeph = () => api<CephState>("/api/ceph");
export const fetchRbdTop = (metric: RbdMetric, range: number, limit = 10) =>
  api<{ metric: RbdMetric; range: number; rows: RbdRow[] }>(`/api/ceph/rbd?metric=${metric}&range=${range}&limit=${limit}`);

// --- Phase 4f: OVN overview -------------------------------------------------------------

export interface OvnNetwork {
  name: string;
  project: string;
  description: string;
  status: string;
  uplink: string;
  ipv4: string;
  ipv6: string;
  ipv4_nat: boolean;
  ipv6_nat: boolean;
  router_ipv4: string;
  router_ipv6: string;
  acls: string[];
  used_by: number;
  chassis: string | null;
  state_error: string | null;
  /** null: LXD couldn't list them */
  forwards: unknown[] | null;
  load_balancers: unknown[] | null;
  peers: unknown[] | null;
  allocations: Record<string, number>;
}

export interface OvnUplink {
  name: string;
  status: string;
  ipv4_gateway: string;
  ipv6_gateway: string;
  ipv4_ranges: string;
  ipv6_ranges: string;
  ipv4_routes: string;
  dns: string;
  bgp_peers: string[];
  networks: string[];
  ipv4_used: number;
  ipv4_size: number;
}

export const fetchOvn = () => api<{ networks: OvnNetwork[]; uplinks: OvnUplink[] }>("/api/ovn");

// --- Phase 4g: hosts (LXD + node_exporter) ----------------------------------------------

export interface NodeNow {
  url: string;
  ok: boolean;
  error: string | null;
  absent: boolean;
  memory_total?: number | null;
  memory_used?: number | null;
  memory_cache?: number | null;
  zfs_arc?: number | null;
  swap_total?: number | null;
  swap_used?: number | null;
  rootfs_size?: number;
  rootfs_used?: number;
  timex_sync?: number | null;
  timex_offset?: number | null;
  cpu_percent?: number;
  cpu_iowait_percent?: number;
  cpu_steal_percent?: number;
  disk_busy_percent?: number;
  disk_busiest?: string;
  disk_read_bps?: number;
  disk_write_bps?: number;
  pressure_cpu?: number;
  pressure_memory?: number;
  pressure_io?: number;
}

export interface Host {
  name: string;
  status: string;
  roles: string[];
  cpus: number | null;
  load1: number | null;
  load5: number | null;
  uptime: number | null;
  memory_total: number | null;
  memory_free: number | null;
  memory_buffered: number | null;
  swap_total: number | null;
  swap_free: number | null;
  instances: number;
  instances_running: number;
  instances_cpu: number;
  instances_memory: number;
  allocated_cpus: number;
  allocated_memory: number;
  unlimited: number;
  /** Running instances with no CPU and/or memory limit (containers; VMs get LXD's defaults). */
  unlimited_instances: { project: string; name: string; missing: ("cpu" | "memory")[] }[];
  net_rx_bps: number | null;
  net_tx_bps: number | null;
  node: NodeNow | null;
}

export const fetchHosts = () => api<{ node_exporter: boolean; hosts: Host[] }>("/api/hosts");
