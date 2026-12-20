import { sortEach } from "../test/sort";
import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../api";
import { ratioSeries } from "../chart/panel";
import { renderAt } from "../test/render";
import { plots } from "../test/uplotMock";
import { Link } from "react-router";
import CephPage from "./CephPage";

const result = (name: string, series: api.Series[]): api.QueryResult => ({
  name,
  kind: "gauge",
  resolution: 0,
  fn: "value",
  start: 0,
  end: 1,
  series,
});

let data: Record<string, api.Series[]> = {};

beforeEach(() => {
  data = {};
  vi.spyOn(api, "queryMetric").mockImplementation((q) => Promise.resolve(result(q.name, data[q.name] ?? [])));
  vi.spyOn(api, "fetchMembers").mockResolvedValue([
    { name: "gw-1", url: "", status: "Online", roles: [], failure_domain: "", message: "", architecture: "" },
  ]);
  vi.spyOn(api, "fetchRbdTop").mockResolvedValue({ metric: "write_bytes", range: 3600, rows: [] });
});
afterEach(() => vi.restoreAllMocks());

const titles = () => plots.map((p) => p.opts.series.slice(1).map((s) => s.label));

const state: api.CephState = {
  enabled: true,
  ok: true,
  mgr: "http://192.0.2.1:9283",
  scraped_at: 1,
  health: { status: "HEALTH_WARN", checks: [{ name: "MON_DISK_LOW", severity: "HEALTH_WARN" }] },
  version: "19.2.3 squid",
  mons: [
    { name: "gw-1", in_quorum: true },
    { name: "gw-2", in_quorum: false },
  ],
  mgrs: [
    { name: "gw-1.x", active: true },
    { name: "gw-2.y", active: false },
  ],
  osds: [
    { id: 1, host: "gw-1", device_class: "ssd", up: true, in: true, pgs: 64, size: 100 * 1024 ** 3, used: 50 * 1024 ** 3, apply_latency_ms: 2, commit_latency_ms: 12 },
    { id: 2, host: "elsewhere", up: false, in: false },
    { id: 3 },
  ],
  pgs: { total: 193, states: { active: 193, clean: 190, degraded: 3 } },
  capacity: { total: 1000, used_raw: 500 },
  pools: [
    { id: 1, name: "lxd_remote", type: "replicated", description: "replica:3", stored: 2 * 1024 ** 3, max_avail: 1024 ** 3, percent_used: 0.684, objects: 12345, pgs: 128 },
    { id: 2 },
  ],
};

