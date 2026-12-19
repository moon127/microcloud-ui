import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { useActions } from "../../actions";
import { useAccess } from "../../access";
import { useApi } from "../../useApi";
import { deployApp, fetchStacks, readCompose, type ComposeService } from "./api";

const NAME = "[a-z]([a-z0-9\\-]{0,38}[a-z0-9])?";

/** A Docker Compose file into a stack (D102, K3c): each service a deploy form, checked here,
 * then deployed in order (those depended on first). */
export default function ComposePage() {
  const { project = "" } = useParams();
  const access = useAccess();
  const stacks = useApi(`k3s:stacks:${project}`, () => fetchStacks(project));
  return (
    <>
      <h1>
        Import a Compose file <span className="beta-badge" title="Beta: supported, but tested live less than the rest">beta</span>
      </h1>
      <p>
        <Link to={`/kubernetes/${encodeURIComponent(project)}?tab=apps`}>Kubernetes in {project}</Link>
      </p>
      {stacks.error && <p role="alert">{stacks.error}</p>}
      {!access.can(project, "manage") ? (
        <p>Deploying needs manage in {project}.</p>
      ) : (
        stacks.data && <Import project={project} stacks={stacks.data.filter((s) => s.managed).map((s) => s.name)} />
      )}
    </>
  );
}

interface Choice {
  deploy: boolean;
  /** variables made secret values (write-only) */
  secret: Set<string>;
}

