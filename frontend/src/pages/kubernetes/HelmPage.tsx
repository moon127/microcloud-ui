import { useId, useState } from "react";
import { Link, useParams } from "react-router";
import { useActions } from "../../actions";
import { useAccess } from "../../access";
import Confirm from "../../Confirm";
import { useApi } from "../../useApi";
import StackPicker from "./StackPicker";
import {
  fetchChartVersions,
  fetchHelm,
  fetchHelmDetail,
  fetchStacks,
  installChart,
  uninstallChart,
  upgradeChart,
  type ChartIn,
  type HelmRelease,
} from "./api";

const RELEASE = "[a-z]([a-z0-9\\-]{0,48}[a-z0-9])?";
const BLANK: ChartIn = { name: "", stack: "", chart: "", repo: "", version: "", values: "" };

/** Helm charts (D102, K5e): the cluster's releases; cluster admins install, change and remove
 * charts through k3s's Helm controller. */
export default function HelmPage() {
  const { project = "" } = useParams();
  const access = useAccess();
  const { version } = useActions();
  const list = useApi(`k3s:helm:${project}:${version}`, () => fetchHelm(project), 10_000);
  const admin = access.clusterAdmin;
  const [installing, setInstalling] = useState(false);
  const [open, setOpen] = useState("");
  return (
    <>
      <h1>
        Helm charts <span className="beta-badge" title="Beta: supported, but tested live less than the rest">beta</span>
      </h1>
      <p>
        <Link to={`/kubernetes/${encodeURIComponent(project)}?tab=apps`}>Kubernetes in {project}</Link>
      </p>
      <p className="muted">
        Releases as Helm keeps them in the cluster, however they were installed. Charts installed here go through k3s&apos;s Helm controller
        into a stack (Pod Security baseline applies to their pods); the cluster&apos;s own (Traefik, cert-manager, the storage drivers) and
        ones installed with the helm command are shown only.
        {admin ? " A chart runs with cluster-wide rights while it installs: install only charts you trust." : " Cluster admins install charts."}
      </p>
      {list.error && <p role="alert">{list.error}</p>}
      {list.data && <Releases project={project} releases={list.data.releases} admin={admin} open={open} setOpen={setOpen} />}
      {admin &&
        (installing ? (
          <ChartForm project={project} onDone={() => setInstalling(false)} />
        ) : (
          <p className="actions">
            <button type="button" className="primary" onClick={() => setInstalling(true)}>
              Install a chart
            </button>
          </p>
        ))}
    </>
  );
}

