import { Link } from "react-router";
import { fetchProjectReplication } from "../../api";
import { useAccess } from "../../access";
import { useHashScroll } from "../../hashScroll";
import { useApi } from "../../useApi";
import ProjectStatus from "./ProjectStatus";

/** A project's page: its disaster recovery (beta, D114), for anyone who can see it. */
export default function ProjectProtection({ project }: { project: string }) {
  const s = useApi(`replication:${project}`, () => fetchProjectReplication(project), 60_000);
  const access = useAccess();
  const p = s.data;
  useHashScroll(p); // an alert's link: /projects/<name>#disaster-recovery
  if (p?.supported === false) return null;
  return (
    <section aria-label="Disaster recovery" id="disaster-recovery">
      <h2>
        Disaster recovery <span className="beta-badge">beta</span>
      </h2>
      {s.error && <p role="alert">{s.error}</p>}
      {p && p.state === "none" && <p>Not protected: no copies of this project go to another MicroCloud.</p>}
      {p && p.state !== "none" && <ProjectStatus p={p} />}
      {access.cluster && (
        <p className="muted">
          <Link to={`/disaster-recovery#project-${project}`}>All protected projects</Link>
        </p>
      )}
    </section>
  );
}