function Import({ project, stacks }: { project: string; stacks: string[] }) {
  const { run } = useActions();
  const navigate = useNavigate();
  const [text, setText] = useState("");
  const [stack, setStack] = useState("");
  const [services, setServices] = useState<ComposeService[] | null>(null);
  const [choices, setChoices] = useState<Record<string, Choice>>({});
  const [error, setError] = useState("");
  const [done, setDone] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);

  const read = async () => {
    setError("");
    try {
      const r = await readCompose(project, text);
      setServices(r.services);
      // secret-looking variables start as secret values (D102 review)
      setChoices(Object.fromEntries(r.services.map((s) => [s.name, { deploy: !s.refused, secret: new Set<string>(s.secret_like ?? []) }])));
      setDone([]);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setServices(null);
    }
  };

  const change = (name: string, fn: (s: ComposeService) => ComposeService) =>
    setServices((all) => all && all.map((s) => (s.name === name ? fn(s) : s)));
  const toggleSecret = (name: string, variable: string) =>
    setChoices((c) => {
      const secret = new Set(c[name].secret);
      if (secret.has(variable)) secret.delete(variable);
      else secret.add(variable);
      return { ...c, [name]: { ...c[name], secret } };
    });

  const chosen = (services ?? []).filter((s) => !s.refused && choices[s.name]?.deploy);
  const left = chosen.filter((s) => !done.includes(s.name));
  const deployAll = () => {
    // in the order given: those depended on first; one run at a time (D102 review)
    setBusy(true);
    void run(`Deploy ${left.length} app${left.length === 1 ? "" : "s"} into ${stack}`, async () => {
      for (const s of left) {
        const secret = choices[s.name].secret;
        await deployApp(project, {
          ...s.form,
          stack,
          env: s.form.env.filter((e) => !secret.has(e.name)),
          secret_env: Object.fromEntries(s.form.env.filter((e) => secret.has(e.name)).map((e) => [e.name, e.value])),
        });
        setDone((d) => [...d, s.name]);
      }
      navigate(`/kubernetes/${encodeURIComponent(project)}?tab=apps`);
    }).finally(() => setBusy(false));
  };

  return (
    <>
      <form
        aria-label="Read a Compose file"
        onSubmit={(e) => {
          e.preventDefault();
          void read();
        }}
      >
        <p className="muted">
          Paste a <code>docker-compose.yml</code> (or choose the file). Each service becomes an app in one stack, where they reach each other by
          name as under Compose. Nothing is deployed until you&apos;ve checked them below. Not taken: builds, the host&apos;s directories,
          devices or network, privileges (each said), and health checks (add one later if you want it).
        </p>
        <label className="field">
          The file
          <input
            type="file"
            accept=".yml,.yaml,text/yaml"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void f.text().then(setText);
            }}
          />
        </label>
        <label className="field">
          Or its text
          <textarea aria-label="Compose file" rows={12} className="log" spellCheck={false} value={text} onChange={(e) => setText(e.target.value)} />
        </label>
        <button type="submit" disabled={!text.trim()}>
          Read it
        </button>
        {error && <p role="alert">{error}</p>}
      </form>

      {services && (
        <form
          aria-label="The services"
          onInput={() => problems.length && setProblems([])}
          onSubmit={(e) => {
            e.preventDefault();
            deployAll();
          }}
        >
          <label className="field">
            Into the stack (an existing one, or a new name)
            <input
              list="k3s-stacks"
              value={stack}
              required
              pattern={NAME}
              maxLength={40}
              title="lower-case letters, digits and -, starting with a letter; at most 40"
              placeholder="e.g. blog"
              disabled={done.length > 0}
              onChange={(e) => setStack(e.target.value)}
            />
            <datalist id="k3s-stacks">
              {stacks.map((s) => (
                <option key={s} value={s} />
              ))}
            </datalist>
          </label>
          {services.map((s) => (
            // an unticked service's fields don't hold the others up (D102 review)
            <fieldset key={s.name} aria-label={`Service ${s.service}`} className="card" disabled={!s.refused && !choices[s.name]?.deploy}>
              <h2>
                <label>
                  <input
                    type="checkbox"
                    disabled={!!s.refused}
                    checked={!s.refused && !!choices[s.name]?.deploy}
                    onChange={(e) => setChoices((c) => ({ ...c, [s.name]: { ...c[s.name], deploy: e.target.checked } }))}
                  />{" "}
                  {s.name}
                </label>{" "}
                <span className="muted">{s.form.image}</span>
              </h2>
              {s.refused && <p role="alert">Can&apos;t be deployed here: {s.refused}.</p>}
              {s.after.length > 0 && <p className="muted">After {s.after.join(", ")}.</p>}
              {s.notes.length > 0 && (
                <ul className="muted">
                  {s.notes.map((n, i) => (
                    <li key={i}>{n}</li>
                  ))}
                </ul>
              )}
              {!s.refused && (
                <>
                  {s.form.env.length > 0 && (
                    <table aria-label={`${s.name}'s environment`}>
                      <thead>
                        <tr>
                          <th>Variable</th>
                          <th>Value</th>
                          <th>Secret</th>
                        </tr>
                      </thead>
                      <tbody>
                        {s.form.env.map((e, i) => (
                          <tr key={e.name}>
                            <td>{e.name}</td>
                            <td>
                              <input
                                aria-label={`${s.name} ${e.name}`}
                                type={choices[s.name]?.secret.has(e.name) ? "password" : "text"}
                                autoComplete="off"
                                value={e.value}
                                required={choices[s.name]?.secret.has(e.name) || (s.unset ?? []).includes(e.name)}
                                placeholder={(s.unset ?? []).includes(e.name) ? "not set in the file: give it" : undefined}
                                onChange={(ev) => change(s.name, (x) => ({ ...x, form: { ...x.form, env: x.form.env.map((y, j) => (j === i ? { ...y, value: ev.target.value } : y)) } }))}
                              />
                            </td>
                            <td>
                              <input
                                type="checkbox"
                                aria-label={`${s.name} ${e.name} is secret`}
                                checked={!!choices[s.name]?.secret.has(e.name)}
                                onChange={() => toggleSecret(s.name, e.name)}
                              />
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                  {s.form.ports.length > 0 && (
                    <p className="actions">
                      Ports:{" "}
                      {s.form.ports.map((p, i) => (
                        <label key={`${p.port}/${p.protocol}`}>
                          <input
                            type="checkbox"
                            aria-label={`${s.name} port ${p.port}/${p.protocol} on a MicroCloud address`}
                            checked={!!p.public}
                            onChange={(ev) =>
                              change(s.name, (x) => ({ ...x, form: { ...x.form, ports: x.form.ports.map((y, j) => (j === i ? { ...y, public: ev.target.checked } : y)) } }))
                            }
                          />{" "}
                          {p.port}/{p.protocol} on a MicroCloud address
                        </label>
                      ))}
                    </p>
                  )}
                  {s.form.volume && (
                    <p className="actions">
                      Volume at {s.form.volume.mount_path}:{" "}
                      <label>
                        <input
                          aria-label={`${s.name} volume size`}
                          type="number"
                          min={1}
                          max={4096}
                          className="narrow"
                          value={s.form.volume.size_gib}
                          onChange={(ev) => change(s.name, (x) => ({ ...x, form: { ...x.form, volume: { ...x.form.volume!, size_gib: Number(ev.target.value) } } }))}
                        />{" "}
                        GiB on ceph
                      </label>
                    </p>
                  )}
                  {(s.form.files ?? []).map((f, i) => (
                    <label className="field" key={f.path}>
                      Config file {f.path}
                      <textarea
                        aria-label={`${s.name} file ${f.path}`}
                        rows={3}
                        value={f.content}
                        onChange={(ev) => change(s.name, (x) => ({ ...x, form: { ...x.form, files: (x.form.files ?? []).map((y, j) => (j === i ? { ...y, content: ev.target.value } : y)) } }))}
                      />
                    </label>
                  ))}
                </>
              )}
              {done.includes(s.name) && <p role="status">Deployed.</p>}
            </fieldset>
          ))}
          {problems.length > 0 && (
            <div role="alert">
              <p>Not deployed. Fix these fields:</p>
              <ul>
                {problems.map((p, i) => (
                  <li key={i}>{p}</li>
                ))}
              </ul>
            </div>
          )}
          <button
            type="submit"
            className="primary"
            disabled={!left.length || !stack || busy}
            onClick={(e) => {
              // say what stops it, as the deploy form does (owner, 2026-11-29)
              const f = e.currentTarget.form;
              if (!f || f.checkValidity()) return setProblems([]);
              const bad = [...f.querySelectorAll<HTMLInputElement>(":invalid")].filter((el) => el.tagName !== "FIELDSET");
              setProblems(bad.map((el) => `${el.getAttribute("aria-label") || "the stack"}: ${el.validationMessage}${el.validity.patternMismatch && el.title ? ` (${el.title})` : ""}`));
            }}
          >
            Deploy {left.length} app{left.length === 1 ? "" : "s"}
            {stack ? ` into ${stack}` : ""}
          </button>
          <p className="muted">One by one, those depended on first; if one fails, the ones before it stay and Deploy again carries on.</p>
        </form>
      )}
    </>
  );
}
