import { useState } from "react";
import RestrictedHelp from "../../RestrictedHelp";
import Tabs from "../../Tabs";
import { tabPanel } from "../../tabPanel";
import { Link, useParams, useSearchParams } from "react-router";
import { useActions } from "../../actions";
import { useAccess } from "../../access";
import Confirm from "../../Confirm";
import { useApi, type ApiState } from "../../useApi";
import Capacity from "./Capacity";
import Health from "./Health";
import HotPods from "./HotPods";
import Snapshots from "./Snapshots";
import { UseCell, UsageGraphs } from "./Usage";
import { useNodeUsage } from "./nodeUsage";
import {
  createCluster,
  deleteCluster,
  deleteStack,
  caUrl,
  setAcme,
  bindUrl,
  fetchCertificates,
  fetchText,
  retryCertificate,
  testDnsKey,
  type KeyTest,
  type AcmeSettings,
  fetchAddresses,
  fetchApps,
  fetchUpdates,
  checkUpdates,
  fetchCluster,
  fetchStacks,
  fetchOptions,
  fetchVersions,
  setWeb,
  fetchStorage,
  setStorage,
  AUTO,
  kubeconfigUrl,
  addNodes,
  removeNode,
  fetchKubeconfigs,
  myKubeconfig,
  revokeKubeconfig,
  STATE,
  upgradeCluster,
  type Addresses as AddressList,
  type Cluster,
  type NewCluster,
  type Options,
  type Stack,
  type ImageUpdate,
} from "./api";

/** A project's k3s cluster, or the form to make one (D102). */
export default function ClusterPage() {
  const { project = "" } = useParams();
  const { version } = useActions();
  const access = useAccess();
  const [tick, setTick] = useState(0);
  const [moving, setMoving] = useState(true);
  // quick while it's being made, upgraded or deleted; else every half-minute (D102 review)
  const cluster = useApi(
    `k3s:cluster:${project}:${version}:${tick}`,
    () =>
      fetchCluster(project).then((r) => {
        setMoving(["creating", "deleting", "upgrading", "growing", "restoring"].includes(r.cluster?.state ?? ""));
        return r;
      }),
    moving ? 4000 : 30_000,
  );
  // the previous project's, while this one's loads (D102 review)
  const stale = !!cluster.data?.cluster && cluster.data.cluster.project !== project;
  const c = stale ? undefined : cluster.data?.cluster;
  return (
    <>
      <h1>
        Kubernetes in {project} <span className="beta-badge" title="Beta: supported, but tested live less than the rest">beta</span>
      </h1>
      {cluster.error && <p role="alert">{cluster.error}</p>}
      {cluster.data && !stale && !c && (access.can(project, "manage") ? (
        <CreateForm project={project} onMade={() => setTick((t) => t + 1)} />
      ) : (
        <p>No cluster in {project}.</p>
      ))}
      {c && <ClusterView c={c} onDeleted={() => setTick((t) => t + 1)} />}
    </>
  );
}

const CLUSTER_TABS = [
  { id: "overview", label: "Overview" },
  { id: "apps", label: "Apps" },
  { id: "capacity", label: "Capacity" },
  { id: "networking", label: "Addresses and web" },
  { id: "storage", label: "Storage" },
  { id: "access", label: "kubectl" },
  { id: "maintenance", label: "Maintenance" },
] as const;

