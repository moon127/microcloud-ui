import { useState, type ReactNode } from "react";
import DocLink from "../../DocLink";
import {
  addChannel,
  deleteChannel,
  fetchAlertRules,
  fetchChannels,
  fetchDeliveries,
  fetchNotifyKinds,
  fetchOAuthInfo,
  fetchProjects,
  findTelegramChats,
  startSignIn,
  testChannel,
  updateChannel,
  type NotifyChannel,
  type NotifyChannelIn,
  type NotifyKind,
  type NotifyKindSpec,
} from "../../api";
import { useActions } from "../../actions";
import Confirm from "../../Confirm";
import { useApi } from "../../useApi";
import { QrCode } from "../../TwoFactor";

// what each setting is called in the form, with where to find it
const FIELDS: Record<string, string> = {
  url: "Webhook URL",
  signing_secret: "Signing secret (optional): signs each message, header X-MCUI-Signature",
  token: "Bot token",
  chat_id: "Chat ID",
  server: "Server",
  topic: "Topic",
  username: "Username (optional)",
  password: "Password",
  host: "SMTP server",
  port: "Port",
  security: "Security",
  sender: "From address",
  to: "To (up to 10 addresses, comma-separated)",
  auth: "Sign-in",
  tenant: "Tenant (directory) ID, or its domain",
  client_id: "Client (application) ID",
  client_secret: "Client secret",
  token_url: "Token URL",
  scope: "Scope (optional; space-separated)",
};
const AUTH: Record<string, string> = {
  password: "Password, or none",
  microsoft: "Microsoft 365 (OAuth2, an app registration)",
  google: "Google (OAuth2, sign in through the app)",
  oauth2: "OAuth2 client credentials (any token endpoint)",
};
// the mail server that goes with a sign-in, filled in if none was typed
const AUTH_HOST: Record<string, string> = { microsoft: "smtp.office365.com", google: "smtp.gmail.com" };
const SECURITY: Record<string, string> = {
  starttls: "STARTTLS (usually port 587)",
  tls: "TLS (usually port 465)",
  none: "None: a relay on your network (usually port 25)",
};
const PORTS: Record<string, string> = { starttls: "587", tls: "465", none: "25" };
const NTFY_TOKEN = "Access token (optional)";
const HINT: Record<NotifyKind, ReactNode> = {
  slack: "In Slack: an app with Incoming Webhooks, added to the channel. Mattermost's incoming webhooks take the same.",
  discord: "In Discord: the channel's settings, Integrations, Webhooks, New Webhook, Copy Webhook URL.",
  teams: "In Teams: the channel's Workflows, \"Post to a channel when a webhook request is received\"; its URL.",
  webhook: (
    <>
      A JSON POST to any URL (its format: <DocLink page="ALERTS.md#setting-up-each-kind">Alerts</DocLink> in the guide).
    </>
  ),
  telegram: "Make a bot with @BotFather, write to it (or add it to a group), then Find chat.",
  ntfy: "Anyone who knows a topic on a public server can read it: keep the random topic, or use an access token.",
  smtp: (
    <>
      Your mail server, or a provider&apos;s SMTP service (the usual settings for Google, Microsoft 365 and others:{" "}
      <DocLink page="ALERTS.md#setting-up-each-kind">Alerts</DocLink> in the guide).
    </>
  ),
};
// what reaches a phone, so a channel for on-call can be chosen by it (D115 U3.16)
const PHONE: Record<NotifyKind, string> = {
  slack: "On a phone: a push from the Slack (or Mattermost) app, as its notification settings allow.",
  discord: "On a phone: a push from the Discord app, as the channel's notification settings allow.",
  teams: "On a phone: a push from the Teams app, as the channel's notification settings allow.",
  webhook: "On a phone: only what the receiving service does with it.",
  telegram: "On a phone: a push from the Telegram app.",
  ntfy: "On a phone: a push from the ntfy app (Android, iOS); critical alerts are sent at urgent priority.",
  smtp: "On a phone: only as your mail app notifies of new mail.",
};
const WHEN = (c: NotifyChannel) =>
  `${c.min_severity === "critical" ? "critical only" : c.min_severity === "info" ? "everything, info too" : "warnings and critical"}` +
  (c.reminder_hours > 0 ? `, reminders every ${c.reminder_hours} h` : "");
