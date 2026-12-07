import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderAt, session } from "../../test/render";
import * as api from "./api";
import Snapshots from "./Snapshots";

afterEach(() => vi.restoreAllMocks());

// nodes_live sorted by name, a worker first: the dialog names the backend's first server
const CLUSTER = { project: "lab", name: "dev", nodes: 3, state: "ready", nodes_live: [{ name: "dev-0-worker" }] } as unknown as api.Cluster;
const SNAPS: api.EtcdSnapshot[] = [
  { name: "mcui-manual-dev-1-1795940000", size: 2_100_000, time: 1795940000, kind: "manual" },
  { name: "etcd-snapshot-dev-1-1795900000", size: 8_400_000, time: 1795900000, kind: "scheduled" },
];

describe("k3s etcd snapshots and restoring one (D102, K5l)", () => {
  it("lists only once opened, takes one, restores one after saying what it does", async () => {
    const f = vi.spyOn(api, "fetchEtcdSnapshots").mockResolvedValue({ node: "dev-1", snapshots: SNAPS });
    const take = vi.spyOn(api, "takeEtcdSnapshot").mockResolvedValue({ snapshot: "mcui-manual-dev-1-1" });
    const restore = vi.spyOn(api, "restoreEtcd").mockResolvedValue({ status: "restoring" });
    const done = vi.fn();
    renderAt(<Snapshots c={CLUSTER} onRestore={done} />, { s: session() });
    expect(f).not.toHaveBeenCalled(); // asked of the node through LXD: only when wanted
    const d = screen.getByText("etcd snapshots and restoring one").closest("details")!;
    d.open = true;
    fireEvent(d, new Event("toggle"));
    const t = within(await screen.findByRole("table", { name: "etcd snapshots" }));
    expect(t.getByText("(k3s's own (every 12 hours))")).toBeInTheDocument();
    expect(t.getByText("2.0 MiB")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Take a snapshot now" }));
    await waitFor(() => expect(take).toHaveBeenCalledWith("lab"));
    await waitFor(() => expect(f).toHaveBeenCalledTimes(2)); // listed again
    fireEvent.click(t.getAllByRole("button", { name: "Restore" })[1]);
    const dlg = within(screen.getByRole("dialog"));
    expect(dlg.getByText(/kubeconfigs made since stop working/)).toBeInTheDocument();
    expect(dlg.getByText(/k3s stops on every server, dev-1 restores/)).toBeInTheDocument();
    expect(dlg.getByText(/kubeconfigs revoked since stay revoked/)).toBeInTheDocument();
    fireEvent.click(dlg.getByRole("button", { name: "Restore" }));
    await waitFor(() => expect(restore).toHaveBeenCalledWith("lab", "etcd-snapshot-dev-1-1795900000"));
    await waitFor(() => expect(done).toHaveBeenCalled());
  });

  it("says when there are none or the node can't be asked; nothing to press while busy", async () => {
    vi.spyOn(api, "fetchEtcdSnapshots").mockResolvedValue({ node: "dev-1", snapshots: [] });
    const view = renderAt(<Snapshots c={{ ...CLUSTER, state: "restoring" }} onRestore={vi.fn()} />, { s: session() });
    let d = screen.getByText("etcd snapshots and restoring one").closest("details")!;
    d.open = true;
    fireEvent(d, new Event("toggle"));
    expect(await screen.findByText("No snapshots yet.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Take a snapshot now" })).toBeDisabled();
    view.unmount();
    vi.spyOn(api, "fetchEtcdSnapshots").mockRejectedValue(new Error("LXD: instance not running"));
    renderAt(<Snapshots c={CLUSTER} onRestore={vi.fn()} />, { s: session() });
    d = screen.getByText("etcd snapshots and restoring one").closest("details")!;
    d.open = true;
    fireEvent(d, new Event("toggle"));
    expect(await screen.findByRole("alert")).toHaveTextContent("instance not running");
  });
});
