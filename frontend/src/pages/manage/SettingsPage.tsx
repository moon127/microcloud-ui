import { useState } from "react";
import More from "../../More";
import RestrictedHelp from "../../RestrictedHelp";
import Tabs from "../../Tabs";
import { tabPanel } from "../../tabPanel";
import {
  fetchAlertSettings,
  fetchHostDeviceSettings,
  deleteOidcProvider,
  fetchOidcProviders,
  fetchGeneralSettings,
  fetchCephMaintenanceSetting,
  fetchKubernetesSetting,
  fetchReplicationSetting,
  updateCephMaintenanceSetting,
  updateKubernetesSetting,
  updateTemplateCategories,
  type TemplateCategory,
  updateReplicationSetting,
  fetchSignInSettings,
  saveOidcProvider,
  updateGeneralSettings,
  updateSignInSettings,
  type OidcProvider,
  type ProviderKind,
  type Require2fa,
  type SignInSettings,
  updateAlertSettings,
  rebuildBrowserHelpers,
  updateHostDeviceSettings,
  type AlertSettingsChange,
  type AlertSettingsView,
  type HostDeviceSettings,
  type SettingSource,
  type GeneralSettings,
} from "../../api";
import { useAccess } from "../../access";
import { useActions } from "../../actions";
import Confirm from "../../Confirm";
import { useApi } from "../../useApi";
import { useHashScroll } from "../../hashScroll";
import { setCephMaintenance, setInstanceName, setKubernetes, setReplication } from "../../serverInfo";
import Notifications from "./Notifications";
import { useLocation, useNavigate } from "react-router";

