import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router";
import { ApiError, fetchMe, logout, setCsrf, type Me, type User } from "./api";
import ActionsProvider from "./ActionsProvider";
import { featuresOn } from "./experimental";
import Layout from "./Layout";
import LoadBoundary from "./LoadBoundary";
import Login from "./Login";
import { useCephMaintenance, useExperimental, useKubernetes, useReplication } from "./serverInfo";
import { KUBERNETES_ROUTES } from "./pages/kubernetes";
import { CEPH_MAINTENANCE_ROUTES } from "./pages/ceph";
import { REPLICATION_ROUTES } from "./pages/replication";
import CephPage from "./pages/CephPage";
import CreateInstancePage from "./pages/create/CreateInstancePage";
import InstancePage from "./pages/instance/InstancePage";
import ImagesPage from "./pages/manage/ImagesPage";
import ProfilePage from "./pages/manage/ProfilePage";
import ProfilesPage from "./pages/manage/ProfilesPage";
import PlacementGroupsPage from "./pages/manage/PlacementGroupsPage";
import ProjectPage from "./pages/manage/ProjectPage";
import ProjectsPage from "./pages/manage/ProjectsPage";
import UsersPage from "./pages/manage/UsersPage";
import SettingsPage from "./pages/manage/SettingsPage";
import InstancesPage from "./pages/InstancesPage";
import MemberPage from "./pages/MemberPage";
import AclPage from "./pages/network/AclPage";
import AclsPage from "./pages/network/AclsPage";
import CreateNetworkPage from "./pages/network/CreateNetworkPage";
import NetworkPage from "./pages/network/NetworkPage";
import OvnPage from "./pages/network/OvnPage";
import NetworksPage from "./pages/NetworksPage";
import OperationsPage from "./pages/OperationsPage";
import Overview from "./pages/Overview";
import StoragePage from "./pages/StoragePage";
import CreatePoolPage from "./pages/storage/CreatePoolPage";
import PoolPage from "./pages/storage/PoolPage";
import VolumePage from "./pages/storage/VolumePage";
import VolumesPage from "./pages/storage/VolumesPage";
import AlertsPage from "./pages/AlertsPage";
import AuditPage from "./pages/AuditPage";
import OAuthCallbackPage from "./pages/OAuthCallbackPage";
import { ProjectProvider } from "./ProjectProvider";
import { SessionContext } from "./session";
import TwoFactorSetup from "./TwoFactor";
import AccountPage from "./pages/AccountPage";
import "./index.css";

type State =
  | { kind: "loading" }
  | { kind: "anonymous" }
  | { kind: "user"; user: User }
  // signed in, but two-factor is required and must be set up first (D99)
  | { kind: "setup"; user: User }
  | { kind: "error"; message: string };