function Releases({
  project,
  releases,
  admin,
  open,
  setOpen,
}: {
  project: string;
  releases: HelmRelease[];
  admin: boolean;
  open: string;
  setOpen: (s: string) => void;
}) {
  if (releases.length === 0) return <p className="muted">No Helm releases.</p>;
  return (
    <>
      <div className="scroll">
        <table aria-label="Helm releases">
          <thead>
            <tr>
              <th>Release</th>
              <th>Namespace</th>
              <th>Chart</th>
              <th>App version</th>
              <th>Status</th>
              <th>Revision</th>
              <th>Updated</th>
            </tr>
          </thead>
          <tbody>
            {releases.map((r) => (
              <tr key={`${r.namespace}/${r.name}`} className={r.status === "failed" ? "alert-warning" : undefined}>
                <td>
                  {admin && r.helmchart?.mine ? (
                    <button type="button" className="link" aria-expanded={open === r.name} onClick={() => setOpen(open === r.name ? "" : r.name)}>
                      {r.name}
                    </button>
                  ) : (
                    r.name
                  )}
                  {!r.helmchart?.mine && <span className="muted"> ({r.helmchart ? "the cluster's own" : "helm command"})</span>}
                </td>
                <td>{r.namespace}</td>
                <td>
                  {r.chart || r.helmchart?.chart} {r.chart_version}
                </td>
                <td>{r.app_version}</td>
                <td>
                  {r.status}
                  {r.status === "failed" && r.description && <div className="muted">{r.description}</div>}
                </td>
                <td>{r.revision || ""}</td>
                <td>{r.updated}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {open && <Detail key={open} project={project} release={open} onClose={() => setOpen("")} />}
    </>
  );
}

/** A chart installed here (cluster admins): its install Job's state and log; change it or remove it. */
function Detail({ project, release, onClose }: { project: string; release: string; onClose: () => void }) {
  const { run, version } = useActions();
  const d = useApi(`k3s:helm:${project}:${release}:${version}`, () => fetchHelmDetail(project, release), 5000);
  const [editing, setEditing] = useState(false);
  const [removing, setRemoving] = useState(false);
  if (d.error) return <p role="alert">{d.error}</p>;
  if (!d.data) return <p role="status">Loading…</p>;
  const x = d.data;
  return (
    <section aria-label={`Chart ${release}`}>
      <h2>{release}</h2>
      <p>
        {x.repo ? `${x.chart} from ${x.repo}` : x.chart}, {x.version ? `version ${x.version}` : "the newest version"}, into stack {x.stack}.
      </p>
      <p className="muted">
        {x.job && x.state !== "gone"
          ? `Its controller's last job (${x.job}): ${x.state}${x.reason ? `, ${x.reason}` : ""}.`
          : "Its controller has no job for it now (not started yet, or done and cleaned up)."}
      </p>
      {x.log && <pre className="log">{x.log}</pre>}
      {editing ? (
        <ChartForm project={project} editing={{ name: x.name, stack: x.stack, chart: x.chart, repo: x.repo, version: x.version, values: x.values ?? "" }} onDone={() => setEditing(false)} />
      ) : (
        <p className="actions">
          <button type="button" onClick={() => setEditing(true)}>
            Change version or values
          </button>
          <button type="button" className="danger" onClick={() => setRemoving(true)}>
            Uninstall
          </button>
          <button type="button" className="link" onClick={onClose}>
            Close
          </button>
        </p>
      )}
      {removing && (
        <Confirm
          title={`Uninstall ${release}?`}
          confirmLabel="Uninstall"
          danger
          onCancel={() => setRemoving(false)}
          onConfirm={() => {
            setRemoving(false);
            void run(`Uninstall ${release}`, () => uninstallChart(project, release).then(onClose));
          }}
        >
          <p>The controller runs helm uninstall: what the chart made goes. Volumes it made usually stay (as the chart says); delete them on the Volumes page.</p>
        </Confirm>
      )}
    </section>
  );
}

/** Install a chart, or change one's version and values. */
function ChartForm({ project, editing, onDone }: { project: string; editing?: ChartIn; onDone: () => void }) {
  const { run } = useActions();
  const stacks = useApi(`k3s:stacks:${project}`, () => fetchStacks(project));
  const [f, setF] = useState<ChartIn>(editing ?? BLANK);
  const [versions, setVersions] = useState<string[] | null>(null);
  const [vError, setVError] = useState("");
  const listId = useId(); // its own: two forms can be open at once (review)
  const oci = f.chart.startsWith("oci://");
  const set = (patch: Partial<ChartIn>) => {
    // another chart or repository: the versions shown were the last one's (review)
    if ("chart" in patch || "repo" in patch) setVersions(null);
    setF({ ...f, ...patch });
  };
  const look = () => {
    setVError("");
    fetchChartVersions(project, f.repo.trim(), f.chart.trim()).then(
      (r) => setVersions(r.versions),
      (e: unknown) => setVError(e instanceof Error ? e.message : String(e)),
    );
  };
  return (
    <form
      aria-label={editing ? `Change ${editing.name}` : "Install a chart"}
      onSubmit={(e) => {
        e.preventDefault();
        const body = { ...f, repo: oci ? "" : f.repo.trim(), chart: f.chart.trim(), version: f.version.trim() };
        if (editing) void run(`Upgrade ${f.name}`, () => upgradeChart(project, body).then(onDone));
        else void run(`Install ${f.name} into ${f.stack}`, () => installChart(project, body).then(onDone));
      }}
    >
      {!editing && (
        <>
          <label className="field">
            Release name
            <input value={f.name} required pattern={RELEASE} maxLength={50} placeholder="e.g. cache" onChange={(e) => set({ name: e.target.value })} />
          </label>
          <StackPicker stacks={(stacks.data ?? []).filter((s) => s.managed && !s.terminating).map((s) => s.name)} value={f.stack} onChange={(stack) => set({ stack })} />
          <label className="field">
            Chart (a name in the repository, or oci://registry/path/chart)
            <input value={f.chart} required placeholder="e.g. redis" onChange={(e) => set({ chart: e.target.value })} />
          </label>
          {!oci && (
            <label className="field">
              Repository (https)
              <input value={f.repo} required type="url" placeholder="e.g. https://charts.example.com/stable" onChange={(e) => set({ repo: e.target.value })} />
            </label>
          )}
        </>
      )}
      <p className="actions">
        <label>
          Version (empty: the newest){" "}
          <input value={f.version} list={listId} placeholder="e.g. 20.1.0" onChange={(e) => set({ version: e.target.value })} />
        </label>
        {!oci && (
          <button type="button" disabled={!f.repo || !f.chart} onClick={look}>
            Show its versions
          </button>
        )}
        {versions && (
          <datalist id={listId}>
            {versions.map((v) => (
              <option key={v} value={v} />
            ))}
          </datalist>
        )}
      </p>
      {versions && <p className="muted">Newest: {versions.slice(0, 5).join(", ") || "none listed"}.</p>}
      {vError && <p role="alert">{vError}</p>}
      <label className="field">
        Values (YAML; empty: the chart&apos;s defaults)
        <textarea rows={10} className="log" spellCheck={false} value={f.values} onChange={(e) => set({ values: e.target.value })} />
      </label>
      <p className="muted">
        Values are kept in the cluster as given (cluster admins see them here): a password in them is readable by anyone with the kubeconfig.
        {editing ? " Saving upgrades the release in place." : ""}
      </p>
      <p className="actions">
        <button type="submit" className="primary" disabled={!f.name || !f.stack || !f.chart}>
          {editing ? "Upgrade" : "Install"}
        </button>
        <button type="button" onClick={onDone}>
          Cancel
        </button>
      </p>
    </form>
  );
}
