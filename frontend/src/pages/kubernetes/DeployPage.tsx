import { useState, type KeyboardEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { useActions } from "../../actions";
import { useAccess } from "../../access";
import { useApi } from "../../useApi";
import {
  deployApp,
  editApp,
  fetchApp,
  fetchAddresses,
  fetchCluster,
  fetchApps,
  fetchStacks,
  fetchStackSecrets,
  setStackSecrets,
  type AppDetail,
  type AppForm,
  type AppSummary,
  type EnvVar,
  type NewApp,
  type Stack,
} from "./api";

const NAME = "[a-z]([a-z0-9\\-]{0,38}[a-z0-9])?";
const NAME_TITLE = "lower-case letters, digits and -, starting with a letter; at most 40";
// no leading zeros, as the server's check (review)
const OCTET = "(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])";
const IPV4 = `(${OCTET}\\.){3}${OCTET}`;
// as the server's: labels of at most 63, the last not all digits (an address isn't a name)
const HOST = "([a-z0-9]([a-z0-9\\-]{0,61}[a-z0-9])?\\.)+(?![0-9]+$)[a-z0-9]([a-z0-9\\-]{0,61}[a-z0-9])?";

/** Deploy an app into a stack (D102, K3a): an app and its database, say. */
export default function DeployPage() {
  const { project = "" } = useParams();
  return <FormPage project={project} />;
}

/** Edit an app (K3b): the same form, as a rolling update. */
export function EditPage() {
  const { project = "", stack = "", app = "" } = useParams();
  const detail = useApi(`k3s:edit:${project}:${stack}:${app}`, () => fetchApp(project, stack, app));
  if (detail.error) return <p role="alert">{detail.error}</p>;
  if (!detail.data) return <p role="status">Loading…</p>;
  if (!detail.data.form) return <p>{app} has no form to edit (it wasn&apos;t deployed here): use its YAML.</p>;
  return <FormPage project={project} editing={detail.data} />;
}

function FormPage({ project, editing }: { project: string; editing?: AppDetail }) {
  const access = useAccess();
  const { version } = useActions();
  const stacks = useApi(`k3s:stacks:${project}:${version}`, () => fetchStacks(project));
  const apps = useApi(`k3s:apps:${project}`, () => fetchApps(project));
  const q = encodeURIComponent(project);
  return (
    <>
      <h1>
        {editing ? `Edit ${editing.name}` : "Deploy an app"} <span className="beta-badge" title="Beta: supported, but tested live less than the rest">beta</span>
      </h1>
      <p>
        <Link to={`/kubernetes/${q}?tab=apps`}>Kubernetes in {project}</Link>
        {editing && (
          <>
            {" "}
            · <Link to={`/kubernetes/${q}/apps/${encodeURIComponent(editing.stack)}/${encodeURIComponent(editing.name)}`}>{editing.name}</Link>
          </>
        )}
      </p>
      {(stacks.error || apps.error) && <p role="alert">{stacks.error || apps.error}</p>}
      {!access.can(project, "manage") ? (
        <p>Deploying needs manage in {project}.</p>
      ) : (
        stacks.data && apps.data && <Form project={project} stacks={stacks.data.filter((s) => s.managed)} apps={apps.data} editing={editing} />
      )}
    </>
  );
}

interface Row {
  name: string;
  value: string;
  kind: "plain" | "secret" | "stack";
  /** a secret value already set (editing): empty keeps it */
  kept?: boolean;
}

type Vol = NonNullable<AppForm["volume"]>;

function rowsOf(d?: AppDetail): Row[] {
  if (!d?.form) return [];
  return [
    ...d.form.env.map((e): Row => (e.from_secret ? { name: e.name, value: e.from_secret, kind: "stack" } : { name: e.name, value: e.value, kind: "plain" })),
    ...d.form.secret_env.map((n): Row => ({ name: n, value: "", kind: "secret", kept: d.secret_keys_set.includes(n) })),
  ];
}

function Form({ project, stacks, apps, editing }: { project: string; stacks: Stack[]; apps: AppSummary[]; editing?: AppDetail }) {
  const { run, version } = useActions();
  const navigate = useNavigate();
  const f = editing?.form;
  const names = stacks.map((s) => s.name);
  const [stack, setStack] = useState(editing?.stack ?? names[0] ?? "");
  const [newStack, setNewStack] = useState(!editing && names.length === 0);
  const [newName, setNewName] = useState("");
  const [name, setName] = useState(editing?.name ?? "");
  const [image, setImage] = useState(f?.image ?? "");
  const [replicas, setReplicas] = useState(f?.replicas ?? 1);
  const [kind, setKind] = useState<NonNullable<AppForm["kind"]>>(f?.kind ?? "deployment");
  const sts = kind === "statefulset";
  // runs to the end, once or on a schedule (K5d): no replicas, ports or health check
  const batch = kind === "job" || kind === "cronjob";
  const [schedule, setSchedule] = useState(f?.schedule ?? "0 3 * * *");
  const [timeZone, setTimeZone] = useState(f?.time_zone ?? "");
  const [concurrency, setConcurrency] = useState<NonNullable<AppForm["concurrency"]>>(f?.concurrency ?? "forbid");
  const [retries, setRetries] = useState(f?.retries ?? 2);
  const [timeLimit, setTimeLimit] = useState(f?.timeout_minutes ?? 0);
  const [env, setEnv] = useState<Row[]>(rowsOf(editing));
  const [ports, setPorts] = useState<{ port: number; protocol: "TCP" | "UDP"; public: boolean; host: string }[]>(
    f?.ports.map((p) => ({ port: p.port, protocol: p.protocol, public: !!p.public, host: p.host ?? "" })) ?? [],
  );
  const [tls, setTls] = useState<NonNullable<AppForm["tls"]>>(f?.tls ?? "");
  const [cert, setCert] = useState({ cert: "", key: "" });
  const anyHost = !batch && ports.some((p) => p.host && p.protocol === "TCP" && !p.public);
  const [address, setAddress] = useState(f?.address ?? "");
  const anyPublic = !batch && ports.some((p) => p.public);
  const addrs = useApi(`k3s:addresses:${project}:${version}`, () => fetchAddresses(project)); // after a deploy, its own address isn't offered again
  // what the cluster's default certificate covers (K4b-3), for the HTTPS choice
  const clusterInfo = useApi(`k3s:cluster-zone:${project}`, () => fetchCluster(project));
  const defaultZone = clusterInfo.data?.cluster?.default_zone ?? "";
  const [vol, setVol] = useState<Vol | null>(f?.volume ? { ...f.volume, claim: f.volume.claim ?? "" } : null);
  const localPool = clusterInfo.data?.cluster?.local_pool ?? "";
  const [files, setFiles] = useState(f?.files ?? []);
  const [mounts, setMounts] = useState(f?.mounts ?? []);
  const [cpu, setCpu] = useState(f?.cpu ?? "");
  const [memory, setMemory] = useState(f?.memory ?? "");
  // a check stored before "restart" was asked for kept restarting: shown and sent as such
  const [check, setCheck] = useState(f?.check ? { ...f.check, restart: f.check.restart ?? true } : null);
  const [command, setCommand] = useState(f?.command.join("\n") ?? "");
  const [args, setArgs] = useState(f?.args.join("\n") ?? "");
  const [pull, setPull] = useState<NonNullable<AppForm["pull"]>>(f?.pull ?? "");
  const [registry, setRegistry] = useState(f?.registry ?? "");
  const [regUser, setRegUser] = useState("");
  const [regPass, setRegPass] = useState("");
  const secrets = useApi(`k3s:stack-secrets:${project}:${stack}:${version}`, () =>
    stack && !newStack ? fetchStackSecrets(project, stack) : Promise.resolve({ keys: [] as string[] }),
  );
  const [newSecret, setNewSecret] = useState({ key: "", value: "" });
  const [problems, setProblems] = useState<string[]>([]);
  // the stack's apps others can reach: those with a port (a Service by their name)
  const others = apps.filter((a) => a.stack === stack && a.managed && a.ports.length > 0 && a.name !== editing?.name);
  // claims no app uses, and the one it has (one app per claim, D102 review)
  const here = stacks.find((s) => s.name === stack);
  const claims = [...new Set([...(here?.free_claims ?? here?.claims ?? []), ...(f?.volume?.claim ? [f.volume.claim] : [])])];
  const newRegistry = registry.trim() !== (f?.registry ?? "");
  const stackOk = new RegExp(`^${NAME}$`).test(stack);
  // one writer per volume (RBD, local): a Deployment's replicas would share it
  const oneWriter = !sts && !!vol && !vol.claim && vol.storage_class !== "cephfs";
  const hadVolume = !!f?.volume && !f.volume.claim;

  const setSecret = () => {
    if (!newSecret.key || !newSecret.value) return;
    // a new stack is made by its first secret, so it can be picked below (D102 review)
    void run(`Set stack secret ${newSecret.key}`, () =>
      setStackSecrets(project, stack, { [newSecret.key]: newSecret.value }).then(() => {
        setNewSecret({ key: "", value: "" });
        if (newStack) setNewStack(false);
      }),
    );
  };
  // Enter in a stack secret's fields sets it; it mustn't deploy the app (D102 review)
  const onSecretKey = (e: KeyboardEvent) => {
    if (e.key === "Enter") {
      e.preventDefault();
      setSecret();
    }
  };

  const setRow = (i: number, patch: Partial<Row>) => setEnv(env.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const lines = (text: string) => text.split("\n").map((l) => l.trim()).filter(Boolean);

  const submit = () => {
    const body: NewApp = {
      stack,
      name,
      image,
      replicas: batch ? 1 : oneWriter ? Math.min(replicas, 1) : replicas,
      env: env
        .filter((r) => r.kind !== "secret" && r.name)
        .map((r): EnvVar => (r.kind === "stack" ? { name: r.name, value: "", from_secret: r.value } : { name: r.name, value: r.value, from_secret: "" })),
      secret_env: Object.fromEntries(env.filter((r) => r.kind === "secret" && r.name).map((r) => [r.name, r.value])),
      // a host name only where it's shown: TCP, not on a MicroCloud address
      ports: batch ? [] : ports.map((p) => ({ ...p, host: p.protocol === "TCP" && !p.public ? p.host : "", name: "" })),
      address: anyPublic ? address.trim() : "",
      // kept as it was when editing: an app's kind doesn't change (review)
      kind: editing || batch ? kind : vol ? kind : "deployment",
      // a job's (K5d); a paused schedule stays paused (Pause and Resume are on its page)
      ...(batch ? { retries, timeout_minutes: timeLimit } : {}),
      ...(kind === "cronjob" ? { schedule: schedule.trim(), time_zone: timeZone.trim(), concurrency, suspend: !!f?.suspend } : {}),
      tls: anyHost ? tls : "",
      tls_cert: anyHost && tls === "upload" ? cert.cert : "",
      tls_key: anyHost && tls === "upload" ? cert.key : "",
      volume: vol,
      files: files.filter((x) => x.path),
      mounts: mounts.filter((m) => m.claim && m.mount_path),
      ...(f?.template ? { template: f.template } : {}),
      cpu,
      memory,
      command: lines(command),
      args: lines(args),
      check: batch ? null : check,
      pull,
      registry: registry.trim(),
      registry_username: regUser,
      registry_password: regPass,
    };
    const page = `/kubernetes/${encodeURIComponent(project)}/apps/${encodeURIComponent(stack)}/${encodeURIComponent(name)}`;
    if (editing) void run(`Update ${name}`, () => editApp(project, stack, name, body).then((r) => navigate(page, { state: { notes: r.notes } })));
    else void run(`Deploy ${name} into ${stack}`, () => deployApp(project, body).then(() => navigate(page)));
  };

  return (
    <form
      aria-label={editing ? `Edit ${editing.name}` : "Deploy an app"}
      onInput={() => problems.length && setProblems([])}
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      {editing ? (
        <p className="muted">
          In stack {stack}.{" "}
          {kind === "job"
            ? "Saving runs it again with the new form: its last run (and its logs) goes."
            : kind === "cronjob"
              ? "Saving changes its next runs; one running carries on as it was."
              : "Saving updates it in place: pods are replaced one by one (all at once with a ceph volume)."}{" "}
          A secret value left empty keeps the one set.
        </p>
      ) : (
        <fieldset>
          <legend>Stack</legend>
          <p className="muted">
            A stack groups related apps, like a Compose project: each reaches the others by name (<code>db:5432</code>). Apps deploy only into
            stacks made here, where Pod Security (baseline) applies.
          </p>
          {names.length > 0 && (
            <label>
              <input type="radio" name="stack-kind" checked={!newStack} onChange={() => (setNewStack(false), setStack(names[0]))} /> An existing one{" "}
              <select aria-label="Stack" value={newStack ? "" : stack} disabled={newStack} onChange={(e) => setStack(e.target.value)}>
                {names.map((s) => (
                  <option key={s}>{s}</option>
                ))}
              </select>
            </label>
          )}
          <label>
            <input type="radio" name="stack-kind" checked={newStack} onChange={() => (setNewStack(true), setStack(newName))} /> A new one, named{" "}
            <input
              aria-label="New stack"
              value={newName}
              placeholder="e.g. monitoring"
              required={newStack}
              pattern={newStack ? NAME : undefined}
              title={NAME_TITLE}
              onChange={(e) => {
                // typing a name chooses a new stack: a disabled box was too easy to miss
                // (owner, 2026-11-29)
                setNewName(e.target.value);
                setNewStack(true);
                setStack(e.target.value);
              }}
            />
          </label>
        </fieldset>
      )}
      {!editing && (
        <label className="field">
          Name
          <input value={name} required pattern={NAME} title={NAME_TITLE} maxLength={40} placeholder="e.g. web or db" onChange={(e) => setName(e.target.value)} />
        </label>
      )}
      <label className="field">
        It runs
        <select
          value={batch ? kind : "app"}
          disabled={!!editing}
          onChange={(e) => {
            const v = e.target.value;
            setKind(v === "job" || v === "cronjob" ? v : vol && sts ? "statefulset" : "deployment");
          }}
        >
          <option value="app">All the time: an app, started again if it stops</option>
          <option value="job">Once, to the end: a job (a migration, an import)</option>
          <option value="cronjob">On a schedule: a scheduled job (a backup, a clean-up)</option>
        </select>
      </label>
      <label className="field">
        Image
        <input value={image} required placeholder="e.g. postgres:17 or ghcr.io/org/app:1.4" onChange={(e) => setImage(e.target.value.trim())} />
      </label>
      {!batch && (
        <label className="field">
          Replicas
          <input type="number" min={0} max={oneWriter ? 1 : 20} value={replicas} onChange={(e) => setReplicas(Number(e.target.value))} />
        </label>
      )}
      {kind === "cronjob" && (
        <fieldset>
          <legend>Schedule</legend>
          <label className="field">
            When (cron: minute hour day-of-month month day-of-week)
            <input value={schedule} required placeholder="0 3 * * *" onChange={(e) => setSchedule(e.target.value)} />
          </label>
          <p className="muted">
            For example <code>0 3 * * *</code> daily at 03:00, <code>*/15 * * * *</code> every 15 minutes, <code>0 4 * * 0</code> Sundays at
            04:00, or <code>@hourly</code>, <code>@daily</code>, <code>@weekly</code>.
          </p>
          <label className="field">
            Time zone (empty: UTC)
            <input value={timeZone} placeholder="e.g. Europe/London" onChange={(e) => setTimeZone(e.target.value.trim())} />
          </label>
          <label className="field">
            When a run is due and the last is still going
            <select value={concurrency} onChange={(e) => setConcurrency(e.target.value as NonNullable<AppForm["concurrency"]>)}>
              <option value="forbid">Skip the new run</option>
              <option value="replace">Stop the last and start the new</option>
              <option value="allow">Run both</option>
            </select>
          </label>
        </fieldset>
      )}
      {batch && (
        <p className="actions">
          <label>
            Retries of a failed run{" "}
            <input type="number" min={0} max={10} className="narrow" value={retries} onChange={(e) => setRetries(Number(e.target.value))} />
          </label>
          <label>
            Time limit, minutes (0: none){" "}
            <input type="number" min={0} max={10080} className="narrow" value={timeLimit} onChange={(e) => setTimeLimit(Number(e.target.value))} />
          </label>
        </p>
      )}
      {batch && (
        <p className="muted">
          A run is a pod that runs its command to the end; a failure (a non-zero exit) is tried again in a new pod. Each run&apos;s pods and logs
          are kept{kind === "cronjob" ? " (the last three that succeeded and three that failed)" : " until it's run again"}.
        </p>
      )}

      <fieldset>
        <legend>Environment</legend>
        {env.map((r, i) => (
          <p className="actions" key={i}>
            <input aria-label={`Variable ${i + 1} name`} value={r.name} placeholder="NAME" onChange={(e) => setRow(i, { name: e.target.value })} />
            <select
              aria-label={`Variable ${i + 1} kind`}
              value={r.kind}
              onChange={(e) => {
                const kind = e.target.value as Row["kind"];
                // back to secret: still set on the server (D102 review)
                setRow(i, { kind, value: "", kept: kind === "secret" && !!editing?.secret_keys_set.includes(r.name) });
              }}
            >
              <option value="plain">value</option>
              <option value="secret">secret value (write-only)</option>
              <option value="stack">from the stack&apos;s secrets</option>
            </select>
            {r.kind === "stack" ? (
              <select aria-label={`Variable ${i + 1} stack secret`} value={r.value} required onChange={(e) => setRow(i, { value: e.target.value })}>
                <option value="">a stack secret…</option>
                {[...new Set([...(secrets.data?.keys ?? []), ...(r.value ? [r.value] : [])])].map((k) => (
                  <option key={k}>{k}</option>
                ))}
              </select>
            ) : (
              <input
                aria-label={`Variable ${i + 1} value`}
                type={r.kind === "secret" ? "password" : "text"}
                autoComplete="off"
                placeholder={r.kept ? "set: empty keeps it" : undefined}
                required={r.kind === "secret" && !r.kept}
                value={r.value}
                onChange={(e) => setRow(i, { value: e.target.value })}
              />
            )}
            {r.kind === "plain" && others.length > 0 && (
              <select aria-label={`Variable ${i + 1} another app`} value="" onChange={(e) => e.target.value && setRow(i, { value: e.target.value })}>
                <option value="">another app&apos;s address…</option>
                {others.map((o) => (
                  <option key={o.name} value={`${o.name}:${o.ports[0]}`}>
                    {o.name}:{o.ports[0]}
                  </option>
                ))}
              </select>
            )}
            <button type="button" className="link" onClick={() => setEnv(env.filter((_, j) => j !== i))}>
              Remove
            </button>
          </p>
        ))}
        <p className="actions">
          <button type="button" onClick={() => setEnv([...env, { name: "", value: "", kind: "plain" }])}>
            Add a variable
          </button>
        </p>
        {stackOk && (
          <div className="actions">
            <span className="muted">Stack secrets{secrets.data?.keys.length ? `: ${secrets.data.keys.join(", ")}` : ": none yet"}.</span>
            {secrets.error && <span role="alert">{secrets.error}</span>}
            <input aria-label="New stack secret name" placeholder="e.g. db-password" value={newSecret.key} onKeyDown={onSecretKey} onChange={(e) => setNewSecret({ ...newSecret, key: e.target.value })} />
            <input
              aria-label="New stack secret value"
              type="password"
              autoComplete="off"
              value={newSecret.value}
              onKeyDown={onSecretKey}
              onChange={(e) => setNewSecret({ ...newSecret, value: e.target.value })}
            />
            <button type="button" disabled={!newSecret.key || !newSecret.value} onClick={setSecret}>
              Set
            </button>
          </div>
        )}
      </fieldset>

      {!batch && (
      <fieldset>
        <legend>Ports (reached in the stack by the app&apos;s name)</legend>
        {ports.map((p, i) => (
          <p className="actions" key={i}>
            <input aria-label={`Port ${i + 1}`} type="number" min={1} max={65535} className="narrow" value={p.port} onChange={(e) => setPorts(ports.map((q, j) => (j === i ? { ...q, port: Number(e.target.value) } : q)))} />
            <select aria-label={`Port ${i + 1} protocol`} value={p.protocol} onChange={(e) => setPorts(ports.map((q, j) => (j === i ? { ...q, protocol: e.target.value as "TCP" | "UDP" } : q)))}>
              <option>TCP</option>
              <option>UDP</option>
            </select>
            <label>
              <input
                type="checkbox"
                aria-label={`Port ${i + 1} on a MicroCloud address`}
                checked={p.public}
                onChange={(e) => setPorts(ports.map((q, j) => (j === i ? { ...q, public: e.target.checked } : q)))}
              />{" "}
              On a MicroCloud address
            </label>
            {p.protocol === "TCP" && !p.public && (
              <input
                aria-label={`Port ${i + 1} host name`}
                value={p.host}
                pattern={HOST}
                title="a host name through the cluster's web address, e.g. wiki.lab.internal"
                placeholder="or a host name, e.g. wiki.lab.internal"
                onChange={(e) => setPorts(ports.map((q, j) => (j === i ? { ...q, host: e.target.value.trim().toLowerCase() } : q)))}
              />
            )}
            <button type="button" className="link" onClick={() => setPorts(ports.filter((_, j) => j !== i))}>
              Remove
            </button>
          </p>
        ))}
        <p className="actions">
          <button type="button" onClick={() => setPorts([...ports, { port: 80, protocol: "TCP", public: false, host: "" }])}>
            Add a port
          </button>
        </p>
        {anyPublic && (
          <label className="field">
            {editing
              ? "The address (optional; empty: keep the one it has, or the next free one)"
              : `The address (optional; empty: the next free one of the cluster's services pool${addrs.data?.next ? `, ${addrs.data.next}` : ""})`}
            <input
              value={address}
              inputMode="decimal"
              pattern={IPV4}
              title="an IPv4 address in the cluster's services pool"
              placeholder={addrs.data?.next ?? "e.g. 203.0.113.20"}
              onChange={(e) => setAddress(e.target.value)}
            />
          </label>
        )}
        {anyPublic && addrs.data && !addrs.data.next && !address && (
          <p className="muted" role="note">
            No free address yet: {addrs.data.why}. It deploys anyway; its address comes once a pool has one.
          </p>
        )}
        {anyHost && (
          <>
            <label className="field">
              HTTPS for its host names
              <select value={tls} onChange={(e) => setTls(e.target.value as NonNullable<AppForm["tls"]>)}>
                <option value="">None: plain http</option>
                <option value="cluster">The cluster&apos;s CA (names under its domain)</option>
                <option value="upload">A certificate of mine</option>
                <option value="letsencrypt">Let&apos;s Encrypt (set up on the cluster&apos;s page)</option>
                <option value="default" disabled={!defaultZone && tls !== "default"}>
                  {defaultZone ? `The cluster's wildcard certificate (*.${defaultZone})` : "The cluster's wildcard certificate (none yet)"}
                </option>
              </select>
            </label>
            <p className="muted">
              Host names go through the cluster&apos;s web address (on its page): point them at it in your DNS. With HTTPS, http is sent on to
              https.
            </p>
            {tls === "upload" && (
              <>
                <label className="field">
                  Certificate (PEM, the chain after it){editing && f?.tls === "upload" ? " (set: empty keeps it)" : ""}
                  <textarea
                    rows={4}
                    autoComplete="off"
                    value={cert.cert}
                    required={!(editing && f?.tls === "upload") || !!cert.key}
                    placeholder="-----BEGIN CERTIFICATE-----"
                    onChange={(e) => setCert({ ...cert, cert: e.target.value })}
                  />
                </label>
                <label className="field">
                  Its private key (PEM; write-only)
                  <textarea
                    rows={4}
                    autoComplete="off"
                    value={cert.key}
                    required={!(editing && f?.tls === "upload") || !!cert.cert}
                    placeholder="-----BEGIN PRIVATE KEY-----"
                    onChange={(e) => setCert({ ...cert, key: e.target.value })}
                  />
                </label>
              </>
            )}
          </>
        )}
      </fieldset>
      )}

      <fieldset>
        <legend>Volume</legend>
        <label>
          <input
            type="checkbox"
            checked={!!vol}
            disabled={editing && sts} // its volumes come from its template (review)
            onChange={(e) =>
              // ticked again while editing: the volume it had (D102 review)
              {
                const v = e.target.checked ? (f?.volume ? { ...f.volume, claim: f.volume.claim ?? "" } : { size_gib: 5, mount_path: "/data", storage_class: "ceph" as const, claim: "" }) : null;
                setVol(v);
                if (!v && !editing && sts) setKind("deployment"); // a volume each needs a volume
                if (v && !v.claim && v.storage_class !== "cephfs" && !sts) setReplicas((r) => Math.min(r, 1)); // one writer
              }
            }
          />{" "}
          Keep data on a volume
        </label>
        {vol && !vol.claim && !editing && !batch && (
          <label>
            <input
              type="checkbox"
              checked={sts}
              onChange={(e) => {
                setKind(e.target.checked ? "statefulset" : "deployment");
                if (!e.target.checked && vol.storage_class !== "cephfs") setReplicas((r) => Math.min(r, 1));
              }}
            />{" "}
            A volume for each replica (a StatefulSet)
          </label>
        )}
        {vol && (
          <p className="actions">
            {claims.length > 0 && !hadVolume && !sts && (
              <select aria-label="Volume source" value={vol.claim} onChange={(e) => setVol({ ...vol, claim: e.target.value })}>
                <option value="">a new volume</option>
                {claims.map((c) => (
                  <option key={c} value={c}>
                    existing claim {c}
                  </option>
                ))}
              </select>
            )}
            {!vol.claim && (
              <>
                <label>
                  Size (GiB){" "}
                  <input
                    type="number"
                    min={hadVolume ? f!.volume!.size_gib : 1}
                    disabled={editing && sts}
                    max={4096}
                    className="narrow"
                    value={vol.size_gib}
                    onChange={(e) => setVol({ ...vol, size_gib: Number(e.target.value) })}
                  />
                </label>
                <label>
                  On{" "}
                  <select
                    value={vol.storage_class}
                    disabled={hadVolume}
                    onChange={(e) => {
                      const c = e.target.value as Vol["storage_class"];
                      setVol({ ...vol, storage_class: c });
                      if (c !== "cephfs" && !sts) setReplicas((r) => Math.min(r, 1)); // one writer
                    }}
                  >
                    <option value="ceph">ceph (replicated, one writer: a database)</option>
                    <option value="cephfs">cephfs (replicated, shared by replicas)</option>
                    {(localPool || vol.storage_class === "local") && <option value="local">local (one copy, on the node&apos;s member)</option>}
                  </select>
                </label>
              </>
            )}
            <label>
              Mounted at <input value={vol.mount_path} required onChange={(e) => setVol({ ...vol, mount_path: e.target.value })} />
            </label>
          </p>
        )}
        {vol?.seed && (
          // its first files came from another claim (D116): mounted until it's let go of
          <p>
            <label>
              <input type="checkbox" checked onChange={() => setVol({ ...vol, seed: "" })} /> Keep mounting {vol.seed}, which this
              volume&apos;s first files were copied from
            </label>
            <br />
            <span className="muted">
              Copied once, before the app first started. Untick it once the app has started, so it no longer needs {vol.seed} (a share
              can then be removed, and the app starts while the NAS is away).
            </span>
          </p>
        )}
        {oneWriter && <p className="muted">One replica at a time, replaced rather than rolled (the volume has one writer).</p>}
        {sts && vol && (
          <p className="muted">
            Each replica gets its own volume ({`data-${name || "app"}-0`}, {`data-${name || "app"}-1`}…) and its own name in the stack (
            {`${name || "app"}-0.${name || "app"}-peers`}); replicas start in order and are spread evenly over the nodes; {name || "app"} reaches
            any ready one. The app itself must copy data between replicas, as databases with replication do. Volumes are kept when replicas are
            scaled down.
          </p>
        )}
        {vol?.storage_class === "local" && (
          <p className="muted">
            Local volumes keep one copy, on the member running the node: fast, but a replica stays on its node; while that member is evacuated,
            the node (and every pod on it) is stopped, not moved; its data is lost with the member or the node. Use them for databases that
            replicate themselves.
          </p>
        )}
        {editing && sts && <p className="muted">A StatefulSet&apos;s volumes keep their size and class here; grow each claim on its own.</p>}
        {editing && <p className="muted">A volume can grow, not shrink. Taken out, it&apos;s kept until the app is deleted.</p>}
        {mounts.map((m, i) => (
          <p className="actions" key={i}>
            <select aria-label={`Other claim ${i + 1}`} value={m.claim} onChange={(e) => setMounts(mounts.map((x, j) => (j === i ? { ...x, claim: e.target.value } : x)))}>
              <option value="">choose a claim</option>
              {[...new Set([...(here?.claims ?? []), ...(m.claim ? [m.claim] : [])])]
                .filter((c) => c !== vol?.claim && c !== `${name}-data`)
                .map((c) => (
                  <option key={c}>{c}</option>
                ))}
            </select>
            <label>
              at <input aria-label={`Other claim ${i + 1} path`} value={m.mount_path} placeholder="/media" onChange={(e) => setMounts(mounts.map((x, j) => (j === i ? { ...x, mount_path: e.target.value } : x)))} />
            </label>
            <label>
              <input type="checkbox" checked={m.read_only} onChange={(e) => setMounts(mounts.map((x, j) => (j === i ? { ...x, read_only: e.target.checked } : x)))} /> read-only
            </label>
            <button type="button" aria-label={`Remove other claim ${i + 1}`} onClick={() => setMounts(mounts.filter((_, j) => j !== i))}>
              Remove
            </button>
          </p>
        ))}
        <p className="actions">
          <button type="button" disabled={mounts.length >= 8} onClick={() => setMounts([...mounts, { claim: "", mount_path: "", read_only: true }])}>
            Also mount another claim
          </button>
        </p>
        {mounts.length > 0 && (
          <p className="muted">Another claim of the stack: a network share (any number of apps), or a claim kept from an app deleted earlier.</p>
        )}
      </fieldset>

      <fieldset>
        <legend>Config files (optional)</legend>
        <p className="muted">Not secret: anyone who can see the project can read them. Put passwords in secret values or stack secrets.</p>
        {files.map((x, i) => (
          <div key={i}>
            <p className="actions">
              <input
                aria-label={`File ${i + 1} path`}
                value={x.path}
                required
                placeholder="/etc/app/config.toml"
                pattern="/.*[^\/]"
                title="a file's full path"
                onChange={(e) => setFiles(files.map((y, j) => (j === i ? { ...y, path: e.target.value } : y)))}
              />
              <button type="button" className="link" onClick={() => setFiles(files.filter((_, j) => j !== i))}>
                Remove
              </button>
            </p>
            <textarea aria-label={`File ${i + 1} content`} rows={4} value={x.content} onChange={(e) => setFiles(files.map((y, j) => (j === i ? { ...y, content: e.target.value } : y)))} />
          </div>
        ))}
        <p className="actions">
          <button type="button" onClick={() => setFiles([...files, { path: "", content: "" }])}>
            Add a file
          </button>
        </p>
      </fieldset>

      <fieldset>
        <legend>Resources (optional)</legend>
        <p className="actions">
          <label>
            CPU <input className="narrow" value={cpu} placeholder="500m" onChange={(e) => setCpu(e.target.value.trim())} />
          </label>
          <label>
            Memory <input className="narrow" value={memory} placeholder="256Mi" onChange={(e) => setMemory(e.target.value.trim())} />
          </label>
        </p>
      </fieldset>

      {!batch && (
      <fieldset>
        <legend>Health check (optional)</legend>
        <select
          aria-label="Health check"
          value={check?.kind ?? ""}
          onChange={(e) =>
            setCheck(e.target.value ? { kind: e.target.value as "http" | "tcp", port: ports[0]?.port ?? 80, path: "/", restart: check?.restart ?? false } : null)
          }
        >
          <option value="">none</option>
          <option value="http">HTTP</option>
          <option value="tcp">TCP</option>
        </select>
        {check && (
          <>
            {" "}
            <input aria-label="Health check port" type="number" min={1} max={65535} className="narrow" value={check.port} onChange={(e) => setCheck({ ...check, port: Number(e.target.value) })} />
            {check.kind === "http" && (
              <input aria-label="Health check path" value={check.path} required pattern="/.*" title="a path, starting with /" onChange={(e) => setCheck({ ...check, path: e.target.value })} />
            )}
            <br />
            <label>
              <input
                type="checkbox"
                checked={check.restart !== false}
                aria-describedby="check-restart-help"
                onChange={(e) => setCheck({ ...check, restart: e.target.checked })}
              />{" "}
              Also restart it when the check keeps failing
            </label>{" "}
            <span className="muted" id="check-restart-help">
              When off, a failing check only takes it out of service (not <strong>Ready</strong>). When on, an app that starts slowly can be restarted
              part-way.
            </span>
          </>
        )}
      </fieldset>
      )}

      <details open={!!f?.registry || !!f?.command.length || !!f?.args.length || !!f?.pull}>
        <summary>More: command, image pulling, a private registry</summary>
        <label className="field">
          Command, one part per line (the image&apos;s own otherwise)
          <textarea rows={2} value={command} onChange={(e) => setCommand(e.target.value)} />
        </label>
        <label className="field">
          Arguments, one per line
          <textarea rows={3} value={args} onChange={(e) => setArgs(e.target.value)} />
        </label>
        <label className="field">
          Pull the image
          <select value={pull} onChange={(e) => setPull(e.target.value as NonNullable<AppForm["pull"]>)}>
            <option value="">by its tag (latest or none: on every start)</option>
            <option value="always">on every start (a tag that moves)</option>
            <option value="if-not-present">once (a fixed tag)</option>
          </select>
        </label>
        <p className="actions">
          <label>
            Private registry <input value={registry} autoComplete="off" placeholder="e.g. ghcr.io (Docker Hub needs none)" onChange={(e) => setRegistry(e.target.value)} />
          </label>
          {registry && (
            <>
              <label>
                Username <input value={regUser} autoComplete="off" required={newRegistry || !!regPass} onChange={(e) => setRegUser(e.target.value)} />
              </label>
              <label>
                Password or token{" "}
                <input
                  type="password"
                  autoComplete="off"
                  value={regPass}
                  required={newRegistry || !!regUser}
                  placeholder={newRegistry ? undefined : "set: empty keeps it"}
                  onChange={(e) => setRegPass(e.target.value)}
                />
              </label>
            </>
          )}
        </p>
      </details>

      {problems.length > 0 && (
        <div role="alert">
          <p>Not {editing ? "saved" : "deployed"}. Fix these fields:</p>
          <ul>
            {problems.map((p, i) => (
              <li key={i}>{p}</li>
            ))}
          </ul>
        </div>
      )}
      {(!stack || !name || !image) && (
        <p className="muted" id="deploy-needs">
          Needs {listed([!stack && (newStack ? "the new stack's name" : "a stack"), !name && "the app's name", !image && "an image"])}.
        </p>
      )}
      <button
        type="submit"
        className="primary"
        disabled={!stack || !name || !image}
        aria-describedby={!stack || !name || !image ? "deploy-needs" : undefined}
        onClick={(e) => {
          // the browser says why only for a field it can show: one in a closed section
          // stopped the form silently (owner, 2026-11-29); open it, and list them all
          const form = e.currentTarget.form;
          if (!form || form.checkValidity()) return setProblems([]);
          const bad = [...form.querySelectorAll<HTMLInputElement>(":invalid")].filter((el) => el.tagName !== "FIELDSET");
          bad.forEach((el) => {
            const d = el.closest("details");
            if (d) d.open = true;
          });
          setProblems(
            bad.map((el) => {
              const hint = el.validity.patternMismatch && el.title ? ` (${el.title})` : "";
              return `${fieldName(el)}: ${el.validationMessage}${hint}`;
            }),
          );
        }}
      >
        {editing ? "Save" : kind === "job" ? "Deploy and run" : "Deploy"}
      </button>
    </form>
  );
}

/** A field's name as the form shows it: its aria-label, or its label's text. */
function fieldName(el: HTMLElement): string {
  const own = el.getAttribute("aria-label");
  if (own) return own;
  const label = el.closest("label");
  const text = [...(label?.childNodes ?? [])]
    .filter((n) => n.nodeType === Node.TEXT_NODE)
    .map((n) => n.textContent ?? "")
    .join(" ")
    .trim();
  return text || el.getAttribute("placeholder") || "a field";
}

/** "a", "a and b", "a, b and c". */
function listed(items: (string | false)[]): string {
  const xs = items.filter((x): x is string => !!x);
  return xs.length > 1 ? `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}` : (xs[0] ?? "");
}