export function AppRoutes() {
  const trying = featuresOn(useExperimental()); // switched on in the config (D101)
  // Kubernetes (beta, D105): its pages when it's on, loaded as they're opened
  const kube = useKubernetes() ? [{ name: "kubernetes", routes: KUBERNETES_ROUTES }] : [];
  // Ceph maintenance (beta, D111): the Ceph page's Maintenance tab when it's on
  const care = useCephMaintenance() ? [{ name: "ceph-maintenance", routes: CEPH_MAINTENANCE_ROUTES }] : [];
  // Disaster recovery (beta, D114): its page when it's on
  const dr = useReplication() ? [{ name: "replication", routes: REPLICATION_ROUTES }] : [];
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Overview />} />
        <Route path="instances" element={<InstancesPage />} />
        <Route path="instances/new" element={<CreateInstancePage />} />
        <Route path="instances/:project/:name" element={<InstancePage />} />
        <Route path="members/:name" element={<MemberPage />} />
        <Route path="profiles" element={<ProfilesPage />} />
        <Route path="placement-groups" element={<PlacementGroupsPage />} />
        <Route path="profiles/:project/:name" element={<ProfilePage />} />
        <Route path="images" element={<ImagesPage />} />
        <Route path="projects" element={<ProjectsPage />} />
        <Route path="users" element={<UsersPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="projects/:name" element={<ProjectPage />} />
        <Route path="storage" element={<StoragePage />} />
        <Route path="storage/pools/new" element={<CreatePoolPage />} />
        <Route path="storage/pools/:name" element={<PoolPage />} />
        <Route path="storage/volumes" element={<VolumesPage />} />
        <Route path="storage/volumes/:project/:pool/:name" element={<VolumePage />} />
        <Route path="ceph" element={<CephPage />} />
        <Route path="networks" element={<NetworksPage />} />
        <Route path="networks/new" element={<CreateNetworkPage />} />
        <Route path="networks/:project/:name" element={<NetworkPage />} />
        <Route path="network-acls" element={<AclsPage />} />
        <Route path="ovn" element={<OvnPage />} />
        <Route path="network-acls/:project/:name" element={<AclPage />} />
        <Route path="operations" element={<OperationsPage />} />
        <Route path="warnings" element={<Navigate to="/alerts?tab=lxd" replace />} />
        <Route path="alerts" element={<AlertsPage />} />
        <Route path="audit" element={<AuditPage />} />
        <Route path="oauth/callback" element={<OAuthCallbackPage />} />
        <Route path="account" element={<AccountPage />} />
        {[...trying, ...kube, ...care, ...dr].flatMap((f) =>
          f.routes.map(({ path, page: Page }) => (
            <Route
              key={`${f.name}:${path}`}
              path={path}
              element={
                <LoadBoundary key={path}>
                  <Suspense fallback={<p role="status">Loading…</p>}>
                    <Page />
                  </Suspense>
                </LoadBoundary>
              }
            />
          )),
        )}
        <Route path="*" element={<p>Page not found.</p>} />
      </Route>
    </Routes>
  );
}

const signedIn = (me: Me): State =>
  me.needs_2fa ? { kind: "setup", user: me.user } : { kind: "user", user: me.user };

export default function App() {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    let active = true;
    fetchMe()
      .then((me) => active && setState(signedIn(me)))
      .catch((e: unknown) => {
        if (!active) return;
        if (e instanceof ApiError && e.status === 401) setState({ kind: "anonymous" });
        else setState({ kind: "error", message: e instanceof Error ? e.message : String(e) });
      });
    return () => {
      active = false;
    };
  }, []);

  const expired = useCallback(() => {
    setCsrf(null);
    setState({ kind: "anonymous" });
  }, []);

  const signOut = useCallback(() => {
    // the session is dropped locally even if the server call fails
    logout()
      .catch(() => undefined)
      .then(expired);
  }, [expired]);

  const user = state.kind === "user" ? state.user : null;
  const session = useMemo(
    () => (user ? { user, onExpired: expired, onLogout: signOut } : null),
    [user, expired, signOut],
  );

  switch (state.kind) {
    case "loading":
      return (
        <main>
          <p role="status">Checking session…</p>
        </main>
      );
    case "error":
      return (
        <main>
          <h1>microcloud-ui</h1>
          <p role="alert">Backend unreachable: {state.message}</p>
        </main>
      );
    case "anonymous":
      return (
        <main>
          <Login onLogin={(me) => setState(signedIn(me))} />
        </main>
      );
    case "setup":
      return (
        <main>
          <h1>Set up two-factor sign-in</h1>
          <p>
            Your account must sign in with a code from an authenticator app as well as your password. Set it up to carry
            on, as {state.user.username}.
          </p>
          <TwoFactorSetup
            onDone={() => setState({ kind: "user", user: { ...state.user, two_factor: true } })}
            onExpired={expired}
          />
          <p>
            <button type="button" onClick={signOut}>
              Sign out
            </button>
          </p>
        </main>
      );
    case "user":
      return (
        <SessionContext.Provider value={session}>
          <ProjectProvider>
            {/* the address updates at once, not in a transition: filters typed into a search box
                live there, and React can't control a text input from a transition (D115 review) */}
            <BrowserRouter useTransitions={false}>
              {/* inside the router: a finished toast links to what it changed (D115 U3.17) */}
              <ActionsProvider>
                <AppRoutes />
              </ActionsProvider>
            </BrowserRouter>
          </ProjectProvider>
        </SessionContext.Provider>
      );
  }
}
