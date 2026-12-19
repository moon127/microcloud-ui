import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { useActions } from "../../actions";
import { useAccess } from "../../access";
import { ApiError } from "../../api";
import Confirm from "../../Confirm";
import AppVolumes from "./AppVolumes";
import PodShell from "./PodShell";
import { CpuCell, MemoryCell, PodGraphs } from "./HotPods";
import { useApi } from "../../useApi";
import {
  deleteApp,
  fetchApp,
  fetchYaml,
  logsUrl,
  pauseJob,
  putYaml,
  restartApp,
  runJob,
  scaleApp,
  setImage,
  withDigest,
  withTag,
  type AppDetail,
  type AppForm,
  type PodRow,
  type RunRow,
  fetchText,
  detailOf,
  fetchPodUsage,
} from "./api";

/** One app in a cluster's stack (D102, K3a): pods, logs, events, and what can be done. */
export default function AppPage() {
  const { project = "", stack = "", app = "" } = useParams();
  const { version } = useActions();
  const detail = useApi(`k3s:app:${project}:${stack}:${app}:${version}`, () => fetchApp(project, stack, app), 5000);
  const d = detail.data;
  return (
    <>
      <h1>
        {app} <span className="beta-badge" title="Beta: supported, but tested live less than the rest">beta</span>
      </h1>
      <p>
        <Link to={`/kubernetes/${encodeURIComponent(project)}?tab=apps`}>Kubernetes in {project}</Link> · stack {stack}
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
  // what its pods use now, and over time once asked (K5m)
  // only the app's own workloads: another's pods aren't tracked by app (review)
  const use = useApi(
    `k3s:pod-usage:${project}:${d.stack}:${d.name}:${d.managed}`,
    () => (d.managed ? fetchPodUsage(project, d.stack, d.name) : Promise.resolve(null)),
    15_000,
  );
  const [graphs, setGraphs] = useState(false);
  const [keep, setKeep] = useState(true);
  const [pod, setPod] = useState("");
  const [shell, setShell] = useState(""); // the pod a shell is open in (D112)
  // clusters are in unrestricted projects, where only global roles may operate (D112 review)
  // and only in its own stacks: the server refuses others' namespaces (docs review)
  const operate = access.cluster && access.can(project, "operate") && d.managed;
  const [newImage, setNewImage] = useState<string | null>(null);
  const [rerun, setRerun] = useState(false);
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
  const job = d.kind === "Job";
  const cron = d.kind === "CronJob";
  const batch = job || cron;
  // one writer per volume (RBD, local), unless each replica has its own (K5a review)
  const oneWriter = !sts && !!volume && !volume.claim && volume.storage_class !== "cephfs";
  const claimsOf = sts ? `claims data-${d.name}-0, data-${d.name}-1…, one per replica` : `claim ${volume?.claim || `${d.name}-data`}`;
  return (
    <section aria-label="App">
      <p>
        {d.images.join(", ")} ·{" "}
        {batch ? (cron ? `a scheduled job, ${d.state ?? "scheduled"}` : `a job, ${d.state ?? ""}`) : `${d.ready} of ${d.replicas} ready`}
        {!d.managed && <span className="muted"> · not deployed by microcloud-ui: shown only, change it with kubectl</span>}
      </p>
      {d.form && (
        <ul className="muted">
          {cron && (
            <li>
              Runs <code>{d.schedule}</code> ({d.time_zone || "UTC"}){d.form.suspend ? ": paused" : ""}; last started{" "}
              {d.last_run || "never"}, last succeeded {d.last_success || "never"}
            </li>
          )}
          {batch && (
            <li>
              A failed run is tried {d.form.retries ?? 2} more time{(d.form.retries ?? 2) === 1 ? "" : "s"}
              {d.form.timeout_minutes ? `; stopped after ${d.form.timeout_minutes} minutes` : ""}
            </li>
          )}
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
      {manage && d.update && <UpdateNote project={project} d={d} />}
      {manage && batch && (
        <p className="actions">
          {cron && (
            <button type="button" className="primary" onClick={() => void run(`Run ${d.name} now`, () => runJob(project, d.stack, d.name).then(() => undefined))}>
              Run now
            </button>
          )}
          {job && d.form && (
            <button type="button" className="primary" onClick={() => setRerun(true)}>
              Run again
            </button>
          )}
          {cron && d.form && (
            <button
              type="button"
              onClick={() =>
                void run(`${d.form?.suspend ? "Resume" : "Pause"} ${d.name}'s schedule`, () =>
                  pauseJob(project, d.stack, d.name, !d.form?.suspend).then(() => undefined),
                )
              }
            >
              {d.form.suspend ? "Resume its schedule" : "Pause its schedule"}
            </button>
          )}
        </p>
      )}
      {rerun && (
        <Confirm
          title={`Run ${d.name} again?`}
          confirmLabel="Run again"
          onCancel={() => setRerun(false)}
          onConfirm={() => {
            setRerun(false);
            void run(`Run ${d.name} again`, () => runJob(project, d.stack, d.name).then(() => undefined));
          }}
        >
          <p>Its last run goes first, with its pods and logs{d.state === "running" ? ": it's still running, and is stopped" : ""}.</p>
        </Confirm>
      )}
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
          {d.form && !batch && pullsAlways(d.form) && (
            <button type="button" onClick={() => void run(`Pull ${d.name}'s image again`, () => restartApp(project, d.stack, d.name).then(() => undefined))}>
              Pull again
            </button>
          )}
          {!batch && (
            <>
              <button type="button" onClick={() => void run(`Restart ${d.name}`, () => restartApp(project, d.stack, d.name).then(() => undefined))}>
                Restart
              </button>
              <button type="button" onClick={() => setScaling(d.replicas)}>
                Scale
              </button>
            </>
          )}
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
            {job
              ? "It runs again with it: its last run (and its logs) goes."
              : cron
                ? "Its next runs use it."
                : `A rolling update: pods are replaced one by one${sts ? ", in order" : oneWriter ? ` (all at once: its ${volume?.storage_class} volume has one writer)` : ""}.`}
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
              deleteApp(project, d.stack, d.name, keep).then(() => navigate(`/kubernetes/${encodeURIComponent(project)}?tab=apps`)),
            );
          }}
        >
          <p>{batch ? "Its runs (pods and logs) and its secret values go." : "Its pods, its Service and its secret values go."}</p>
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
                  <Link to={`/kubernetes/${encodeURIComponent(project)}?tab=networking`}>Retry it on the cluster&apos;s Addresses and web tab</Link> once that&apos;s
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
      {d.runs && <Runs runs={d.runs} cron={cron} />}
      <AppVolumes project={project} stack={d.stack} vols={d.volumes ?? []} manage={manage} history={d.history !== false} levels={d.claim_levels} />
      <h2>Pods</h2>
      {d.pods.length === 0 ? (
        <p className="muted">{batch ? "None: a run's pods are kept with it." : "None running."}</p>
      ) : (
        <div className="scroll">
          <table aria-label="Pods">
            <thead>
              <tr>
                <th>Pod</th>
                {batch && <th>Run</th>}
                <th>Status</th>
                <th>Restarts</th>
                <th>Node</th>
                <th>CPU</th>
                <th>Memory</th>
                {operate && <th />}
              </tr>
            </thead>
            <tbody>
              {d.pods.map((p) => {
                const u = use.data?.rows.find((r) => r.pod === p.name);
                return (
                  <tr key={p.name}>
                    <td>{p.name}</td>
                    {batch && <td>{p.job}</td>}
                    <td>{p.ready ? "Ready" : p.reason || p.phase}</td>
                    <td>{p.restarts}</td>
                    <td>{p.node}</td>
                    {u ? <CpuCell r={u} /> : <td className="muted">—</td>}
                    {u ? <MemoryCell r={u} /> : <td className="muted">—</td>}
                    {operate && (
                      <td className="actions">
                        {p.phase === "Running" && (
                          <button type="button" aria-label={`Shell in ${p.name}`} onClick={() => setShell(p.name)}>
                            Shell
                          </button>
                        )}
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!d.managed && <p className="muted">What its pods use is on the cluster&apos;s page (What pods use): it isn&apos;t microcloud-ui&apos;s.</p>}
          {use.error && <p className="muted">What its pods use: {use.error}</p>}
          {use.data && !use.data.available && <p className="muted">{use.data.why}</p>}
          {d.managed && (
            <details onToggle={(e) => setGraphs(e.currentTarget.open)}>
              <summary>Use over time</summary>
              {use.data && use.data.history === false && (
                <p className="muted">Not kept: metric collection is off in the app&apos;s config.</p>
              )}
              {graphs && use.data?.history !== false && <PodGraphs project={project} stack={d.stack} app={d.name} />}
            </details>
          )}
        </div>
      )}
      {operate && d.pods.some((p) => p.name === shell) && (
        <PodShell
          key={shell}
          project={project}
          stack={d.stack}
          app={d.name}
          pod={d.pods.find((p) => p.name === shell)!}
          onClose={() => setShell("")}
        />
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

/** A job's runs, newest first (K5d). */
function Runs({ runs, cron }: { runs: RunRow[]; cron: boolean }) {
  return (
    <section aria-label="Runs">
      <h2>Runs</h2>
      {runs.length === 0 ? (
        <p className="muted">{cron ? "None yet: the first comes at its scheduled time, or Run now." : "None."}</p>
      ) : (
        <div className="scroll">
          <table aria-label="Runs">
            <thead>
              <tr>
                <th>Run</th>
                <th>State</th>
                <th>Started</th>
                <th>Finished</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.name} className={r.state === "failed" ? "alert-warning" : undefined}>
                  <td>
                    {r.name}
                    {r.manual && <span className="muted"> (by hand)</span>}
                  </td>
                  <td>
                    {r.state}
                    {r.failed_pods > 0 && <span className="muted"> ({r.failed_pods} failed attempt{r.failed_pods === 1 ? "" : "s"})</span>}
                    {r.reason && <div className="muted">{r.reason}</div>}
                  </td>
                  <td>{r.started}</td>
                  <td>{r.finished}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

/** What its image's registry last said (K5d): a new build of its tag, a newer version. */
function UpdateNote({ project, d }: { project: string; d: AppDetail }) {
  const { run } = useActions();
  const u = d.update!;
  const image = d.form?.image ?? u.image;
  const [pending, setPending] = useState<string | null>(null);
  const update = (img: string) => void run(`Update ${d.name} to ${img}`, () => setImage(project, d.stack, d.name, img).then(() => undefined));
  // a job runs again with it, its last run gone: asked first, as Update image does (review)
  const to = (img: string) => (d.kind === "Job" ? setPending(img) : update(img));
  const rebuilt = u.state === "rebuilt";
  if (!rebuilt && !u.newer && !u.newer_major && u.state !== "error") return null;
  return (
    <section aria-label="Image updates">
      {pending && (
        <Confirm
          title={`Run ${d.name} again with ${pending}?`}
          confirmLabel="Run again"
          onCancel={() => setPending(null)}
          onConfirm={() => {
            setPending(null);
            update(pending);
          }}
        >
          <p>It runs again with it: its last run (and its logs) goes.</p>
        </Confirm>
      )}
      {rebuilt && (
        <p className="actions">
          <span>
            {image} has a new build ({u.latest.slice(0, 19)}…){d.kind === "CronJob" && u.pulls_always ? ": its next run pulls it." : "."}
          </span>
          {d.form && !(d.kind === "CronJob" && u.pulls_always) && (
            <button
              type="button"
              onClick={() =>
                u.pulls_always && d.kind !== "Job"
                  ? void run(`Pull ${d.name}'s image again`, () => restartApp(project, d.stack, d.name).then(() => undefined))
                  : to(withDigest(image, u.latest))
              }
            >
              {u.pulls_always && d.kind !== "Job" ? "Pull again" : "Use this build"}
            </button>
          )}
        </p>
      )}
      {u.newer && d.form && (
        <p className="actions">
          <span>A newer version: {u.newer}.</span>
          <button type="button" onClick={() => to(withTag(image, u.newer))}>
            Use {u.newer}
          </button>
        </p>
      )}
      {u.newer_major && (
        <p className="muted">
          A newer major version: {u.newer_major}. Read its release notes first (a database&apos;s data usually needs upgrading); then use Update
          image.
        </p>
      )}
      {u.state === "error" && <p className="muted">Its registry couldn&apos;t say: {u.error}</p>}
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
