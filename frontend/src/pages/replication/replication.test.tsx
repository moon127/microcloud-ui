import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../../api";
import type { ProjectReplication, Replicator, ReplicationView } from "../../api";
import { AppRoutes } from "../../App";
import * as serverInfo from "../../serverInfo";
import { resetInstanceName } from "../../serverInfo";
import { renderAt, session } from "../../test/render";
import SettingsPage from "../manage/SettingsPage";
import ProjectProtection from "./ProjectProtection";

const NOW = 1_800_000_000;

const rep = (over: Partial<Replicator> = {}): Replicator => ({
  name: "r1",
  link: "site-b",
  schedule: "@hourly",
  interval: 3600,
  last_run_at: NOW - 600,
  last_run_status: "Completed",
  failed: false,
  warning: "",
  last_success_at: NOW - 600,
  oldest_snapshot_at: NOW - 600,
  ...over,
});

const proj = (over: Partial<ProjectReplication>): ProjectReplication => ({
  project: "web",
  role: "leader",
  link: "site-b",
  replicators: [rep()],
  state: "ok",
  last_good: NOW - 600,
  age: 600,
  interval: 3600,
  copies: null,
  checks: [],
  ...over,
});

const VIEW: ReplicationView = {
  supported: true,
  read_at: NOW,
  links: [
    {
      name: "site-b",
      description: "the other room",
      type: "bidirectional",
      addresses: ["192.0.2.12:8443"],
      projects: ["web"],
      replicators: 1,
    },
  ],
  projects: [
    proj({}),
    proj({
      project: "shop",
      state: "failing",
      replicators: [
        rep({ failed: true, last_run_status: "Failure", warning: "Replication of 1 out of 2 instances failed" }),
      ],
    }),
    proj({ project: "late", age: 3 * 3600, late: "warning" }),
    proj({ project: "later", age: 5 * 3600, late: "critical" }),
    proj({
      project: "db",
      role: "standby",
      state: "standby",
      replicators: [],
      last_good: null,
      age: null,
      interval: null,
      copies: 2,
      checks: [
        { kind: "network", name: "db-net", instances: ["c1", "c2"], text: "network db-net doesn't exist here", blocking: true },
      ],
    }),
    proj({ project: "ready", role: "standby", state: "standby", replicators: [], copies: 1, age: null }),
    proj({ project: "empty", role: "standby", state: "standby", replicators: [], copies: 0, age: null }),
    proj({
      project: "old",
      state: "unprotected",
      replicators: [],
      link: "",
      age: null,
      checks: [
        { kind: "profiles", name: "", instances: [], text: "uses the default project's profiles", blocking: true },
        {
          kind: "volumes-feature",
          name: "",
          instances: [],
          text: "keeps its volumes in the default project, so they aren't copied",
          blocking: false,
        },
      ],
    }),
    proj({ project: "never", state: "never", replicators: [rep({ last_success_at: null })], last_good: null, age: null }),
    proj({ project: "gone", state: "unread", replicators: [], age: null }),
    proj({ project: "byhand", state: "manual", replicators: [rep({ schedule: "", interval: null })], interval: null }),
    proj({
      project: "unread",
      role: "standby",
      state: "standby",
      replicators: [],
      copies: null,
      checks: [{ kind: "unread", name: "", instances: [], text: "not read: boom", blocking: false }],
    }),
  ],
};

beforeEach(() => {
  resetInstanceName();
  vi.spyOn(api, "fetchProjects").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchAlerts").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "queryMetric").mockResolvedValue({ series: [] } as unknown as api.QueryResult);
});
afterEach(() => vi.restoreAllMocks());

const on = (replication = true) =>
  vi.spyOn(api, "fetchHealth").mockResolvedValue({ status: "ok", version: "1", replication });

