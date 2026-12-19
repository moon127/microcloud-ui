import { Link } from "react-router";
import { fetchProjects, fetchReplication, fetchReplicationLinks } from "../../api";
import { useActions } from "../../actions";
import { useHashScroll } from "../../hashScroll";
import { useState } from "react";
import { useApi } from "../../useApi";
import { useAccess } from "../../access";
import Links from "./Links";
import ProjectActions, { AcceptButton, ProtectDialog } from "./ProjectActions";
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
            {admin && (
              <ProtectFromHere taken={d.projects.map((p) => p.project)} />
            )}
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

/** Protecting starts here too, not only on a project's page (D115 U2.11). */
function ProtectFromHere({ taken }: { taken: string[] }) {
  const projects = useApi("projects", fetchProjects);
  // as the dialog offers them: links paired from microcloud-ui (review)
  const links = useApi("replication:links", fetchReplicationLinks);
  const linked = (links.data ?? []).some((l) => l.pairing?.state === "active");
  const [pick, setPick] = useState("");
  const [open, setOpen] = useState(false);
  // not default, nor one LXD's replicators would refuse (shared profiles or volumes;
  // the dialog explains those on a project's own page) (review)
  const own = (c: Record<string, string>) => c["features.profiles"] === "true" && c["features.storage.volumes"] === "true";
  const free = (projects.data ?? []).filter((p) => p.name !== "default" && own(p.config ?? {}) && !taken.includes(p.name)).map((p) => p.name);
  const chosen = free.includes(pick) ? pick : ""; // one protected since is gone (review)
  if (projects.error) return <p role="alert">Couldn&apos;t list the projects: {projects.error}</p>;
  if (!links.data) return null;
  if (!linked) return <p className="muted">Link another MicroCloud (above) to protect a project towards it.</p>;
  if (free.length === 0) return null;
  return (
    <div className="actions">
      <label>
        Protect a project{" "}
        <select value={chosen} onChange={(e) => setPick(e.target.value)}>
          <option value="">choose one…</option>
          {free.map((n) => (
            <option key={n}>{n}</option>
          ))}
        </select>
      </label>{" "}
      <button type="button" disabled={!chosen} onClick={() => setOpen(true)}>
        Protect…
      </button>
      {open && chosen && (
        <ProtectDialog
          project={chosen}
          onClose={() => {
            setOpen(false);
            setPick("");
          }}
        />
      )}
    </div>
  );
}
