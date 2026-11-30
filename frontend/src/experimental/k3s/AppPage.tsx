import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { useActions } from "../../actions";
import { useAccess } from "../../access";
import { ApiError } from "../../api";
import Confirm from "../../Confirm";
import { useApi } from "../../useApi";
import { deleteApp, fetchApp, fetchYaml, logsUrl, putYaml, restartApp, scaleApp, setImage, type AppDetail, type AppForm, type PodRow, fetchText, detailOf } from "./api";

/** One app in a cluster's stack (D102, K3a): pods, logs, events, and what can be done. */
export default function AppPage() {
  const { project = "", stack = "", app = "" } = useParams();
  const { version } = useActions();
  const detail = useApi(`k3s:app:${project}:${stack}:${app}:${version}`, () => fetchApp(project, stack, app), 5000);
  const d = detail.data;
  return (
    <>
      <h1>
        {app} <span className="experimental-badge">experimental</span>
      </h1>
      <p>
        <Link to={`/kubernetes/${encodeURIComponent(project)}`}>Kubernetes in {project}</Link> · stack {stack}
      </p>
      {detail.error && <p role="alert">{detail.error}</p>}
      {d && <AppView project={project} d={d} />}
    </>
  );
}

function AppView({ project, d }: { project: string; d: AppDetail }) {
  const access = useAccess();
  const { run } = useActions();
  const navigate = useNavigate();
  const manage = access.can(project, "manage") && d.managed;
  const [scaling, setScaling] = useState<number | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [keep, setKeep] = useState(true);
  const [pod, setPod] = useState("");
  const [newImage, setNewImage] = useState<string | null>(null);
  // an edit's notes, once: not again on reload or back (D102 review)
  const location = useLocation();
  const [notes] = useState<string[]>(() => (location.state as { notes?: string[] } | null)?.notes ?? []);
  useEffect(() => {
    if (notes.length) navigate(location.pathname, { replace: true, state: null });
  }, [notes, navigate, location.pathname]);
  const q = encodeURIComponent(project);
  const shown = d.pods.find((p) => p.name === pod) ?? d.pods[0];
  const volume = d.form?.volume;
  const sts = d.kind === "StatefulSet";
  // one writer per volume (RBD, local), unless each replica has its own (K5a review)
  const oneWriter = !sts && !!volume && !volume.claim && volume.storage_class !== "cephfs";
  const claimsOf = sts ? `claims data-${d.name}-0, data-${d.name}-1…, one per replica` : `claim ${volume?.claim || `${d.name}-data`}`;
  return (
    <section aria-label="App">
      <p>
        {d.images.join(", ")} · {d.ready} of {d.replicas} ready
        {!d.managed && <span className="muted"> · not deployed by microcloud-ui: shown only, change it with kubectl</span>}
      </p>
      {d.form && (
        <ul className="muted">
          {!!d.form.ports.length && (
            <li>
              In the stack: {d.form.ports.map((p) => `${d.name}:${p.port}${p.protocol === "UDP" ? "/udp" : ""}`).join(", ")}
            </li>
          )}
          {volume && (
            <li>
              {d.share ? (
                <>
                  Volume: {d.share} at {volume.mount_path} (claim {volume.claim})
                </>
              ) : (
                <>
                  Volume: {volume.size_gib} GiB on {volume.storage_class} at {volume.mount_path} ({claimsOf})
                </>
              )}
            </li>
          )}
          {!!d.secret_keys_set.length && <li>Secret values set: {d.secret_keys_set.join(", ")}</li>}
          {d.form.env.some((e) => e.from_secret) && (
            <li>
              From the stack&apos;s secrets:{" "}
              {d.form.env
                .filter((e) => e.from_secret)
                .map((e) => `${e.name} (${e.from_secret})`)
                .join(", ")}
            </li>
          )}
        </ul>
      )}
      {notes.map((n) => (
        <p role="status" key={n}>
          {n}
        </p>
      ))}
      {manage && (
        <p className="actions">
          {d.form && (
            <Link className="button" to={`/kubernetes/${q}/apps/${encodeURIComponent(d.stack)}/${encodeURIComponent(d.name)}/edit`}>
              Edit
            </Link>
          )}
          {d.form && (
            <button type="button" onClick={() => setNewImage(d.form!.image)}>
              Update image
            </button>
          )}
          {d.form && pullsAlways(d.form) && (
            <button type="button" onClick={() => void run(`Pull ${d.name}'s image again`, () => restartApp(project, d.stack, d.name).then(() => undefined))}>
              Pull again
            </button>
          )}
          <button type="button" onClick={() => void run(`Restart ${d.name}`, () => restartApp(project, d.stack, d.name).then(() => undefined))}>
            Restart
          </button>
          <button type="button" onClick={() => setScaling(d.replicas)}>
            Scale
          </button>
          <button type="button" className="danger" onClick={() => setDeleting(true)}>
            Delete
          </button>
        </p>
      )}
      {newImage !== null && (
        <Confirm
          title={`Update ${d.name}'s image`}
          confirmLabel="Update"
          confirmDisabled={!newImage.trim() || newImage.trim() === d.form?.image}
          onCancel={() => setNewImage(null)}
          onConfirm={() => {
            const img = newImage.trim();
            setNewImage(null);
            void run(`Update ${d.name} to ${img}`, () => setImage(project, d.stack, d.name, img).then(() => undefined));
          }}
        >
          <label className="field">
            Image
            <input value={newImage} onChange={(e) => setNewImage(e.target.value)} />
          </label>
          <p className="muted">
            A rolling update: pods are replaced one by one{sts ? ", in order" : oneWriter ? ` (all at once: its ${volume?.storage_class} volume has one writer)` : ""}.
          </p>
        </Confirm>
      )}
      {scaling !== null && (
        <Confirm
          title={`Scale ${d.name}`}
          confirmLabel="Scale"
          confirmDisabled={!Number.isInteger(scaling) || scaling < 0 || scaling > (oneWriter ? 1 : 20)}
          onCancel={() => setScaling(null)}
          onConfirm={() => {
            const n = scaling;
            setScaling(null);
            void run(`Scale ${d.name} to ${n}`, () => scaleApp(project, d.stack, d.name, n).then(() => undefined));
          }}
        >
          <label className="field">
            Replicas
            <input type="number" min={0} max={oneWriter ? 1 : 20} value={Number.isNaN(scaling) ? "" : scaling} onChange={(e) => setScaling(e.target.value === "" ? NaN : Number(e.target.value))} />
          </label>
          {oneWriter && <p className="muted">Its ceph volume takes one writer: 0 or 1.</p>}
        </Confirm>
      )}
      {deleting && (
        <Confirm
          title={`Delete ${d.name}?`}
          confirmLabel="Delete"
          danger
          onCancel={() => setDeleting(false)}
          onConfirm={() => {
            setDeleting(false);
            void run(`Delete ${d.name}`, () =>
              deleteApp(project, d.stack, d.name, keep).then(() => navigate(`/kubernetes/${encodeURIComponent(project)}`)),
            );
          }}
        >
          <p>Its pods, its Service and its secret values go.</p>
          {volume && (
            <label>
              <input type="checkbox" checked={keep} onChange={(e) => setKeep(e.target.checked)} /> Keep {sts ? "its volumes" : "its volume"} ({claimsOf},
              and {sts ? "their LXD volumes" : "its LXD volume"}; unticked, their snapshots go too)
            </label>
          )}
        </Confirm>
      )}
      {!!d.web?.length && (
        <section aria-label="Web">
          <h2>Web</h2>
          <ul>
            {d.web.map((w) => (
              <li key={w.host}>
                <a href={`${w.https ? "https" : "http"}://${w.host}/`} target="_blank" rel="noreferrer">
                  {w.https ? "https" : "http"}://{w.host}/
                </a>{" "}
                <span className="muted">(port {w.port}, through the cluster&apos;s web address)</span>
              </li>
            ))}
          </ul>
          {d.certificate !== undefined && d.certificate !== "" && (
            <p className="muted">
              Its certificate: {d.certificate.replace(/\.$/, "")}.{d.certificate_hint ? ` Look at: ${d.certificate_hint}.` : ""}
              {access.can(project, "manage") && (
                <>
                  {" "}
                  <Link to={`/kubernetes/${encodeURIComponent(project)}`}>Retry it on the cluster&apos;s page</Link> once that&apos;s
                  fixed.
                </>
              )}
            </p>
          )}
        </section>
      )}
      {d.public?.service && (
        <section aria-label="Reached at">
          <h2>Reached at</h2>
          {d.public.address ? (
            <p>
              {(d.public.ports ?? []).map((p) => `${d.public?.address}:${p.split("/")[0]}${p.endsWith("/UDP") ? " (UDP)" : ""}`).join(", ")}
            </p>
          ) : (
            <p className="muted">No MicroCloud address yet{d.public.error ? `: ${d.public.error}` : ": it comes within a few seconds"}.</p>
          )}
        </section>
      )}
      <h2>Pods</h2>
      {d.pods.length === 0 ? (
        <p className="muted">None running.</p>
      ) : (
        <div className="scroll">
          <table aria-label="Pods">
            <thead>
              <tr>
                <th>Pod</th>
                <th>Status</th>
                <th>Restarts</th>
                <th>Node</th>
              </tr>
            </thead>
            <tbody>
              {d.pods.map((p) => (
                <tr key={p.name}>
                  <td>{p.name}</td>
                  <td>{p.ready ? "Ready" : p.reason || p.phase}</td>
                  <td>{p.restarts}</td>
                  <td>{p.node}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {shown && (
        <>
          <h2>Logs</h2>
          {d.pods.length > 1 && (
            <label className="field">
              Pod
              <select value={shown.name} onChange={(e) => setPod(e.target.value)}>
                {d.pods.map((p) => (
                  <option key={p.name}>{p.name}</option>
                ))}
              </select>
            </label>
          )}
          <Logs key={shown.name} project={project} stack={d.stack} app={d.name} pod={shown} />
        </>
      )}
      {access.can(project, "manage") && <Yaml project={project} d={d} />}
      <h2>Events</h2>
      {d.events.length === 0 ? (
        <p className="muted">None recently.</p>
      ) : (
        <div className="scroll">
          <table aria-label="Events">
            <thead>
              <tr>
                <th>When</th>
                <th>Type</th>
                <th>Reason</th>
                <th>Object</th>
                <th>Message</th>
              </tr>
            </thead>
            <tbody>
              {[...d.events].reverse().map((e, i) => (
                <tr key={i} className={e.type === "Warning" ? "alert-warning" : undefined}>
                  <td>{e.time}</td>
                  <td>{e.type}</td>
                  <td>{e.reason}</td>
                  <td>{e.object}</td>
                  <td>
                    {e.message}
                    {e.count > 1 && <span className="muted"> ×{e.count}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

const MAX_SHOWN = 200_000; // characters of a log kept on the page

/** A pod's recent log, and, followed, its new lines as they come. */
function Logs({ project, stack, app, pod }: { project: string; stack: string; app: string; pod: PodRow }) {
  const container = pod.containers[0] ?? "";
  const [round, setRound] = useState(0);
  const recent = useApi(`k3s:logs:${project}:${stack}:${pod.name}:${round}`, () => fetchText(logsUrl(project, stack, app, pod.name, container)));
  const [extra, setExtra] = useState("");
  const [error, setError] = useState("");
  const [following, setFollowing] = useState(false);
  const stop = useRef<AbortController | null>(null);
  useEffect(() => () => stop.current?.abort(), []);

  const follow = async () => {
    const ctl = new AbortController();
    stop.current = ctl;
    setFollowing(true);
    setError("");
    try {
      const res = await fetch(logsUrl(project, stack, app, pod.name, container, true), { credentials: "same-origin", signal: ctl.signal });
      if (!res.ok || !res.body) throw new ApiError(res.status, await detailOf(res));
      const reader = res.body.getReader();
      const dec = new TextDecoder();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        const chunk = dec.decode(value, { stream: true });
        setExtra((t) => (t + chunk).slice(-MAX_SHOWN));
      }
    } catch (e) {
      if (!ctl.signal.aborted) setError(e instanceof Error ? e.message : String(e));
    } finally {
      setFollowing(false);
    }
  };

  const text = ((recent.data ?? "") + extra).slice(-MAX_SHOWN);
  return (
    <div aria-label="Logs">
      <p className="actions">
        <button
          type="button"
          disabled={following}
          onClick={() => {
            setExtra("");
            setRound((r) => r + 1);
          }}
        >
          Reload
        </button>
        {following ? (
          <button type="button" onClick={() => stop.current?.abort()}>
            Stop following
          </button>
        ) : (
          <button type="button" onClick={() => void follow()}>
            Follow
          </button>
        )}
      </p>
      {(recent.error || error) && <p role="alert">{recent.error || error}</p>}
      <pre className="log">{text || "(empty)"}</pre>
    </div>
  );
}

/** Does a restart pull the image again (a moving tag)? As the backend decides. */
function pullsAlways(form: AppForm): boolean {
  if (form.pull) return form.pull === "always";
  const tail = form.image.split("/").pop() ?? "";
  if (tail.includes("@")) return false;
  const tag = tail.includes(":") ? tail.split(":")[1] : "";
  return tag === "" || tag === "latest";
}

/** The app's Deployment or StatefulSet as the cluster has it; cluster admins may change it (K3b). */
function Yaml({ project, d }: { project: string; d: AppDetail }) {
  const access = useAccess();
  const { run } = useActions();
  const [shown, setShown] = useState(false);
  const [round, setRound] = useState(0);
  const y = useApi(`k3s:yaml:${project}:${d.stack}:${d.name}:${round}`, () => (shown ? fetchYaml(project, d.stack, d.name) : Promise.resolve(null)));
  const [text, setText] = useState<string | null>(null);
  const [bad, setBad] = useState("");
  const shownText = text ?? (y.data ? JSON.stringify(y.data, null, 2) : "");
  if (!shown)
    return (
      <p>
        <button type="button" onClick={() => (setShown(true), setRound((r) => r + 1))}>
          Show its YAML
        </button>
      </p>
    );
  const apply = () => {
    let obj: unknown;
    try {
      obj = JSON.parse(shownText);
    } catch (e) {
      setBad(`Not valid JSON (which is YAML): ${e instanceof Error ? e.message : String(e)}`);
      return;
    }
    setBad("");
    void run(`Apply ${d.name}'s YAML`, () =>
      putYaml(project, d.stack, d.name, obj).then(() => {
        setText(null);
        setRound((r) => r + 1);
      }),
    );
  };
  return (
    <section aria-label="YAML">
      <h2>YAML</h2>
      <p className="muted">
        Its {d.kind}, as JSON (which is YAML).
        {access.clusterAdmin
          ? " Cluster admins can change it: it's applied as it is (in stacks made here, Pod Security still holds). The form shows only what it set itself: saving the form, Update image or Scale drops what only the YAML set."
          : ""}
      </p>
      {y.error && <p role="alert">{y.error}</p>}
      {access.clusterAdmin ? (
        <>
          <textarea aria-label="YAML" rows={20} className="log" value={shownText} spellCheck={false} onChange={(e) => setText(e.target.value)} />
          {bad && <p role="alert">{bad}</p>}
          <p className="actions">
            <button type="button" className="primary" disabled={text === null} onClick={apply}>
              Apply
            </button>
            <button type="button" disabled={text === null} onClick={() => setText(null)}>
              Undo changes
            </button>
          </p>
        </>
      ) : (
        <pre className="log">{shownText}</pre>
      )}
    </section>
  );
}
