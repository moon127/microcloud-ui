import { useState } from "react";
import { Link, useParams } from "react-router";
import { useActions } from "../../actions";
import { useAccess } from "../../access";
import { useApi } from "../../useApi";
import StackPicker, { STACK_NAME } from "./StackPicker";
import {
  deployTemplate,
  fetchAddresses,
  fetchCluster,
  fetchClusterShares,
  fetchStacks,
  fetchTemplates,
  previewTemplate,
  type Answers,
  type TemplateCard,
  type TemplatePreview,
  type TemplateQuestion,
} from "./api";

/** App templates (D102, K5c): a ready-made stack of apps, a few questions, a preview with
 * every check passed, then its apps deployed in order. Afterwards they're ordinary apps. */
export default function TemplatesPage() {
  const { project = "" } = useParams();
  const access = useAccess();
  const list = useApi(`k3s:templates:${project}`, () => fetchTemplates(project));
  const [chosen, setChosen] = useState<TemplateCard | null>(null);
  const q = encodeURIComponent(project);
  return (
    <>
      <h1>
        Templates <span className="beta-badge" title="Beta: supported, but tested live less than the rest">beta</span>
      </h1>
      <p>
        <Link to={`/kubernetes/${q}?tab=apps`}>Kubernetes in {project}</Link>
      </p>
      {list.error && <p role="alert">{list.error}</p>}
      {!access.can(project, "manage") ? (
        <p>Deploying needs manage in {project}.</p>
      ) : chosen ? (
        <TemplateForm project={project} t={chosen} onBack={() => setChosen(null)} />
      ) : (
        <div className="grid" role="list" aria-label="Templates">
          {(list.data ?? []).map((t) => (
            <section className="card" role="listitem" key={t.id}>
              <h2>{t.name}</h2>
              <p>{t.summary}</p>
              <p className="muted">{t.apps.map((a) => `${a.name} (${a.image})${a.when ? " optional" : ""}`).join(", ")}</p>
              <button type="button" aria-label={`Use ${t.name}`} onClick={() => setChosen(t)}>
                Use it
              </button>
            </section>
          ))}
        </div>
      )}
    </>
  );
}

function initial(t: TemplateCard): Answers {
  return Object.fromEntries(t.questions.map((q) => [q.id, q.default ?? (q.kind === "bool" ? false : "")]));
}