function ClusterView({ c, onDeleted }: { c: Cluster; onDeleted: () => void }) {
  const access = useAccess();
  const { run } = useActions();
  const [deleting, setDeleting] = useState(false);
  const [keep, setKeep] = useState(true);
  const [upgradeTo, setUpgradeTo] = useState<string | null>(null);
  const manage = access.can(c.project, "manage");
  const busy = c.state === "creating" || c.state === "deleting" || c.state === "upgrading" || c.state === "growing" || c.state === "restoring";
  const [nodeAction, setNodeAction] = useState<{ add?: "agent" | "servers"; remove?: string } | null>(null);
  const live = c.state === "ready" || c.state === "upgrading" || c.state === "growing";
  // servers first, then workers: drained when there's more than one node (K5g review)
  const many = c.nodes > 1 || !!c.agent_names?.length;
  const ups = c.state === "ready" ? (c.upgrades ?? []) : [];
  const vms = (c.nodes_live ?? []).map((n) => n.name);
  // only running VMs: a stopped one's last figures aren't now's (review)
  const running = (c.nodes_live ?? []).filter((n) => n.status === "Running").map((n) => n.name);
  const { usage, error: usageError } = useNodeUsage(c.project, live ? running : []);
  const [graphs, setGraphs] = useState(false);
  // the page in tabs (D115 U2.10): it had grown to one long scroll. ?tab= so alerts can
  // link to the right one (an upgrade stopped: Maintenance; image updates: Apps)
  const [params, setParams] = useSearchParams();
  const tabs = CLUSTER_TABS.filter((t) => live || t.id === "overview" || t.id === "maintenance");
  const tab = tabs.find((t) => t.id === params.get("tab"))?.id ?? "overview";
  const show = (id: (typeof CLUSTER_TABS)[number]["id"]) => tab === id;
  return (
    <section aria-label="Cluster">
      {/* above the tabs: an alert may link to any of them (review) */}
      {c.error && <p role="alert">{c.error}</p>}
      {c.note && <p role="status">{c.note}</p>}
      <Tabs
        name="cluster"
        label="Cluster sections"
        tabs={tabs}
        current={tab}
        onSelect={(id) => {
          const next = new URLSearchParams(params);
          if (id === "overview") next.delete("tab");
          else next.set("tab", id);
          setParams(next);
        }}
      />
      <div {...tabPanel("cluster", tab)}>
      {show("overview") && (
        <>
      <p>
        <strong>{c.name}</strong>: {shape(c)}, k3s{" "}
        {c.version}, {c.cpu} CPU / {c.memory_gib} GiB / {c.disk_gib} GiB each, on {c.pool} and {c.network}.{" "}
        <strong>{STATE[c.state]}</strong>
        {busy && c.step && <>: {c.step}…</>}
      </p>
      {c.nodes === 1 && (
        <p className="muted">One server: no high availability. If it&apos;s lost, so is the cluster (its volumes stay in Ceph).</p>
      )}
      {c.nodes === 2 && (
        <p role="alert">Two servers: less safe than one (either lost stops the cluster). Add the third: Make it highly available.</p>
      )}
      {live && (
        <p>
          API: <code>https://{c.api_address || c.nodes_live?.[0]?.address || "?"}:6443</code>
          {!c.api_address && <span className="muted"> (a node's address: reachable only from its network)</span>}
        </p>
      )}
      {!!c.nodes_live?.length && (
        <div className="scroll">
          <table aria-label="Nodes">
            <thead>
              <tr>
                <th>Node</th>
                <th>VM</th>
                <th>Member</th>
                <th>Address</th>
                <th>Kubernetes</th>
                <th>Roles</th>
                <th>CPU</th>
                <th>Memory</th>
                <th>Disk</th>
                {manage && <th />}
              </tr>
            </thead>
            <tbody>
              {c.nodes_live.map((n) => (
                <tr key={n.name}>
                  <td>
                    <Link to={`/instances/${encodeURIComponent(c.project)}/${encodeURIComponent(n.name)}`}>{n.name}</Link>
                  </td>
                  <td>{n.status}</td>
                  <td>{n.location ?? ""}</td>
                  <td>{n.address}</td>
                  <td>{n.ready === "yes" ? `Ready, ${n.version}` : n.ready === "no" ? "not Ready" : "—"}</td>
                  <td>{n.roles || (c.agent_names?.includes(n.name) ? "worker" : "")}</td>
                  <UseCell node={n.name} what="CPU" use={usage?.[n.name]} />
                  <UseCell node={n.name} what="memory" use={usage?.[n.name]} />
                  <UseCell node={n.name} what="disk" use={usage?.[n.name]} />
                  {manage && (
                    <td>
                      {c.agent_names?.includes(n.name) && c.state === "ready" && (
                        <button type="button" onClick={() => setNodeAction({ remove: n.name })}>
                          Remove
                        </button>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted">
            Each running VM&apos;s use of what it was given, its latest figures: CPU, memory (what the VM can&apos;t free:
            its page cache isn&apos;t counted) and its root filesystem, which holds container images and pod logs. Volumes
            (Ceph, local pools, network shares) aren&apos;t in it.
            {usageError && <> The metrics can&apos;t say now: {usageError}</>}
          </p>
          {live && (
            <details onToggle={(e) => setGraphs(e.currentTarget.open)}>
              <summary>Graphs</summary>
              {graphs && <UsageGraphs project={c.project} names={vms} />}
            </details>
          )}
        </div>
      )}
      {manage && c.state === "ready" && (
        <p className="actions">
          <button type="button" onClick={() => setNodeAction({ add: "agent" })}>
            Add a worker node
          </button>
          {c.nodes < 3 && (
            <button type="button" onClick={() => setNodeAction({ add: "servers" })}>
              Make it highly available
            </button>
          )}
        </p>
      )}
      {nodeAction && (
        <Confirm
          title={nodeAction.remove ? `Remove worker ${nodeAction.remove}?` : nodeAction.add === "agent" ? "Add a worker node?" : "Make it highly available?"}
          confirmLabel={nodeAction.remove ? "Remove" : "Add"}
          danger={!!nodeAction.remove}
          onCancel={() => setNodeAction(null)}
          onConfirm={() => {
            const a = nodeAction;
            setNodeAction(null);
            if (a.remove) void run(`Remove ${a.remove}`, () => removeNode(c.project, a.remove!).then(() => undefined));
            else if (a.add) void run(a.add === "agent" ? "Add a worker node" : "Add two servers", () => addNodes(c.project, a.add!).then(() => undefined));
          }}
        >
          {nodeAction.remove ? (
            <p>
              Its pods are moved to the other nodes first (drained), then it leaves Kubernetes and its VM is deleted. A pod on a{" "}
              <strong>local</strong> volume on it can&apos;t move: the LXD volume stays on that member&apos;s pool, and the pod waits for a node
              there again.
            </p>
          ) : nodeAction.add === "agent" ? (
            <p>
              Another VM like the others ({c.cpu} CPU, {c.memory_gib} GiB, {c.disk_gib} GiB on {c.pool}), on the member with the fewest of the
              cluster&apos;s nodes, joined as a worker: it runs pods, not the control plane. It counts against the project&apos;s limits.
            </p>
          ) : (
            <p>
              {3 - c.nodes === 1 ? "One more server" : "Two more servers"} like the first ({c.cpu} CPU, {c.memory_gib} GiB, {c.disk_gib} GiB
              each), each on a member without one: three in all, so the cluster carries on if one is lost. They join its etcd one by one.{" "}
              {c.api_address
                ? "The API's load balancer gets all three."
                : "The cluster has no API address: the kubeconfig still points at the first server, so the API isn't highly available."}{" "}
              This can&apos;t be undone here.
            </p>
          )}
        </Confirm>
      )}
          {ups.length > 0 && (
            <p>
              k3s {ups[ups.length - 1]} is available: see <strong>Maintenance</strong>.
            </p>
          )}
          {live && <Health h={c.health} />}
        </>
      )}
      {live && show("capacity") && (
        <>
          <Capacity project={c.project} />
          <HotPods project={c.project} />
        </>
      )}
      {live && show("access") && (
        <>
          <p>
            API: <code>https://{c.api_address || c.nodes_live?.[0]?.address || "?"}:6443</code>
          </p>
          <Kubeconfigs project={c.project} adminFile={manage && c.kubeconfig_set} />
        </>
      )}
      {live && show("apps") && <Apps project={c.project} />}
      {live && show("networking") && <Exposed c={c} />}
      {live && show("storage") && <Storage c={c} />}
      {show("maintenance") && busy && (
        <p role="status">
          The cluster is {STATE[c.state]}
          {c.step && <>: {c.step}…</>}
        </p>
      )}
      {show("maintenance") && !busy && ups.length === 0 && !manage && <p className="muted">No upgrade is available.</p>}
      {show("maintenance") && ups.length > 0 && (
        <section aria-label="Upgrades">
          <p>
            <strong>k3s {ups[ups.length - 1]} available</strong>
            {ups.length > 1 && <> (and {ups[0]}, the newest of {c.version.split(".").slice(0, 2).join(".")})</>}.
          </p>
          {manage && (
            <p className="actions">
              {ups.map((v) => (
                <button key={v} type="button" onClick={() => setUpgradeTo(v)}>
                  Upgrade to {v}
                </button>
              ))}
            </p>
          )}
        </section>
      )}
      {upgradeTo && (
        <Confirm
          title={`Upgrade ${c.name} to ${upgradeTo}?`}
          confirmLabel="Upgrade"
          onCancel={() => setUpgradeTo(null)}
          onConfirm={() => {
            const v = upgradeTo;
            setUpgradeTo(null);
            void run(`Upgrade cluster ${c.name} to ${v}`, () => upgradeCluster(c.project, v).then(onDeleted));
          }}
        >
          <p>First an etcd snapshot, kept on {c.nodes_live?.[0]?.name ?? "the first node"}. Then each node in turn:</p>
          <ul>
            {many && (
              <li>
                drained: its pods move to the others (emptyDir data on it is lost; a pod no controller manages, or a
                disruption budget, stops the drain and the upgrade),
              </li>
            )}
            <li>k3s {upgradeTo} put in (checked against the release&apos;s checksums) and restarted,</li>
            <li>waited for until it&apos;s Ready on {upgradeTo}{many ? ", then uncordoned" : ""}.</li>
          </ul>
          <p>
            {c.nodes > 1
              ? `The cluster keeps running throughout. If a node doesn't come back, it stops there and says which: the nodes before it stay on ${upgradeTo}, which Kubernetes allows, and Upgrade carries on from there.`
              : "One node: its pods keep running, but the API is down while k3s restarts (a minute or so). If it doesn't come back on the new version, it says so, and Upgrade tries again."}
          </p>
        </Confirm>
      )}
      {show("maintenance") && manage && (c.state === "ready" || c.state === "restoring") && <Snapshots c={c} onRestore={onDeleted} />}
      {show("maintenance") && manage && !busy && (
        <p>
          <button type="button" className="danger" onClick={() => setDeleting(true)}>
            Delete the cluster
          </button>
        </p>
      )}
      {deleting && (
        <Confirm
          title={`Delete cluster ${c.name}?`}
          confirmLabel="Delete"
          typeToConfirm={c.name}
          danger
          onCancel={() => setDeleting(false)}
          onConfirm={() => {
            setDeleting(false);
            void run(`Delete cluster ${c.name}`, () => deleteCluster(c.project, keep).then(onDeleted));
          }}
        >
          <p>Its VMs{c.api_address && c.api_address !== AUTO ? ", the API's load balancer" : ""} and the CSI driver's identity go.</p>
          <label>
            <input type="checkbox" checked={keep} onChange={(e) => setKeep(e.target.checked)} /> Keep its volumes (LXD
            custom volumes named csi-…, in {c.project})
          </label>
        </Confirm>
      )}
      </div>
    </section>
  );
}

/** For those who may make one: its options tell of cluster-wide pools (D102 review). */
function CreateForm({ project, onMade }: { project: string; onMade: () => void }) {
  const options = useApi(`k3s:options:${project}`, () => fetchOptions(project));
  const versions = useApi("k3s:versions", fetchVersions);
  if (options.error) return <p role="alert">{options.error}</p>;
  if (!options.data || !versions.data) return <p role="status">Loading…</p>;
  if (options.data.unsupported)
    return (
      <p role="alert">
        {options.data.unsupported}. See &ldquo;Before you start&rdquo; in the Kubernetes guide.
      </p>
    );
  if (options.data.restricted)
    return (
      <>
        <p role="alert">
          {project} is a restricted project. A cluster&apos;s volumes need an LXD fix first: until then, clusters go in
          unrestricted projects only (see the k3s guide).
        </p>
        <RestrictedHelp />
      </>
    );
  return <Form project={project} o={options.data} channels={versions.data.channels} dflt={versions.data.default} onMade={onMade} />;
}

function Form({
  project,
  o,
  channels,
  dflt,
  onMade,
}: {
  project: string;
  o: Options;
  channels: Record<string, string>;
  dflt: string;
  onMade: () => void;
}) {
  const { run } = useActions();
  const pools = o.pools.filter((p) => p.driver !== "cephfs");
  const firstNet = o.networks.find((n) => n.type === "ovn") ?? o.networks[0];
  const [f, setF] = useState<NewCluster>({
    name: "dev",
    nodes: 1,
    preset: "small",
    pool: pools[0]?.name ?? "",
    network: firstNet?.name ?? "",
    version: dflt,
    dns: [],
    api_address: "",
  });
  const [dns, setDns] = useState("");
  // the API's address: the next free one in the uplink's pools where there is one, on
  // whichever network is picked, until the user chooses (D102 review)
  const [lb, setLb] = useState<"auto" | "typed" | "none" | null>(null);
  const set = (patch: Partial<NewCluster>) => setF({ ...f, ...patch });
  const net = o.networks.find((n) => n.name === f.network);
  const ovn = net?.type === "ovn";
  const next = ovn ? net?.next_address : null;
  const chosen = lb ?? (next ? "auto" : "none");
  const mode = chosen === "auto" && !next ? "none" : chosen;
  const apiAddress = !ovn ? "" : mode === "auto" ? AUTO : mode === "typed" ? f.api_address : "";
  const versions = [...new Set(Object.values(channels))].sort().reverse();
  const tooFew = f.nodes === 3 && o.members > 0 && o.members < 3;
  return (
    <form
      aria-label="Make a cluster"
      onSubmit={(e) => {
        e.preventDefault();
        const body = { ...f, dns: dns.split(/[\s,]+/).filter(Boolean), api_address: apiAddress };
        void run(`Make cluster ${f.name}`, () => createCluster(project, body).then(onMade));
      }}
    >
      <p className="muted">No cluster in {project} yet. Making one takes a few minutes; you can watch it here.</p>
      <label className="field">
        Name
        <input
          value={f.name}
          required
          onChange={(e) => set({ name: e.target.value })}
          pattern="[a-z][a-z0-9\-]{0,22}[a-z0-9]"
          title="2 to 24 lower-case letters, digits and -"
        />
      </label>
      <fieldset>
        <legend>Shape</legend>
        <label>
          <input type="radio" name="shape" checked={f.nodes === 1} onChange={() => set({ nodes: 1 })} /> Development: one node (no
          high availability)
        </label>
        <label>
          <input type="radio" name="shape" checked={f.nodes === 3} onChange={() => set({ nodes: 3 })} /> High availability: three
          nodes, one per member
        </label>
        {tooFew && <p role="alert">Three nodes need three cluster members online; {o.members} are.</p>}
      </fieldset>
      <label className="field">
        Node size
        <select
          value={f.preset}
          onChange={(e) => {
            const preset = e.target.value as NewCluster["preset"];
            // custom starts from the smallest preset, not empty fields
            const from = o.presets.small ?? { cpu: 2, memory_gib: 4, disk_gib: 20 };
            set(preset === "custom" ? { preset, cpu: f.cpu ?? from.cpu, memory_gib: f.memory_gib ?? from.memory_gib, disk_gib: f.disk_gib ?? from.disk_gib } : { preset });
          }}
        >
          {Object.entries(o.presets).map(([k, v]) => (
            <option key={k} value={k}>
              {k[0].toUpperCase() + k.slice(1)}: {v.cpu} CPU, {v.memory_gib} GiB, {v.disk_gib} GiB disk
            </option>
          ))}
          <option value="custom">Custom</option>
        </select>
      </label>
      {f.preset === "custom" && (
        <p className="actions">
          <label>
            CPU <input type="number" min={2} max={64} className="narrow" value={f.cpu ?? ""} required onChange={(e) => set({ cpu: Number(e.target.value) })} />
          </label>
          <label>
            Memory (GiB){" "}
            <input type="number" min={3} max={512} className="narrow" value={f.memory_gib ?? ""} required onChange={(e) => set({ memory_gib: Number(e.target.value) })} />
          </label>
          <label>
            Disk (GiB){" "}
            <input type="number" min={20} max={4096} className="narrow" value={f.disk_gib ?? ""} required onChange={(e) => set({ disk_gib: Number(e.target.value) })} />
          </label>
        </p>
      )}
      <label className="field">
        Root disks on
        <select value={f.pool} onChange={(e) => set({ pool: e.target.value })}>
          {pools.map((p) => (
            <option key={p.name} value={p.name}>
              {p.name} ({p.driver})
            </option>
          ))}
        </select>
      </label>
      {pools.find((p) => p.name === f.pool)?.driver === "ceph" && (
        <p className="muted">etcd on Ceph works, but it&apos;s sensitive to latency: a local pool is faster where there is one.</p>
      )}
      <label className="field">
        Network
        <select value={f.network} onChange={(e) => set({ network: e.target.value })}>
          {o.networks.map((n) => (
            <option key={n.name} value={n.name}>
              {n.name} ({n.type})
            </option>
          ))}
        </select>
      </label>
      {ovn && (
        <fieldset>
          <legend>The API&apos;s address (an OVN load balancer on the uplink)</legend>
          {next && (
            <label>
              <input type="radio" name="lb" checked={mode === "auto"} onChange={() => setLb("auto")} /> The next free one in the
              uplink&apos;s pools (now {next})
            </label>
          )}
          <label>
            <input type="radio" name="lb" checked={mode === "typed"} onChange={() => setLb("typed")} /> This one:{" "}
            <input
              aria-label="API address"
              value={f.api_address}
              placeholder="e.g. 192.0.2.20"
              required={mode === "typed"}
              onChange={(e) => {
                setLb("typed"); // typing in it picks it; tabbing through doesn't (D102 review)
                set({ api_address: e.target.value });
              }}
            />
          </label>
          <label>
            <input type="radio" name="lb" checked={mode === "none"} onChange={() => setLb("none")} /> None: the API on a node&apos;s
            address, reachable only from its network
          </label>
          {!next && net?.next_note && <p className="muted">No address to pick: {net.next_note}.</p>}
        </fieldset>
      )}
      <label className="field">
        k3s version
        <select value={f.version} onChange={(e) => set({ version: e.target.value })}>
          {versions.map((v) => (
            <option key={v} value={v}>
              {v}
              {v === dflt ? " (stable)" : ""}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        The nodes&apos; DNS servers (optional; empty: the network&apos;s own)
        <input value={dns} placeholder="e.g. 1.1.1.1" onChange={(e) => setDns(e.target.value)} />
      </label>
      <button type="submit" className="primary" disabled={!f.pool || !f.network || tooFew}>
        Make the cluster
      </button>
    </form>
  );
}

const IPV4 = "((25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])\\.){3}(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])";

const DOMAIN = "[a-z0-9]([a-z0-9\\-]{0,61}[a-z0-9])?(\\.[a-z0-9]([a-z0-9\\-]{0,61}[a-z0-9])?)+";

/** Its web address (K4b): k3s's Traefik on a MicroCloud address, and the cluster's own CA. */
function Web({ c, addrs }: { c: Cluster; addrs: ApiState<AddressList> }) {
  const access = useAccess();
  const { run } = useActions();
  const manage = access.can(c.project, "manage");
  const traefik = addrs.data?.services.find((s) => s.namespace === "kube-system" && s.name === "traefik");
  const [editing, setEditing] = useState(false);
  const [on, setOn] = useState(!!c.web);
  const [address, setAddress] = useState(c.web_address ?? "");
  const [domain, setDomain] = useState(c.ca_domain ?? "");
  const open = () => {
    setOn(true);
    setAddress(c.web_address ?? "");
    setDomain(c.ca_domain ?? "");
    setEditing(true);
  };
  return (
    <section aria-label="Web address">
      <h2>Web address</h2>
      {!c.web ? (
        <p className="muted">Off. Apps&apos; host names (HTTP and HTTPS through k3s&apos;s Traefik) need it.</p>
      ) : (
        <p>
          {traefik?.address ? (
            <>
              <strong>{traefik.address}</strong>, ports 80 and 443. Point apps&apos; host names (or a wildcard) at it in your DNS.
            </>
          ) : (
            <span className="muted">No address yet{traefik?.error ? `: ${traefik.error}` : ": it comes within a few seconds"}.</span>
          )}
        </p>
      )}
      {!!c.web && c.ca_domain && (
        <p>
          The cluster&apos;s CA signs names under <strong>{c.ca_domain}</strong>
          {c.default_zone === c.ca_domain ? `, and Traefik serves *.${c.ca_domain} by default` : ""}.{" "}
          {!c.web_ready || c.web_error ? (
            <span className="muted">{c.web_step || "setting up"}…</span>
          ) : (
            <>
              <a href={caUrl(c.project)} download>
                Download its certificate
              </a>{" "}
              and trust it on your devices.
            </>
          )}
        </p>
      )}
      {!!c.web && !c.ca_domain && c.web_step && (
        <p className="muted" role="status">
          {c.web_step}…
        </p>
      )}
      {c.web_error && <p role="alert">The web address&apos;s setup: {c.web_error}</p>}
      {manage && !editing && (
        <p className="actions">
          <button type="button" onClick={open}>
            {c.web ? "Change" : "Switch on"}
          </button>
        </p>
      )}
      {editing && (
        <form
          aria-label="The web address"
          onSubmit={(e) => {
            e.preventDefault();
            void run(on ? "Set the web address" : "Switch the web address off", () =>
              setWeb(c.project, { enabled: on, address: address.trim(), ca_domain: domain.trim() }).then(() => setEditing(false)),
            );
          }}
        >
          <label>
            <input type="checkbox" checked={on} onChange={(e) => setOn(e.target.checked)} /> On
          </label>
          {!on && !!c.web && (
            <p className="muted" role="note">
              Off: apps&apos; host names stop answering until it&apos;s on again (their settings are kept).
            </p>
          )}
          <label className="field">
            The address (optional; empty: the next free one of the services pool)
            <input value={address} pattern={IPV4} title="an IPv4 address in a services pool" disabled={!on} onChange={(e) => setAddress(e.target.value)} />
          </label>
          <label className="field">
            The cluster&apos;s CA, for names under (optional; e.g. lab.internal)
            <input
              value={domain}
              pattern={DOMAIN}
              title="a domain name, lower-case, e.g. lab.internal"
              disabled={!on}
              onChange={(e) => setDomain(e.target.value.toLowerCase())}
            />
          </label>
          {c.ca_domain && domain.trim() && domain.trim() !== c.ca_domain && (
            <p className="muted" role="note">
              A new domain makes a new CA: trust its certificate again on your devices.
            </p>
          )}
          <p className="actions">
            <button type="submit" className="primary">
              Save
            </button>
            <button type="button" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </p>
        </form>
      )}
      {!!c.web && <LetsEncrypt c={c} manage={manage} />}
    </section>
  );
}

/** Its Services on MicroCloud addresses (K4a): OVN load balancers the app looks after. */
/** Let's Encrypt for apps' host names (K4b-2): HTTP-01 through the web address (a public
 * name and port 80 forwarded to it), DNS-01 through RFC2136 (a DNS server that takes
 * TSIG-signed updates, e.g. bind9), LAN-only names too. */
function LetsEncrypt({ c, manage }: { c: Cluster; manage: boolean }) {
  const { run } = useActions();
  const [editing, setEditing] = useState(false);
  const blank = (): AcmeSettings => ({
    email: c.acme_email ?? "",
    server: c.acme_server ?? "staging",
    http: !!c.acme_http,
    dns_server: c.dns_server ?? "",
    dns_zone: c.dns_zone ?? "",
    dns_key_name: c.dns_key_name ?? "",
    dns_key_alg: c.dns_key_alg ?? "hmac-sha256",
    dns_key_secret: "",
    shared: !!c.dns_shared,
    wildcard: !!c.acme_wildcard,
  });
  const [f, setF] = useState<AcmeSettings>(blank);
  const access = useAccess();
  const [bind, setBind] = useState<string | null>(null);
  const [test, setTest] = useState<KeyTest | null>(null);
  // DNS-01: off, the MicroCloud's zone (a key made here, K4b-3) or one of yours
  const [own, setOwn] = useState(!!c.dns_server && !c.dns_shared);
  const mode = f.shared ? "shared" : own ? "own" : "off";
  const setMode = (m: string) => {
    setOwn(m === "own");
    if (m === "shared") set({ shared: true, dns_server: "" });
    // a key made here isn't yours: its zone, name and secret aren't carried over (review)
    else if (m === "own")
      set(c.dns_shared ? { shared: false, dns_server: "", dns_zone: "", dns_key_name: "", dns_key_secret: "" } : { shared: false, dns_server: f.dns_server || c.dns_server || "" });
    else set({ shared: false, dns_server: "", wildcard: false });
  };
  const set = (patch: Partial<AcmeSettings>) => setF({ ...f, ...patch });
  const on = !!c.acme_http || !!c.dns_zone; // a way to prove names (review)
  return (
    <div role="group" aria-label="Let's Encrypt">
      <h3>Let&apos;s Encrypt</h3>
      {!on ? (
        <p className="muted">Not set up: apps&apos; host names can have certificates everyone trusts, checked by HTTP-01 or DNS-01.</p>
      ) : (
        <p>
          {c.acme_server === "production" ? "Production" : "Staging (untrusted certificates, for trying it)"}
          {c.acme_email ? `, account ${c.acme_email}` : ""}. {c.acme_http ? "HTTP-01 for names reaching the web address from the internet. " : ""}
          {c.dns_zone ? `DNS-01 for names in ${c.dns_zone}, through ${c.dns_server} (key ${c.dns_key_name}). ` : ""}
          {c.acme_wildcard ? `Its wildcard *.${c.dns_zone} is served by default. ` : ""}
          {!c.acme_state ? (
            <span className="muted">Its account is ready.</span>
          ) : ["not set up yet", "registering with Let's Encrypt"].includes(c.acme_state) ? (
            <span className="muted" role="status">
              Its account: {c.acme_state}…
            </span>
          ) : (
            <span role="alert">Its account: {c.acme_state}</span>
          )}
        </p>
      )}
      {manage && !editing && (
        <p className="actions">
          <button
            type="button"
            onClick={() => {
              setF(blank());
              setOwn(!!c.dns_server && !c.dns_shared);
              setBind(null); // shown lines may be about to go stale
              setTest(null); // and a test of the key being changed
              setEditing(true);
            }}
          >
            {on ? "Change Let's Encrypt" : "Set up Let's Encrypt"}
          </button>
          {!!c.dns_zone && (
            <button
              type="button"
              onClick={() =>
                void run("Test the key", (progress) => {
                  progress("from inside the cluster, where cert-manager runs: up to a minute and a half");
                  return testDnsKey(c.project).then(setTest);
                })
              }
            >
              Test the key
            </button>
          )}
          {access.clusterAdmin && !!c.dns_shared && (
            <button type="button" onClick={() => void run("Show the key for bind9", () => fetchText(bindUrl(c.project)).then(setBind))}>
              Its key for bind9
            </button>
          )}
        </p>
      )}
      {test && (
        <div role={test.ok ? "status" : "alert"} aria-label="The key's test">
          {test.ok ? (
            <p>The key works: {test.says} (a test record added and removed).</p>
          ) : (
            <p>
              The key didn&apos;t work, {test.step}: <strong>{test.says}</strong>
              {test.zone ? ` (the server answered for zone ${test.zone})` : ""}.{test.hint ? ` ${test.hint}.` : ""}
            </p>
          )}
          <button type="button" onClick={() => setTest(null)}>
            Dismiss
          </button>
        </div>
      )}
      {bind !== null && (
        <div role="region" aria-label="Its key for bind9">
          <p className="muted">
            Add the key to bind9&apos;s configuration and the grant to the zone&apos;s <code>update-policy</code>, then{" "}
            <code>named-checkconf &amp;&amp; rndc reload</code>. It holds the key&apos;s secret: keep it out of chats and tickets.
          </p>
          <pre className="log">{bind}</pre>
          <button type="button" onClick={() => setBind(null)}>
            Hide it
          </button>
        </div>
      )}
      {editing && (
        <form
          aria-label="Let's Encrypt settings"
          onSubmit={(e) => {
            e.preventDefault();
            // off: no server sent, whatever was typed before (its key then forgotten)
            const body = mode === "off" ? { ...f, dns_server: "", wildcard: false } : f;
            void run("Set Let's Encrypt", () => setAcme(c.project, body).then(() => setEditing(false)));
          }}
        >
          <fieldset>
            <legend>The account</legend>
            <label className="field">
              Email (optional: Let&apos;s Encrypt&apos;s contact for the account)
              <input type="email" value={f.email} onChange={(e) => set({ email: e.target.value })} />
            </label>
            <label className="field">
              Server
              <select value={f.server} onChange={(e) => set({ server: e.target.value as AcmeSettings["server"] })}>
                <option value="staging">Staging: untrusted certificates, generous limits (try it first)</option>
                <option value="production">Production: trusted certificates, strict limits</option>
              </select>
            </label>
          </fieldset>
          <fieldset>
            <legend>HTTP-01</legend>
            <label>
              <input type="checkbox" checked={f.http} onChange={(e) => set({ http: e.target.checked })} /> On: Let&apos;s Encrypt fetches a file
              from each name on port 80 (public DNS to your public address, its port 80 forwarded to the web address)
            </label>
          </fieldset>
          <fieldset>
            <legend>DNS-01 through RFC2136 (optional)</legend>
            <p className="muted">No port opened: LAN-only names too. Names in the zone use it; others use HTTP-01.</p>
            <label>
              <input type="radio" name="dns-mode" checked={mode === "off"} onChange={() => setMode("off")} /> Off
            </label>
            {(c.dns_shared_zone || !!c.dns_shared) && (
              <label>
                <input type="radio" name="dns-mode" checked={mode === "shared"} onChange={() => setMode("shared")} /> The MicroCloud&apos;s
                zone: <strong>{c.dns_shared_zone || c.dns_zone}</strong>
                {!c.dns_shared_zone ? " (no longer offered: kept as it is)" : c.dns_shared && c.dns_zone !== c.dns_shared_zone ? ` (now ${c.dns_shared_zone}: saving makes a new key)` : ""}, with a key made for this cluster (its lines for bind9 after saving)
              </label>
            )}
            <label>
              <input type="radio" name="dns-mode" checked={mode === "own"} onChange={() => setMode("own")} /> A zone and key of mine
            </label>
            <label>
              <input type="checkbox" checked={f.wildcard} disabled={mode === "off"} onChange={(e) => set({ wildcard: e.target.checked })} /> A
              wildcard for the zone, served by default: apps with names directly under it need no certificate of their own
            </label>
          </fieldset>
          {mode === "own" && (
          <fieldset>
            <legend>A zone and key of mine</legend>
            <label className="field">
              DNS server (its address, :port; empty: DNS-01 off, its key forgotten)
              <input value={f.dns_server} placeholder="e.g. 192.0.2.53:53" onChange={(e) => set({ dns_server: e.target.value })} />
            </label>
            <label className="field">
              Zone it updates
              <input value={f.dns_zone} placeholder="e.g. apps.example.com" disabled={!f.dns_server} onChange={(e) => set({ dns_zone: e.target.value })} />
            </label>
            <label className="field">
              TSIG key name
              <input value={f.dns_key_name} placeholder="e.g. mcui-acme" disabled={!f.dns_server} onChange={(e) => set({ dns_key_name: e.target.value })} />
            </label>
            <label className="field">
              Its algorithm
              <select value={f.dns_key_alg} disabled={!f.dns_server} onChange={(e) => set({ dns_key_alg: e.target.value as AcmeSettings["dns_key_alg"] })}>
                <option value="hmac-sha256">hmac-sha256</option>
                <option value="hmac-sha512">hmac-sha512</option>
                <option value="hmac-sha1">hmac-sha1</option>
              </select>
            </label>
            <label className="field">
              Its secret (base64, as in the key file; write-only{c.dns_key_secret_set && f.dns_server && !c.dns_shared ? ", set: empty keeps it" : ""})
              <input
                type="password"
                autoComplete="off"
                value={f.dns_key_secret}
                disabled={!f.dns_server}
                required={!!f.dns_server && (!c.dns_key_secret_set || !!c.dns_shared)}
                onChange={(e) => set({ dns_key_secret: e.target.value })}
              />
            </label>
          </fieldset>
          )}
          <p className="actions">
            <button type="submit" className="primary">
              Save
            </button>
            <button type="button" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </p>
        </form>
      )}
    </div>
  );
}

/** The cluster's certificates and what each is waiting on, with a retry that skips
 * cert-manager's back-off (K4b-4). */
function Certificates({ c }: { c: Cluster }) {
  const access = useAccess();
  const { run, version } = useActions();
  const manage = access.can(c.project, "manage");
  const got = useApi(`k3s:certs:${c.project}:${version}`, () => fetchCertificates(c.project), 30_000);
  if (got.error) return <p className="muted">Certificates: {got.error}</p>;
  if (!got.data?.length) return null;
  const stuck = got.data.filter((x) => !x.ready).length;
  return (
    <section aria-label="Certificates">
      <h2>Certificates</h2>
      {stuck > 0 && <p role="status">{stuck === 1 ? "1 certificate isn't ready." : `${stuck} certificates aren't ready.`}</p>}
      <div className="scroll">
        <table aria-label="Certificates">
          <thead>
            <tr>
              <th>For</th>
              <th>From</th>
              <th>State</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {got.data.map((x) => (
              <tr key={`${x.namespace}/${x.name}`}>
                <td>
                  {x.names.join(", ")}
                  <span className="muted"> ({x.namespace === "kube-system" ? "the cluster's" : x.namespace})</span>
                </td>
                <td>{ISSUER[x.issuer] ?? x.issuer}</td>
                <td className="wrap">
                  {x.ready ? (
                    <>Ready{x.expires ? `, valid until ${x.expires.slice(0, 10)}` : ""}</>
                  ) : (
                    <>
                      <strong>{x.reason || "not ready"}</strong>
                      {x.hint && (
                        <>
                          <br />
                          <span className="muted">Look at: {x.hint}.</span>
                        </>
                      )}
                    </>
                  )}
                </td>
                <td>
                  {manage && !x.ready && x.retry && (
                    <button
                      type="button"
                      aria-label={`Retry ${x.names[0] ?? x.name} now`}
                      onClick={() => void run(`Retry ${x.names[0] ?? x.name}`, () => retryCertificate(c.project, x.namespace, x.name).then(() => undefined))}
                    >
                      Retry now
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted">
        Retry now starts one again at once: cert-manager otherwise waits an hour after a failure (then two, four…). Fix what its
        reason says first.
      </p>
    </section>
  );
}

const ISSUER: Record<string, string> = {
  "mcui-letsencrypt": "Let's Encrypt",
  "mcui-ca": "the cluster's CA",
  "mcui-selfsigned": "self-signed (the CA itself)",
};

/** Its storage classes (K5a): ceph and cephfs always; `local` on a local LXD pool, one
 * copy on the member running the node, for databases that replicate themselves. */
function Storage({ c }: { c: Cluster }) {
  const { run } = useActions();
  const access = useAccess();
  const [editing, setEditing] = useState(false);
  const [pool, setPool] = useState(c.local_pool ?? "");
  const got = useApi(`k3s:storage:${c.project}:${editing}`, () => (editing ? fetchStorage(c.project) : Promise.resolve(null)));
  return (
    <section aria-label="Storage">
      <h2>Storage</h2>
      <p>
        <strong>ceph</strong> (the default) and <strong>cephfs</strong>: replicated by Ceph, volumes follow pods anywhere.{" "}
        {c.local_pool ? (
          <>
            <strong>local</strong>: on LXD pool {c.local_pool}, one copy on the member running the node.
          </>
        ) : (
          <span className="muted">No local storage: a local LXD pool (ZFS, LVM, btrfs or dir) can back a local class.</span>
        )}
      </p>
      <p>
        <Link to={`/kubernetes/${encodeURIComponent(c.project)}/storage`}>Volumes and snapshots</Link>: claims, what uses each, growing one,
        snapshots and restoring one.
      </p>
      {access.clusterAdmin && !editing && (
        <p className="actions">
          <button
            type="button"
            onClick={() => {
              setPool(c.local_pool ?? "");
              setEditing(true);
            }}
          >
            {c.local_pool ? "Change local storage" : "Set up local storage"}
          </button>
        </p>
      )}
      {editing && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void run(pool ? `Local storage on ${pool}` : "Remove local storage", () => setStorage(c.project, pool).then(() => setEditing(false)));
          }}
        >
          {got.error && <p role="alert">{got.error}</p>}
          {got.data && got.data.choices.length === 0 && !c.local_pool && <p className="muted">The MicroCloud has no local LXD pool.</p>}
          <label className="field">
            Local LXD pool
            <select value={pool} onChange={(e) => setPool(e.target.value)}>
              <option value="">none</option>
              {[...new Set([...(got.data?.choices ?? []), ...(c.local_pool ? [c.local_pool] : [])])].map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </label>
          <p className="muted">
            Its volumes are made on the member where the pod&apos;s node runs and can&apos;t move: while that member is evacuated, the node
            (and every pod on it) is stopped, not moved, and its data goes with the member or the node. Another pool remakes the class, only
            while nothing uses it.
          </p>
          <p className="actions">
            <button type="submit" className="primary">
              Save
            </button>
            <button type="button" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </p>
        </form>
      )}
    </section>
  );
}

/** Addresses and the web address, from one fetch (review). */
function Exposed({ c }: { c: Cluster }) {
  const { version } = useActions();
  const got = useApi(`k3s:addresses:${c.project}:${version}`, () => fetchAddresses(c.project), 30_000);
  return (
    <>
      <Addresses got={got} />
      <Web c={c} addrs={got} />
      {!!c.web && <Certificates c={c} />}
    </>
  );
}

function Addresses({ got }: { got: ApiState<AddressList> }) {
  const a = got.data;
  return (
    <section aria-label="Addresses">
      <h2>Addresses</h2>
      {got.error && <p role="alert">{got.error}</p>}
      {a?.error && <p role="alert">Not looked at just now: {a.error}</p>}
      {a && a.services.length === 0 && (
        <p className="muted">
          No app on a MicroCloud address yet. Tick &ldquo;On a MicroCloud address&rdquo; for a port, or make a Service of type
          LoadBalancer.
        </p>
      )}
      {a && a.services.length > 0 && (
        <div className="scroll">
          <table aria-label="Addresses">
            <thead>
              <tr>
                <th>Namespace</th>
                <th>Service</th>
                <th>Address</th>
                <th>Ports</th>
              </tr>
            </thead>
            <tbody>
              {a.services.map((s) => (
                <tr key={`${s.namespace}/${s.name}`}>
                  <td>{s.namespace}</td>
                  <td>{s.name}</td>
                  <td>
                    {s.address || "—"}
                    {s.error && <span className="muted"> ({s.error})</span>}
                  </td>
                  <td>{s.ports.join(", ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {a && (
        <p className="muted">
          {a.next
            ? `Next free address: ${a.next}, from the uplink's services pools (cluster admins: the Kubernetes page).`
            : `No free address: ${a.why}.`}
        </p>
      )}
    </section>
  );
}

/** The cluster's apps, by stack (K3a), and the stacks that can go, with their apps when asked. */
function Apps({ project }: { project: string }) {
  const access = useAccess();
  const { run, version } = useActions();
  const apps = useApi(`k3s:apps:${project}:${version}`, () => fetchApps(project), 10_000);
  // polled too: a stack being deleted is shown so until it's gone (review)
  const stacks = useApi(`k3s:stacks:${project}:${version}`, () => fetchStacks(project), 10_000);
  // images' last update check (K5d)
  const updates = useApi(`k3s:updates:${project}:${version}`, () => fetchUpdates(project), 60_000);
  const manage = access.can(project, "manage");
  const q = encodeURIComponent(project);
  // only once the apps are known: else every stack would look empty (D102 review)
  // every stack of ours can go; one with apps takes them with it, when asked (owner, 2026-11-29)
  const ours = apps.data ? (stacks.data ?? []).filter((s) => s.managed && !s.terminating) : [];
  const going = (stacks.data ?? []).filter((s) => s.terminating).map((s) => s.name);
  const [deleting, setDeleting] = useState(false);
  // what was shown when it was chosen: what's confirmed is what goes (review)
  const [dropping, setDropping] = useState<{ stack: Stack; apps: { name: string; managed: boolean }[] } | null>(null);
  const [withVolumes, setWithVolumes] = useState(false);
  const [withApps, setWithApps] = useState(false);
  const choose = (name: string) => {
    const stack = ours.find((s) => s.name === name);
    setWithApps(false);
    setWithVolumes(false);
    setDropping(stack ? { stack, apps: (apps.data ?? []).filter((a) => a.stack === name).map((a) => ({ name: a.name, managed: a.managed })) } : null);
  };
  return (
    <section aria-label="Apps">
      <h2>Apps</h2>
      {apps.error && <p role="alert">{apps.error}</p>}
      {apps.data && apps.data.length === 0 && <p className="muted">No apps yet.</p>}
      {!!apps.data?.length && (
        <div className="scroll">
          <table aria-label="Apps">
            <thead>
              <tr>
                <th>Stack</th>
                <th>App</th>
                <th>Image</th>
                <th>Ready</th>
              </tr>
            </thead>
            <tbody>
              {apps.data.map((a) => (
                <tr key={`${a.stack}/${a.name}`}>
                  <td>{a.stack}</td>
                  <td>
                    {/* either kind has a page (K5a review: StatefulSets weren't linked) */}
                    <Link to={`/kubernetes/${q}/apps/${encodeURIComponent(a.stack)}/${encodeURIComponent(a.name)}`}>{a.name}</Link>
                    {!a.managed && <span className="muted"> (not ours: shown only)</span>}
                  </td>
                  <td>
                    {a.images.join(", ")}
                    <UpdateBadge u={updates.data?.apps[`${a.stack}/${a.name}`]} />
                  </td>
                  <td>
                    {a.kind === "CronJob" ? (
                      <>
                        {a.state} <span className="muted">({a.schedule})</span>
                      </>
                    ) : a.kind === "Job" ? (
                      a.state
                    ) : (
                      <>
                        {a.ready} / {a.replicas}
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {manage && !apps.error && (
        <p className="actions">
          <Link className="button primary" to={`/kubernetes/${q}/deploy`}>
            Deploy an app
          </Link>
          <Link className="button" to={`/kubernetes/${q}/templates`}>
            From a template
          </Link>
          <Link className="button" to={`/kubernetes/${q}/compose`}>
            Import a Compose file
          </Link>
          <Link className="button" to={`/kubernetes/${q}/helm`}>
            Helm charts
          </Link>
          {ours.length > 0 && (
            <button
              type="button"
              onClick={() => {
                setDropping(null);
                setDeleting(true);
              }}
            >
              Delete a stack…
            </button>
          )}
          {!!apps.data?.length && (
            <button type="button" onClick={() => void run("Check the apps' images for updates", () => checkUpdates(project).then(() => undefined))}>
              Check images now
            </button>
          )}
        </p>
      )}
      {!!apps.data?.length && updates.data && (
        <p className="muted">
          {updates.data.at
            ? `Images last checked for newer ones ${new Date(updates.data.at * 1000).toLocaleString()}${updates.data.error ? ` (${updates.data.error})` : ""}; every six hours.`
            : "Images not checked for newer ones yet: they are every six hours."}
        </p>
      )}
      {!manage && !apps.error && (
        <p>
          <Link to={`/kubernetes/${q}/helm`}>Helm charts</Link>
        </p>
      )}
      {going.length > 0 && <p className="muted">Being deleted: {going.join(", ")}.</p>}
      {deleting && (
        <Confirm
          title={dropping ? `Delete stack ${dropping.stack.name}?` : "Delete a stack"}
          confirmLabel="Delete"
          danger
          confirmDisabled={!dropping || (dropping.apps.length > 0 && !withApps) || (dropping.stack.claims.length > 0 && !withVolumes)}
          onCancel={() => setDeleting(false)}
          onConfirm={() => {
            if (!dropping) return;
            const name = dropping.stack.name;
            setDeleting(false);
            void run(`Delete stack ${name}`, () => deleteStack(project, name, withApps, withVolumes).then(() => undefined));
          }}
        >
          <label className="field">
            Stack
            <select value={dropping?.stack.name ?? ""} onChange={(e) => choose(e.target.value)}>
              <option value="">Choose one</option>
              {ours.map((s) => (
                <option key={s.name} value={s.name}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
          {dropping && (
            <>
              <p>Its stack secrets go with it.</p>
              {dropping.apps.length > 0 && (
                <>
                  <p>
                    It has apps:{" "}
                    {dropping.apps.map((a) => (a.managed ? a.name : `${a.name} (not ours)`)).join(", ")}. Deleting the stack deletes
                    them, and everything else in its namespace.
                  </p>
                  <label>
                    <input type="checkbox" checked={withApps} onChange={(e) => setWithApps(e.target.checked)} /> Delete its apps too
                  </label>
                </>
              )}
              {dropping.stack.claims.length > 0 && (
                <>
                  <p>
                    It keeps volumes: {dropping.stack.claims.join(", ")}. Deleting the stack deletes them, and their LXD volumes.
                  </p>
                  <label>
                    <input type="checkbox" checked={withVolumes} onChange={(e) => setWithVolumes(e.target.checked)} /> Delete its volumes
                    too
                  </label>
                </>
              )}
            </>
          )}
        </Confirm>
      )}
    </section>
  );
}

/** What an app's image's last check found (K5d), in a word. */
function UpdateBadge({ u }: { u?: ImageUpdate }) {
  if (!u) return null;
  if (u.state === "rebuilt") return <span className="muted"> · a new build</span>;
  if (u.newer) return <span className="muted"> · {u.newer} out</span>;
  if (u.newer_major) return <span className="muted"> · {u.newer_major} out (a new major)</span>;
  return null;
}

const ROLE_TEXT = { "cluster-admin": "everything (Kubernetes' cluster-admin)", view: "read the app's stacks (Kubernetes' view: no Secrets)" };

/** Per-user kubeconfigs (K5f): one's own, as one's role allows, revocable; cluster admins see
 * and revoke everyone's. The shared admin kubeconfig stays for managers. */
function Kubeconfigs({ project, adminFile }: { project: string; adminFile: boolean }) {
  const access = useAccess();
  const { run, version } = useActions();
  const list = useApi(`k3s:kubeconfigs:${project}:${version}`, () => fetchKubeconfigs(project));
  const [days, setDays] = useState(30);
  const me = access.user.username;
  const mine = list.data?.kubeconfigs.find((k) => k.username === me);
  const others = (list.data?.kubeconfigs ?? []).filter((k) => k.username !== me);
  const when = (t: number) => new Date(t * 1000).toLocaleString();
  const get = () =>
    void run(`Make my kubeconfig for ${project}`, () =>
      myKubeconfig(project, days).then((r) => {
        const url = URL.createObjectURL(new Blob([r.kubeconfig], { type: "application/yaml" }));
        const a = document.createElement("a");
        a.href = url;
        a.download = r.file;
        document.body.append(a); // in the page, and the URL kept a moment: some browsers
        a.click(); // cancel a download otherwise (review)
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      }),
    );
  return (
    <section aria-label="Kubeconfigs">
      <h2>kubectl</h2>
      {list.error && <p role="alert">{list.error}</p>}
      {adminFile && (
        // whatever the list says: it's the fallback (review)
        <p>
          <a className="button" href={kubeconfigUrl(project)} download>
            The cluster&apos;s admin kubeconfig
          </a>
        </p>
      )}
      {list.data?.role && (
        <>
          <p>
            Your own kubeconfig: {ROLE_TEXT[list.data.role]}, as your role here allows.{" "}
            {mine ? `Yours last until ${when(mine.expires_at)} at the latest; a new one doesn't stop an older one (revoke to stop them all).` : "You have none yet."}
          </p>
          <p className="actions">
            <label>
              Valid for{" "}
              <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
                {[1, 7, 30, 90].map((d) => (
                  <option key={d} value={d}>
                    {d} day{d === 1 ? "" : "s"}
                  </option>
                ))}
              </select>
            </label>
            <button type="button" className="primary" onClick={get}>
              Get my kubeconfig
            </button>
            {mine && (
              <button type="button" onClick={() => void run("Revoke my kubeconfig", () => revokeKubeconfig(project, me).then(() => undefined))}>
                Revoke mine
              </button>
            )}
          </p>
          <p className="muted">
            Revoking stops every kubeconfig you&apos;ve got here within seconds. If your role changes, or you lose the project, yours follows within a
            minute. {adminFile ? "The cluster's admin kubeconfig is shared and can't be revoked: prefer your own." : ""}
          </p>
        </>
      )}
      {access.clusterAdmin && others.length > 0 && (
        <div className="scroll">
          <table aria-label="Kubeconfigs">
            <thead>
              <tr>
                <th>User</th>
                <th>Allowed</th>
                <th>Expires</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {others.map((k) => (
                <tr key={k.username}>
                  <td>{k.username}</td>
                  <td>{k.role === "cluster-admin" ? "everything" : "read the stacks"}</td>
                  <td>{when(k.expires_at)}</td>
                  <td>
                    <button type="button" onClick={() => void run(`Revoke ${k.username}'s kubeconfig`, () => revokeKubeconfig(project, k.username).then(() => undefined))}>
                      Revoke
                    </button>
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

/** "one server (development)", "three servers (high availability)", and its workers. */
function shape(c: Cluster): string {
  const servers = c.nodes === 3 ? "three servers (high availability)" : c.nodes === 2 ? "two servers" : "one server (development)";
  const w = c.agent_names?.length ?? 0;
  return w ? `${servers} and ${w} worker${w === 1 ? "" : "s"}` : servers;
}
