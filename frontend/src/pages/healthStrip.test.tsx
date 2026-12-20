import { screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../api";
import { resetInstanceName } from "../serverInfo";
import { renderAt, session } from "../test/render";
import HealthStrip from "./HealthStrip";
import * as k8s from "./kubernetes/api";

const member = (name: string, status: string) => ({ name, status }) as api.Member;

beforeEach(() => resetInstanceName());
afterEach(() => vi.restoreAllMocks());

function setup(over: { members?: api.Member[]; ceph?: Partial<api.CephState>; alerts?: Partial<api.AlertRow>[]; health?: Partial<api.Health> } = {}) {
  vi.spyOn(api, "fetchHealth").mockResolvedValue({ status: "ok", version: "1", ...over.health });
  vi.spyOn(api, "fetchMembers").mockResolvedValue(over.members ?? [member("m1", "Online"), member("m2", "Online")]);
  vi.spyOn(api, "fetchCeph").mockResolvedValue({ enabled: true, health: { status: "HEALTH_OK", checks: [] }, ...over.ceph } as api.CephState);
  vi.spyOn(api, "fetchOvn").mockResolvedValue({ networks: [{ name: "web", chassis: "m1", state_error: null } as api.OvnNetwork], uplinks: [] });
  vi.spyOn(api, "fetchAlerts").mockResolvedValue((over.alerts ?? []) as api.AlertRow[]);
  vi.spyOn(api, "fetchReplication").mockResolvedValue({
    supported: true, links: [], read_at: 0,
    projects: [
      { project: "web", role: "leader", replicators: [{}], state: "ok", age: 600 },
      { project: "db", role: "leader", replicators: [{}], state: "failing", age: 90 },
    ] as api.ProjectReplication[],
  });
  vi.spyOn(k8s, "fetchClusters").mockResolvedValue([{ name: "lab", state: "ready" }, { name: "dev", state: "creating" }] as k8s.Cluster[]);
}
const tile = (label: string) => screen.getByText(label).closest(".tile") as HTMLElement;

describe("the Overview's health strip (D115 U2.8)", () => {
  it("says it in words and colour, each tile linking to its detail", async () => {
    setup({ members: [member("m1", "Online"), member("m2", "Evacuated")], ceph: { health: { status: "HEALTH_WARN", checks: [] } }, alerts: [{ severity: "critical" }, { severity: "warning" }, { severity: "warning" }] });
    renderAt(<HealthStrip />);
    expect(await screen.findByText("m2 evacuated")).toBeInTheDocument();
    expect(tile("Members")).toHaveClass("warn");
    expect(tile("Members")).toHaveAttribute("href", "/members/m2");
    expect(await within(tile("Ceph")).findByText("Warning (HEALTH_WARN)")).toBeInTheDocument();
    expect(tile("Ceph")).toHaveClass("warn");
    expect(within(tile("OVN")).getByText("1 network, gateways up")).toBeInTheDocument();
    // the state in a word and a sign as well as the colour (D115 U4.20)
    expect(tile("Members")).toHaveAccessibleName("Members: m2 evacuated, needs a look");
    expect(within(tile("Members")).getByText("!")).toHaveAttribute("aria-hidden", "true");
    expect(await within(tile("Alerts")).findByText("1 critical, 2 warning")).toBeInTheDocument();
    expect(tile("Alerts")).toHaveClass("bad");
    expect(tile("Alerts")).toHaveAccessibleName("Alerts: 1 critical, 2 warning, problem");
    expect(within(tile("Alerts")).getByText("✗")).toBeInTheDocument();
    expect(within(tile("OVN")).getByText("✓")).toBeInTheDocument();
    expect(screen.queryByText("Disaster recovery")).toBeNull(); // off
    expect(screen.queryByText("Kubernetes")).toBeNull();
  });

  it("adds the betas when they're on: failing copies, clusters not ready", async () => {
    setup({ health: { kubernetes: true, replication: true } });
    renderAt(<HealthStrip />);
    expect(await screen.findByText("needs attention: db")).toBeInTheDocument();
    expect(tile("Disaster recovery")).toHaveClass("bad");
    expect(await screen.findByText("dev creating")).toBeInTheDocument();
    expect(tile("Kubernetes")).toHaveClass("warn");
    expect(within(tile("Members")).getByText("all 2 online")).toBeInTheDocument();
    expect(screen.getByText("all 2 online").closest("a")).toBeNull(); // the page it's on: no link
  });

  it("judges disaster recovery as its badges and alert do: late, unread, never copied (review)", async () => {
    setup({ health: { replication: true }, alerts: [{ severity: "info" }] });
    const repl = vi.spyOn(api, "fetchReplication");
    const view = (projects: Partial<api.ProjectReplication>[]) =>
      repl.mockResolvedValue({ supported: true, links: [], read_at: 0, projects: projects.map((p) => ({ role: "leader", replicators: [{}], ...p })) as api.ProjectReplication[] });
    view([{ project: "web", state: "ok", age: 18000, late: "critical" }]);
    const a = renderAt(<HealthStrip />);
    expect(await screen.findByText("needs attention: web")).toBeInTheDocument();
    expect(within(tile("Alerts")).getByText("1 info")).toBeInTheDocument();
    a.unmount();
    view([{ project: "web", state: "ok", age: 5000, late: "warning" }]);
    const b = renderAt(<HealthStrip />);
    expect(await screen.findByText("copies late for web")).toBeInTheDocument();
    expect(tile("Disaster recovery")).toHaveClass("warn");
    b.unmount();
    view([{ project: "web", state: "never", age: null }]);
    const c = renderAt(<HealthStrip />);
    expect(await screen.findByText("not copied yet: web")).toBeInTheDocument();
    c.unmount();
    // warnings on the page, warnings here: unread, live with nothing copying it out
    view([{ project: "web", state: "unread", age: null }, { project: "db", state: "unprotected", age: null, replicators: [] }]);
    renderAt(<HealthStrip />);
    expect(await screen.findByText("check web, db")).toBeInTheDocument();
    expect(tile("Disaster recovery")).toHaveClass("warn");
  });

  it("shows a project user only their alerts", async () => {
    setup();
    renderAt(<HealthStrip />, { s: session({ user: { username: "pat", role: "project", grants: { web: "operator" } } }) });
    expect(await within(await screen.findByRole("list", { name: "Health" })).findByText("none")).toBeInTheDocument();
    expect(screen.queryByText("Members")).toBeNull();
    expect(api.fetchMembers).not.toHaveBeenCalled();
  });
});