// Settings in tabs (D115 U2.7): one long page outgrew itself. The tab follows the
// address's #anchor, so links to a section (#notifications, #kubernetes) still land.
const TABS = [
  { id: "general", label: "General" },
  { id: "alerts", label: "Alerts" },
  { id: "notifications", label: "Notifications" },
  { id: "sign-in", label: "Sign-in" },
  { id: "features", label: "Features (beta)" },
  { id: "host-devices", label: "Host devices" },
] as const;
type Tab = (typeof TABS)[number]["id"];
const ANCHORS: Record<string, Tab> = {
  kubernetes: "features",
  "ceph-maintenance": "features",
  "disaster-recovery": "features",
};
const tabOf = (hash: string): Tab => {
  const h = hash.replace(/^#/, "");
  return TABS.find((t) => t.id === h)?.id ?? ANCHORS[h] ?? (h.startsWith("alert") ? "alerts" : "general");
};

/** How long ago a timestamp (seconds) was, roughly. */
const age = (t: number) => {
  const h = Math.max(0, (Date.now() / 1000 - t) / 3600);
  return h < 48 ? `${Math.max(1, Math.round(h))} h` : `${Math.round(h / 24)} days`;
};

const SOURCE: Record<SettingSource, string> = {
  app: "saved here",
  config: "from the config file",
  default: "built-in default",
};

/** Settings a cluster admin changes here instead of in the config file (D87): the folders
 * hidden from project admins, and the folder browser. Saved values win over the file. */
export default function SettingsPage() {
  const access = useAccess();
  const { version } = useActions();
  const s = useApi(`settings:host-devices:${version}`, fetchHostDeviceSettings);
  const al = useApi(`settings:alerts:${version}`, fetchAlertSettings);
  const { hash } = useLocation();
  const go = useNavigate();
  const tab = tabOf(hash);
  // a tab's own anchor just picks the tab; only a section inside one scrolls (review)
  useHashScroll(TABS.some((t) => `#${t.id}` === hash) ? null : al.data);
  if (!access.clusterAdmin) return <p role="alert">Settings need the cluster admin role.</p>;
  return (
    <>
      <h1>Settings</h1>
      <p className="muted">
        Saved here, a setting wins over the config file&apos;s <code>[alerts]</code> and <code>[host_devices]</code> sections;{" "}
        <strong>Use the config file</strong> goes back to it.
      </p>
      <Tabs name="settings" label="Settings sections" tabs={TABS} current={tab} onSelect={(id) => void go({ hash: id }, { replace: true })} />
      <div {...tabPanel("settings", tab)}>
      {tab === "general" && <General />}
      {tab === "alerts" && (
        <>
          {al.error && <p role="alert">{al.error}</p>}
          {!al.data && !al.error && <p role="status">Loading…</p>}
          {al.data && <Alerts key={JSON.stringify(al.data)} s={al.data} />}
        </>
      )}
      {tab === "notifications" && <Notifications />}
      {tab === "sign-in" && <SignIn />}
      {tab === "features" && (
        <>
          <Kubernetes />
          <CephMaintenance />
          <Replication />
        </>
      )}
      {tab === "host-devices" && (
        <>
          {s.error && <p role="alert">{s.error}</p>}
          {!s.data && !s.error && <p role="status">Loading…</p>}
          {s.data && <HostDevices key={JSON.stringify(s.data)} s={s.data} />}
        </>
      )}
      </div>
    </>
  );
}

/** Alert rules: on or off, and their thresholds (D91). */
function Alerts({ s }: { s: AlertSettingsView }) {
  const { run } = useActions();
  const [off, setOff] = useState(new Set(s.disabled));
  const [limits, setLimits] = useState(s.thresholds);
  const [problem, setProblem] = useState("");
  const changedOff = [...off].sort().join() !== [...s.disabled].sort().join();
  const changedLimits = JSON.stringify(limits) !== JSON.stringify(s.thresholds);
  const set = (name: string, i: 0 | 1, v: string) => {
    const next = [...limits[name]] as [number, number];
    next[i] = v.trim() === "" ? NaN : Number(v); // empty isn't 0: that would alert on everything
    setLimits({ ...limits, [name]: next });
  };
  const save = () => {
    for (const [name, [warn, crit]] of Object.entries(limits)) {
      if (!Number.isFinite(warn) || !Number.isFinite(crit)) return setProblem(`${name}: numbers only`);
      if (name === "cert_days" ? crit > warn : crit < warn) return setProblem(`${name}: critical must be past warning`);
      // as the server checks (config.threshold_problem)
      if (name === "replication") {
        if (!(warn >= 1 && crit <= 100 && warn < crit))
          return setProblem(`${name}: times the schedule, warning below critical, between 1 and 100`);
        continue;
      }
      if (name === "cert_days" ? !(crit > 0 && warn <= 3650) : !(warn > 0 && crit <= 100))
        return setProblem(name === "cert_days" ? `${name}: days above 0` : `${name}: percent between 0 and 100`);
    }
    setProblem("");
    const change: AlertSettingsChange = {};
    if (changedLimits) change.thresholds = limits;
    if (changedOff) change.disabled = [...off];
    void run("Save alert settings", () => updateAlertSettings(change).then(() => undefined));
  };
  return (
    <section aria-label="Alerts">
      <h2>Alerts</h2>
      <p className="muted">
        Checked every {s.interval_seconds} seconds{s.enabled ? "" : " (switched off in the config file)"}; cleared alerts
        are kept {s.retention_days} days. Percentages, except certificates (days left) and disaster recovery (times a project&apos;s
        copy schedule). An alert fires once its condition has held for the time shown, and clears 2 points below its threshold
        (disaster recovery: a quarter of the schedule).
      </p>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th>On</th>
              <th>Watches</th>
              <th>Warning at</th>
              <th>Critical at</th>
              <th>Holds for</th>
            </tr>
          </thead>
          <tbody>
            {s.rules.map((r) => (
              <tr key={r.name}>
                <td>
                  <input
                    type="checkbox"
                    aria-label={`${r.name} on`}
                    checked={!off.has(r.name)}
                    onChange={(e) => {
                      const next = new Set(off);
                      if (e.target.checked) next.delete(r.name);
                      else next.add(r.name);
                      setOff(next);
                    }}
                  />
                </td>
                <td>
                  {r.description} <span className="muted">({r.name})</span>
                </td>
                {r.threshold ? (
                  ([0, 1] as const).map((i) => (
                    <td key={i}>
                      <input
                        type="number"
                        className="narrow"
                        aria-label={`${r.threshold} ${i ? "critical" : "warning"}`}
                        value={limits[r.threshold!][i]}
                        onChange={(e) => set(r.threshold!, i, e.target.value)}
                      />
                    </td>
                  ))
                ) : (
                  <td colSpan={2} className="muted">
                    as reported
                  </td>
                )}
                <td>{r.for_seconds ? `${r.for_seconds} s` : "at once"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {problem && <p role="alert">{problem}</p>}
      <p className="actions">
        <button type="button" className="primary" disabled={!changedOff && !changedLimits} onClick={save}>
          Save
        </button>
        <button type="button" onClick={() => setLimits(s.default_thresholds)}>
          Built-in thresholds
        </button>
        {(s.thresholds_saved || s.disabled_saved) && (
          <button
            type="button"
            onClick={() => void run("Alert settings from the config file", () => updateAlertSettings({ reset_thresholds: true, reset_disabled: true }).then(() => undefined))}
          >
            Use the config file
          </button>
        )}
      </p>
    </section>
  );
}

function HostDevices({ s }: { s: HostDeviceSettings }) {
  const { run } = useActions();
  const [text, setText] = useState(s.hidden_paths.join("\n"));
  const [off, setOff] = useState(false);
  const [rebuild, setRebuild] = useState(false);
  const paths = text
    .split("\n")
    .map((p) => p.trim())
    .filter(Boolean);
  const bad = paths.filter((p) => !p.startsWith("/"));
  const changed = paths.join("\n") !== s.hidden_paths.join("\n");
  const b = s.browser;
  const save = (label: string, change: Parameters<typeof updateHostDeviceSettings>[0]) =>
    void run(label, () => updateHostDeviceSettings(change).then(() => undefined));

  return (
    <section aria-label="Host devices">
      <h2>Host devices</h2>
      <p className="muted">
        Who may attach host paths and USB devices is set per user (Users → Projects → host devices). These settings decide
        what project admins with that right can find and attach. Cluster admins aren&apos;t limited by them.
      </p>

      <h3>Folders hidden from project admins</h3>
      <More
        about="hidden folders"
        lead={
          <>
            One per line, with everything inside: project admins can&apos;t browse to or type a path in them, though a symlink
            in a folder instances can write to still can, so don&apos;t allow those. <span>Now: {SOURCE[s.hidden_source]}.</span>
          </>
        }
      >
        <p>
          They don&apos;t see them in the folder browser or in the list of mounted filesystems. USB disks (
          <code>/dev/disk/by-id/usb-…</code>) are always offered. Like a project&apos;s <code>restricted.devices.disk.paths</code>{" "}
          in LXD, it&apos;s a check on the path as typed, which is why the symlink matters. The folder browser resolves links
          before it checks.
        </p>
      </More>
      <label className="field">
        Hidden folders
        <textarea rows={Math.max(8, paths.length + 1)} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      {bad.length > 0 && <p role="alert">Not absolute: {bad.join(", ")}</p>}
      {paths.length === 0 && <p role="alert">Nothing hidden: project admins with the right see every folder ordinary users can.</p>}
      <p className="actions">
        <button
          type="button"
          className="primary"
          disabled={!changed || bad.length > 0}
          onClick={() => save("Save hidden folders", { hidden_paths: paths })}
        >
          Save
        </button>
        <button type="button" onClick={() => setText(s.default_hidden.join("\n"))}>
          Built-in list
        </button>
        {s.hidden_source === "app" && (
          <button type="button" onClick={() => save("Hidden folders from the config file", { reset_hidden: true })}>
            Use the config file{s.config_hidden ? "" : " (it sets none: the built-in list)"}
          </button>
        )}
      </p>

      <h3>Folder browser</h3>
      <More
        label="How it works"
        lead={
          <>
            Lets people with the host-devices right browse a member&apos;s folders when adding a host path. Now:{" "}
            {s.browse ? "on" : "off"} ({SOURCE[s.browse_source]}).
          </>
        }
      >
        <p>
          LXD can&apos;t list a member&apos;s files, so the app keeps a small helper container on each member, in its own
          project, with the member&apos;s <code>/</code> mounted read-only. Helpers start when someone browses and stop after{" "}
          {s.browse_idle_minutes} idle minutes. They see only what an ordinary user on the member could (not{" "}
          <code>/root</code> or private home folders). Every listing is in the audit log. Switching it off deletes the helpers,
          their image and the project.
        </p>
        <p>
          Helpers have no network and aren&apos;t updated in place: one older than {s.browse_refresh_days} days is made again
          from the newest build of <code>{b?.image ?? "its image"}</code> the next time it starts. Rebuild helpers does it now
          for all of them, after a security fix you don&apos;t want to wait for.
        </p>
      </More>
      {b?.image_warning && <p role="alert">{b.image_warning}.</p>}
      {b?.error && <p role="alert">Helpers unavailable: {b.error}</p>}
      {b && !b.error && (
        <p>
          Project <code>{b.project}</code>:{" "}
          {!b.exists
            ? "not there."
            : !b.ours
              ? "exists but isn't the app's (no user.mcui.role=host-browser): choose another browse_project in the config file."
              : (b.helpers ?? []).length === 0
                ? "there, no helpers yet."
                : null}
        </p>
      )}
      {b && !b.error && (b.helpers ?? []).length > 0 && (
        <div className="scroll">
          <table aria-label="Browser helpers">
            <thead>
              <tr>
                <th>Member</th>
                <th>Status</th>
                <th>Made from</th>
                <th>Made</th>
              </tr>
            </thead>
            <tbody>
              {(b.helpers ?? []).map((h) => (
                <tr key={h.name}>
                  <td>{h.member}</td>
                  <td>{h.status.toLowerCase()}</td>
                  <td>{h.image || <span className="muted">unknown</span>}</td>
                  <td>
                    {h.created_at ? `${age(h.created_at)} ago` : "?"}
                    {h.stale && (
                      <span className="muted">
                        {h.status === "Running" ? " (made again after it stops)" : " (made again when next used)"}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="actions">
        {s.browse ? (
          <button type="button" className="danger" onClick={() => setOff(true)}>
            Switch off and remove the helpers
          </button>
        ) : (
          <button type="button" className="primary" onClick={() => save("Switch the folder browser on", { browse: true })}>
            Switch on
          </button>
        )}
        {b?.ours && (b.helpers ?? []).length > 0 && (
          <button type="button" onClick={() => setRebuild(true)}>
            Rebuild helpers
          </button>
        )}
        {s.browse_source === "app" && (
          <button type="button" onClick={() => save("Folder browser as in the config file", { reset_browse: true })}>
            Use the config file ({s.config_browse ? "on" : "off"})
          </button>
        )}
      </p>
      {rebuild && (
        <Confirm
          title="Rebuild the browser helpers?"
          confirmLabel="Rebuild"
          onCancel={() => setRebuild(false)}
          onConfirm={() => {
            setRebuild(false);
            void run("Rebuild the browser helpers", () => rebuildBrowserHelpers().then(() => undefined));
          }}
        >
          <p>
            The helpers and their image are deleted; each is made again from the image server&apos;s newest build the next time
            someone browses on its member (that needs the image server to be reachable). One in use right now is made again
            once it stops.
          </p>
        </Confirm>
      )}
      {off && (
        <Confirm
          title="Switch the folder browser off?"
          confirmLabel="Switch off"
          danger
          onCancel={() => setOff(false)}
          onConfirm={() => {
            setOff(false);
            save("Switch the folder browser off", { browse: false });
          }}
        >
          <p>
            The helper containers, their image and the project <code>{b?.project ?? "mcui-server"}</code> are deleted.
            Instances keep the host paths already attached.
          </p>
        </Confirm>
      )}
    </section>
  );
}

const REQUIRE: Record<Require2fa, string> = {
  off: "Nobody: each user chooses",
  admins: "Cluster admins",
  all: "Every local account",
};

/** Who must sign in with two-factor, and the break-glass account (D99). */
/** The name of this copy of the app (D100): sent with every message, shown in the tab. */
function General() {
  const { run, version } = useActions();
  const s = useApi(`general:${version}`, fetchGeneralSettings);
  return (
    <section aria-label="General">
      <h2 id="general">General</h2>
      {s.error && <p role="alert">{s.error}</p>}
      {s.data && <NameForm key={`${s.data.name}:${version}`} s={s.data} run={run} />}
    </section>
  );
}

function NameForm({ s, run }: { s: GeneralSettings; run: ReturnType<typeof useActions>["run"] }) {
  const [name, setName] = useState(s.name === s.default ? "" : s.name);
  const saved = s.name === s.default ? "" : s.name;
  // as the server keeps it: spaces folded, the default meaning none
  const folded = name.split(/\s+/).join(" ").trim();
  const unchanged = (folded === s.default ? "" : folded) === saved;
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        void run("Save the name", () =>
          updateGeneralSettings(name).then((r) => {
            setInstanceName(r.name);
          }),
        );
      }}
    >
      <label className="field">
        Name of this instance
        <input value={name} maxLength={60} placeholder={s.default} onChange={(e) => setName(e.target.value)} />
      </label>
      <p className="muted">
        Starts every alert sent out (chat, Telegram, ntfy, email; a field in webhooks) and shows in the header, the
        browser tab and on the sign-in page, which anyone who can reach the app sees. It tells you which cloud a
        message is about: useful with one copy per MicroCloud, or a channel shared with other bots. Empty:{" "}
        {s.default}.
      </p>
      <button type="submit" className="primary" disabled={unchanged}>
        Save
      </button>
    </form>
  );
}

function SignIn() {
  const { run, version } = useActions();
  const s = useApi(`sign-in:${version}`, fetchSignInSettings);
  return (
    <section aria-label="Sign-in">
      <h2 id="sign-in">Sign-in</h2>
      {s.error && <p role="alert">{s.error}</p>}
      {s.data && (
        <>
          <label className="field">
            Must sign in with two-factor (an authenticator app)
            <select
              value={s.data.require_2fa}
              onChange={(e) =>
                void run("Save sign-in settings", () =>
                  updateSignInSettings(e.target.value as Require2fa).then(() => undefined),
                )
              }
            >
              {(Object.keys(REQUIRE) as Require2fa[]).map((k) => (
                <option key={k} value={k}>
                  {REQUIRE[k]}
                </option>
              ))}
            </select>
          </label>
          <p className="muted">
            Someone who must and hasn&apos;t set it up is asked to at their next sign-in, before anything else.
            {s.data.without_2fa.length > 0 && ` Without it now: ${s.data.without_2fa.join(", ")}.`}
          </p>
          <p className="muted">
            Break-glass account: <strong>{s.data.break_glass ?? "none"}</strong>. The local cluster admin for when other
            sign-ins don&apos;t work: it can&apos;t be removed or demoted here, and each sign-in with it raises an alert. To
            make another admin the break-glass account, run <code>mcui user break-glass NAME</code> on the host.
          </p>
          <Providers />
          <PasswordSignIn s={s.data} />
        </>
      )}
    </section>
  );
}

const KIND_LABEL: Record<ProviderKind, string> = {
  google: "Google Workspace",
  entra: "Microsoft Entra ID",
  generic: "Another OpenID Connect provider",
};
const split = (v: string) =>
  v
    .split(/[\s,]+/)
    .map((x) => x.trim())
    .filter(Boolean);

/** Single sign-on providers (OIDC, D98). */
function Providers() {
  const { run, version } = useActions();
  const list = useApi(`oidc:${version}`, fetchOidcProviders);
  const [editing, setEditing] = useState<OidcProvider | "new" | null>(null);
  const [removing, setRemoving] = useState<OidcProvider | null>(null);
  return (
    <>
      <h3>Single sign-on (OpenID Connect)</h3>
      <More lead="People sign in with their organisation's account: Google Workspace, Microsoft Entra ID, or any OpenID Connect provider.">
        <p>
          Okta, Keycloak, Authentik and the like work too. Someone new arrives with no access, until a cluster admin gives them
          a role on Users. Their two-factor is the provider&apos;s.
          {list.data && (
            <>
              {" "}
              Each provider has its own redirect URI to register with it, shown in its form and below.
            </>
          )}
        </p>
      </More>
      {list.data?.warning && <p role="alert">{list.data.warning}.</p>}
      {list.error && <p role="alert">{list.error}</p>}
      {list.data && list.data.providers.length > 0 && (
        <ul aria-label="Sign-in providers">
          {list.data.providers.map((p) => (
            <li key={p.id}>
              <strong>{p.name}</strong> <span className="muted">({KIND_LABEL[p.kind]}{p.enabled ? "" : ", off"}; {p.users} people)</span>{" "}
              <code className="muted">{list.data?.redirect_uri}{p.slug}</code>{" "}
              <button type="button" onClick={() => setEditing(p)}>
                Edit
              </button>{" "}
              <button type="button" className="danger" onClick={() => setRemoving(p)}>
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}
      <p>
        <button type="button" onClick={() => setEditing("new")}>
          Add a sign-in provider
        </button>
      </p>
      {editing && (
        <ProviderDialog
          provider={editing === "new" ? null : editing}
          redirectBase={list.data?.redirect_uri ?? ""}
          onClose={() => setEditing(null)}
        />
      )}
      {removing && (
        <Confirm
          title={`Remove ${removing.name}?`}
          confirmLabel="Remove"
          danger
          onCancel={() => setRemoving(null)}
          onConfirm={() => {
            const p = removing;
            setRemoving(null);
            void run(`Remove sign-in provider ${p.name}`, () => deleteOidcProvider(p.id));
          }}
        >
          <p>
            Its {removing.users} people are signed out and can no longer sign in. Their accounts stay (with their roles),
            but adding the provider back gives them new, empty accounts: to stop sign-ins for a while, switch it off
            instead (Edit, then untick On).
          </p>
        </Confirm>
      )}
    </>
  );
}

const newSlug = () => {
  const b = new Uint8Array(8);
  crypto.getRandomValues(b);
  return Array.from(b, (x) => (x % 36).toString(36)).join("") + "x";
};

function ProviderDialog({
  provider,
  redirectBase,
  onClose,
}: {
  provider: OidcProvider | null;
  redirectBase: string;
  onClose: () => void;
}) {
  const [slug] = useState(() => provider?.slug ?? newSlug());
  const { run } = useActions();
  const [kind, setKind] = useState<ProviderKind>(provider?.kind ?? "google");
  const [name, setName] = useState(provider?.name ?? "");
  const [clientId, setClientId] = useState(provider?.client_id ?? "");
  const [secret, setSecret] = useState("");
  const [issuer, setIssuer] = useState(provider?.issuer ?? "");
  const [tenant, setTenant] = useState(provider?.tenant ?? "");
  const [domains, setDomains] = useState((provider?.domains ?? []).join(", "));
  const [emails, setEmails] = useState((provider?.emails ?? []).join(", "));
  const [anyone, setAnyone] = useState(provider?.anyone ?? false);
  const [enabled, setEnabled] = useState(provider?.enabled ?? true);
  const save = () =>
    void run(provider ? `Save ${name}` : `Add ${name}`, () =>
      saveOidcProvider(provider?.id ?? null, {
        name: name.trim(),
        kind,
        client_id: clientId.trim(),
        ...(secret ? { client_secret: secret } : {}),
        issuer: kind === "generic" ? issuer.trim() : "",
        tenant: kind === "entra" ? tenant.trim() : "",
        domains: kind === "entra" ? [] : split(domains),
        emails: kind === "entra" ? [] : split(emails),
        anyone: kind === "generic" && anyone,
        enabled,
        ...(provider ? {} : { slug }),
      }).then(() => undefined),
    ).then((ok) => ok && onClose());
  return (
    <Confirm title={provider ? `Edit ${provider.name}` : "Add a sign-in provider"} confirmLabel="Save" onCancel={onClose} onConfirm={save}>
      <div className="tall">
        <label className="field">
          Kind
          <select value={kind} disabled={!!provider} onChange={(e) => setKind(e.target.value as ProviderKind)}>
            {(Object.keys(KIND_LABEL) as ProviderKind[]).map((k) => (
              <option key={k} value={k}>
                {KIND_LABEL[k]}
              </option>
            ))}
          </select>
        </label>
        <p className="muted">
          Redirect URI to register with the provider: <code>{redirectBase + slug}</code>
        </p>
        <label className="field">
          Name (on the sign-in button)
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Example Ltd" />
        </label>
        {kind === "generic" && (
          <label className="field">
            Issuer URL (https://…, the one its discovery document names)
            <input value={issuer} onChange={(e) => setIssuer(e.target.value)} />
          </label>
        )}
        {kind === "entra" && (
          <label className="field">
            Tenant: your directory (tenant) ID, or its domain (not common or organizations)
            <input value={tenant} onChange={(e) => setTenant(e.target.value)} />
          </label>
        )}
        <label className="field">
          Client ID
          <input value={clientId} autoComplete="off" onChange={(e) => setClientId(e.target.value)} />
        </label>
        <label className="field">
          Client secret
          <input
            type="password"
            autoComplete="new-password"
            value={secret}
            placeholder={provider?.secret_set ? "saved: leave empty to keep" : ""}
            onChange={(e) => setSecret(e.target.value)}
          />
        </label>
        {kind !== "entra" && (
          <>
            <label className="field">
              {kind === "google" ? "Your Workspace's primary domain (Google's hd; people from it sign in)" : "Allowed email domains"}
              <input value={domains} onChange={(e) => setDomains(e.target.value)} placeholder="example.com" />
            </label>
            <label className="field">
              Or these addresses (comma-separated)
              <input value={emails} onChange={(e) => setEmails(e.target.value)} />
            </label>
          </>
        )}
        {kind === "entra" && <p className="muted">Anyone in that tenant may sign in; who gets access is up to you on Users.</p>}
        {kind === "generic" && (
          <label>
            <input type="checkbox" checked={anyone} onChange={(e) => setAnyone(e.target.checked)} /> Anyone the provider signs
            in (its own assignment of users to this app decides)
          </label>
        )}
        <label>
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> On
        </label>
      </div>
    </Confirm>
  );
}

/** Password sign-in off, but for the break-glass account and named local accounts. */
function PasswordSignIn({ s }: { s: SignInSettings }) {
  const { run } = useActions();
  const { user } = useAccess();
  const [users, setUsers] = useState((s.password_users ?? []).join(", "));
  const [confirm, setConfirm] = useState(false);
  const off = s.password_signin === "off";
  const named = split(users);
  const meLocked = !user.provider && !user.break_glass && !named.includes(user.username);
  return (
    <>
      <h3>Password sign-in</h3>
      <p className="muted">
        With single sign-on set up, passwords can be switched off: then only the break-glass account ({s.break_glass ?? "none"})
        and the local accounts named here sign in with one. Now: {off ? "off" : "on, for every local account"}.
      </p>
      <label className="field">
        Local accounts that still sign in with a password (comma-separated)
        <input value={users} onChange={(e) => setUsers(e.target.value)} />
      </label>
      <p className="actions">
        <button
          type="button"
          onClick={() => void run("Save password sign-in", () => updateSignInSettings({ password_users: split(users) }).then(() => undefined))}
        >
          Save the names
        </button>
        <button
          type="button"
          className={off ? "primary" : "danger"}
          onClick={() =>
            off
              ? void run("Password sign-in on", () => updateSignInSettings({ password_signin: "on" }).then(() => undefined))
              : setConfirm(true)
          }
        >
          {off ? "Switch password sign-in on" : "Switch password sign-in off"}
        </button>
      </p>
      {confirm && (
        <Confirm
          title="Switch password sign-in off?"
          confirmLabel="Switch off"
          danger
          onCancel={() => setConfirm(false)}
          onConfirm={() => {
            setConfirm(false);
            // the names as typed go with it, saved or not (D98 review)
            void run("Password sign-in off", () =>
              updateSignInSettings({ password_signin: "off", password_users: named }).then(() => undefined),
            );
          }}
        >
          <p>
            Only the break-glass account ({s.break_glass ?? "none"})
            {named.length ? ` and ${named.join(", ")}` : ""} will sign in with a password; every other local account is
            refused one.
          </p>
          {meLocked && (
            <p role="alert">
              That includes you ({user.username}): sign in through a provider next time, or add your name above first.
            </p>
          )}
        </Confirm>
      )}
    </>
  );
}

/** Kubernetes (beta, D105): off by default; can't go off while a cluster exists. */
function Kubernetes() {
  const { run, version } = useActions();
  const s = useApi(`settings:kubernetes:${version}`, fetchKubernetesSetting);
  const [busy, setBusy] = useState(false);
  const on = !!s.data?.enabled;
  const locked = on && (s.data?.clusters.length ?? 0) > 0;
  return (
    <section aria-label="Kubernetes">
      <h2 id="kubernetes">
        Kubernetes <span className="beta-badge">beta</span>
      </h2>
      {s.error && <p role="alert">{s.error}</p>}
      {s.data && (
        <>
          <label>
            <input
              type="checkbox"
              checked={on}
              disabled={locked || busy}
              aria-describedby={locked ? "kubernetes-beta kubernetes-locked" : "kubernetes-beta"}
              onChange={(e) => {
                const want = e.target.checked;
                setBusy(true);
                void run(want ? "Switch Kubernetes on" : "Switch Kubernetes off", () =>
                  updateKubernetesSetting(want).then((r) => setKubernetes(r.enabled)),
                ).finally(() => setBusy(false));
              }}
            />{" "}
            Kubernetes clusters (k3s) on MicroCloud VMs, for every project
          </label>
          <p className="muted" id="kubernetes-beta">
            Beta: supported, and reviewed and tested like the rest, but tried on real clusters less, so expect rough edges and say
            what you find. Off, it isn&apos;t in the menu and nothing of it runs; MicroCloud&apos;s instances, storage and networks are
            the same either way. Making a cluster still needs an unrestricted project.
          </p>
          <RestrictedHelp />
          {locked && (
            <p className="muted" id="kubernetes-locked">
              It can&apos;t be switched off while there are clusters (in {s.data.clusters.join(", ")}): delete them first.
            </p>
          )}
          {on && s.data.categories && <TemplateCategories categories={s.data.categories} />}
        </>
      )}
    </section>
  );
}

// the shortcuts' sets (D116): what each shows; everything else is hidden
const SETS: Record<string, string[]> = {
  Home: ["building-blocks", "productivity", "home-life", "media", "monitoring", "security", "network", "home-automation", "games"],
  Work: ["building-blocks", "websites", "productivity", "developer", "monitoring", "security", "communication"],
};

/** Which app template categories the gallery shows (D116): tidying, not access control. */
function TemplateCategories({ categories: loaded }: { categories: TemplateCategory[] }) {
  const { run } = useActions();
  const [busy, setBusy] = useState(false);
  // what the last save answered: the page's reload can lag behind it, and a quick second
  // click must build on the first, not undo it (review)
  const [saved, setSaved] = useState<TemplateCategory[] | null>(null);
  const categories = saved ?? loaded;
  const save = (what: string, hidden: string[]) => {
    setBusy(true);
    void run(what, () =>
      updateTemplateCategories(hidden).then((r) => {
        if (r.categories) setSaved(r.categories);
      }),
    ).finally(() => setBusy(false));
  };
  const hiddenNow = categories.filter((c) => c.hidden).map((c) => c.id);
  return (
    <fieldset>
      <legend>App template categories</legend>
      <p className="muted" id="template-categories-help">
        Which categories the Templates page shows, to keep a work cloud free of games or a home one free of developer tools. It only
        tidies the list: apps already deployed stay, and anyone who can deploy can still use a hidden template through the API.
      </p>
      <p className="actions">
        {Object.entries(SETS).map(([name, shown]) => (
          <button
            key={name}
            type="button"
            disabled={busy}
            onClick={() => save(`Show the ${name} categories`, categories.filter((c) => !shown.includes(c.id)).map((c) => c.id))}
          >
            {name}
          </button>
        ))}
        <button type="button" disabled={busy || hiddenNow.length === 0} onClick={() => save("Show every category", [])}>
          All
        </button>
      </p>
      {categories.map((c) => (
        <div key={c.id}>
        <label>
          <input
            type="checkbox"
            checked={!c.hidden}
            disabled={busy}
            aria-describedby="template-categories-help"
            onChange={(e) =>
              save(
                `${e.target.checked ? "Show" : "Hide"} ${c.name}`,
                e.target.checked ? hiddenNow.filter((h) => h !== c.id) : [...hiddenNow, c.id],
              )
            }
          />{" "}
          {c.name} <span className="muted">({c.templates === 1 ? "1 template" : `${c.templates} templates`})</span>
        </label>
        </div>
      ))}
    </fieldset>
  );
}

/** Ceph maintenance (beta, D111): off by default; can't go off while it has the balancer
 *  paused or an action stopped partway (off, there'd be no Undo). */
function CephMaintenance() {
  const { run, version } = useActions();
  const s = useApi(`settings:ceph-maintenance:${version}`, fetchCephMaintenanceSetting);
  const [busy, setBusy] = useState(false);
  const on = !!s.data?.enabled;
  const locked = on ? (s.data?.locked ?? "") : "";
  return (
    <section aria-label="Ceph maintenance">
      <h2 id="ceph-maintenance">
        Ceph maintenance <span className="beta-badge">beta</span>
      </h2>
      {s.error && <p role="alert">{s.error}</p>}
      {s.data && (
        <>
          <label>
            <input
              type="checkbox"
              checked={on}
              disabled={!!locked || busy}
              aria-describedby={locked ? "ceph-maintenance-beta ceph-maintenance-locked" : "ceph-maintenance-beta"}
              onChange={(e) => {
                const want = e.target.checked;
                setBusy(true);
                void run(want ? "Switch Ceph maintenance on" : "Switch Ceph maintenance off", () =>
                  updateCephMaintenanceSetting(want).then((r) => setCephMaintenance(r.enabled)),
                ).finally(() => setBusy(false));
              }}
            />{" "}
            Ceph&apos;s warnings explained, where the space goes, suggestions and alerts: a Health &amp; space tab on the Ceph page
          </label>
          <p className="muted" id="ceph-maintenance-beta">
            Beta: supported, and reviewed and tested like the rest, but tried on real clusters less, so expect rough edges and say
            what you find. It needs <code>ceph</code> on the server and a read-only key of its own; running suggestions from here
            needs a second key, so on its own this switch changes nothing in Ceph. Off, there&apos;s no tab and it reads nothing.
          </p>
          {locked && (
            <p className="muted" id="ceph-maintenance-locked">
              It can&apos;t be switched off now: {locked}.
            </p>
          )}
        </>
      )}
    </section>
  );
}

/** Disaster recovery (beta, D114): off by default; on only where LXD has replicators. It
 *  can go off at any time: LXD keeps copying, the app stops watching. */
function Replication() {
  const { run, version } = useActions();
  const s = useApi(`settings:replication:${version}`, fetchReplicationSetting);
  const [busy, setBusy] = useState(false);
  const on = !!s.data?.enabled;
  const unsupported = s.data?.supported === false && !on;
  return (
    <section aria-label="Disaster recovery">
      <h2 id="disaster-recovery">
        Disaster recovery <span className="beta-badge">beta</span>
      </h2>
      {s.error && <p role="alert">{s.error}</p>}
      {s.data && (
        <>
          <label>
            <input
              type="checkbox"
              checked={on}
              disabled={unsupported || busy}
              aria-describedby={unsupported ? "dr-beta dr-unsupported" : "dr-beta"}
              onChange={(e) => {
                const want = e.target.checked;
                setBusy(true);
                void run(want ? "Switch disaster recovery on" : "Switch disaster recovery off", () =>
                  updateReplicationSetting(want).then((r) => setReplication(r.enabled)),
                ).finally(() => setBusy(false));
              }}
            />{" "}
            Projects copied to a second MicroCloud: how fresh each copy is, whether the other side could take over, and alerts
          </label>
          <p className="muted" id="dr-beta">
            Beta: supported, and reviewed and tested like the rest, but tried on real clusters less. It shows what LXD&apos;s
            cluster links and replicators are doing; switching it on or off changes nothing in LXD.
          </p>
          {unsupported && (
            <p className="muted" id="dr-unsupported">
              Not available here: it needs LXD 6.10 or later (MicroCloud 3.4).
            </p>
          )}
        </>
      )}
    </section>
  );
}