const time = (t: number) => new Date(t * 1000).toLocaleString();
const NAME = /^[\p{L}\p{N}_][\p{L}\p{N}_ .,()+'-]{0,63}$/u;

/** Where alerts are sent (D94): the cluster's channels (Settings), or a project's (its
 * page). A project's channels get only its alerts. */
export default function Notifications({ project }: { project?: string }) {
  const { run, version } = useActions();
  const kinds = useApi("notify:kinds", fetchNotifyKinds);
  const list = useApi(`notify:${project ?? ""}:${version}`, () => fetchChannels(project));
  const [editing, setEditing] = useState<NotifyChannel | "new" | null>(null);
  const [removing, setRemoving] = useState<NotifyChannel | null>(null);
  const [log, setLog] = useState<NotifyChannel | null>(null);
  const [tested, setTested] = useState<Record<number, string>>({});
  const test = async (c: NotifyChannel) => {
    setTested({ ...tested, [c.id]: "Sending…" });
    try {
      const r = await testChannel(project, c.id);
      setTested((t) => ({ ...t, [c.id]: r.ok ? "Sent: check it arrived" : `Failed: ${r.error}` }));
    } catch (e) {
      setTested((t) => ({ ...t, [c.id]: `Failed: ${(e as Error).message}` }));
    }
  };
  const signIn = async (c: NotifyChannel) => {
    try {
      const { url } = await startSignIn(project, c.id);
      window.location.assign(url); // to Google, then back to /oauth/callback
    } catch (e) {
      setTested((t) => ({ ...t, [c.id]: `Sign-in failed: ${(e as Error).message}` }));
    }
  };
  return (
    <section aria-label="Notifications">
      <h2 id="notifications">Notifications</h2>
      <p className="muted">
        {project
          ? `Alerts about project ${project} (its instances, limits and networks) sent to chat, Telegram, ntfy or email.`
          : "Alerts sent to chat, Telegram, ntfy or email. Projects can add their own channels for their alerts."}{" "}
        A channel gets an alert when it fires, when a warning turns critical and when it clears; critical alerts nobody
        has acknowledged are sent again. Secrets are never shown again once saved.
      </p>
      {list.error && <p role="alert">{list.error}</p>}
      {list.data && list.data.length === 0 && <p>No channels yet.</p>}
      {list.data && list.data.length > 0 && (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Channel</th>
                <th>Kind</th>
                {!project && <th>Project</th>}
                <th>Sends</th>
                <th>Last message</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {list.data.map((c) => (
                <tr key={c.id}>
                  <td>
                    {c.name} {!c.enabled && <span className="muted">(off)</span>}
                    {needsSignIn(c) && !c.secrets_set.includes("refresh_token") && (
                      <span className="muted"> (not signed in)</span>
                    )}
                  </td>
                  <td>{kinds.data?.[c.kind]?.label ?? c.kind}</td>
                  {!project && <td>{c.project ?? (c.projects.length ? `only ${c.projects.join(", ")}` : "all")}</td>}
                  <td>{WHEN(c)}</td>
                  <td>
                    {c.last ? (
                      c.last.status === "failed" ? (
                        <strong title={time(c.last.created_at)}>failed: {c.last.error}</strong>
                      ) : (
                        <span title={time(c.last.created_at)}>{c.last.status}</span>
                      )
                    ) : (
                      <span className="muted">none yet</span>
                    )}
                    {tested[c.id] && (
                      <div role="status" className="muted">
                        {tested[c.id]}
                      </div>
                    )}
                  </td>
                  <td>
                    <span className="actions">
                      {/* a project's channel is signed in to from its project's page */}
                      {needsSignIn(c) && (project !== undefined || c.project === null) && (
                        <button type="button" onClick={() => void signIn(c)}>
                          {c.secrets_set.includes("refresh_token") ? "Sign in again" : "Sign in"}
                        </button>
                      )}
                      <button type="button" onClick={() => void test(c)}>
                        Send test
                      </button>
                      <button type="button" onClick={() => setEditing(c)}>
                        Edit
                      </button>
                      <button type="button" onClick={() => setLog(c)}>
                        Log
                      </button>
                      <button type="button" className="danger" onClick={() => setRemoving(c)}>
                        Delete
                      </button>
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="actions">
        <button type="button" className="primary" disabled={!kinds.data} onClick={() => setEditing("new")}>
          Add channel
        </button>
      </p>
      {editing && kinds.data && (
        <ChannelDialog
          kinds={kinds.data}
          project={project}
          channel={editing === "new" ? undefined : editing}
          onClose={() => setEditing(null)}
        />
      )}
      {log && <DeliveryLog project={project} channel={log} onClose={() => setLog(null)} />}
      {removing && (
        <Confirm
          title={`Delete channel ${removing.name}?`}
          confirmLabel="Delete"
          danger
          onCancel={() => setRemoving(null)}
          onConfirm={() => {
            const c = removing;
            setRemoving(null);
            void run(`Delete channel ${c.name}`, () => deleteChannel(project, c.id));
          }}
        >
          <p>Messages waiting to be sent to it are dropped.</p>
        </Confirm>
      )}
    </section>
  );
}

const needsSignIn = (c: NotifyChannel) => c.kind === "smtp" && c.config.auth === "google";

const randomTopic = () => {
  const b = new Uint8Array(9);
  crypto.getRandomValues(b);
  return "mcui-" + Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
};

function ChannelDialog({
  kinds,
  project,
  channel,
  onClose,
}: {
  kinds: Record<NotifyKind, NotifyKindSpec>;
  project?: string;
  channel?: NotifyChannel;
  onClose: () => void;
}) {
  const { run } = useActions();
  const [kind, setKind] = useState<NotifyKind>(channel?.kind ?? "slack");
  const spec = kinds[kind];
  const [name, setName] = useState(channel?.name ?? "");
  const [enabled, setEnabled] = useState(channel?.enabled ?? true);
  const [minSeverity, setMinSeverity] = useState(channel?.min_severity ?? "warning");
  const [reminder, setReminder] = useState(String(channel?.reminder_hours ?? 4));
  const [config, setConfig] = useState<Record<string, string>>(
    // a channel saved before a setting existed gets its default (D96 review: an email
    // channel from before sign-ins would otherwise lose its password field)
    channel ? { ...spec.defaults, ...channel.config } : { ...spec.defaults, ...(kind === "ntfy" ? { topic: randomTopic() } : {}) },
  );
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [projects, setProjects] = useState<string[]>(channel?.projects ?? []);
  const [exclude, setExclude] = useState<string[]>(channel?.exclude_rules ?? []);
  // picked from lists, not typed (D115 U3.16); a saved name no list has still shows
  const projectList = useApi(`notify:projects:${!project}`, () => (project ? Promise.resolve([]) : fetchProjects()));
  const ruleList = useApi("alert-rules", fetchAlertRules);
  const [chats, setChats] = useState<{ id: string; type: string; name: string }[] | string | null>(null);
  const saved = new Set(channel?.secrets_set ?? []);
  const shown = (f: string) => {
    const w = spec.when?.[f];
    return !w || w.values.includes(config[w.field] ?? "");
  };
  const google = kind === "smtp" && config.auth === "google";
  const oauthInfo = useApi(`notify:oauth:${google}`, () => (google ? fetchOAuthInfo() : Promise.resolve(null)));
  const pickKind = (k: NotifyKind) => {
    setKind(k);
    setConfig({ ...kinds[k].defaults, ...(k === "ntfy" ? { topic: randomTopic() } : {}) });
    setSecrets({});
    setChats(null);
  };
  const label = (f: string) =>
    kind === "ntfy" && f === "token"
      ? NTFY_TOKEN
      : kind === "telegram" && f === "token"
        ? "Bot token (from @BotFather)"
        : kind === "smtp" && f === "password"
          ? "Password (with a username)"
          : kind === "ntfy" && f === "password"
            ? "Password (optional, with a username)"
            : kind === "ntfy" && f === "username"
              ? "Username (optional, with a password)"
          : kind === "smtp" && f === "username" && config.auth && config.auth !== "password"
            ? "Mailbox (the address it signs in as)"
          : (FIELDS[f] ?? f);
  // the usual port follows the security picked, unless a port of its own was typed
  const setChoice = (f: string, v: string) =>
    setConfig({
      ...config,
      [f]: v,
      ...(kind === "smtp" && f === "security" && Object.values(PORTS).includes(config.port ?? "") ? { port: PORTS[v] } : {}),
      ...(kind === "smtp" && f === "auth" && !config.host && AUTH_HOST[v] ? { host: AUTH_HOST[v] } : {}),
    });
  const missing = spec.required.filter((f) => !(config[f] || secrets[f] || (saved.has(f) && secrets[f] !== "")));
  const hours = Number(reminder);
  // as the server checks: a name that shows in other channels' messages, plain words only
  const problems = [
    ...(NAME.test(name.trim()) ? [] : ["a name (letters, digits, spaces and . , ( ) + ' - _)"]),
    ...missing.map((f) => label(f)),
    ...(Number.isFinite(hours) && hours >= 0 && hours <= 168 ? [] : ["reminder hours from 0 to 168"]),
  ];
  const valid = problems.length === 0;
  const save = () => {
    const body: NotifyChannelIn = {
      name: name.trim(),
      kind,
      enabled,
      min_severity: minSeverity,
      config: Object.fromEntries(
        spec.config.filter(shown).map((f) => [f, config[f] ?? ""]).filter(([, v]) => v !== ""),
      ),
      // only what was typed (or cleared): the rest stays as saved
      secrets: Object.fromEntries(
        Object.entries(secrets).filter(([f, v]) => shown(f) && (v !== "" || saved.has(f))),
      ),
      reminder_hours: hours,
      // a rule the server no longer has would refuse the save: dropped, as the list says (review)
      exclude_rules: ruleList.data ? exclude.filter((r) => ruleList.data!.some((x) => x.name === r)) : exclude,
      projects: project ? [] : projects,
    };
    // the dialog stays open until it's saved, so a refusal ("must use https") doesn't
    // lose what was typed
    void run(channel ? `Save channel ${body.name}` : `Add channel ${body.name}`, () =>
      (channel ? updateChannel(project, channel.id, body) : addChannel(project, body)).then(() => undefined),
    ).then((ok) => ok && onClose());
  };
  const findChats = async () => {
    setChats("Looking…");
    try {
      const found = await findTelegramChats(project, secrets.token ? { token: secrets.token } : { channel_id: channel?.id });
      setChats(found.length ? found : "None seen: write to the bot (or add it to the group) and try again.");
    } catch (e) {
      setChats((e as Error).message);
    }
  };
  return (
    <Confirm title={channel ? `Edit channel ${channel.name}` : "Add a notification channel"} confirmLabel="Save" onCancel={onClose} onConfirm={() => valid && save()}>
      <div className="tall">
        <label className="field">
          Kind
          <select value={kind} disabled={!!channel} onChange={(e) => pickKind(e.target.value as NotifyKind)}>
            {(Object.keys(kinds) as NotifyKind[]).map((k) => (
              <option key={k} value={k}>
                {kinds[k].label}
              </option>
            ))}
          </select>
        </label>
        <p className="muted">{HINT[kind]}</p>
        <p className="muted">{PHONE[kind]}</p>
        <label className="field">
          Name
          <input value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        {spec.config.filter(shown).map((f) =>
          spec.choices?.[f] ? (
            <label className="field" key={f}>
              {label(f)}
              <select value={config[f] ?? ""} onChange={(e) => setChoice(f, e.target.value)}>
                {/* a project's email must be encrypted: the server refuses None */}
                {spec.choices[f].filter((c) => !(project && kind === "smtp" && c === "none")).map((c) => (
                  <option key={c} value={c}>
                    {(f === "security" && SECURITY[c]) || (f === "auth" && AUTH[c]) || c}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <label className="field" key={f}>
              {label(f)}
              <span className="actions">
                <input
                  value={config[f] ?? ""}
                  autoComplete="off"
                  onChange={(e) => setConfig({ ...config, [f]: e.target.value })}
                />
                {kind === "ntfy" && f === "topic" && (
                  <button type="button" onClick={() => setConfig({ ...config, topic: randomTopic() })}>
                    Random
                  </button>
                )}
                {kind === "telegram" && f === "chat_id" && (
                  <button type="button" disabled={!secrets.token && !saved.has("token")} onClick={() => void findChats()}>
                    Find chat
                  </button>
                )}
              </span>
            </label>
          ),
        )}
        {kind === "telegram" && chats !== null && (
          <div role="status">
            {typeof chats === "string" ? (
              <p className="muted">{chats}</p>
            ) : (
              <ul aria-label="Chats the bot has seen">
                {chats.map((c) => (
                  <li key={c.id}>
                    <button type="button" onClick={() => setConfig({ ...config, chat_id: c.id })}>
                      Use {c.name || c.id}
                    </button>{" "}
                    <span className="muted">
                      {c.type} {c.id}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
        {google && (
          <p className="muted">
            In Google Cloud: an OAuth client of type Web application, with the Gmail API on and this redirect URI:{" "}
            <code>{oauthInfo.data?.redirect_uri ?? "…"}</code>. Save the channel, then Sign in on its row.
            {oauthInfo.data?.warning && <strong> {oauthInfo.data.warning}.</strong>}
          </p>
        )}
        {kind === "smtp" && config.auth === "microsoft" && (
          <p className="muted">
            An app registration with the SMTP.SendAsApp permission, its service principal allowed to send as the mailbox
            (the steps: <DocLink page="ALERTS.md#email-with-oauth2">Email with OAuth2</DocLink> in the guide).
          </p>
        )}
        {spec.secrets.filter(shown).map((f) => (
          <label className="field" key={f}>
            {label(f)}
            <span className="actions">
              <input
                type="password"
                // "off" is ignored for passwords: this stops the browser filling in the
                // user's own sign-in (and sending it to an ntfy server, D94 review)
                autoComplete="new-password"
                placeholder={saved.has(f) && secrets[f] === undefined ? "saved: leave empty to keep" : ""}
                value={secrets[f] ?? ""}
                onChange={(e) => setSecrets({ ...secrets, [f]: e.target.value })}
              />
              {saved.has(f) && !spec.required.includes(f) && (
                <button type="button" onClick={() => setSecrets({ ...secrets, [f]: "" })} disabled={secrets[f] === ""}>
                  {secrets[f] === "" ? "Will be removed" : "Remove"}
                </button>
              )}
            </span>
          </label>
        ))}
        {kind === "ntfy" && config.server && config.topic && <NtfySubscribe server={config.server} topic={config.topic} />}
        <label className="field">
          Send
          <select value={minSeverity} onChange={(e) => setMinSeverity(e.target.value as "info" | "warning" | "critical")}>
            <option value="info">Everything, info too (e.g. a new release available)</option>
            <option value="warning">Warnings and critical alerts</option>
            <option value="critical">Critical alerts only</option>
          </select>
        </label>
        <label className="field">
          Remind of unacknowledged critical alerts every (hours, 0 for never)
          <input type="number" className="narrow" min={0} max={168} value={reminder} onChange={(e) => setReminder(e.target.value)} />
        </label>
        {!project && (
          <CheckList
            legend="Only alerts about these projects: not cluster-wide ones such as a member down or Ceph (none ticked: every alert)"
            names={(projectList.data ?? []).map((p) => ({ name: p.name, description: p.description }))}
            value={projects}
            onChange={setProjects}
            error={projectList.error}
          />
        )}
        <CheckList
          legend={project ? "Leave out these rules (it gets only alerts about this project)" : "Leave out these rules"}
          names={ruleList.data ?? []}
          value={exclude}
          onChange={setExclude}
          error={ruleList.error}
          stale={ruleList.data ? "no longer a rule: dropped when you save" : undefined}
        />
        <label>
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> On
        </label>
        {problems.length > 0 && <p className="muted">Needed: {problems.join(", ")}</p>}
      </div>
    </Confirm>
  );
}

/** Ticked names from a list, with any saved name the list lacks kept (and shown). */
function CheckList({
  legend,
  names,
  value,
  onChange,
  error,
  stale,
}: {
  legend: string;
  names: { name: string; description?: string }[];
  value: string[];
  onChange: (v: string[]) => void;
  error: string | null;
  /** what to say of a saved name the list lacks */
  stale?: string;
}) {
  const all = [
    ...names,
    ...[...new Set(value)].filter((v) => !names.some((n) => n.name === v)).map((name) => ({ name, description: stale ?? "" })),
  ];
  return (
    <fieldset className="checklist">
      <legend>{legend}</legend>
      {error && <p className="muted">Couldn&apos;t load the list ({error}).</p>}
      <div className="checklist-items">
        {all.map((n) => (
          <label key={n.name}>
            <input
              type="checkbox"
              checked={value.includes(n.name)}
              onChange={(e) => onChange(e.target.checked ? [...value, n.name] : value.filter((v) => v !== n.name))}
            />{" "}
            {n.name}
            {n.description && <span className="muted"> — {n.description}</span>}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

/** Subscribing a phone to an ntfy topic: the topic's address, as a link and a QR code. */
function NtfySubscribe({ server, topic }: { server: string; topic: string }) {
  // only a topic the server would save, and an address a QR code holds (a long one threw: review)
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(topic) || server.length > 2000) return null;
  let url: string;
  let base: string;
  try {
    const u = new URL(encodeURIComponent(topic), server.endsWith("/") ? server : `${server}/`);
    // only a web address, and never a password typed into the server's address
    if (u.protocol !== "https:" && u.protocol !== "http:") return null;
    u.username = "";
    u.password = "";
    url = u.href;
    base = url.slice(0, url.length - encodeURIComponent(topic).length).replace(/\/$/, "");
  } catch {
    return null;
  }
  // from the parsed address, so https://NTFY.sh:443/ is ntfy.sh too (review)
  const own = base !== "https://ntfy.sh";
  return (
    <div className="ntfy-subscribe">
      <QrCode text={url} size={140} label={`QR code for ${url}`} />
      <p className="muted">
        To get these on a phone: install the ntfy app, tap <strong>+</strong> and type the topic <code>{topic}</code>
        {own && (
          <>
            , ticking <strong>Use another server</strong> and giving <code>{base}</code> (iPhones get pushes from your own server only if it sets
            upstream-base-url to https://ntfy.sh)
          </>
        )}
        . The link and code hold the topic&apos;s address, <a href={url} target="_blank" rel="noreferrer">{url}</a>, handy for checking it.
      </p>
    </div>
  );
}

function DeliveryLog({ project, channel, onClose }: { project?: string; channel: NotifyChannel; onClose: () => void }) {
  const log = useApi(`notify:log:${channel.id}`, () => fetchDeliveries(project, channel.id));
  return (
    <Confirm title={`Messages to ${channel.name}`} closeOnly onCancel={onClose}>
      {log.error && <p role="alert">{log.error}</p>}
      {log.data && log.data.length === 0 && <p>Nothing sent yet.</p>}
      {log.data && log.data.length > 0 && (
        <ul aria-label="Recent messages" className="tall">
          {log.data.map((d) => (
            <li key={d.id}>
              {time(d.created_at)}: <strong>{d.status}</strong>
              {d.attempts > 1 && ` after ${d.attempts} tries`}
              {d.error && <span>: {d.error}</span>}
              <div className="muted">{d.events.map((e) => `${e.event} ${e.severity}: ${e.title}`).join("; ")}</div>
            </li>
          ))}
        </ul>
      )}
    </Confirm>
  );
}