describe("Disaster recovery, a beta page (D114)", () => {
  it("is in the menu for cluster roles when it's on, and shows what's protected", async () => {
    on();
    vi.spyOn(api, "fetchReplication").mockResolvedValue(VIEW);
    renderAt(<AppRoutes />, { url: "/disaster-recovery", s: session({ user: { username: "v", role: "viewer" } }) });
    expect(await screen.findByRole("link", { name: /Disaster recovery/ })).toHaveTextContent("beta");
    const links = await screen.findByRole("region", { name: "Linked MicroClouds" });
    expect(within(links).getByRole("row", { name: /site-b/ })).toHaveTextContent(
      "site-bthe other room192.0.2.12:8443bidirectionalweb1",
    );
    const web = screen.getByRole("article", { name: "Project web" });
    expect(web).toHaveTextContent("Protected Copied to site-b.");
    expect(web).toHaveTextContent(/Last good copy10m 0s ago/);
    expect(web).toHaveTextContent("every 1h 0m at most");
    expect(within(web).getByRole("link", { name: "web" })).toHaveAttribute("href", "/projects/web");
    expect(within(web).getByRole("figure", { name: "Age of web's last good copy" })).toBeInTheDocument();
    const shop = screen.getByRole("article", { name: "Project shop" });
    expect(within(shop).getAllByText("Failure")[0]).toHaveClass("status", "critical"); // a state as a dot and its word (D115 U4.23)
    expect(shop).toHaveTextContent("Copies failing Copies to site-b are failing");
    expect(shop).toHaveTextContent("Replication of 1 out of 2 instances failed");
    expect(shop).toHaveTextContent(/isn't copied when the other side lacks a network/);
    expect(within(screen.getByRole("article", { name: "Project late" })).getByText("Copies late")).toHaveClass("warning");
    expect(within(screen.getByRole("article", { name: "Project later" })).getByText("Copies late")).toHaveClass("critical");
    expect(web).not.toHaveTextContent("Copies late");
    expect(screen.getByRole("article", { name: "Project gone" })).toHaveTextContent("Couldn't be read LXD couldn't be asked");
    const db = screen.getByRole("article", { name: "Project db" });
    expect(db).toHaveTextContent("A standby copy from site-b: 2 instances copied here");
    expect(db).toHaveTextContent("Not ready These would stop it taking over here:");
    expect(db).toHaveTextContent("network db-net doesn't exist here (c1, c2)");
    expect(db).toHaveTextContent(/Forwards, load balancers and DNS/);
    expect(within(db).queryByRole("figure")).toBeNull();
    expect(screen.getByRole("article", { name: "Project ready" })).toHaveTextContent(
      "1 instance copied here, stopped until a failover.Ready:",
    );
    expect(screen.getByRole("article", { name: "Project empty" })).toHaveTextContent("nothing has been copied here yet");
    const old = screen.getByRole("article", { name: "Project old" });
    expect(old).toHaveTextContent("Live here, with nothing copying it to another MicroCloud");
    expect(old).toHaveTextContent("These would stop it coming back here after a failover:");
    // not a bar to a takeover: a note, not "Not ready" (review)
    expect(old).toHaveTextContent("Note: it keeps its volumes in the default project, so they aren't copied.");
    expect(within(old).getAllByText(/Not ready/)).toHaveLength(1);
    expect(screen.getByRole("article", { name: "Project never" })).toHaveTextContent(/none has finished yet.*none yet/);
    expect(screen.getByRole("article", { name: "Project byhand" })).toHaveTextContent(
      /only when someone runs a copy.*none: copied only when asked/,
    );
    const unread = screen.getByRole("article", { name: "Project unread" });
    expect(unread).toHaveTextContent("Its readiness couldn't be checked: not read: boom");
    expect(unread).toHaveTextContent("what has been copied here couldn't be read");
    expect(unread).not.toHaveTextContent("nothing has been copied");
  });

  it("says so when nothing is linked or protected, or LXD can't", async () => {
    on();
    const get = vi.spyOn(api, "fetchReplication").mockResolvedValue({ ...VIEW, links: [], projects: [] });
    const { unmount } = renderAt(<AppRoutes />, { url: "/disaster-recovery" });
    expect(await screen.findByText("No other MicroCloud is linked to this one yet.")).toBeInTheDocument();
    expect(screen.getByText(/No project here is copied/)).toBeInTheDocument();
    unmount();
    get.mockResolvedValue({ supported: false, links: [], projects: [], read_at: NOW });
    renderAt(<AppRoutes />, { url: "/disaster-recovery" });
    expect(await screen.findByText(/needs LXD 6.10 or later/)).toBeInTheDocument();
  });

  it("isn't there when it's off, nor in a project user's menu", async () => {
    on(false);
    renderAt(<AppRoutes />, { url: "/disaster-recovery" });
    expect(await screen.findByText("Page not found.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Disaster recovery/ })).toBeNull();
  });

  it("isn't in a project user's menu even when on", async () => {
    on();
    renderAt(<AppRoutes />, {
      url: "/nowhere",
      s: session({ user: { username: "pat", role: "project", grants: { web: "viewer" } } }),
    });
    await waitFor(() => expect(api.fetchHealth).toHaveBeenCalled());
    await screen.findByRole("link", { name: "Instances" });
    expect(screen.queryByRole("link", { name: /Disaster recovery/ })).toBeNull();
  });
});

describe("A project's page: its disaster recovery (D114)", () => {
  it("is a section of the project's page when it's on", async () => {
    on();
    vi.spyOn(api, "fetchProject").mockResolvedValue({ name: "web", description: "", config: {}, used_by: [] } as never);
    vi.spyOn(api, "fetchProjectReplication").mockResolvedValue(proj({}));
    renderAt(<AppRoutes />, { url: "/projects/web" });
    const s = await screen.findByRole("region", { name: "Disaster recovery" });
    expect(await within(s).findByText(/Copied to site-b/)).toBeInTheDocument();
  });

  it("shows its state to anyone who can see it", async () => {
    vi.spyOn(api, "fetchProjectReplication").mockResolvedValue(proj({}));
    renderAt(<ProjectProtection project="web" />, {
      s: session({ user: { username: "pat", role: "project", grants: { web: "viewer" } } }),
    });
    const s = await screen.findByRole("region", { name: "Disaster recovery" });
    expect(await within(s).findByText(/Copied to site-b/)).toBeInTheDocument();
    expect(within(s).queryByRole("link", { name: "All protected projects" })).toBeNull(); // a cluster page
  });

  it("says when it isn't protected, links the overview for cluster roles, and hides without LXD's support", async () => {
    const get = vi.spyOn(api, "fetchProjectReplication").mockResolvedValue({ ...proj({ state: "none", role: "" }), supported: true });
    const { unmount } = renderAt(<ProjectProtection project="lab" />);
    expect(await screen.findByText(/Not protected: no copies/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "All protected projects" })).toHaveAttribute(
      "href",
      "/disaster-recovery#project-lab",
    );
    unmount();
    get.mockResolvedValue({ ...proj({ state: "none" }), supported: false });
    renderAt(<ProjectProtection project="other" />);
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Disaster recovery" })).toBeNull());
  });
});

describe("Disaster recovery on Settings (D114)", () => {
  beforeEach(() => {
    vi.spyOn(api, "fetchAlertSettings").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "fetchNotifyKinds").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "fetchSignInSettings").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "fetchGeneralSettings").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "fetchChannels").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "fetchHostDeviceSettings").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "fetchKubernetesSetting").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "fetchCephMaintenanceSetting").mockReturnValue(new Promise(() => {}));
  });
  const region = async () => within(await screen.findByRole("region", { name: "Disaster recovery" }));

  it("switches it on and off, and the menu follows", async () => {
    vi.spyOn(api, "fetchReplicationSetting").mockResolvedValue({ enabled: false, supported: true });
    const put = vi.spyOn(api, "updateReplicationSetting").mockResolvedValue({ enabled: true, supported: true });
    const menu = vi.spyOn(serverInfo, "setReplication");
    renderAt(<SettingsPage />, { url: "/settings#features" });
    const s = await region();
    expect(s.getByRole("heading")).toHaveTextContent("beta");
    const box = await s.findByRole("checkbox", { name: /copied to a second MicroCloud/ });
    expect(box).not.toBeChecked();
    fireEvent.click(box);
    await waitFor(() => expect(put).toHaveBeenCalledWith(true));
    await waitFor(() => expect(menu).toHaveBeenCalledWith(true));
  });

  it("can't be switched on without LXD's replicators", async () => {
    vi.spyOn(api, "fetchReplicationSetting").mockResolvedValue({ enabled: false, supported: false });
    renderAt(<SettingsPage />, { url: "/settings#features" });
    const s = await region();
    expect(await s.findByRole("checkbox")).toBeDisabled();
    expect(s.getByText(/needs LXD 6.10 or later/)).toBeInTheDocument();
  });

  it("checks its alert threshold in times the schedule", async () => {
    vi.spyOn(api, "fetchReplicationSetting").mockReturnValue(new Promise(() => {}));
    vi.mocked(api.fetchAlertSettings).mockResolvedValue({
      enabled: true,
      interval_seconds: 30,
      retention_days: 90,
      thresholds: { replication: [2, 4] },
      disabled: [],
      rules: [{ name: "replication", description: "Disaster recovery (beta)", threshold: "replication" }],
    } as unknown as api.AlertSettingsView);
    const put = vi.spyOn(api, "updateAlertSettings").mockResolvedValue(undefined as never);
    renderAt(<SettingsPage />, { url: "/settings#alerts" });
    const alerts = within(await screen.findByRole("region", { name: "Alerts" }));
    expect(alerts.getByText(/times a project's/)).toBeInTheDocument();
    const fields = alerts.getAllByRole("spinbutton");
    fireEvent.change(fields[0], { target: { value: "0.5" } });
    fireEvent.click(alerts.getByRole("button", { name: /Save/ }));
    expect(await alerts.findByText(/replication: times the schedule/)).toBeInTheDocument();
    fireEvent.change(fields[0], { target: { value: "3" } });
    fireEvent.click(alerts.getByRole("button", { name: /Save/ }));
    await waitFor(() => expect(put).toHaveBeenCalledWith({ thresholds: { replication: [3, 4] } }));
  });
});
