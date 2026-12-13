import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as root from "../../api";
import { renderAt } from "../../test/render";
import { plots } from "../../test/uplotMock";
import * as api from "./api";
import AppVolumes from "./AppVolumes";
import ClaimUse from "./ClaimUse";
import { fullIn } from "./fillTime";
import StoragePage from "./StoragePage";
import KubeClaim from "../storage/KubeClaim";
import { MemoryRouter } from "react-router";

afterEach(() => vi.restoreAllMocks());

const GIB = 2 ** 30;
const VOL: api.AppVolume = {
  namespace: "shop",
  name: "db-data",
  managed: true,
  class: "ceph",
  access: ["ReadWriteOnce"],
  phase: "Bound",
  size_gib: 10,
  capacity_gib: 10,
  growing: false,
  error: "",
  used_by: ["db"],
  volume: "csi-1234",
  size_bytes: 10 * GIB,
  used_bytes: 9 * GIB,
  used_pct: 90,
  mounted: true,
  mounts: [{ container: "db", path: "/var/lib/postgresql", read_only: false }],
  full_in_days: 4.2,
};

describe("How full claims are (D112)", () => {
  it("says when one fills, in words", () => {
    expect(fullIn(null)).toBe("");
    expect(fullIn(undefined)).toBe("");
    expect(fullIn(0)).toBe("full now");
    expect(fullIn(0.4)).toBe("full within a day at this rate");
    expect(fullIn(1.2)).toBe("full in about 1 day at this rate");
    expect(fullIn(4.2)).toBe("full in about 4 days at this rate");
    expect(fullIn(30)).toBe("full in about 4 weeks at this rate");
    expect(fullIn(200)).toBe("full in about 7 months at this rate");
  });

  it("shows a bar, the figures and a word as it fills", () => {
    const { rerender } = render(<ClaimUse c={{ name: "a", used_pct: 50, used_bytes: 5 * GIB, size_bytes: 10 * GIB }} />);
    expect(screen.getByLabelText("a used")).toHaveAttribute("value", "50");
    expect(screen.getByText(/5\.0 GiB of 10\.0 GiB/)).toBeInTheDocument();
    expect(screen.queryByText(/filling up|nearly full/)).toBeNull();
    rerender(<ClaimUse c={{ name: "a", used_pct: 90, used_bytes: 9 * GIB, size_bytes: 10 * GIB }} />);
    expect(screen.getByText("filling up")).toBeInTheDocument();
    rerender(<ClaimUse c={{ namespace: "shop", name: "a", used_pct: 104, used_bytes: 1, size_bytes: 1 }} />);
    expect(screen.getByText("nearly full")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull(); // the bell says so; a table cell doesn't shout (review)
    expect(screen.getByLabelText("shop/a used")).toHaveAttribute("value", "100"); // stack/claim: unique
    // the words follow the claim alert's levels on Settings (review)
    rerender(<ClaimUse c={{ name: "a", used_pct: 75, used_bytes: 1, size_bytes: 1 }} levels={[70, 80]} />);
    expect(screen.getByText("filling up")).toBeInTheDocument();
    rerender(<ClaimUse c={{ name: "a", used_pct: 75, used_bytes: 1, size_bytes: 1 }} levels={[70]} />);
    expect(screen.queryByText("filling up")).toBeNull(); // not a pair: the defaults
    rerender(<ClaimUse c={{ name: "a", block: true, used_pct: null }} />);
    expect(screen.getByText("raw block: not measured")).toBeInTheDocument();
    rerender(<ClaimUse c={{ name: "a", used_pct: null, used_bytes: null, mounted: false }} />);
    expect(screen.getByText("not mounted")).toBeInTheDocument();
    rerender(<ClaimUse c={{ name: "a", share: "smb" }} />);
    expect(screen.getByText("on its server")).toBeInTheDocument();
  });

  it("an app's claims: where mounted, how full, when it fills; Grow and the graph", async () => {
    const grow = vi.spyOn(api, "growClaim").mockResolvedValue({ status: "growing" });
    const q = vi.spyOn(root, "queryMetric").mockResolvedValue({ name: "m", kind: "gauge", resolution: 0, fn: "value", start: 0, end: 1, series: [{ labels: { claim: "db-data" }, points: [[1, 5]] }, { labels: { claim: "other" }, points: [[1, 5]] }] });
    const vols: api.AppVolume[] = [
      VOL,
      {
        ...VOL,
        name: "cache",
        used_bytes: null,
        used_pct: null,
        mounted: false,
        full_in_days: null,
        class: "cephfs",
        mounts: [
          { container: "db", path: "/cache", read_only: true },
          { container: "side", path: "/c", read_only: false },
          { container: "side", path: "/dev/xvdb", read_only: false, device: true },
        ],
        phase: "Pending",
        volume: "",
      },
      { ...VOL, name: "nas", share: "nfs", source: "192.0.2.5:/media", mounts: [], used_pct: null, used_bytes: null, full_in_days: null, error: "boom" },
      { ...VOL, name: "slow", growing: true, full_in_days: 90, used_pct: 20, mounts: [{ container: "db", path: "/slow", read_only: false }] },
    ];
    renderAt(<AppVolumes project="lab" stack="shop" vols={vols} manage />);
    const t = within(screen.getByRole("table", { name: "Its claims" }));
    expect(t.getByText("/var/lib/postgresql")).toBeInTheDocument();
    expect(t.getByText("full in about 4 days at this rate")).not.toHaveClass("muted");
    expect(t.getByText("full in about 3 months at this rate")).toHaveClass("muted");
    expect(t.getByText("(read-only)")).toBeInTheDocument();
    expect(t.getByText("(a raw device)")).toBeInTheDocument();
    expect(screen.getByText(/looks nearly empty from inside the app/)).toBeInTheDocument(); // a cephfs claim here
    expect(t.getAllByText("in side")).toHaveLength(2); // two containers: each named
    expect(t.getByText("not mounted")).toBeInTheDocument();
    expect(t.getByText("not mounted now")).toBeInTheDocument();
    expect(t.getByText("(Pending)")).toBeInTheDocument();
    expect(t.getByText("NFS share 192.0.2.5:/media")).toBeInTheDocument();
    expect(t.getByRole("alert")).toHaveTextContent("Growing failed: boom");
    expect(t.getByRole("status")).toHaveTextContent("growing");
    expect(t.getAllByText("csi-1234")).toHaveLength(3); // cache has none yet
    expect(t.queryByRole("button", { name: "Grow cache" })).toBeNull(); // not bound
    expect(t.queryByRole("button", { name: "Grow nas" })).toBeNull(); // a share
    fireEvent.click(t.getByRole("button", { name: "Grow db-data" }));
    const dlg = within(screen.getByRole("dialog"));
    expect(dlg.getByText(/uses 9\.0 GiB of 10\.0 GiB now/)).toBeInTheDocument();
    expect(dlg.getByRole("button", { name: "Grow" })).toBeEnabled(); // 11 GiB offered
    fireEvent.change(dlg.getByLabelText("New size (GiB)"), { target: { value: "10" } });
    expect(dlg.getByRole("button", { name: "Grow" })).toBeDisabled();
    fireEvent.change(dlg.getByLabelText("New size (GiB)"), { target: { value: "20" } });
    fireEvent.click(dlg.getByRole("button", { name: "Grow" }));
    await waitFor(() => expect(grow).toHaveBeenCalledWith("lab", "shop", "db-data", 20));
    // the graph only when opened, only its own claims
    expect(q).not.toHaveBeenCalled();
    const d = screen.getByText("Use over time").closest("details")!;
    d.open = true;
    fireEvent(d, new Event("toggle"));
    await waitFor(() => expect(screen.getAllByTestId("uplot")).toHaveLength(1));
    expect(q.mock.calls[0][0]).toMatchObject({ name: "mcui_claim_used_bytes", match: { project: "lab", namespace: "shop" }, by: ["claim"] });
    await waitFor(() => expect(plots.at(-1)!.opts.series.map((s) => s.label)).toContain("db-data"));
    expect(plots.at(-1)!.opts.series.map((s) => s.label)).not.toContain("other");
  });

  it("no claims, nothing shown; viewers get no Grow; with none measured, no graph", () => {
    const { unmount } = renderAt(<AppVolumes project="lab" stack="shop" vols={[]} manage />);
    expect(screen.queryByRole("region", { name: "Storage" })).toBeNull();
    unmount();
    renderAt(<AppVolumes project="lab" stack="shop" vols={[{ ...VOL, used_bytes: null, used_pct: null }]} manage={false} />);
    expect(screen.queryByRole("button", { name: /Grow/ })).toBeNull();
    expect(screen.queryByText("Use over time")).toBeNull();
    expect(screen.queryByText(/looks nearly empty/)).toBeNull(); // no cephfs claim: no note
  });

  it("with metric collection off, the graph says it isn't kept and asks nothing", () => {
    const q = vi.spyOn(root, "queryMetric");
    renderAt(<AppVolumes project="lab" stack="shop" vols={[VOL]} manage history={false} levels={[80, 90]} />);
    const d = screen.getByText("Use over time").closest("details")!;
    d.open = true;
    fireEvent(d, new Event("toggle"));
    expect(screen.getByText(/Not kept: metric collection is off/)).toBeInTheDocument();
    expect(q).not.toHaveBeenCalled();
    expect(screen.getByText("nearly full")).toBeInTheDocument(); // 90% at levels 80/90
  });

  it("the Storage page says how full each claim is", async () => {
    vi.spyOn(api, "fetchClusterShares").mockResolvedValue([]);
    vi.spyOn(api, "fetchVolumes").mockResolvedValue({
      claims: [VOL, { ...VOL, name: "idle", used_bytes: null, used_pct: null, mounted: false }],
      snapshots: [],
      snapshots_supported: true,
      claim_levels: [95, 99],
    });
    renderAt(<StoragePage />, { url: "/kubernetes/lab/storage", path: "/kubernetes/:project/storage" });
    const t = within(await screen.findByRole("table", { name: "Claims" }));
    expect(t.getByRole("columnheader", { name: "Used" })).toBeInTheDocument();
    expect(t.getByLabelText("shop/db-data used")).toHaveAttribute("value", "90");
    expect(t.getByText("not mounted")).toBeInTheDocument();
    expect(t.queryByText("filling up")).toBeNull(); // 90% is under this cluster's 95
  });

  it("a csi- volume names its claim and app", () => {
    const k = { project: "lab", namespace: "shop", claim: "db-data", apps: ["db"], managed: true };
    const { rerender } = render(
      <MemoryRouter>
        <KubeClaim k={k} />
      </MemoryRouter>,
    );
    expect(screen.getByRole("link", { name: "shop/db-data" })).toHaveAttribute("href", "/kubernetes/lab/storage");
    expect(screen.getByRole("link", { name: "db" })).toHaveAttribute("href", "/kubernetes/lab/apps/shop/db");
    rerender(
      <MemoryRouter>
        <KubeClaim k={{ ...k, apps: ["a", "b"] }} />
      </MemoryRouter>,
    );
    expect(screen.getByText(/of a, b/)).toBeInTheDocument();
    rerender(
      <MemoryRouter>
        <KubeClaim k={{ ...k, apps: [] }} />
      </MemoryRouter>,
    );
    expect(screen.getByText("(no app uses it now)")).toBeInTheDocument();
  });
});
