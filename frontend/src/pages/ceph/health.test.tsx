import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderAt } from "../../test/render";
import * as cc from "./api";
import MaintenancePage, { Words } from "./MaintenancePage";
import demo from "./health.demo.json";

const health = demo as cc.CephCareHealth;
const status: cc.CephCareStatus = {
  command: "ceph",
  caps: "mon 'allow r' mgr 'allow command \"osd df\"'",
  keyring: { path: "/etc/mcui/ceph/mcui.keyring", ok: true, client: "client.mcui", problem: "" },
  client_version: "20.2.0 tentacle",
  mons: 1,
  connected: true,
  error: "",
  cluster: { fsid: "f-1", health: "HEALTH_WARN", versions: [] },
};

afterEach(() => vi.restoreAllMocks());

const card = (code: string) => screen.getByRole("article", { name: new RegExp(code) });

describe("Ceph maintenance: health explained", () => {
  it("explains each warning, with Ceph's own words, its detail and its page", async () => {
    vi.spyOn(cc, "fetchCephCareStatus").mockResolvedValue(status);
    vi.spyOn(cc, "fetchCephCareHealth").mockResolvedValue(health);
    renderAt(<MaintenancePage />);
    expect(await screen.findByRole("heading", { name: "Health: warnings" })).toBeInTheDocument();
    const down = card("OSD_DOWN");
    expect(within(down).getByRole("heading", { name: /A disk \(OSD\) is down/ })).toBeInTheDocument();
    expect(within(down).getByText("warning")).toHaveClass("badge", "warning");
    expect(within(down).getByText(/Ceph says: 1 osds down/)).toBeInTheDocument();
    expect(within(down).getByText("What to do:")).toBeInTheDocument();
    expect(within(down).getByText("sudo snap services microceph")).toBeInTheDocument(); // as code
    expect(within(down).getByText(/Ceph's detail \(1 line\)/)).toBeInTheDocument();
    expect(within(down).getByRole("link", { name: "Ceph's page on OSD_DOWN" })).toHaveAttribute("href", expect.stringMatching(/#osd-down$/));
    // the muted one is tucked away
    expect(screen.getByText(/1 muted/)).toBeInTheDocument();
  });

  it("shows what Ceph is doing now, PG states in plain words", async () => {
    vi.spyOn(cc, "fetchCephCareStatus").mockResolvedValue(status);
    vi.spyOn(cc, "fetchCephCareHealth").mockResolvedValue(health);
    renderAt(<MaintenancePage />);
    expect(await screen.findByText(/Disks \(OSDs\): 2 of 3 up \(answering\), 3 in \(holding data\)/)).toBeInTheDocument();
    expect(screen.getByText(/Monitors: 3 of 3 in quorum/)).toBeInTheDocument();
    expect(screen.getByText(/33.3% of copies missing; not copying at the moment/)).toBeInTheDocument();
    const row = screen.getByText("active+undersized+degraded").closest("tr") as HTMLElement;
    expect(within(row).getByRole("img", { name: "needs attention" })).toBeInTheDocument();
    expect(within(row).getByText(/serving reads and writes; fewer disks than copies wanted; a copy short/)).toBeInTheDocument();
  });

  it("a healthy cluster, an unknown check, and recovery under way", async () => {
    vi.spyOn(cc, "fetchCephCareStatus").mockResolvedValue(status);
    const f = vi.spyOn(cc, "fetchCephCareHealth").mockResolvedValue({ ...health, status: "HEALTH_OK", checks: [] });
    const { unmount } = renderAt(<MaintenancePage />);
    expect(await screen.findByText("Ceph reports nothing wrong.")).toBeInTheDocument();
    unmount();
    const unknown: cc.CephCheck = { ...health.checks[0], code: "NEW_THING", known: false, title: "", summary: "something new", detail: ["a"], more: 3, severity: "error", muted: false };
    f.mockResolvedValue({
      ...health,
      status: "HEALTH_ERR",
      checks: [unknown],
      now: { ...health.now, recovery: { degraded_ratio: 0.004, misplaced_ratio: 0.1, recovering_bytes_per_sec: 2048, recovering_objects_per_sec: 1 }, progress: [{ id: "e1", message: "Rebalancing", progress: 0.42 }] },
    });
    renderAt(<MaintenancePage />);
    const c = await screen.findByRole("article", { name: /NEW_THING/ });
    expect(within(c).getByText(/no explanation here for this one yet/)).toBeInTheDocument();
    expect(within(c).getByText("critical")).toHaveClass("badge", "critical"); // Ceph's HEALTH_ERR
    expect(within(c).getByText(/Ceph's detail \(4 lines\)/)).toBeInTheDocument();
    expect(within(c).getByText(/… and 3 more/)).toBeInTheDocument();
    expect(screen.getByText(/0.40% of copies missing; 10.0% in the wrong place; copying 2(\.0)? KiB\/s/)).toBeInTheDocument();
    expect(screen.getByText("Rebalancing: 42%")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Health: errors" })).toBeInTheDocument();
  });

  it("says why there's no health, and doesn't ask before it's connected", async () => {
    vi.spyOn(cc, "fetchCephCareStatus").mockResolvedValue(status);
    const f = vi.spyOn(cc, "fetchCephCareHealth").mockResolvedValue({ ...health, status: "", checks: [], error: "Error EACCES: access denied" });
    const { unmount } = renderAt(<MaintenancePage />);
    expect(await screen.findByText(/Couldn't read Ceph's health: Error EACCES/)).toBeInTheDocument();
    unmount();
    // only the status failed: the checks still show, with what's missing said
    f.mockResolvedValue({ ...health, error: "ceph didn't answer within 15 s" });
    const { unmount: u1 } = renderAt(<MaintenancePage />);
    expect(await screen.findByText(/Couldn't read what Ceph is doing now: ceph didn't answer/)).toBeInTheDocument();
    expect(card("OSD_DOWN")).toBeInTheDocument();
    u1();
    f.mockRejectedValue(new Error("boom"));
    const { unmount: u2 } = renderAt(<MaintenancePage />);
    expect(await screen.findByText("boom")).toBeInTheDocument();
    u2();
    f.mockClear();
    vi.spyOn(cc, "fetchCephCareStatus").mockResolvedValue({ ...status, connected: false, cluster: null });
    renderAt(<MaintenancePage />);
    expect(await screen.findByRole("heading", { name: "Set it up" })).toBeInTheDocument();
    expect(f).not.toHaveBeenCalled();
  });

  it("shows commands in backticks as code", () => {
    render(<Words text="run `a b` then `c`, not `" />);
    expect(screen.getByText("a b").tagName).toBe("CODE");
    expect(screen.getByText("c").tagName).toBe("CODE");
  });
});
