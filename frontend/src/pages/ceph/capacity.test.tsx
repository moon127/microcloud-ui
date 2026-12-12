import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderAt } from "../../test/render";
import * as cc from "./api";
import MaintenancePage from "./MaintenancePage";
import demo from "./capacity.demo.json";
import health from "./health.demo.json";

const capacity = demo as cc.CephCareCapacity;
const status: cc.CephCareStatus = {
  command: "ceph",
  caps: "mon 'allow r' mgr 'allow command \"osd df\"'",
  keyring: { path: "/etc/mcui/ceph/mcui.keyring", ok: true, client: "client.mcui", problem: "" },
  client_version: "20.2.0 tentacle",
  mons: 3,
  connected: true,
  error: "",
  cluster: { fsid: "f-1", health: "HEALTH_WARN", versions: [] },
};

afterEach(() => vi.restoreAllMocks());

function mock(c: Partial<cc.CephCareCapacity> = {}) {
  vi.spyOn(cc, "fetchCephCareStatus").mockResolvedValue(status);
  vi.spyOn(cc, "fetchCephCareHealth").mockResolvedValue(health as cc.CephCareHealth);
  return vi.spyOn(cc, "fetchCephCareCapacity").mockResolvedValue({ ...capacity, ...c });
}

const finding = (title: RegExp) => screen.getByRole("article", { name: title });

describe("Ceph maintenance: space and balance", () => {
  it("says what's used, what still fits, and why one disk fills first", async () => {
    mock();
    renderAt(<MaintenancePage />);
    expect(await screen.findByRole("heading", { name: "Space and balance" })).toBeInTheDocument();
    expect(screen.getByText(/more data before the first warning/).closest("p")).toHaveTextContent(/most of it by lxd_remote \(3 copies, one per member\)/);
    expect(screen.getByText("40.0 GiB")).toBeInTheDocument();
    const fail = finding(/A failed disk's data wouldn't fit/);
    expect(within(fail).getByText("warning")).toHaveClass("warning");
    expect(finding(/Bigger members can't use all their space/)).toHaveTextContent(/node-3 \(500 GiB\)/);
    expect(finding(/osd.2 holds more than its share/)).toHaveTextContent(/24 of lxd_remote's placement groups/);
  });

  it("lists every disk against its even spread, and the pools", async () => {
    mock();
    renderAt(<MaintenancePage />);
    const disks = await screen.findByRole("table", { name: "Disks" });
    const row = within(disks).getByText("osd.2").closest("tr") as HTMLElement;
    expect(within(row).getByText("node-2")).toBeInTheDocument();
    expect(within(row).getByRole("meter", { name: "osd.2 used" })).toHaveAttribute("high", "85");
    expect(row).toHaveTextContent(/82\.0%.*72\.8%.*24 of 21\.3.*doesn't fit \(osd\.3\)/);
    const pools = screen.getByRole("table", { name: "Pools" });
    expect(within(pools).getByText("(ideal 128)")).toBeInTheDocument();
    expect(within(pools).getByText("17.0 GiB")).toBeInTheDocument();
  });

  it("marks down, out and reweighted disks, and where a failed disk's data can't go", async () => {
    const [h] = capacity.hosts;
    const d = h.osds[0];
    mock({
      layout: { ...capacity.layout, pool: "" },
      hosts: [
        { ...h, name: "", osds: [{ ...d, up: false }, { ...d, id: 98, name: "osd.98", in: false }, { ...d, id: 99, name: "osd.99", reweight: 0.8, if_fails: null }, { ...d, id: 97, name: "osd.97", if_fails: 0.7, fails_to: "osd.99" }] },
      ],
      headroom: { ...capacity.headroom, first: "" },
    });
    renderAt(<MaintenancePage />);
    const disks = await screen.findByRole("table", { name: "Disks" });
    expect(within(disks).getAllByText("(no member)")).toHaveLength(4); // every row says, for screen readers
    expect(within(disks).getByText(/osd.0 \(down\)/)).toBeInTheDocument();
    expect(within(disks).getByText(/osd.98 \(out\)/)).toBeInTheDocument();
    expect(within(disks).getByText("reweight 0.80")).toBeInTheDocument();
    expect(within(disks).getByText("stays a copy short")).toBeInTheDocument();
    expect(within(disks).getByText("osd.99 at 70.0%")).toBeInTheDocument();
    expect(within(disks).queryByText(/PGs of/)).toBeNull();
    expect(screen.queryByText(/more data before the first warning/)).toBeNull();
  });

  it("two findings of one kind each get their own card, named by its title", async () => {
    mock({
      findings: [
        { level: "info", kind: "autoscale", title: "The autoscaler wants to change a's PGs", text: "x", pool: "a" } as cc.CephFinding,
        { level: "info", kind: "autoscale", title: "The autoscaler wants to change b's PGs", text: "`y`" } as cc.CephFinding,
      ],
    });
    renderAt(<MaintenancePage />);
    expect(await screen.findByRole("article", { name: /change b's PGs/ })).toHaveTextContent("`y`"); // plain text
    expect(screen.getByRole("article", { name: /change a's PGs/ })).toBeInTheDocument();
  });

  it("a critical card, and a level it doesn't know, are never shown as fine", async () => {
    mock({
      findings: [
        { level: "critical", kind: "fullest", title: "The fullest disk is osd.2, at 91.0%", text: "x", osd: "osd.2" },
        { level: "severe" as cc.CephFinding["level"], kind: "new", title: "Something new", text: "y" },
      ],
    });
    renderAt(<MaintenancePage />);
    const crit = await screen.findByRole("article", { name: /The fullest disk/ });
    expect(within(crit).getByText("critical")).toHaveClass("badge", "critical");
    const odd = screen.getByRole("article", { name: /Something new/ });
    expect(within(odd).getByText("severe")).toHaveClass("badge", "warning");
    for (const card of [crit, odd]) expect(within(card).queryByRole("img", { name: "fine" })).toBeNull();
  });

  it("says why there's nothing, and a finding that's fine", async () => {
    const f = mock({ error: "Error EACCES: access denied" });
    const { unmount } = renderAt(<MaintenancePage />);
    expect(await screen.findByText(/Couldn't read Ceph's space: Error EACCES/)).toBeInTheDocument();
    unmount();
    f.mockRejectedValue(new Error("nope"));
    const { unmount: u2 } = renderAt(<MaintenancePage />);
    expect(await screen.findByText("nope")).toBeInTheDocument();
    u2();
    f.mockResolvedValue({ ...capacity, findings: [{ level: "ok", kind: "balancer", title: "The balancer", text: "It's on." }] });
    renderAt(<MaintenancePage />);
    expect(within(await screen.findByRole("article", { name: /The balancer/ })).getByRole("img", { name: "fine" })).toBeInTheDocument();
  });
});
