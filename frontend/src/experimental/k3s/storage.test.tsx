import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderAt, session } from "../../test/render";
import * as api from "./api";
import StoragePage from "./StoragePage";

afterEach(() => vi.restoreAllMocks());

const CLAIM: api.ClaimRow = {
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
};
const SNAP: api.SnapshotRow = { namespace: "shop", name: "db-1", managed: true, deleting: false, claim: "db-data", ready: true, size_gib: 10, created: "2026-11-30T10:00:00Z", error: "" };
const at = { url: "/kubernetes/lab/storage", path: "/kubernetes/:project/storage" };

describe("k3s storage (D102, K5b)", () => {
  beforeEach(() => {
    vi.spyOn(api, "fetchClusterShares").mockResolvedValue([]);
  });

  it("lists claims and snapshots; grows, snapshots, restores and deletes", async () => {
    vi.spyOn(api, "fetchVolumes").mockResolvedValue({
      claims: [CLAIM, { ...CLAIM, name: "old", used_by: [], size_gib: 5.5, capacity_gib: 5, growing: true, volume: "" }, { ...CLAIM, namespace: "other", name: "x", managed: false, phase: "Pending", volume: "" }, { ...CLAIM, name: "new", phase: "Pending", used_by: [], volume: "" }, { ...CLAIM, name: "full", used_by: [], size_gib: 50, capacity_gib: 10, growing: true, error: "exceeds the project's disk limit", volume: "csi-9" }],
      snapshots: [SNAP, { ...SNAP, name: "db-2", ready: false, error: "" }, { ...SNAP, name: "db-3", ready: false, error: "boom" }, { ...SNAP, name: "db-4", ready: false, deleting: true }, { ...SNAP, namespace: "other", name: "theirs", managed: false }],
      snapshots_supported: true,
    });
    const grow = vi.spyOn(api, "growClaim").mockResolvedValue({ status: "growing" });
    const snap = vi.spyOn(api, "snapshotClaim").mockResolvedValue({ status: "taken" });
    const del = vi.spyOn(api, "deleteClaim").mockResolvedValue({ status: "deleted" });
    const restore = vi.spyOn(api, "restoreSnapshot").mockResolvedValue({ status: "restoring" });
    const delSnap = vi.spyOn(api, "deleteSnapshot").mockResolvedValue({ status: "deleted" });
    renderAt(<StoragePage />, at);
    const claims = within(await screen.findByRole("table", { name: "Claims" }));
    expect(claims.getByText("csi-1234")).toBeInTheDocument();
    expect(claims.getAllByText("(Pending)")).toHaveLength(2);
    expect(claims.getByText(/growing from 5 GiB/)).toBeInTheDocument();
    expect(claims.getByText("not ours: shown only")).toBeInTheDocument();
    expect(claims.queryByRole("button", { name: "Delete shop/db-data" })).toBeNull(); // in use
    expect(claims.queryByRole("button", { name: "Grow shop/new" })).toBeNull(); // not bound yet
    expect(claims.getByText(/growing failed: exceeds the project's disk limit/)).toBeInTheDocument();
    // a failed grow is retried at any size above what it has
    fireEvent.click(claims.getByRole("button", { name: "Grow shop/full" }));
    expect(screen.getByLabelText(/New size/)).toHaveValue(11);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    // grow
    fireEvent.click(claims.getByRole("button", { name: "Grow shop/db-data" }));
    const size = screen.getByLabelText(/New size/);
    expect(size).toHaveValue(11);
    fireEvent.change(size, { target: { value: "10" } });
    expect(screen.getByRole("button", { name: "Grow" })).toBeDisabled();
    fireEvent.change(size, { target: { value: "20" } });
    fireEvent.click(screen.getByRole("button", { name: "Grow" }));
    await waitFor(() => expect(grow).toHaveBeenCalledWith("lab", "shop", "db-data", 20));
    // snapshot, its name proposed
    fireEvent.click(claims.getByRole("button", { name: "Snapshot shop/db-data" }));
    const name = screen.getByLabelText("Snapshot name");
    expect((name as HTMLInputElement).value).toMatch(/^db-data-\d{8}-\d{4}$/);
    fireEvent.change(name, { target: { value: "Bad" } });
    expect(screen.getByRole("button", { name: "Snapshot" })).toBeDisabled();
    fireEvent.change(name, { target: { value: "before-upgrade" } });
    fireEvent.click(screen.getByRole("button", { name: "Snapshot" }));
    await waitFor(() => expect(snap).toHaveBeenCalledWith("lab", "shop", "db-data", "before-upgrade"));
    // delete an unused claim
    fireEvent.click(claims.getByRole("button", { name: "Delete shop/old" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("lab", "shop", "old"));
    // snapshots: one being taken, one failed; restore a ready one
    const snaps = within(screen.getByRole("table", { name: "Snapshots" }));
    expect(snaps.getByText(/being taken/)).toBeInTheDocument();
    expect(snaps.getByRole("alert")).toHaveTextContent("boom");
    expect(snaps.getByText(/being deleted/)).toBeInTheDocument();
    expect(snaps.getByRole("button", { name: "Delete shop/db-4" })).toBeDisabled();
    expect(snaps.queryByRole("button", { name: "Restore other/theirs" })).toBeNull(); // not ours
    expect(snaps.getByRole("button", { name: "Restore shop/db-2" })).toBeDisabled();
    fireEvent.click(snaps.getByRole("button", { name: "Restore shop/db-1" }));
    expect(screen.getByLabelText(/New claim in shop/)).toHaveValue("db-data-restored");
    fireEvent.click(screen.getByRole("button", { name: "Restore" }));
    await waitFor(() => expect(restore).toHaveBeenCalledWith("lab", "shop", "db-1", "db-data-restored"));
    fireEvent.click(snaps.getByRole("button", { name: "Delete shop/db-1" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(delSnap).toHaveBeenCalledWith("lab", "shop", "db-1"));
  });

  it("adds network shares, shows them by what they mount, and changes SMB credentials (K5c)", async () => {
    vi.spyOn(api, "fetchVolumes").mockResolvedValue({
      claims: [
        { ...CLAIM, name: "films", share: "nfs", source: "nas.example.com:/volume1/films (read-only)", used_by: ["plex", "jellyfin"], volume: "" },
        { ...CLAIM, name: "music", share: "smb", source: "//nas.example.com/music", used_by: [], volume: "" },
      ],
      snapshots: [],
      snapshots_supported: true,
      share_drivers: { nfs: true, smb: false },
    });
    vi.spyOn(api, "fetchStacks").mockResolvedValue([
      { name: "media", managed: true, claims: [] },
      { name: "default", managed: false, claims: [] },
    ]);
    const add = vi.spyOn(api, "addShare").mockResolvedValue({ status: "added" });
    const creds = vi.spyOn(api, "setShareCredentials").mockResolvedValue({ status: "set" });
    renderAt(<StoragePage />, at);
    const claims = within(await screen.findByRole("table", { name: "Claims" }));
    expect(claims.getByText(/NFS share nas.example.com:\/volume1\/films \(read-only\)/)).toBeInTheDocument();
    expect(claims.getByText(/its driver is being installed/)).toBeInTheDocument(); // SMB's, not yet
    expect(claims.queryByRole("button", { name: "Grow shop/films" })).toBeNull();
    expect(claims.queryByRole("button", { name: "Snapshot shop/films" })).toBeNull();
    expect(claims.queryByRole("button", { name: "Credentials of shop/films" })).toBeNull(); // NFS has none
    fireEvent.click(claims.getByRole("button", { name: "Credentials of shop/music" }));
    fireEvent.change(screen.getByLabelText("Username"), { target: { value: "plex" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: "Set" }));
    await waitFor(() => expect(creds).toHaveBeenCalledWith("lab", "shop", "music", { username: "plex", password: "pw", domain: "" }));
    fireEvent.click(claims.getByRole("button", { name: "Delete shop/music" }));
    expect(screen.getByText(/its files on \/\/nas.example.com\/music are left alone/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    // add an SMB share to one stack
    fireEvent.click(screen.getByRole("button", { name: "Add a network share" }));
    const form = within(screen.getByRole("form", { name: "Add a network share" }));
    expect(form.queryByLabelText("Stack")).toBeNull(); // for the cluster, by default
    fireEvent.click(form.getByLabelText(/One stack only/));
    expect(form.getByLabelText("Stack")).toHaveValue("media"); // ours only
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "tv" } });
    fireEvent.change(form.getByLabelText(/^Server/), { target: { value: " nas.example.com " } });
    expect(form.getByLabelText("NFS version")).toHaveValue("4.1");
    fireEvent.change(form.getByLabelText("Kind"), { target: { value: "smb" } });
    fireEvent.change(form.getByLabelText(/^Share/), { target: { value: "tv" } });
    expect(form.getByRole("button", { name: "Add" })).toBeDisabled(); // needs credentials
    fireEvent.change(form.getByLabelText("Username"), { target: { value: "kube" } });
    fireEvent.change(form.getByLabelText("Password"), { target: { value: "pw2" } });
    fireEvent.change(form.getByLabelText(/Files appear as user/), { target: { value: "" } });
    expect(form.getByRole("button", { name: "Add" })).toBeDisabled(); // empty: not root by accident
    fireEvent.change(form.getByLabelText(/Files appear as user/), { target: { value: "568" } });
    fireEvent.click(form.getByLabelText("Read-only"));
    fireEvent.click(form.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(add).toHaveBeenCalled());
    expect(add.mock.calls[0]).toEqual([
      "lab",
      "media",
      { name: "tv", kind: "smb", server: "nas.example.com", path: "tv", read_only: false, nfs_version: "4.1", uid: 568, gid: 1000, username: "kube", password: "pw2", domain: "" },
    ]);
    await waitFor(() => expect(screen.queryByRole("form", { name: "Add a network share" })).toBeNull());
  });

  it("lets only cluster admins delete a share", async () => {
    vi.spyOn(api, "fetchVolumes").mockResolvedValue({
      claims: [{ ...CLAIM, name: "music", share: "smb", source: "//nas.example.com/music", used_by: [], volume: "" }, { ...CLAIM, name: "old", used_by: [] }],
      snapshots: [],
      snapshots_supported: true,
    });
    // a project admin manages the project, but shares are cluster admins'
    renderAt(<StoragePage />, { ...at, s: session({ user: { username: "pam", role: "project", grants: { lab: "admin" } } }) });
    await screen.findByRole("table", { name: "Claims" });
    expect(screen.getByRole("button", { name: "Delete shop/old" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete shop/music" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Credentials of shop/music" })).toBeNull();
  });

  it("offers shares only to cluster admins, and says when there's no stack", async () => {
    vi.spyOn(api, "fetchVolumes").mockResolvedValue({ claims: [], snapshots: [], snapshots_supported: true });
    vi.spyOn(api, "fetchStacks").mockResolvedValue([]);
    const view = renderAt(<StoragePage />, at);
    fireEvent.click(await screen.findByRole("button", { name: "Add a network share" }));
    expect(screen.getByLabelText(/One stack only/)).toBeDisabled(); // no stack yet
    expect(screen.getByRole("button", { name: "Add" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    view.unmount();
    renderAt(<StoragePage />, { ...at, s: session({ user: { username: "pam", role: "project" } }) });
    await screen.findByText(/No claims yet/);
    expect(await screen.findByText(/a cluster admin adds them/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add a network share" })).toBeNull();
  });

  it("says when there's nothing, or no snapshot support, and shows a viewer no buttons", async () => {
    vi.spyOn(api, "fetchVolumes").mockResolvedValue({ claims: [], snapshots: [], snapshots_supported: false });
    const view = renderAt(<StoragePage />, at);
    expect(await screen.findByText(/No claims yet/)).toBeInTheDocument();
    expect(screen.getByText(/no snapshot support/)).toBeInTheDocument();
    view.unmount();
    vi.spyOn(api, "fetchVolumes").mockResolvedValue({ claims: [CLAIM], snapshots: [], snapshots_supported: true });
    const v2 = renderAt(<StoragePage />, { ...at, s: session({ user: { username: "vic", role: "viewer" } }) });
    await screen.findByRole("table", { name: "Claims" });
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText(/None yet: Snapshot/)).toBeInTheDocument();
    v2.unmount();
    vi.spyOn(api, "fetchVolumes").mockRejectedValue(new Error("the cluster's API can't be reached"));
    renderAt(<StoragePage />, at);
    expect(await screen.findByRole("alert")).toHaveTextContent("can't be reached");
  });

  it("lists the cluster's shares, adds one, uses one in a stack, changes its account and deletes it (K5c part 3)", async () => {
    vi.spyOn(api, "fetchVolumes").mockResolvedValue({
      claims: [
        { ...CLAIM, namespace: "media", name: "films", share: "nfs", source: "nas.example.com:/films (read-only)", used_by: [], volume: "", cluster_share: "films" },
      ],
      snapshots: [],
      snapshots_supported: true,
    });
    const SHARE: api.ClusterShare = { name: "films", kind: "nfs", server: "nas.example.com", path: "/films", source: "nas.example.com:/films", read_only: true, nfs_version: "4.1", uid: 1000, gid: 1000, username: "", domain: "", password_set: false, stacks: ["media"] };
    vi.spyOn(api, "fetchClusterShares").mockResolvedValue([
      SHARE,
      { ...SHARE, name: "music", kind: "smb", source: "//nas.example.com/music", read_only: false, username: "plex", domain: "HOME", password_set: true, stacks: [] },
      { ...SHARE, name: "tv", source: "nas.example.com:/tv", stacks: null },
    ]);
    vi.spyOn(api, "fetchStacks").mockResolvedValue([{ name: "media", managed: true, claims: ["films"] }, { name: "kids", managed: true, claims: [] }]);
    const add = vi.spyOn(api, "addClusterShare").mockResolvedValue({ status: "added" });
    const use = vi.spyOn(api, "addShareToStack").mockResolvedValue({ status: "added" });
    const acct = vi.spyOn(api, "setClusterShareCredentials").mockResolvedValueOnce({ status: "set", not_updated: [] }).mockResolvedValue({ status: "set", not_updated: ["kids"] });
    const del = vi.spyOn(api, "deleteClusterShare").mockResolvedValue({ status: "deleted" });
    renderAt(<StoragePage />, at);
    const table = within(await screen.findByRole("table", { name: "The cluster's shares" }));
    expect(table.getByText(/NFS 4.1 nas.example.com:\/films/)).toBeInTheDocument();
    expect(table.getByText(/as plex@HOME/)).toBeInTheDocument();
    expect(table.getByText("read-write")).toBeInTheDocument();
    expect(table.getByText(/unknown \(the cluster can't be asked\)/)).toBeInTheDocument();
    expect(table.getByRole("button", { name: "Delete films" })).toBeDisabled(); // in a stack
    expect(table.queryByRole("button", { name: "Account of films" })).toBeNull(); // NFS
    // its copy in a stack: shown as the cluster's, deleted by whoever manages the stack
    const claims = within(screen.getByRole("table", { name: "Claims" }));
    expect(claims.getByText(/the cluster's share films/)).toBeInTheDocument();
    // used in a stack: one without it is proposed; or a new one
    fireEvent.click(table.getByRole("button", { name: "Use films in a stack" }));
    expect(screen.getByLabelText("Stack")).toHaveValue("kids");
    fireEvent.change(screen.getByLabelText("Stack"), { target: { value: "\u0000new" } });
    expect(screen.getByRole("button", { name: "Add" })).toBeDisabled(); // a name first
    fireEvent.change(screen.getByLabelText("New stack's name"), { target: { value: "cinema" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(use).toHaveBeenCalledWith("lab", "films", "cinema"));
    // the account: kept username, new password; a stack not reached is said
    fireEvent.click(table.getByRole("button", { name: "Account of music" }));
    expect(screen.getByLabelText("Username")).toHaveValue("plex");
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "new" } });
    fireEvent.click(screen.getByRole("button", { name: "Set" }));
    await waitFor(() => expect(acct).toHaveBeenCalledWith("lab", "music", { username: "plex", password: "new", domain: "HOME" }));
    fireEvent.click(table.getByRole("button", { name: "Account of music" }));
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "again" } });
    fireEvent.click(screen.getByRole("button", { name: "Set" }));
    expect(await screen.findByText(/not given to kids/)).toBeInTheDocument();
    // deleted
    fireEvent.click(table.getByRole("button", { name: "Delete music" }));
    expect(screen.getByText(/its files on \/\/nas.example.com\/music are left alone/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("lab", "music"));
    // a new one, for the cluster
    fireEvent.click(screen.getByRole("button", { name: "Add a network share" }));
    const form = within(screen.getByRole("form", { name: "Add a network share" }));
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "photos" } });
    fireEvent.change(form.getByLabelText(/^Server/), { target: { value: "nas.example.com" } });
    fireEvent.change(form.getByLabelText(/^Export path/), { target: { value: "/photos" } });
    fireEvent.click(form.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(add).toHaveBeenCalled());
    expect(add.mock.calls[0][1]).toMatchObject({ name: "photos", kind: "nfs", server: "nas.example.com", path: "/photos", read_only: true, username: "" });
  });

  it("lets a project admin use the cluster's shares and remove a stack's copy, not change them", async () => {
    vi.spyOn(api, "fetchVolumes").mockResolvedValue({
      claims: [{ ...CLAIM, name: "films", share: "nfs", source: "nas.example.com:/films", used_by: [], volume: "", cluster_share: "films" }],
      snapshots: [],
      snapshots_supported: true,
    });
    vi.spyOn(api, "fetchClusterShares").mockResolvedValue([
      { name: "films", kind: "smb", server: "nas.example.com", path: "films", source: "//nas.example.com/films", read_only: true, nfs_version: "4.1", uid: 1000, gid: 1000, username: "u", domain: "", password_set: true, stacks: [] },
    ]);
    vi.spyOn(api, "fetchStacks").mockResolvedValue([]);
    renderAt(<StoragePage />, { ...at, s: session({ user: { username: "pam", role: "project", grants: { lab: "admin" } } }) });
    const table = within(await screen.findByRole("table", { name: "The cluster's shares" }));
    expect(table.getByRole("button", { name: "Use films in a stack" })).toBeInTheDocument();
    expect(table.queryByRole("button", { name: "Account of films" })).toBeNull();
    expect(table.queryByRole("button", { name: "Delete films" })).toBeNull();
    expect(screen.getByRole("button", { name: "Delete shop/films" })).toBeInTheDocument();
    fireEvent.click(table.getByRole("button", { name: "Use films in a stack" }));
    expect(screen.getByLabelText("New stack's name")).toBeInTheDocument(); // no stack yet: a new one
  });

  it("says when the cluster's shares can't be listed", async () => {
    vi.spyOn(api, "fetchVolumes").mockResolvedValue({ claims: [], snapshots: [], snapshots_supported: true });
    vi.spyOn(api, "fetchClusterShares").mockRejectedValue(new Error("no cluster"));
    renderAt(<StoragePage />, at);
    expect(await screen.findByText("no cluster")).toBeInTheDocument();
  });
});
