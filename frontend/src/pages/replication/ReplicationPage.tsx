import { Link } from "react-router";
import { fetchReplication } from "../../api";
import { useActions } from "../../actions";
import { useHashScroll } from "../../hashScroll";
import { useApi } from "../../useApi";
import { useAccess } from "../../access";
import Links from "./Links";
import ProjectActions, { AcceptButton } from "./ProjectActions";
import ProjectStatus from "./ProjectStatus";

/** Disaster recovery (beta, D114): the linked MicroClouds, projects offered to accept as
 *  standbys, and every protected project, with cluster admins' actions. */
export default function ReplicationPage() {
  const { version } = useActions();
  const v = useApi(`replication:${version}`, fetchReplication, 60_000);
  const admin = useAccess().clusterAdmin;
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
          <Links view={d} admin={admin} />
          {admin && !!d.offers?.length && (
            <section aria-label="Waiting to be accepted">
              <h2>Waiting to be accepted here</h2>
              <p className="muted">Projects a linked MicroCloud protects towards this one.</p>
              <ul>
                {d.offers.map((o) => (
                  <li key={`${o.link}:${o.project}`}>
                    <strong>{o.project}</strong> from {o.link} <AcceptButton offer={o} />
                  </li>
                ))}
              </ul>
            </section>
          )}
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
                {admin && <ProjectActions p={p} />}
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
