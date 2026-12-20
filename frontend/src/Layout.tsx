import { Link, NavLink, Outlet, useLocation } from "react-router";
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
import { ROLE_LABELS } from "./pages/manage/roles";
import { ActionsContext } from "./actions";
import { useContext, useMemo, useState } from "react";
import JumpBox from "./JumpBox";
import type { Target } from "./jump";

// who sees each page: everyone, a global role ("cluster"), or a cluster admin (D81)
type Item = { to: string; label: string; end?: boolean; also?: string; who?: "cluster" | "admin"; badge?: "beta" | "experimental" };
// the menu in groups, on the left (owner, 2026-12-19, D115 U2.6): it outgrew one row
const NAV: { group: string; items: Item[] }[] = [
  {
    group: "",
    items: [
      { to: "/", label: "Overview", end: true },
      { to: "/alerts", label: "Alerts" },
    ],
  },
  {
    group: "Compute",
    items: [
      { to: "/instances", label: "Instances" },
      { to: "/profiles", label: "Profiles" },
      { to: "/images", label: "Images" },
    ],
  },
  {
    group: "Storage",
    items: [
      { to: "/storage", label: "Storage pools", who: "cluster", end: true, also: "/storage/pools/" },
      // everyone's: project admins upload ISOs and import backups there (D115 docs review)
      { to: "/storage/volumes", label: "Custom volumes" },
      { to: "/ceph", label: "Ceph", who: "cluster" },
    ],
  },
  { group: "Networking", items: [{ to: "/networks", label: "Networks" }] },
  { group: "Beta", items: [] }, // the betas switched on, below
  {
    group: "Manage",
    items: [
      { to: "/projects", label: "Projects" },
      { to: "/users", label: "Users", who: "admin" },
      { to: "/operations", label: "Operations" },
      { to: "/audit", label: "Audit" },
      { to: "/settings", label: "Settings", who: "admin" },
    ],
  },
];

export default function Layout() {
  const { user, onLogout } = useSession();
  const access = useAccess();
  const { pathname } = useLocation();
  const { project, setProject } = useProject();
  const projects = useApi("projects", fetchProjects, 300_000);
  const alerts = useAlertCenter();
  // changes still going, counted in the header (D115 U3.17); none outside the provider
  const running = useContext(ActionsContext)?.running ?? 0;
  // on a narrow screen the menu folds behind a button (D115 U4.21); any navigation folds it
  // again, Back and a link to the page it's on included (review: keyed on the path, Back
  // reopened it)
  const location = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);
  const [menuAt, setMenuAt] = useState(location);
  if (location !== menuAt) {
    setMenuAt(location);
    setMenuOpen(false);
  }
  const name = useInstanceName();
  const trying = featuresOn(useExperimental()).flatMap((f) => (f.nav ? [f.nav] : []));
  const kube = useKubernetes();
  const dr = useReplication() && access.cluster;
  const sees = (n: Item) => !n.who || (n.who === "cluster" ? access.cluster : access.clusterAdmin);
  const platform: Item[] = [
    ...(kube ? [{ to: "/kubernetes", label: "Kubernetes", badge: "beta" as const }] : []),
    ...(dr ? [{ to: "/disaster-recovery", label: "Disaster recovery", badge: "beta" as const }] : []),
  ];
  // experimental features switched on (D101), in their own group
  const groups = [
    ...NAV.map((g) => ({ ...g, items: g.group === "Beta" ? platform : g.items })),
    { group: "Experimental", items: trying.map((n): Item => ({ ...n, badge: "experimental" })) },
  ]
    .map((g) => ({ ...g, items: g.items.filter(sees) }))
    .filter((g) => g.items.length > 0);
  const pageKey = groups.flatMap((g) => g.items.map((n) => `${n.to}|${n.label}`)).join(",");
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const pages = useMemo<Target[]>(() => groups.flatMap((g) => g.items.map((n) => ({ to: n.to, label: n.label, kind: "Page" }))), [pageKey]);
  return (
    <div className="shell">
      {/* focuses the page without changing the address: Settings' tab follows its #hash (review) */}
      <a
        href="#main"
        className="skip-link"
        onClick={(e) => {
          e.preventDefault();
          document.getElementById("main")?.focus();
        }}
      >
        Skip to the page
      </a>
      <aside className="sidebar">
        <Link to="/" className="brand">
          <strong>
          {name === DEFAULT_NAME ? (
            DEFAULT_NAME
          ) : (
            <>
              {name} <span className="muted">· {DEFAULT_NAME}</span>
            </>
          )}
          </strong>
        </Link>
        <button
          type="button"
          className="menu-toggle"
          aria-expanded={menuOpen}
          aria-controls="main-menu"
          onClick={() => setMenuOpen(!menuOpen)}
        >
          Menu
        </button>
      <nav aria-label="Main" id="main-menu" className={menuOpen ? "open" : undefined}>
        {groups.map((g) => (
          // labelled by its visible heading; the first, unheaded, isn't a group (review)
          <div
            key={g.group || "top"}
            className="nav-group"
            role={g.group ? "group" : undefined}
            aria-labelledby={g.group ? `nav-${g.group}` : undefined}
          >
            {g.group && (
              <div className="nav-heading" id={`nav-${g.group}`}>
                {g.group}
              </div>
            )}
            {g.items.map((n) => (
              <NavLink
                key={n.to}
                to={n.to}
                end={n.end}
                // from the folded menu, which hides as it goes: the focus to the page, not lost (review)
                onClick={() => menuOpen && document.getElementById("main")?.focus()}
                // its own pages below it, but not Custom volumes' (D115 review)
                className={({ isActive }) => (isActive || (n.also && pathname.startsWith(n.also)) ? "active" : undefined)}
                title={
                  n.badge === "beta"
                    ? "Beta: supported, but tested live less than the rest"
                    : n.badge === "experimental"
                      ? "Experimental: may change or go away"
                      : undefined
                }
              >
                {n.label}
                {n.badge && (
                  <>
                    {" "}
                    <span className={`${n.badge}-badge`}>{n.badge}</span>
                  </>
                )}
              </NavLink>
            ))}
          </div>
        ))}
      </nav>
      </aside>
      <div className="page">
      <header className="topbar">
        <JumpBox pages={pages} projects={projects.data ?? []} members={access.cluster} />
        <label className="project">
          <span className="label-text">Project</span>{" "}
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
        {running > 0 && (
          <span className="running" title="Their progress is at the bottom right">
            <span aria-hidden="true">⏳</span> {running} {running === 1 ? "change" : "changes"} running
          </span>
        )}
        <AlertBell center={alerts} />
        <ThemeSelect />
        <span>
          <Link to="/account" title="Your password and two-factor sign-in">
            {user.username}
          </Link>{" "}
          ({ROLE_LABELS[user.role]}){" "}
          <button type="button" onClick={onLogout}>
            Sign out
          </button>
        </span>
      </header>
      <AlertNotices center={alerts} />
      <main id="main" tabIndex={-1}>
        <Outlet />
      </main>
      </div>
    </div>
  );
}

// whole names: on a narrow screen the select's label isn't shown (review)
const THEME_LABELS: Record<Theme, string> = { system: "System theme", light: "Light theme", dark: "Dark theme" };

function ThemeSelect() {
  const theme = useThemeChoice();
  return (
    <label className="project">
      <span className="label-text">Theme</span>{" "}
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
