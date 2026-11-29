import { useState, type KeyboardEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { useActions } from "../../actions";
import { useAccess } from "../../access";
import { useApi } from "../../useApi";
import { deployApp, fetchApps, fetchStacks, fetchStackSecrets, setStackSecrets, type AppSummary, type EnvVar, type NewApp } from "./api";

const NAME = "[a-z]([a-z0-9\\-]{0,61}[a-z0-9])?";
const NAME_TITLE = "lower-case letters, digits and -; starting with a letter";

/** Deploy an app into a stack (D102, K3a): an app and its database, say. */
export default function DeployPage() {
  const { project = "" } = useParams();
  const access = useAccess();
  const { version } = useActions();
  const stacks = useApi(`k3s:stacks:${project}:${version}`, () => fetchStacks(project));
  const apps = useApi(`k3s:apps:${project}`, () => fetchApps(project));
  return (
    <>
      <h1>
        Deploy an app <span className="experimental-badge">experimental</span>
      </h1>
      <p>
        <Link to={`/kubernetes/${encodeURIComponent(project)}`}>Kubernetes in {project}</Link>
      </p>
      {(stacks.error || apps.error) && <p role="alert">{stacks.error || apps.error}</p>}
      {!access.can(project, "manage") ? (
        <p>Deploying needs manage in {project}.</p>
      ) : (
        stacks.data &&
        apps.data && <Form project={project} stacks={stacks.data.filter((s) => s.managed).map((s) => s.name)} apps={apps.data} />
      )}
    </>
  );
}

interface Row {
  name: string;
  value: string;
  kind: "plain" | "secret" | "stack";
}

function Form({ project, stacks, apps }: { project: string; stacks: string[]; apps: AppSummary[] }) {
  const { run, version } = useActions();
  const navigate = useNavigate();
  const [stack, setStack] = useState(stacks[0] ?? "");
  const [newStack, setNewStack] = useState(stacks.length === 0);
  const [name, setName] = useState("");
  const [image, setImage] = useState("");
  const [replicas, setReplicas] = useState(1);
  const [env, setEnv] = useState<Row[]>([]);
  const [ports, setPorts] = useState<{ port: number; protocol: "TCP" | "UDP" }[]>([]);
  const [vol, setVol] = useState<{ size_gib: number; mount_path: string; storage_class: "ceph" | "cephfs" } | null>(null);
  const [cpu, setCpu] = useState("");
  const [memory, setMemory] = useState("");
  const [check, setCheck] = useState<{ kind: "http" | "tcp"; port: number; path: string } | null>(null);
  const [command, setCommand] = useState("");
  const [args, setArgs] = useState("");
  const secrets = useApi(`k3s:stack-secrets:${project}:${stack}:${version}`, () =>
    stack && !newStack ? fetchStackSecrets(project, stack) : Promise.resolve({ keys: [] as string[] }),
  );
  const [newSecret, setNewSecret] = useState({ key: "", value: "" });
  // the stack's apps others can reach: those with a port (a Service by their name)
  const others = apps.filter((a) => a.stack === stack && a.managed && a.ports.length > 0);
  const stackOk = new RegExp(`^${NAME}$`).test(stack);
  const oneWriter = vol?.storage_class === "ceph";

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
      replicas: oneWriter ? Math.min(replicas, 1) : replicas,
      env: env
        .filter((r) => r.kind !== "secret" && r.name)
        .map((r): EnvVar => (r.kind === "stack" ? { name: r.name, value: "", from_secret: r.value } : { name: r.name, value: r.value, from_secret: "" })),
      secret_env: Object.fromEntries(env.filter((r) => r.kind === "secret" && r.name).map((r) => [r.name, r.value])),
      ports: ports.map((p) => ({ ...p, name: "" })),
      volume: vol,
      cpu,
      memory,
      command: lines(command),
      args: lines(args),
      check,
    };
    void run(`Deploy ${name} into ${stack}`, () =>
      deployApp(project, body).then(() => navigate(`/kubernetes/${encodeURIComponent(project)}/apps/${encodeURIComponent(stack)}/${encodeURIComponent(name)}`)),
    );
  };

  return (
    <form
      aria-label="Deploy an app"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <fieldset>
        <legend>Stack</legend>
        <p className="muted">
          A stack groups related apps, like a Compose project: each reaches the others by name (<code>db:5432</code>). Apps
          deploy only into stacks made here, where Pod Security (baseline) applies.
        </p>
        {stacks.length > 0 && (
          <label>
            <input type="radio" name="stack-kind" checked={!newStack} onChange={() => (setNewStack(false), setStack(stacks[0]))} /> An existing one{" "}
            <select aria-label="Stack" value={newStack ? "" : stack} disabled={newStack} onChange={(e) => setStack(e.target.value)}>
              {stacks.map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </label>
        )}
        <label>
          <input type="radio" name="stack-kind" checked={newStack} onChange={() => (setNewStack(true), setStack(""))} /> A new one{" "}
          <input aria-label="New stack" value={newStack ? stack : ""} disabled={!newStack} required={newStack} pattern={NAME} title={NAME_TITLE} onChange={(e) => setStack(e.target.value)} />
        </label>
      </fieldset>
      <label className="field">
        Name
        <input value={name} required pattern={NAME} title={NAME_TITLE} maxLength={63} placeholder="e.g. web or db" onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="field">
        Image
        <input value={image} required placeholder="e.g. postgres:17 or ghcr.io/org/app:1.4" onChange={(e) => setImage(e.target.value.trim())} />
      </label>
      <label className="field">
        Replicas
        <input type="number" min={0} max={oneWriter ? 1 : 20} value={replicas} onChange={(e) => setReplicas(Number(e.target.value))} />
      </label>

      <fieldset>
        <legend>Environment</legend>
        {env.map((r, i) => (
          <p className="actions" key={i}>
            <input aria-label={`Variable ${i + 1} name`} value={r.name} placeholder="NAME" onChange={(e) => setRow(i, { name: e.target.value })} />
            <select aria-label={`Variable ${i + 1} kind`} value={r.kind} onChange={(e) => setRow(i, { kind: e.target.value as Row["kind"], value: "" })}>
              <option value="plain">value</option>
              <option value="secret">secret value (write-only)</option>
              <option value="stack">from the stack&apos;s secrets</option>
            </select>
            {r.kind === "stack" ? (
              <select aria-label={`Variable ${i + 1} stack secret`} value={r.value} required onChange={(e) => setRow(i, { value: e.target.value })}>
                <option value="">a stack secret…</option>
                {(secrets.data?.keys ?? []).map((k) => (
                  <option key={k}>{k}</option>
                ))}
              </select>
            ) : (
              <input
                aria-label={`Variable ${i + 1} value`}
                type={r.kind === "secret" ? "password" : "text"}
                autoComplete="off"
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

      <fieldset>
        <legend>Ports (reached in the stack by the app&apos;s name)</legend>
        {ports.map((p, i) => (
          <p className="actions" key={i}>
            <input aria-label={`Port ${i + 1}`} type="number" min={1} max={65535} className="narrow" value={p.port} onChange={(e) => setPorts(ports.map((q, j) => (j === i ? { ...q, port: Number(e.target.value) } : q)))} />
            <select aria-label={`Port ${i + 1} protocol`} value={p.protocol} onChange={(e) => setPorts(ports.map((q, j) => (j === i ? { ...q, protocol: e.target.value as "TCP" | "UDP" } : q)))}>
              <option>TCP</option>
              <option>UDP</option>
            </select>
            <button type="button" className="link" onClick={() => setPorts(ports.filter((_, j) => j !== i))}>
              Remove
            </button>
          </p>
        ))}
        <p className="actions">
          <button type="button" onClick={() => setPorts([...ports, { port: 80, protocol: "TCP" }])}>
            Add a port
          </button>
        </p>
      </fieldset>

      <fieldset>
        <legend>Volume</legend>
        <label>
          <input type="checkbox" checked={!!vol} onChange={(e) => setVol(e.target.checked ? { size_gib: 5, mount_path: "/data", storage_class: "ceph" } : null)} /> Keep data on a
          volume
        </label>
        {vol && (
          <p className="actions">
            <label>
              Size (GiB) <input type="number" min={1} max={4096} className="narrow" value={vol.size_gib} onChange={(e) => setVol({ ...vol, size_gib: Number(e.target.value) })} />
            </label>
            <label>
              Mounted at <input value={vol.mount_path} required onChange={(e) => setVol({ ...vol, mount_path: e.target.value })} />
            </label>
            <label>
              On{" "}
              <select value={vol.storage_class} onChange={(e) => setVol({ ...vol, storage_class: e.target.value as "ceph" | "cephfs" })}>
                <option value="ceph">ceph (one writer: a database)</option>
                <option value="cephfs">cephfs (shared by replicas)</option>
              </select>
            </label>
          </p>
        )}
        {oneWriter && <p className="muted">One replica at a time, replaced rather than rolled (the volume has one writer).</p>}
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

      <fieldset>
        <legend>Health check (optional)</legend>
        <select
          aria-label="Health check"
          value={check?.kind ?? ""}
          onChange={(e) => setCheck(e.target.value ? { kind: e.target.value as "http" | "tcp", port: ports[0]?.port ?? 80, path: "/" } : null)}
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
          </>
        )}
      </fieldset>

      <details>
        <summary>Command and arguments (optional: the image&apos;s own otherwise)</summary>
        <label className="field">
          Command, one part per line
          <textarea rows={2} value={command} onChange={(e) => setCommand(e.target.value)} />
        </label>
        <label className="field">
          Arguments, one per line
          <textarea rows={3} value={args} onChange={(e) => setArgs(e.target.value)} />
        </label>
      </details>

      <button type="submit" className="primary" disabled={!stack || !name || !image}>
        Deploy
      </button>
    </form>
  );
}
