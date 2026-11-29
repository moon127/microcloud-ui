import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { useActions } from "../../actions";
import { fetchProjects } from "../../api";
import { useAccess } from "../../access";
import { useApi } from "../../useApi";
import { addPool, deletePool, fetchClusters, fetchUplinks, STATE, type Pool, type Uplink } from "./api";

/** Kubernetes clusters (k3s, experimental, D102): one per project. */
export default function ClustersPage() {
  const access = useAccess();
  const clusters = useApi("k3s:clusters", fetchClusters, 10_000);
  const projects = useApi("projects", fetchProjects);
  const [project, setProject] = useState("");
  const navigate = useNavigate();
  const taken = new Set((clusters.data ?? []).map((c) => c.project));
  const free = (projects.data ?? []).map((p) => p.name).filter((n) => !taken.has(n) && access.can(n, "manage"));
  return (
    <>
      <h1>
        Kubernetes <span className="experimental-badge">experimental</span>
      </h1>
      <p className="muted">
        k3s clusters on this MicroCloud: VMs in a project, Ceph volumes through LXD, the API on an OVN load balancer.
        One cluster per project. See the guide, docs/experimental/k3s.md.
      </p>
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
                  <td>{c.nodes === 3 ? "3 (HA)" : "1 (development)"}</td>
                  <td>{c.version}</td>
                  <td>{STATE[c.state]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {free.length > 0 && (
        <form
          className="actions"
          onSubmit={(e) => {
            e.preventDefault();
            if (project) navigate(`/kubernetes/${encodeURIComponent(project)}`);
          }}
        >
          <label>
            Make a cluster in{" "}
            <select value={project} onChange={(e) => setProject(e.target.value)} aria-label="Project">
              <option value="">a project…</option>
              {free.map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </label>{" "}
          <button type="submit" className="primary" disabled={!project}>
            Continue
          </button>
        </form>
      )}
      {access.clusterAdmin && <Pools projects={(projects.data ?? []).map((p) => p.name)} />}
    </>
  );
}

/** Each uplink's load balancer address pools, which clusters' APIs (and later their
 * Services) take the next free address from (cluster admins; D102). */
function Pools({ projects }: { projects: string[] }) {
  const { version } = useActions();
  const uplinks = useApi(`k3s:uplinks:${version}`, fetchUplinks);
  if (uplinks.error) return <p role="alert">{uplinks.error}</p>;
  if (!uplinks.data?.length) return null;
  return (
    <section aria-label="Load balancer address pools">
      <h2>Load balancer address pools</h2>
      <p className="muted">
        Where clusters&apos; load balancers may take addresses on each uplink. A pool must be inside the uplink&apos;s routes
        (<code>ipv4.routes</code>) and clear of the OVN routers&apos; range. One inside the uplink&apos;s subnet is answered there;
        one outside it is reached through BGP, which LXD advertises each load balancer&apos;s address to. A cluster takes the first
        address LXD doesn&apos;t already hold in any project: from its project&apos;s own pools first, then the shared ones.
        Services pools are for exposing apps (coming next).
      </p>
      {uplinks.data.map((u) => (
        <UplinkPools key={u.name} u={u} projects={projects} />
      ))}
    </section>
  );
}

const USE = { api: "Kubernetes APIs", services: "Services" } as const;

function UplinkPools({ u, projects }: { u: Uplink; projects: string[] }) {
  const { run } = useActions();
  const [addresses, setAddresses] = useState("");
  const [use, setUse] = useState<Pool["use"]>("api");
  const [project, setProject] = useState("");
  return (
    <div aria-label={`Pools on ${u.name}`} role="group">
      <h3>
        {u.name}{" "}
        <span className="muted">
          {u.subnet && `gateway ${u.gateway}, ${u.subnet}`}
          {u.ovn_ranges && ` · OVN ${u.ovn_ranges}`}
          {u.routes !== undefined && ` · routes ${u.routes || "none"}`}
          {u.bgp !== undefined && (u.bgp ? " · BGP" : " · no BGP")}
        </span>
      </h3>
      {u.error && <p role="alert">{u.error}</p>}
      {u.pools.length > 0 && (
        <div className="scroll">
          <table aria-label={`Pools on ${u.name}`}>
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
              {u.pools.map((p) => (
                <tr key={p.id}>
                  <td>{p.first === p.last ? p.first : `${p.first}–${p.last}`}</td>
                  <td>{USE[p.use]}</td>
                  <td>{p.project || "all"}</td>
                  <td>{p.error ? <span role="alert">{p.error}</span> : (p.next ?? "none free")}</td>
                  <td>
                    <button type="button" onClick={() => void run(`Delete pool ${p.first}–${p.last}`, () => deletePool(p.id).then(() => undefined))}>
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {!u.missing && (
        <form
          aria-label={`Add a pool on ${u.name}`}
          className="actions"
          onSubmit={(e) => {
            e.preventDefault();
            void run(`Add pool ${addresses} on ${u.name}`, () =>
              addPool(u.name, { addresses, use, project }).then(() => setAddresses("")),
            );
          }}
        >
          <label>
            Addresses{" "}
            <input size={28} value={addresses} required placeholder="e.g. 192.0.2.64/26 or 192.0.2.11-" onChange={(e) => setAddresses(e.target.value)} />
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