describe("CephPage", () => {
  it("shows health, OSDs, pools and history", async () => {
    vi.spyOn(api, "fetchCeph").mockResolvedValue(state);
    data = {
      ceph_pool_stored: [{ labels: { pool_id: "1" }, points: [[10, 5]] }, { labels: { pool_id: "9" }, points: [[10, 1]] }],
      ceph_osd_op_w_latency_sum: [
        { labels: { ceph_daemon: "osd.1" }, points: [[10, 0.5], [20, 0.2]] },
        { labels: { ceph_daemon: "osd.9" }, points: [[10, 1]] },
      ],
      ceph_osd_op_w_latency_count: [{ labels: { ceph_daemon: "osd.1" }, points: [[10, 100], [20, 0]] }],
      ceph_cluster_total_bytes: [{ labels: {}, points: [[10, 9]] }],
      ceph_cluster_total_used_raw_bytes: [{ labels: {}, points: [[10, 3]] }],
      ceph_pool_rd_bytes: [{ labels: { pool_id: "1" }, points: [[10, 1]] }],
      ceph_pool_wr_bytes: [{ labels: { pool_id: "1" }, points: [[10, 1]] }],
      ceph_pool_rd: [{ labels: { pool_id: "1" }, points: [[10, 1]] }],
      ceph_pool_wr: [{ labels: { pool_id: "1" }, points: [[10, 1]] }],
      ceph_osd_apply_latency_ms: [{ labels: { ceph_daemon: "osd.1" }, points: [[10, 3]] }],
      ceph_osd_commit_latency_ms: [{ labels: { ceph_daemon: "osd.1" }, points: [[10, 4]] }],
      ceph_osd_op_r_latency_sum: [{ labels: { ceph_daemon: "osd.1" }, points: [[10, 0.1]] }],
      ceph_osd_op_r_latency_count: [{ labels: { ceph_daemon: "osd.1" }, points: [[10, 50]] }],
    };
    renderAt(<CephPage />);
    expect(await screen.findByRole("status")).toHaveTextContent("HEALTH_WARN · Ceph 19.2.3 squid · from http://192.0.2.1:9283");
    expect(screen.getByRole("list", { name: "Health checks" })).toHaveTextContent("MON_DISK_LOW HEALTH_WARN");
    expect(screen.getByText(/1 \/ 2/)).toHaveTextContent("(out: gw-2)");
    expect(screen.getByText("gw-1.x")).toBeInTheDocument();
    expect(screen.getByText("1 up, 1 in, of 3")).toBeInTheDocument();
    expect(screen.getByText("193: 193 active, 190 clean, 3 degraded")).toBeInTheDocument();
    expect(screen.getByRole("meter", { name: "Raw used" })).toHaveAttribute("value", "50");
    const osd1 = screen.getByText("osd.1").closest("tr")!;
    expect(await within(osd1).findByRole("link", { name: "gw-1" })).toHaveAttribute("href", "/members/gw-1");
    expect(osd1).toHaveTextContent("up, in");
    expect(osd1).toHaveTextContent("2.0 ms");
    expect(osd1).toHaveTextContent("12 ms");
    expect(osd1).toHaveTextContent("50.0%");
    expect(within(osd1).queryByRole("alert")).toBeNull(); // below nearfull
    // no ratios from this backend: Ceph's defaults, said so
    expect(screen.getByText(/Nearfull at 85.0%, full at 95.0% \(Ceph's defaults/)).toBeInTheDocument();
    const osd2 = screen.getByText("osd.2").closest("tr")!;
    expect(osd2).toHaveTextContent("elsewhere");
    expect(within(osd2).getByText("down").tagName).toBe("STRONG"); // in bold, not a live alert in a table that refreshes (D115 U4.23)
    expect(osd2).toHaveTextContent("out");
    expect(screen.getByText("osd.3").closest("tr")).toHaveTextContent("osd.3––");
    const pool = screen.getByText("lxd_remote").closest("tr")!;
    expect(pool).toHaveTextContent("replicated replica:3");
    expect(pool).toHaveTextContent("68.4%");
    expect(pool).toHaveTextContent("12.3k");
    expect(screen.getByText("pool 2").closest("tr")).toHaveTextContent("pool 2 –––––");
    expect(screen.getAllByRole("figure")).toHaveLength(8);
    await vi.waitFor(() => expect(plots.length).toBe(8));
    expect(titles()).toContainEqual(["lxd_remote", "pool 9"]);
    expect(titles()).toContainEqual(["used (raw)", "total (raw)"]);
    expect(titles()).toContainEqual(["lxd_remote read", "lxd_remote write"]);
    // per-op latency: osd.9 has no count series, so only osd.1; 0.5 / 100 s = 5 ms, zero-count point dropped
    const lat = plots.filter((p) => p.opts.series[1]?.label === "osd.1");
    expect(lat.map((p) => p.data[1])).toContainEqual([5]);
    expect(lat.map((p) => p.data[1])).toContainEqual([2]); // read: 0.1 / 50 s
  });

  it("flags OSDs past the cluster's nearfull and full ratios", async () => {
    const osd = (id: number, used: number): api.CephOsd => ({ id, up: true, in: true, size: 100, used });
    vi.spyOn(api, "fetchCeph").mockResolvedValue({
      ...state,
      // as Ceph Tentacle exports them, here lowered by the cluster's admin
      full_ratios: { nearfull: 0.75, full: 0.9, default: false },
      osds: [osd(1, 60), osd(2, 80), osd(3, 93)],
    });
    renderAt(<CephPage />);
    expect(await screen.findByText(/Nearfull at 75.0%, full at 90.0% \(this cluster's settings\)/)).toBeInTheDocument();
    const row = (id: number) => screen.getByText(`osd.${id}`).closest("tr")!;
    expect(within(row(1)).queryByRole("alert")).toBeNull();
    expect(within(row(2)).getByRole("alert")).toHaveTextContent("80.0% nearfull");
    expect(within(row(3)).getByRole("alert")).toHaveTextContent("93.0% full");
    // the meter: amber from nearfull, red from full
    const meter = within(row(2)).getByRole("meter", { name: "osd.2 used" });
    expect(meter).toHaveAttribute("low", "75");
    expect(meter).toHaveAttribute("high", "90");
    expect(meter).toHaveAttribute("optimum", "0");
  });

  it("sorts the OSDs, fullest first, from the address (D115 U3.12)", async () => {
    const osd = (id: number, used: number, host: string): api.CephOsd => ({ id, up: true, in: true, size: 100, used, host });
    vi.spyOn(api, "fetchCeph").mockResolvedValue({ ...state, osds: [osd(1, 60, "m2"), osd(2, 80, "m1"), osd(3, 93, "m3")] });
    renderAt(<CephPage />, { url: "/ceph?sort=pct&dir=desc" });
    await screen.findByText("osd.3");
    const ids = () => screen.getAllByText(/^osd\.\d$/).map((e) => e.textContent);
    expect(ids()).toEqual(["osd.3", "osd.2", "osd.1"]);
    expect(screen.getByRole("columnheader", { name: /% used/ })).toHaveAttribute("aria-sort", "descending");
    fireEvent.click(screen.getByRole("button", { name: "Host" }));
    expect(ids()).toEqual(["osd.2", "osd.1", "osd.3"]);
    sortEach(screen.getByRole("button", { name: "Host" }).closest("table")!);
  });

  it("lists monitors with their hosts and free space, and scrolls to an alert's section", async () => {
    const disk = (free: number, state: "ok" | "low" | "critical") => ({ mountpoint: "/", size: 100 * 1024 ** 3, avail: free * 1024 ** 3, free_percent: free, state });
    vi.spyOn(api, "fetchCeph").mockResolvedValue({
      ...state,
      mons: [
        { name: "gw-1", in_quorum: true, host: "gw-1", rank: 0, address: "192.0.2.11", member: "gw-1", disk: disk(30, "low") },
        { name: "gw-2", in_quorum: false, host: "gw-2", rank: 1, member: "gw-2", disk: disk(5, "critical") },
        { name: "gw-3", in_quorum: true, host: "gw-3", rank: 3, member: "gw-3", disk: disk(31, "ok") },
        { name: "ceph-9", in_quorum: true, host: "ceph-9", rank: 2, member: null, disk: null },
        { name: "old", in_quorum: true },
      ],
    });
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll; // jsdom has none
    try {
      renderAt(
        <>
          <CephPage />
          <Link to="/ceph">Ceph</Link>
          <Link to="/ceph#monitors">MON_DISK_LOW</Link>
        </>,
        { url: "/ceph#monitors" },
      );
      const row = (name: string) => screen.getByText(`mon.${name}`).closest("tr")!;
      const heading = await screen.findByRole("heading", { name: "Monitors" });
      expect(heading).toHaveAttribute("id", "monitors");
      await vi.waitFor(() => expect(scroll).toHaveBeenCalledTimes(1));
      expect(scroll.mock.contexts[0]).toBe(heading);
      expect(await within(row("gw-1")).findByRole("link", { name: "gw-1" })).toHaveAttribute("href", "/members/gw-1");
      expect(row("gw-1")).toHaveTextContent("192.0.2.11");
      expect(row("gw-1")).toHaveTextContent("/ 30.0 GiB free of 100 GiB");
      expect(row("gw-1")).toHaveTextContent("30% low");
      const meter = within(row("gw-1")).getByRole("meter", { name: "mon.gw-1 free" });
      expect(meter).toHaveAttribute("low", "6");
      expect(meter).toHaveAttribute("high", "31");
      expect(row("gw-2")).toHaveTextContent("out");
      expect(row("gw-2")).toHaveTextContent("5% critically low");
      expect(row("gw-3")).toHaveTextContent("31%");
      expect(row("gw-3")).not.toHaveTextContent("low");
      // the bell announces these; a refreshed figure mustn't interrupt again (review)
      expect(within(heading.nextElementSibling!.nextElementSibling as HTMLElement).queryAllByRole("alert")).toEqual([]);
      expect(row("ceph-9")).toHaveTextContent("ceph-9");
      expect(within(row("ceph-9")).queryByRole("link")).toBeNull(); // not an LXD member
      expect(row("ceph-9")).toHaveTextContent("not monitored");
      expect(row("old")).toHaveTextContent("mon.old––in");
      expect(screen.getByRole("heading", { name: "OSDs" })).toHaveAttribute("id", "osds");
      expect(screen.getByRole("heading", { name: "Pools" })).toHaveAttribute("id", "pools");
      // away and back, and the same link again: each visit scrolls (review)
      fireEvent.click(screen.getByRole("link", { name: "Ceph" }));
      fireEvent.click(screen.getByRole("link", { name: "MON_DISK_LOW" }));
      await vi.waitFor(() => expect(scroll).toHaveBeenCalledTimes(2));
      fireEvent.click(screen.getByRole("link", { name: "MON_DISK_LOW" }));
      await vi.waitFor(() => expect(scroll).toHaveBeenCalledTimes(3));
    } finally {
      delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    }
  });

  it("ignores a hash that names no section", async () => {
    vi.spyOn(api, "fetchCeph").mockResolvedValue(state);
    renderAt(<CephPage />, { url: "/ceph#%" });
    expect(await screen.findByRole("heading", { name: "Monitors" })).toBeInTheDocument();
  });

  it("shows VAR, use by host and why the fullest host sets the limit", async () => {
    // the shape of the test cloud on 2026-11-28: a small OSD next to a big one, a bigger host
    const G = 1024 ** 3;
    const osd = (id: number, host: string, size: number, used: number, pgs: number, weight = 1): api.CephOsd => ({ id, host, up: true, in: true, size: size * G, used: used * G, pgs, weight });
    vi.spyOn(api, "fetchCeph").mockResolvedValue({
      ...state,
      osds: [osd(3, "h1", 112, 83, 61), osd(4, "h1", 250, 184, 132), osd(2, "h2", 112, 94, 65), osd(9, "h2", 250, 173, 128), osd(1, "h3", 224, 118, 89), osd(6, "h3", 250, 148, 104, 0.9)],
      pools: [{ id: 1, name: "lxd_remote", description: "replica:3" }, { id: 2, name: "other" }],
    });
    renderAt(<CephPage />);
    const row = (id: number) => screen.getByText(`osd.${id}`).closest("tr")!;
    await screen.findByText("osd.2");
    // VAR against the cluster's average (800 / 1198 GiB): osd.2 flagged, with PGs on hover
    expect(within(row(2)).getByText("1.26").tagName).toBe("STRONG");
    expect(within(row(2)).getByTitle("65 PGs; 60 if h2's were spread by size")).toBeInTheDocument();
    expect(within(row(1)).getByText("0.79").tagName).not.toBe("STRONG");
    // someone changed a reweight: the column shows
    expect(screen.getByRole("columnheader", { name: "Reweight" })).toBeInTheDocument();
    expect(row(6)).toHaveTextContent("0.90");
    expect(screen.getByLabelText("Use by host")).toHaveTextContent("h1 73.8% (267 GiB of 362 GiB) · h2 73.8% (267 GiB of 362 GiB) · h3 56.1% (266 GiB of 474 GiB)");
    expect(screen.getByText(/With 3 hosts and 3 copies, each host holds a full copy/)).toHaveTextContent("the extra space on h3 can't be used");
  });

  it("leaves out reweight and the full-copy note when they don't apply", async () => {
    const osd = (id: number, host: string): api.CephOsd => ({ id, host, up: true, in: true, size: 100, used: 50, pgs: 10, weight: 1 });
    vi.spyOn(api, "fetchCeph").mockResolvedValue({ ...state, osds: [osd(1, "a"), osd(2, "b")], pools: [{ id: 1, description: "replica:3" }] });
    renderAt(<CephPage />);
    expect(await screen.findByLabelText("Use by host")).toHaveTextContent("a 50.0% (50 B of 100 B) · b 50.0%");
    expect(screen.queryByRole("columnheader", { name: "Reweight" })).toBeNull();
    expect(screen.queryByText(/each host holds a full copy/)).toBeNull(); // 2 hosts, 3 copies; same sizes
  });

  it("counts only OSDs that are in and have a host and their use, and the main pool's copies", async () => {
    const osd = (o: Partial<api.CephOsd> & { id: number }): api.CephOsd => ({ up: true, in: true, size: 100, used: 50, pgs: 10, weight: 1, ...o });
    vi.spyOn(api, "fetchCeph").mockResolvedValue({
      ...state,
      osds: [
        osd({ id: 1, host: "a" }),
        osd({ id: 2, host: "a", pgs: undefined }), // no PG count: a's even spread unknown
        osd({ id: 3, host: "b" }),
        osd({ id: 4, host: "c", size: 1000, used: 1, in: false, weight: 0 }), // being drained: out
        osd({ id: 5, host: "c" }),
        osd({ id: 6, host: "" }), // no metadata
        osd({ id: 7, host: "b", used: undefined }), // a partial scrape
      ],
      // the main pool keeps 2 copies; only the small one has 3
      pools: [
        { id: 1, description: "replica:2", stored: 900 },
        { id: 2, description: "replica:3", stored: 1 },
      ],
    });
    renderAt(<CephPage />);
    const row = (id: number) => screen.getByText(`osd.${id}`).closest("tr")!;
    expect(await screen.findByLabelText("Use by host")).toHaveTextContent("By host: a 50.0% (100 B of 200 B) · b 50.0% (50 B of 100 B) · c 50.0% (50 B of 100 B)");
    expect(row(1)).toHaveTextContent("1.00"); // the out OSD doesn't drag the average down
    expect(within(row(1)).queryByTitle(/PGs/)).toBeNull();
    expect(within(row(3)).getByTitle("10 PGs; 10 if b's were spread by size")).toBeInTheDocument();
    expect(row(3)).toHaveTextContent(", 10 PGs; 10 if b's were spread by size"); // for screen readers
    for (const id of [4, 6, 7]) expect(row(id).lastElementChild?.previousElementSibling?.previousElementSibling).toHaveTextContent("–");
    expect(screen.queryByRole("columnheader", { name: "Reweight" })).toBeNull(); // out's 0 isn't a reweight
    expect(screen.queryByText(/each host holds a full copy/)).toBeNull();
  });

  it("hides OSD size and per-op latency when the mgr leaves out perf counters (Tentacle)", async () => {
    vi.spyOn(api, "fetchCeph").mockResolvedValue({ ...state, perf_counters: false });
    renderAt(<CephPage />);
    expect(await screen.findByText(/doesn't export OSD performance counters/)).toHaveTextContent(
      "sudo ceph config set mgr mgr/prometheus/exclude_perf_counters false",
    );
    const osdTable = screen.getByText("osd.1").closest("table")!;
    expect(within(osdTable).queryByRole("columnheader", { name: "Size" })).toBeNull();
    expect(within(osdTable).getByRole("columnheader", { name: "Apply" })).toBeInTheDocument();
    expect(screen.getByText("OSD apply latency")).toBeInTheDocument();
    expect(screen.queryByText("OSD read latency (per op)")).toBeNull();
    expect(screen.queryByText("OSD write latency (per op)")).toBeNull();
  });

  it("lists the busiest RBD images with their owners", async () => {
    vi.spyOn(api, "fetchCeph").mockResolvedValue({ enabled: true, ok: true, pools: [] });
    const top = vi.spyOn(api, "fetchRbdTop").mockResolvedValue({
      metric: "write_bytes",
      range: 3600,
      rows: [
        { pool: "lxd_remote", image: "container_web", value: 2048, owner: { kind: "instance", type: "container", project: "default", name: "web" } },
        { pool: "lxd_remote", image: "virtual-machine_lab_vm1.block", value: 1024, owner: { kind: "instance", type: "virtual-machine", project: "lab", name: "vm1", block: true } },
        { pool: "lxd_remote", image: "virtual-machine_vm2", value: 10, owner: { kind: "instance", type: "virtual-machine", project: "default", name: "vm2", block: false } },
        { pool: "lxd_remote", image: "custom_lab_data", value: 512, owner: { kind: "volume", type: "custom", project: "lab", name: "data" } },
        { pool: "lxd_remote", image: "image_abcdef0123456789_ext4", value: 5, owner: { kind: "image", name: "abcdef0123456789" } },
        { pool: "lxd_remote", image: "zombie_container_old", value: 1, owner: { kind: "instance", name: "old", deleted: true } },
        { pool: "other", image: "lxd_lxd_remote", value: 0, owner: { kind: "other" } },
      ],
    });
    renderAt(<CephPage />);
    const section = within(await screen.findByRole("region", { name: "Busiest disks" }));
    expect(await section.findByRole("link", { name: "web" })).toHaveAttribute("href", "/instances/default/web");
    expect(section.getByText("web").closest("tr")).toHaveTextContent("container");
    expect(section.getByRole("link", { name: "lab/vm1" }).closest("tr")).toHaveTextContent("VM disk");
    expect(section.getByRole("link", { name: "vm2" }).closest("tr")).toHaveTextContent("VM config");
    expect(section.getByRole("link", { name: "data" })).toHaveAttribute("href", "/storage/volumes/lab/remote/data");
    expect(section.getByText("image abcdef012345")).toBeInTheDocument();
    expect(section.getByText("zombie_container_old")).toBeInTheDocument();
    expect(section.getByText("lxd_lxd_remote")).toBeInTheDocument();
    expect(section.getByText("2.0 KiB/s")).toBeInTheDocument();
    fireEvent.change(section.getByLabelText("Show"), { target: { value: "write_latency" } });
    await vi.waitFor(() => expect(top).toHaveBeenLastCalledWith("write_latency", 3600));
    expect(await section.findByText("2048 ms")).toBeInTheDocument();
    fireEvent.change(section.getByLabelText("Show"), { target: { value: "read_ops" } });
    expect(await section.findByText("2.0k/s")).toBeInTheDocument();
  });

  it("explains when Ceph is off, unreachable or empty", async () => {
    vi.spyOn(api, "fetchCeph").mockResolvedValue({ enabled: false });
    const a = renderAt(<CephPage />);
    expect(await screen.findByText(/Ceph metrics are turned off/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "History" })).toBeNull();
    a.unmount();
    vi.spyOn(api, "fetchCeph").mockResolvedValue({ enabled: true, ok: false, error: "no active ceph-mgr found" });
    vi.spyOn(api, "fetchRbdTop").mockRejectedValue(new Error("history off"));
    const b = renderAt(<CephPage />);
    expect(await screen.findByText("No data from ceph-mgr: no active ceph-mgr found")).toBeInTheDocument();
    expect(await screen.findByText("history off")).toBeInTheDocument();
    b.unmount();
    vi.spyOn(api, "fetchCeph").mockResolvedValue({ enabled: true, ok: true });
    vi.spyOn(api, "fetchRbdTop").mockResolvedValue({ metric: "write_bytes", range: 3600, rows: [] });
    const c = renderAt(<CephPage />);
    expect(await screen.findByText("No RBD image data in this range.")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("UNKNOWN");
    expect(screen.getByText("0 / 0")).toBeInTheDocument();
    expect(screen.getByText("0 up, 0 in, of 0")).toBeInTheDocument();
    expect(screen.getByText("0: –")).toBeInTheDocument();
    c.unmount();
    vi.spyOn(api, "fetchCeph").mockRejectedValue(new Error("backend down"));
    renderAt(<CephPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("backend down");
  });
});

describe("ratioSeries", () => {
  it("divides matching series point by point", () => {
    const out = ratioSeries("k", 2, " w")([
      result("sum", [
        { labels: { k: "a" }, points: [[1, 4], [2, 6], [3, 1]] },
        { labels: { k: "b" }, points: [[1, 1]] },
      ]),
      result("count", [{ labels: { k: "a" }, points: [[1, 2], [2, 0]] }]),
    ]);
    expect(out).toEqual([{ label: "a w", points: [[1, 4]] }]);
  });
});
