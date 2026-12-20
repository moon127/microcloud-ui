import { useState } from "react";
import DocLink from "../../DocLink";
import More from "../../More";
import Tabs from "../../Tabs";
import { tabPanel } from "../../tabPanel";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useActions } from "../../actions";
import { fetchProjects } from "../../api";
import { useAccess } from "../../access";
import Confirm from "../../Confirm";
import { useApi } from "../../useApi";
import { addNetworkPool, addPool, deletePool, fetchClusters, fetchDns, fetchNetworks, fetchUplinks, setDns, STATE, type DnsDefault, type OvnNetwork, type Pool } from "./api";

/** Kubernetes clusters (k3s, beta: D102, D105): one per project. Making one comes first,
 *  then the clusters; the addresses and DNS clusters draw on are their own tab (D115 U2.10). */
export default function ClustersPage() {
  const access = useAccess();
  const [params, setParams] = useSearchParams();
  const setup = access.clusterAdmin && params.get("tab") === "setup";
  const clusters = useApi("k3s:clusters", fetchClusters, 10_000);
  const projects = useApi("projects", fetchProjects);
  const [project, setProject] = useState("");
  const navigate = useNavigate();
  const taken = new Set((clusters.data ?? []).map((c) => c.project));
  const manageable = (projects.data ?? []).map((p) => p.name).filter((n) => access.can(n, "manage"));
  const free = manageable.filter((n) => !taken.has(n));
  const tab = (to: "" | "setup") => {
    const next = new URLSearchParams(params);
    if (to) next.set("tab", to);
    else next.delete("tab");
    setParams(next);
  };
  return (
    <>
      <h1>
        Kubernetes <span className="beta-badge" title="Beta: supported, but tested live less than the rest">beta</span>
      </h1>
      <p className="muted">
        k3s clusters on this MicroCloud: VMs in a project, Ceph volumes through LXD, the API on an OVN load balancer.
        One cluster per project. See the <DocLink page="KUBERNETES.md">Kubernetes guide</DocLink>.
      </p>
      {access.clusterAdmin && (
        <Tabs
          name="kubernetes"
          label="Kubernetes sections"
          tabs={[
            { id: "clusters", label: "Clusters" },
            { id: "setup", label: "Addresses and DNS" },
          ]}
          current={setup ? "setup" : "clusters"}
          onSelect={(id) => tab(id === "setup" ? "setup" : "")}
        />
      )}
      {/* a panel of the tabs only where there are tabs (cluster admins) */}
      <div {...(access.clusterAdmin ? tabPanel("kubernetes", setup ? "setup" : "clusters") : {})}>
      {setup ? (
        <>
          <Pools projects={(projects.data ?? []).map((p) => p.name)} />
          <DnsZone />
        </>
      ) : (
        <>
          <section aria-label="Create a cluster">
            <h2>Create a cluster</h2>
            {access.clusterAdmin && <Ready onSetup={() => tab("setup")} />}
            {projects.error && <p role="alert">Couldn&apos;t list the projects: {projects.error}</p>}
            {projects.data && manageable.length === 0 ? (
              <p className="muted">Making a cluster needs the right to manage a project.</p>
            ) : projects.data && free.length === 0 ? (
              <p className="muted">Every project you can manage already has a cluster: one per project.</p>
            ) : (
              <form
                className="actions"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (project) navigate(`/kubernetes/${encodeURIComponent(project)}`);
                }}
              >
                <label>
                  In the project{" "}
                  <select value={project} onChange={(e) => setProject(e.target.value)} aria-label="Project">
                    <option value="">choose one…</option>
                    {free.map((n) => (
                      <option key={n}>{n}</option>
                    ))}
                  </select>
                </label>{" "}
                <button type="submit" className="primary" disabled={!project}>
                  Continue
                </button>{" "}
                {!project && <span className="muted">Choose a project first: the next page sets the cluster up.</span>}
              </form>
            )}
          </section>
          <h2>Clusters</h2>
          {clusters.error && <p role="alert">{clusters.error}</p>}
          {clusters.data && clusters.data.length === 0 && <p>No clusters yet.</p>}
          {!!clusters.data?.length && (
            <div className="scroll">
              <table aria-label="Clusters">
                <thead>
                  <tr>
                    <th>Project</th>
                    <th>Name</th>
                    <th>Nodes</th>
                    <th>Version</th>
                    <th>State</th>
                  </tr>
                </thead>
                <tbody>
                  {clusters.data.map((c) => (
                    <tr key={c.project}>
                      <td>
                        <Link to={`/kubernetes/${encodeURIComponent(c.project)}`}>{c.project}</Link>
                      </td>
                      <td>{c.name}</td>
                      <td>
                        {c.nodes === 3 ? "3 (HA)" : `${c.nodes}${c.nodes === 1 ? " (development)" : ""}`}
                        {c.agent_names?.length ? ` + ${c.agent_names.length} worker${c.agent_names.length === 1 ? "" : "s"}` : ""}
                      </td>
                      <td>{c.version}</td>
                      <td>{STATE[c.state]}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
      </div>
    </>
  );
}

/** What a cluster draws on, ticked off (cluster admins): an address for its API is recommended;
 *  Services' addresses and DNS for Let's Encrypt are optional. */
function Ready({ onSetup }: { onSetup: () => void }) {
  const uplinks = useApi("k3s:uplinks", fetchUplinks);
  const networks = useApi("k3s:networks", fetchNetworks);
  const dns = useApi("k3s:dns", fetchDns);
  const failed = uplinks.error || networks.error;
  if (failed) return <p className="muted">Couldn&apos;t check the address pools: {failed}</p>;
  if (!uplinks.data || !networks.data) return null;
  const pools = [...uplinks.data.flatMap((u) => u.pools ?? []), ...networks.data.flatMap((n) => n.pools ?? [])];
  const has = (use: Pool["use"]) => pools.some((p) => p.use === use);
  const items = [
    { ok: has("api"), text: "An address pool for clusters' APIs", need: "recommended" },
    { ok: has("services"), text: "An address pool for Services (apps reached from outside)", need: "optional" },
    { ok: !!dns.data?.dns, text: "DNS for Let's Encrypt certificates", need: "optional" },
  ];
  return (
    <>
      <ul className="plain checklist" aria-label="Ready for a cluster">
        {items.map((i) => (
          <li key={i.text}>
            <span aria-hidden="true">{i.ok ? "✓" : i.need === "recommended" ? "✗" : "–"}</span> {i.text}{" "}
            <span className="muted">({i.ok ? "set up" : i.need})</span>
          </li>
        ))}
      </ul>
      {!items[0].ok && (
        <p>
          No pool for clusters&apos; APIs yet: without one, a cluster&apos;s API is reachable only from its own network.{" "}
          <button type="button" onClick={onSetup}>
            Set up addresses
          </button>
        </p>
      )}
    </>
  );
}

/** Load balancer address pools, which clusters' APIs and Services take the next free
 * address from (cluster admins; D102): on each uplink, and inside OVN networks (K4c). */
function Pools({ projects }: { projects: string[] }) {
  const { version } = useActions();
  const uplinks = useApi(`k3s:uplinks:${version}`, fetchUplinks);
  const networks = useApi(`k3s:networks:${version}`, fetchNetworks);
  // a full editor only where a pool can go (no NAT, room beside DHCP) or one is already
  const fits = (n: OvnNetwork) => n.pools.length > 0 || (!n.error && !n.nat && !!n.suggest);
  const usable = (networks.data ?? []).filter(fits);
  const others = (networks.data ?? []).filter((n) => !fits(n));
  const label = (n: OvnNetwork) => `${n.name}${n.project !== "default" ? ` (${n.project})` : ""}`;
  if (uplinks.error) return <p role="alert">{uplinks.error}</p>;
  if (!uplinks.data?.length) return null;
  return (
    <section aria-label="Load balancer address pools">
      <h2>Load balancer address pools</h2>
      <More about="address pools" lead="Where clusters' load balancers may take addresses on each uplink (the network OVN reaches the outside through).">
        <p>
          A pool must be inside the uplink&apos;s routes (<code>ipv4.routes</code>) and clear of the OVN routers&apos; range. One
          inside the uplink&apos;s subnet is answered there; one outside it is reached through BGP, which LXD advertises each
          load balancer&apos;s address to. A cluster takes the first address LXD doesn&apos;t already hold in any project: from its
          project&apos;s own pools first, then the shared ones.
        </p>
      </More>
      {uplinks.data.map((u) => (
        <PoolGroup
          key={u.name}
          name={u.name}
          detail={[
            u.subnet && `gateway ${u.gateway}, ${u.subnet}`,
            u.ovn_ranges && `OVN ${u.ovn_ranges}`,
            u.routes !== undefined && `routes ${u.routes || "none"}`,
            u.bgp !== undefined && (u.bgp ? "BGP" : "no BGP"),
          ]}
          error={u.error}
          pools={u.pools}
          canAdd={!u.missing}
          placeholder="e.g. 192.0.2.64/26 or 192.0.2.11-"
          add={(body) => addPool(u.name, body)}
          projects={projects}
        />
      ))}
      <h3>Inside OVN networks</h3>
      <More about="pools inside OVN networks" lead="A network's own addresses, for clusters on that network, offered before the uplink's.">
        <p>
          Only when the network isn&apos;t NAT&apos;d and your router or BGP sends its subnet to it: on a NAT&apos;d network they&apos;d
          be reachable from inside it only, so they aren&apos;t used. They use none of the uplink&apos;s addresses. A pool must be
          clear of the network&apos;s DHCP ranges (<code>ipv4.dhcp.ranges</code>; without them DHCP hands out the whole subnet).
        </p>
      </More>
      {networks.error && <p role="alert">{networks.error}</p>}
      {networks.data?.length === 0 && <p className="muted">No OVN networks.</p>}
      {usable.map((n) => (
        <PoolGroup
          key={`${n.project}/${n.name}`}
          level={4}
          name={label(n)}
          detail={[
            n.subnet && `${n.subnet}`,
            n.nat !== undefined && (n.nat ? "NAT'd: not used" : "no NAT"),
            n.dhcp !== undefined && (n.dhcp ? (n.dhcp_ranges ? `DHCP ${n.dhcp_ranges}` : "DHCP: the whole subnet") : "no DHCP"),
          ]}
          error={n.error}
          pools={n.pools}
          canAdd={!n.error && !n.nat && !!n.suggest}
          placeholder={n.suggest ? `e.g. ${n.suggest}-` : "e.g. 192.0.2.20-"}
          add={(body) => addNetworkPool(n.project, n.name, body)}
          projects={projects}
        />
      ))}
      {others.length > 0 && (
        <p className="muted">
          Without room for a pool:{" "}
          {others.map((n) => `${label(n)} (${n.error ? "its settings can't be read" : n.nat ? "NAT'd" : "DHCP has the whole subnet"})`).join(", ")}.
        </p>
      )}
    </section>
  );
}

const USE = { api: "Kubernetes APIs", services: "Services" } as const;

function PoolGroup({
  level = 3,
  name,
  detail,
  error,
  pools,
  canAdd,
  placeholder,
  add,
  projects,
}: {
  level?: 3 | 4;
  name: string;
  detail: (string | false | undefined | "")[];
  error: string;
  pools: Pool[];
  canAdd: boolean;
  placeholder: string;
  add: (body: { addresses: string; use: Pool["use"]; project: string }) => Promise<unknown>;
  projects: string[];
}) {
  const { run } = useActions();
  const [addresses, setAddresses] = useState("");
  const [use, setUse] = useState<Pool["use"]>("api");
  const [project, setProject] = useState("");
  const [dropping, setDropping] = useState<Pool | null>(null);
  const shown = detail.filter(Boolean).join(" · ");
  return (
    <div aria-label={`Pools on ${name}`} role="group">
      {dropping && (
        <Confirm
          title={`Delete pool ${dropping.first}–${dropping.last}?`}
          confirmLabel="Delete"
          danger
          onCancel={() => setDropping(null)}
          onConfirm={() => {
            const p = dropping;
            setDropping(null);
            void run(`Delete pool ${p.first}–${p.last}`, () => deletePool(p.id).then(() => undefined));
          }}
        >
          <p>
            Clusters keep the addresses they already have from it; new clusters and services can&apos;t take any more from it.
          </p>
        </Confirm>
      )}
      {level === 3 ? (
        <h3>
          {name} {shown && <span className="muted">{shown}</span>}
        </h3>
      ) : (
        <h4>
          {name} {shown && <span className="muted">{shown}</span>}
        </h4>
      )}
      {error && <p role="alert">{error}</p>}
      {pools.length > 0 && (
        <div className="scroll">
          <table aria-label={`Pools on ${name}`}>
            <thead>
              <tr>
                <th>Addresses</th>
                <th>For</th>
                <th>Cluster</th>
                <th>Next free</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {pools.map((p) => (
                <tr key={p.id}>
                  <td>{p.first === p.last ? p.first : `${p.first}–${p.last}`}</td>
                  <td>{USE[p.use]}</td>
                  <td>{p.project || "all"}</td>
                  <td>{p.error ? <span role="alert">{p.error}</span> : (p.next ?? "none free")}</td>
                  <td>
                    <button type="button" className="danger" onClick={() => setDropping(p)}>
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {canAdd && (
        <form
          aria-label={`Add a pool on ${name}`}
          className="actions"
          onSubmit={(e) => {
            e.preventDefault();
            void run(`Add pool ${addresses} on ${name}`, () => add({ addresses, use, project }).then(() => setAddresses("")));
          }}
        >
          <label>
            Addresses{" "}
            <input size={28} value={addresses} required placeholder={placeholder} onChange={(e) => setAddresses(e.target.value)} />
          </label>
          <label>
            For{" "}
            <select value={use} onChange={(e) => setUse(e.target.value as Pool["use"])}>
              <option value="api">{USE.api}</option>
              <option value="services">{USE.services}</option>
            </select>
          </label>
          <label>
            Cluster{" "}
            <select value={project} onChange={(e) => setProject(e.target.value)}>
              <option value="">all (shared)</option>
              {projects.map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </label>
          <button type="submit">Add</button>
        </form>
      )}
    </div>
  );
}

/** The MicroCloud's DNS zone for clusters' DNS-01 (cluster admins; K4b-3): each cluster
 * can use its own subdomain, with a key made for it that may write there only. */
function DnsZone() {
  const { run, version } = useActions();
  const got = useApi(`k3s:dns:${version}`, fetchDns);
  const [editing, setEditing] = useState(false);
  const [f, setF] = useState<DnsDefault>({ server: "", zone: "", alg: "hmac-sha256" });
  const d = got.data?.dns;
  return (
    <section aria-label="DNS for Let's Encrypt">
      <h2>DNS for Let&apos;s Encrypt</h2>
      <More about="the DNS zone" lead="A DNS zone that takes signed updates (e.g. bind9), so clusters can get Let's Encrypt certificates.">
        <p>
          For DNS-01 over RFC2136: each cluster may use its own subdomain of it (<code>&lt;cluster&gt;.zone</code>), with a key
          made for that cluster which may only write challenge records there. Its lines for bind9 are on the cluster&apos;s page.
        </p>
      </More>
      {got.error && <p role="alert">{got.error}</p>}
      {got.data && (
        <p>{d ? `${d.zone}, through ${d.server} (keys ${d.alg}).` : "None set."}</p>
      )}
      {!editing ? (
        <p className="actions">
          <button
            type="button"
            onClick={() => {
              setF(d ?? { server: "", zone: "", alg: "hmac-sha256" });
              setEditing(true);
            }}
          >
            {d ? "Change" : "Set one"}
          </button>
        </p>
      ) : (
        <form
          aria-label="The DNS zone for clusters"
          onSubmit={(e) => {
            e.preventDefault();
            void run("Set the DNS zone for clusters", () => setDns(f).then(() => setEditing(false)));
          }}
        >
          <label className="field">
            DNS server (its address, :port; empty: none)
            <input value={f.server} placeholder="e.g. 192.0.2.53" onChange={(e) => setF({ ...f, server: e.target.value })} />
          </label>
          <label className="field">
            Zone
            <input value={f.zone} placeholder="e.g. k3s.example.com" disabled={!f.server} onChange={(e) => setF({ ...f, zone: e.target.value })} />
          </label>
          <label className="field">
            Keys&apos; algorithm
            <select value={f.alg} disabled={!f.server} onChange={(e) => setF({ ...f, alg: e.target.value as DnsDefault["alg"] })}>
              <option value="hmac-sha256">hmac-sha256</option>
              <option value="hmac-sha512">hmac-sha512</option>
              <option value="hmac-sha1">hmac-sha1</option>
            </select>
          </label>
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
