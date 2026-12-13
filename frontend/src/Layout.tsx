import { Link, NavLink, Outlet } from "react-router";
import { AlertBell, AlertNotices } from "./AlertBell";
import { useAlertCenter } from "./alertCenter";
import { fetchProjects } from "./api";
import { useProject } from "./project";
import { applyTheme, THEMES, useThemeChoice, type Theme } from "./theme";
import { useSession } from "./session";
import { useApi } from "./useApi";
import { useAccess } from "./access";
import { featuresOn } from "./experimental";
import { DEFAULT_NAME, useExperimental, useInstanceName, useKubernetes, useReplication } from "./serverInfo";

// who sees each page: everyone, a global role ("cluster"), or a cluster admin (D81)
const NAV: { to: string; label: string; end?: boolean; who?: "cluster" | "admin" }[] = [
  { to: "/", label: "Overview", end: true },
  { to: "/instances", label: "Instances" },
  { to: "/profiles", label: "Profiles" },
  { to: "/images", label: "Images" },
  { to: "/projects", label: "Projects" },
  { to: "/storage", label: "Storage", who: "cluster" },
  { to: "/ceph", label: "Ceph", who: "cluster" },
  { to: "/networks", label: "Networks" },
  { to: "/operations", label: "Operations" },
  { to: "/alerts", label: "Alerts" },
  { to: "/audit", label: "Audit" },
  { to: "/users", label: "Users", who: "admin" },
  { to: "/settings", label: "Settings", who: "admin" },
];

export default function Layout() {
  const { user, onLogout } = useSession();
  const access = useAccess();
  const { project, setProject } = useProject();
  const projects = useApi("projects", fetchProjects, 300_000);
  const alerts = useAlertCenter();
  const name = useInstanceName();
  const trying = featuresOn(useExperimental()).flatMap((f) => (f.nav ? [f.nav] : []));
  const kube = useKubernetes();
  const dr = useReplication() && access.cluster;
  return (
    <>
      <header className="topbar">
        <strong>
          {name === DEFAULT_NAME ? (
            DEFAULT_NAME
          ) : (
            <>
              {name} <span className="muted">· {DEFAULT_NAME}</span>
            </>
          )}
        </strong>
        <nav aria-label="Main">
          {NAV.filter((n) => !n.who || (n.who === "cluster" ? access.cluster : access.clusterAdmin)).map((n) => (
            <NavLink key={n.to} to={n.to} end={n.end}>
              {n.label}
            </NavLink>
          ))}
          {kube && (
            <NavLink to="/kubernetes" title="Beta: supported, but tested live less than the rest">
              Kubernetes <span className="beta-badge">beta</span>
            </NavLink>
          )}
          {dr && (
            <NavLink to="/disaster-recovery" title="Beta: supported, but tested live less than the rest">
              Disaster recovery <span className="beta-badge">beta</span>
            </NavLink>
          )}
          {/* experimental features switched on (D101) */}
          {trying
            .filter((n) => !n.who || (n.who === "cluster" ? access.cluster : access.clusterAdmin))
            .map((n) => (
              <NavLink key={n.to} to={n.to} title="Experimental: may change or go away">
                {n.label} <span className="experimental-badge">experimental</span>
              </NavLink>
            ))}
        </nav>
        <label className="project">
          Project{" "}
          <select value={project} onChange={(e) => setProject(e.target.value)}>
            <option value="">All projects</option>
            {(projects.data ?? []).map((p) => (
              <option key={p.name} value={p.name}>
                {p.name}
              </option>
            ))}
            {project && !(projects.data ?? []).some((p) => p.name === project) && (
              <option value={project}>{project}</option>
            )}
          </select>
        </label>
        <AlertBell center={alerts} />
        <ThemeSelect />
        <span>
          <Link to="/account" title="Your password and two-factor sign-in">
            {user.username}
          </Link>{" "}
          ({user.role}){" "}
          <button type="button" onClick={onLogout}>
            Sign out
          </button>
        </span>
      </header>
      <AlertNotices center={alerts} />
      <main>
        <Outlet />
      </main>
    </>
  );
}

const THEME_LABELS: Record<Theme, string> = { system: "System", light: "Light", dark: "Dark" };

function ThemeSelect() {
  const theme = useThemeChoice();
  return (
    <label className="project">
      Theme{" "}
      <select value={theme} onChange={(e) => applyTheme(e.target.value as Theme)}>
        {THEMES.map((t) => (
          <option key={t} value={t}>
            {THEME_LABELS[t]}
          </option>
        ))}
      </select>
    </label>
  );
}