function TemplateForm({ project, t, onBack }: { project: string; t: TemplateCard; onBack: () => void }) {
  const { run, version } = useActions();
  const stacks = useApi(`k3s:stacks:${project}:${version}`, () => fetchStacks(project));
  const cluster = useApi(`k3s:cluster-zone:${project}`, () => fetchCluster(project));
  const addrs = useApi(`k3s:addresses:${project}`, () => fetchAddresses(project));
  const clusterShares = useApi(`k3s:shares:${project}:${version}`, () => fetchClusterShares(project));
  const c = cluster.data?.cluster;
  const ours = (stacks.data ?? []).filter((s) => s.managed && !s.terminating);
  const [stack, setStack] = useState(t.id);
  const [answers, setAnswers] = useState<Answers>(() => initial(t));
  const [tls, setTls] = useState("");
  const [klass, setKlass] = useState("ceph");
  const [preview, setPreview] = useState<TemplatePreview | null>(null);
  const [error, setError] = useState("");
  const [result, setResult] = useState<{ deployed: string[]; failed: { app: string; error: string } | null; shares?: string[] } | null>(null);
  // the cluster's shares (added to the stack on deploy; K5c part 3), then the stack's own
  // claims no app uses, and its shares (any number of apps; review)
  const here = ours.find((s) => s.name === stack);
  const shared = (clusterShares.data ?? []).map((s) => s.name);
  const claims = (here?.free_claims ?? here?.claims ?? []).filter((c) => !shared.includes(c));
  const anyHost = t.questions.some((q) => q.kind === "host" && String(answers[q.id] ?? "").trim());
  const set = (id: string, v: Answers[string]) => {
    const next = { ...answers, [id]: v };
    // a MicroCloud address asked for now: the next free one, to change if wanted
    for (const q of t.questions)
      if (q.kind === "address" && q.when === id && v && !next[q.id] && addrs.data?.next) next[q.id] = addrs.data.next;
    setAnswers(next);
    setPreview(null); // a changed answer: preview again
    setError("");
  };
  const all: Answers = { ...answers, _tls: anyHost ? tls : "", _class: klass };
  const stackOk = new RegExp(`^${STACK_NAME}$`).test(stack);
  const check = async () => {
    setError("");
    try {
      setPreview(await previewTemplate(project, t.id, stack, all));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  if (result)
    return (
      <section aria-label="Deployed">
        {!!result.shares?.length && (
          <p>
            Added to {stack}: the cluster&apos;s {result.shares.length === 1 ? "share" : "shares"} {result.shares.join(", ")}.
          </p>
        )}
        {result.deployed.length > 0 && (
          <p>
            Deployed into {stack}: {result.deployed.join(", ")}. They start on their own;{" "}
            <Link to={`/kubernetes/${encodeURIComponent(project)}?tab=apps`}>the cluster&apos;s Apps tab</Link> shows them.
          </p>
        )}
        {result.failed && (
          <p role="alert">
            {result.failed.app} wasn&apos;t deployed: {result.failed.error}
          </p>
        )}
      </section>
    );
  return (
    <form
      aria-label={`Deploy ${t.name}`}
      onSubmit={(e) => {
        e.preventDefault();
        void run(`Deploy ${t.name} into ${stack}`, () =>
          deployTemplate(project, t.id, stack, all).then((r) => {
            setResult(r);
            // deployed in part: said as a failure, not a tick (review)
            if (r.failed) throw new Error(`${r.failed.app} wasn't deployed: ${r.failed.error}`);
          }),
        );
      }}
    >
      <h2>{t.name}</h2>
      <p>{t.summary}</p>
      {t.notes && (
        <p className="muted" style={{ whiteSpace: "pre-line" }}>
          {t.notes}
        </p>
      )}
      <StackPicker
        stacks={ours.map((s) => s.name)}
        value={stack}
        onChange={(v) => {
          setStack(v);
          setPreview(null);
          setError("");
          // another stack: its own claims differ; the cluster's shares stay chosen (review)
          setAnswers(
            Object.fromEntries(
              Object.entries(answers).map(([k, x]) => [k, t.questions.find((q) => q.id === k)?.kind === "share" && !shared.includes(String(x)) ? "" : x]),
            ),
          );
        }}
      />
      {t.questions
        .filter((q) => !q.when || answers[q.when])
        .map((q) => (
        <Question key={q.id} q={q} value={answers[q.id]} shares={shared} claims={claims} onChange={(v) => set(q.id, v)} />
      ))}
      {anyHost && (
        <label className="field">
          HTTPS for its host name
          <select value={tls} onChange={(e) => {
              setTls(e.target.value);
              setPreview(null);
            }}>
            {!t.https && <option value="">None: plain http</option>}
            <option value="cluster">The cluster&apos;s CA (names under its domain)</option>
            <option value="letsencrypt">Let&apos;s Encrypt (set up on the cluster&apos;s page)</option>
            <option value="default" disabled={!c?.default_zone}>
              {c?.default_zone ? `The cluster's wildcard certificate (*.${c.default_zone})` : "The cluster's wildcard certificate (none yet)"}
            </option>
          </select>
        </label>
      )}
      {!!c?.local_pool && (
        <label className="field">
          New volumes on
          <select value={klass} onChange={(e) => {
              setKlass(e.target.value);
              setPreview(null);
            }}>
            <option value="ceph">ceph (replicated)</option>
            <option value="local">local (one copy, on the node&apos;s member)</option>
          </select>
        </label>
      )}
      {error && <p role="alert">{error}</p>}
      {preview && (
        <div role="group" aria-label="What it deploys">
          <p>Checked: it deploys, in this order:</p>
          <ul>
            {preview.apps.map((a) => (
              <li key={a.name}>
                <strong>{a.name}</strong> ({a.image})
                {a.ports.length > 0 && <> · {a.ports.map((p) => (p.host ? `${p.host} (port ${p.port})` : p.public ? `port ${p.port} on a MicroCloud address` : `port ${p.port}`)).join(", ")}</>}
                {a.volume && <> · {a.volume.claim ? `claim ${a.volume.claim}` : `${a.volume.size_gib} GiB on ${a.volume.storage_class}`} at {a.volume.mount_path}</>}
                {a.mounts.map((m) => (
                  <span key={m.claim}>
                    {" "}
                    · {m.claim} at {m.mount_path}
                    {m.read_only ? " (read-only)" : ""}
                  </span>
                ))}
              </li>
            ))}
          </ul>
          {!!preview.shares?.length && <p>First, the cluster&apos;s {preview.shares.length === 1 ? "share" : "shares"} {preview.shares.join(", ")} added to {stack}.</p>}
          {preview.secrets.length > 0 && <p className="muted">Generated stack secrets (never shown): {preview.secrets.join(", ")}; an existing one is kept.</p>}
        </div>
      )}
      <p className="actions">
        <button type="button" disabled={!stackOk} onClick={() => void check()}>
          Check it
        </button>
        <button type="submit" className="primary" disabled={!preview}>
          Deploy
        </button>
        <button type="button" onClick={onBack}>
          Back
        </button>
      </p>
    </form>
  );
}

function Question({
  q,
  value,
  shares,
  claims,
  onChange,
}: {
  q: TemplateQuestion;
  value: Answers[string];
  shares: string[];
  claims: string[];
  onChange: (v: Answers[string]) => void;
}) {
  const label = `${q.label}${q.required || q.kind === "bool" || q.kind === "size" ? "" : " (optional)"}`;
  if (q.kind === "bool")
    return (
      <label>
        <input type="checkbox" checked={!!value} onChange={(e) => onChange(e.target.checked)} /> {q.label}
      </label>
    );
  if (q.kind === "share")
    return (
      <label className="field">
        {label}
        <select value={String(value ?? "")} onChange={(e) => onChange(e.target.value)}>
          <option value="">{q.required ? "choose one" : "none"}</option>
          {shares.length > 0 && (
            <optgroup label="The cluster's network shares">
              {shares.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </optgroup>
          )}
          {claims.length > 0 && (
            <optgroup label="This stack's claims">
              {claims.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </optgroup>
          )}
        </select>
        {shares.length === 0 && claims.length === 0 && (
          <span className="muted"> No network shares yet: a cluster admin adds them on the Volumes page.</span>
        )}
      </label>
    );
  return (
    <label className="field">
      {label}
      <input
        type={q.kind === "password" ? "password" : q.kind === "size" ? "number" : "text"}
        autoComplete={q.kind === "password" ? "new-password" : "off"}
        min={q.kind === "size" ? 1 : undefined}
        value={value === null || value === undefined ? "" : String(value)}
        placeholder={q.help}
        onChange={(e) => onChange(q.kind === "size" ? Number(e.target.value) : e.target.value)}
      />
    </label>
  );
}
