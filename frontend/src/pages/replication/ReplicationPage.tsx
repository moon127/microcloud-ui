import { Link } from "react-router";
import { fetchReplication } from "../../api";
import { useHashScroll } from "../../hashScroll";
import { useApi } from "../../useApi";
import ProjectStatus from "./ProjectStatus";

/** Disaster recovery (beta, D114), phase R1: what's protected, read-only. Linking two
 *  MicroClouds and protecting a project from here come later; today LXD's own commands do
 *  that (the guide says how). */
export default function ReplicationPage() {
  const v = useApi("replication", fetchReplication, 60_000);
  useHashScroll(v.data);
  const d = v.data;
  return (
    <>
      <h1>
        Disaster recovery <span className="beta-badge">beta</span>
      </h1>
      <p className="muted">
        Projects copied to another MicroCloud by LXD&apos;s replicators, so it can take over if this one is lost. Only instances
        and their own volumes are copied: the other side needs the same storage pools, networks and profiles.
      </p>
      {v.error && <p role="alert">{v.error}</p>}
      {d && !d.supported && <p>Not available here: it needs LXD 6.10 or later (MicroCloud 3.4).</p>}
      {d?.supported && (
        <>
          <section aria-label="Linked MicroClouds">
            <h2>Linked MicroClouds</h2>
            {d.links.length === 0 ? (
              <p>No other MicroCloud is linked to this one yet.</p>
            ) : (
              <div className="scroll">
                <table>
                  <thead>
                    <tr>
                      <th scope="col">Name</th>
                      <th scope="col">Addresses</th>
                      <th scope="col">Type</th>
                      <th scope="col">Projects</th>
                      <th scope="col">Replicators</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.links.map((l) => (
                      <tr key={l.name}>
                        <td>
                          {l.name}
                          {l.description && <div className="muted">{l.description}</div>}
                        </td>
                        <td>{l.addresses.join(", ") || "–"}</td>
                        <td>{l.type}</td>
                        <td>{l.projects.join(", ") || "–"}</td>
                        <td>{l.replicators}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
          <section aria-label="Protected projects">
            <h2>Projects</h2>
            {d.projects.length === 0 && <p>No project here is copied to or from another MicroCloud.</p>}
            {d.projects.map((p) => (
              <article key={p.project} id={`project-${p.project}`} aria-label={`Project ${p.project}`}>
                <h3>
                  <Link to={`/projects/${encodeURIComponent(p.project)}`}>{p.project}</Link>{" "}
                  <span className="muted">{p.role === "standby" ? "standby" : p.role === "leader" ? "live here" : ""}</span>
                </h3>
                <ProjectStatus p={p} />
              </article>
            ))}
          </section>
          <p className="muted">
            Read {new Date(d.read_at * 1000).toLocaleTimeString()}. Setting it up, failing over and failing back: the Disaster
            recovery guide in the docs.
          </p>
        </>
      )}
    </>
  );
}
