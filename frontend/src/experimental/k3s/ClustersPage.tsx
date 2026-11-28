import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { fetchProjects } from "../../api";
import { useAccess } from "../../access";
import { useApi } from "../../useApi";
import { fetchClusters, STATE } from "./api";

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
    </>
  );
}
