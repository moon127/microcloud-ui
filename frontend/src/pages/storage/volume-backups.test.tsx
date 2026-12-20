import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../../api";
import { renderAt, session } from "../../test/render";
import { isoName } from "./request";
import VolumePage from "./VolumePage";
import VolumesPage from "./VolumesPage";

const ok: api.Started = { operation: null, metadata: null };
const dialog = () => within(screen.getByRole("dialog"));
const member = (name: string): api.Member => ({ name, url: "", status: "Online", roles: [], failure_domain: "", message: "", architecture: "" });
const operator = () => session({ user: { username: "o", role: "project", grants: { web: "operator" } } });
const detail: api.VolumeDetail = {
  name: "data",
  type: "custom",
  content_type: "filesystem",
  description: "",
  config: {},
  location: "m1",
  used_by: [],
  pool: "local",
  state: null,
};

function open(url: string, s = session()) {
  return renderAt(
    <Routes>
      <Route path="/storage/volumes" element={<VolumesPage />} />
      <Route path="/storage/volumes/:project/:pool/:name" element={<VolumePage />} />
    </Routes>,
    { url, s },
  );
}

beforeEach(() => {
  vi.spyOn(api, "fetchProject").mockResolvedValue({ name: "web", description: "", config: { "features.storage.volumes": "true" }, used_by: [] });
  vi.spyOn(api, "fetchInstances").mockResolvedValue([]);
  vi.spyOn(api, "fetchStoragePools").mockResolvedValue([
    { name: "local", driver: "zfs", status: "Created", description: "" },
    { name: "remote", driver: "ceph", status: "Created", description: "" },
    { name: "obj", driver: "cephobject", status: "Created", description: "" },
  ]);
  vi.spyOn(api, "fetchMembers").mockResolvedValue([member("m1"), member("m2")]);
});
afterEach(() => {
  vi.restoreAllMocks();
  localStorage.removeItem("mcui.project");
});

describe("a volume's backups", () => {
  it("lists and makes them on the volume's member; operators get snapshots and backups", async () => {
    vi.spyOn(api, "fetchVolume").mockResolvedValue(detail);
    vi.spyOn(api, "fetchVolumeSnapshots").mockResolvedValue([
      { name: "data/s1", description: "", created_at: "2026-11-13T10:00:00Z", config: {} },
    ]);
    const list = vi.spyOn(api, "fetchVolumeBackups").mockResolvedValue([
      { name: "b1", created_at: "2026-11-13T10:00:00Z", volume_only: true },
    ]);
    const make = vi.spyOn(api, "createVolumeBackup").mockResolvedValue(ok);
    const ren = vi.spyOn(api, "renameVolumeBackup").mockResolvedValue(ok);
    const del = vi.spyOn(api, "deleteVolumeBackup").mockResolvedValue(ok);
    open("/storage/volumes/web/local/data?member=m1", operator());
    const region = await screen.findByRole("region", { name: "Backups" });
    const row = within((await within(region).findAllByRole("row"))[1]);
    expect(list).toHaveBeenCalledWith("web", "local", "data", "m1");
    expect(row.getByText("left out")).toBeInTheDocument();
    expect(row.getByRole("link", { name: "Download" })).toHaveAttribute(
      "href",
      "/api/volumes/web/local/data/backups/b1/export?target=m1",
    );
    // snapshots: an operator's right, as on the server
    expect(screen.getByRole("button", { name: "Create snapshot" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Attach…" })).toBeNull(); // managing stays with admins
    fireEvent.change(within(region).getByLabelText("Name"), { target: { value: "full" } });
    fireEvent.click(within(region).getByLabelText(/Leave out snapshots/));
    fireEvent.click(within(region).getByRole("button", { name: "Make backup" }));
    expect(make).toHaveBeenCalledWith("web", "local", "data", { name: "full", volume_only: true, optimized_storage: false }, "m1");
    fireEvent.click(row.getByRole("button", { name: "Rename" }));
    fireEvent.change(dialog().getByLabelText("New name"), { target: { value: "b2" } });
    fireEvent.click(dialog().getByRole("button", { name: "OK" }));
    expect(ren).toHaveBeenCalledWith("web", "local", "data", "b1", "b2", "m1");
    fireEvent.click(row.getByRole("button", { name: "Delete" }));
    fireEvent.click(dialog().getByRole("button", { name: "Delete" }));
    expect(del).toHaveBeenCalledWith("web", "local", "data", "b1", "m1");
  });
});

describe("Volumes → Import backup", () => {
  beforeEach(() => vi.spyOn(api, "fetchVolumes").mockResolvedValue([]));

  it("uploads to a local pool's member with progress", async () => {
    localStorage.setItem("mcui.project", "web");
    let report: (f: number) => void = () => {};
    const imp = vi.spyOn(api, "importVolumeBackup").mockImplementation((_f, _d, onProgress) => {
      report = onProgress!;
      return Promise.resolve(ok);
    });
    open("/storage/volumes");
    fireEvent.click(await screen.findByRole("button", { name: "Import backup" }));
    await waitFor(() => expect(dialog().getByLabelText("Member")).toBeInTheDocument());
    expect(within(dialog().getByLabelText("Pool")).queryByText(/obj/)).toBeNull();
    fireEvent.click(dialog().getByRole("button", { name: "Import" }));
    expect(dialog().getByRole("alert")).toHaveTextContent("Choose a backup file.");
    const file = new File(["t"], "data.tar.gz");
    fireEvent.change(dialog().getByLabelText("Backup file"), { target: { files: [file] } });
    fireEvent.change(dialog().getByLabelText(/^Name/), { target: { value: "-bad" } });
    fireEvent.click(dialog().getByRole("button", { name: "Import" }));
    expect(dialog().getByRole("alert")).toHaveTextContent(/Names start/);
    fireEvent.change(dialog().getByLabelText(/^Name/), { target: { value: "restored" } });
    fireEvent.change(dialog().getByLabelText("Member"), { target: { value: "m2" } });
    fireEvent.click(dialog().getByRole("button", { name: "Import" }));
    expect(imp).toHaveBeenCalledWith(file, { project: "web", pool: "local", name: "restored", target: "m2" }, expect.any(Function));
    const toasts = screen.getByRole("list", { name: "Actions" });
    act(() => report(0.5));
    await waitFor(() => expect(toasts).toHaveTextContent("✓ Import data.tar.gz into local"));
  });

  it("a remote pool has no member choice; Cancel closes", async () => {
    vi.spyOn(api, "fetchStoragePools").mockResolvedValue([{ name: "remote", driver: "ceph", status: "Created", description: "" }]);
    const imp = vi.spyOn(api, "importVolumeBackup").mockResolvedValue(ok);
    open("/storage/volumes");
    fireEvent.click(await screen.findByRole("button", { name: "Import backup" }));
    await waitFor(() => expect(dialog().getByLabelText("Pool")).toHaveValue("remote"));
    expect(dialog().queryByLabelText("Member")).toBeNull();
    fireEvent.change(dialog().getByLabelText("Backup file"), { target: { files: [new File(["t"], "v.tar")] } });
    fireEvent.click(dialog().getByRole("button", { name: "Import" }));
    expect(imp).toHaveBeenCalledWith(expect.any(File), { project: "default", pool: "remote", name: "", target: "" }, expect.any(Function));
    fireEvent.click(screen.getByRole("button", { name: "Import backup" }));
    fireEvent.click(dialog().getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("needs a pool", async () => {
    vi.spyOn(api, "fetchStoragePools").mockResolvedValue([]);
    open("/storage/volumes");
    fireEvent.click(await screen.findByRole("button", { name: "Import backup" }));
    fireEvent.change(dialog().getByLabelText("Backup file"), { target: { files: [new File(["t"], "v.tar")] } });
    fireEvent.click(dialog().getByRole("button", { name: "Import" }));
    expect(dialog().getByRole("alert")).toHaveTextContent("Choose a pool.");
  });
});

describe("ISOs (Phase 7d)", () => {
  it("lists an ISO's size in bytes readably", async () => {
    vi.spyOn(api, "fetchVolumes").mockResolvedValue([
      { name: "inst", pool: "remote", type: "custom", content_type: "iso", description: "", config: { size: "3268411392" }, location: "none", used_by: [] },
    ]);
    open("/storage/volumes");
    expect((await screen.findByRole("link", { name: "inst" })).closest("tr")).toHaveTextContent("3.0 GiB");
  });

  it("names a volume after the file", () => {
    expect(isoName("ubuntu-26.04-live-server-amd64.iso")).toBe("ubuntu-26.04-live-server-amd64");
    expect(isoName("My Installer (v2).ISO")).toBe("My-Installer--v2-");
    expect(isoName("__x.iso")).toBe("x");
    expect(isoName(`${"a".repeat(80)}.iso`)).toHaveLength(63);
  });

  it("uploads one, named after the file unless given a name", async () => {
    vi.spyOn(api, "fetchVolumes").mockResolvedValue([]);
    vi.spyOn(api, "fetchStoragePools").mockResolvedValue([{ name: "remote", driver: "ceph", status: "Created", description: "" }]);
    const up = vi.spyOn(api, "uploadIso").mockResolvedValue(ok);
    open("/storage/volumes");
    fireEvent.click(await screen.findByRole("button", { name: "Upload ISO" }));
    await waitFor(() => expect(dialog().getByLabelText("Pool")).toHaveValue("remote"));
    fireEvent.click(dialog().getByRole("button", { name: "Upload" }));
    expect(dialog().getByRole("alert")).toHaveTextContent("Choose an ISO image.");
    fireEvent.change(dialog().getByLabelText("ISO image"), { target: { files: [new File(["CD001"], "ubuntu-26.04.iso")] } });
    fireEvent.click(dialog().getByRole("button", { name: "Upload" }));
    expect(up).toHaveBeenCalledWith(expect.any(File), { project: "default", pool: "remote", name: "ubuntu-26.04", target: "" }, expect.any(Function));
    await waitFor(() => expect(screen.getByRole("list", { name: "Actions" })).toHaveTextContent("✓ Upload ubuntu-26.04.iso into remote"));
    fireEvent.click(screen.getByRole("button", { name: "Upload ISO" }));
    await waitFor(() => expect(dialog().getByLabelText("Pool")).toHaveValue("remote"));
    fireEvent.change(dialog().getByLabelText("ISO image"), { target: { files: [new File(["CD001"], "!!!.iso")] } });
    fireEvent.click(dialog().getByRole("button", { name: "Upload" }));
    expect(dialog().getByRole("alert")).toHaveTextContent(/Names start/); // nothing usable in the file name
    fireEvent.change(dialog().getByLabelText(/^Name/), { target: { value: "installer" } });
    fireEvent.click(dialog().getByRole("button", { name: "Upload" }));
    expect(up).toHaveBeenLastCalledWith(expect.any(File), expect.objectContaining({ name: "installer" }), expect.any(Function));
  });

  it("attaches one to a VM, booted first unless unticked", async () => {
    vi.spyOn(api, "fetchVolume").mockResolvedValue({ ...detail, content_type: "iso", location: "none", pool: "remote" });
    vi.spyOn(api, "fetchVolumeSnapshots").mockResolvedValue([]);
    vi.spyOn(api, "fetchVolumeBackups").mockResolvedValue([]);
    vi.spyOn(api, "fetchInstances").mockResolvedValue([
      { name: "c1", project: "web", type: "container", status: "Running", location: "m1", description: "", profiles: [] },
      { name: "vm1", project: "web", type: "virtual-machine", status: "Stopped", location: "m1", description: "", profiles: [] },
    ] as unknown as api.Instance[]);
    const attach = vi.spyOn(api, "attachVolume").mockResolvedValue(ok);
    open("/storage/volumes/web/remote/data");
    fireEvent.click(await screen.findByRole("button", { name: "Attach…" }));
    const inst = dialog().getByLabelText("Instance");
    await waitFor(() => expect(within(inst).getAllByRole("option").map((o) => o.textContent)).toEqual(["vm1 (virtual-machine, Stopped)"]));
    expect(dialog().queryByLabelText("Mount path")).toBeNull();
    fireEvent.click(dialog().getByRole("button", { name: "Attach" }));
    expect(attach).toHaveBeenLastCalledWith("web", "remote", "data", { instance: "vm1", device: "data", boot_priority: 10 });
    fireEvent.click(screen.getByRole("button", { name: "Attach…" }));
    await waitFor(() => expect(within(dialog().getByLabelText("Instance")).getAllByRole("option")).toHaveLength(1));
    fireEvent.click(dialog().getByLabelText(/Boot from it first/));
    fireEvent.click(dialog().getByRole("button", { name: "Attach" }));
    expect(attach).toHaveBeenLastCalledWith("web", "remote", "data", { instance: "vm1", device: "data" });
  });

  it("says when there's no VM to attach it to", async () => {
    vi.spyOn(api, "fetchVolume").mockResolvedValue({ ...detail, content_type: "iso" });
    vi.spyOn(api, "fetchVolumeSnapshots").mockResolvedValue([]);
    vi.spyOn(api, "fetchVolumeBackups").mockResolvedValue([]);
    open("/storage/volumes/web/local/data?member=m1");
    fireEvent.click(await screen.findByRole("button", { name: "Attach…" }));
    fireEvent.click(dialog().getByRole("button", { name: "Attach" }));
    expect(dialog().getByRole("alert")).toHaveTextContent("There is no VM in this project to attach it to");
  });
});

describe("copy and move (Phase 10a)", () => {
  beforeEach(() => {
    vi.spyOn(api, "fetchVolumeSnapshots").mockResolvedValue([]);
    vi.spyOn(api, "fetchVolumeBackups").mockResolvedValue([]);
    vi.spyOn(api, "fetchProjects").mockResolvedValue([
      { name: "web", description: "", config: {}, used_by: [] },
      { name: "lab", description: "", config: {}, used_by: [] },
    ]);
  });

  it("copies to another project's local pool on a chosen member, without snapshots", async () => {
    vi.spyOn(api, "fetchVolume").mockResolvedValue({ ...detail, location: "none", pool: "remote" });
    const copy = vi.spyOn(api, "copyVolume").mockResolvedValue(ok);
    open("/storage/volumes/web/remote/data");
    fireEvent.click(await screen.findByRole("button", { name: "Copy…" }));
    expect(dialog().getByLabelText("Name")).toHaveValue("data-copy");
    await waitFor(() => expect(within(dialog().getByLabelText("Pool")).getAllByRole("option")).toHaveLength(2));
    expect(dialog().queryByLabelText("Member")).toBeNull(); // remote: no member
    fireEvent.change(dialog().getByLabelText("Pool"), { target: { value: "local" } });
    await waitFor(() => expect(dialog().getByLabelText("Project")).toHaveTextContent("lab"));
    fireEvent.change(dialog().getByLabelText("Project"), { target: { value: "lab" } });
    expect(dialog().getByText(/applies lab's limits/)).toBeInTheDocument();
    fireEvent.change(dialog().getByLabelText("Member"), { target: { value: "m2" } });
    fireEvent.click(dialog().getByLabelText(/Leave out its snapshots/));
    fireEvent.click(dialog().getByRole("button", { name: "Copy" }));
    expect(copy).toHaveBeenCalledWith(
      "web",
      "remote",
      "data",
      { name: "data-copy", pool: "local", volume_only: true, project: "lab", target: "m2" },
      undefined,
    );
    // the toast leads to the copy, on the member it went to (D115 U3.17)
    const toasts = screen.getByRole("list", { name: "Actions" });
    await waitFor(() => expect(within(toasts).getByRole("link", { name: "Open" })).toHaveAttribute("href", "/storage/volumes/lab/local/data-copy?member=m2"));
  });

  it("links a copy on a remote pool, and none on a local pool whose member LXD picks (D115 U3.17)", async () => {
    vi.spyOn(api, "fetchVolume").mockResolvedValue({ ...detail, location: "none", pool: "remote" });
    vi.spyOn(api, "copyVolume").mockResolvedValue(ok);
    open("/storage/volumes/web/remote/data");
    fireEvent.click(await screen.findByRole("button", { name: "Copy…" }));
    await waitFor(() => expect(within(dialog().getByLabelText("Pool")).getAllByRole("option")).toHaveLength(2));
    fireEvent.click(dialog().getByRole("button", { name: "Copy" }));
    const toasts = screen.getByRole("list", { name: "Actions" });
    await waitFor(() => expect(within(toasts).getByRole("link", { name: "Open" })).toHaveAttribute("href", "/storage/volumes/web/remote/data-copy"));
    fireEvent.click(within(toasts).getByRole("button", { name: /Dismiss/ }));
    fireEvent.click(screen.getByRole("button", { name: "Copy…" }));
    await waitFor(() => expect(within(dialog().getByLabelText("Pool")).getAllByRole("option")).toHaveLength(2));
    fireEvent.change(dialog().getByLabelText("Pool"), { target: { value: "local" } });
    fireEvent.click(dialog().getByRole("button", { name: "Copy" }));
    await waitFor(() => expect(toasts).toHaveTextContent("✓ Copy data to web/local/data-copy"));
    expect(within(toasts).queryByRole("link", { name: "Open" })).toBeNull();
  });

  it("moves to another pool and opens it there; refuses a no-op and a bad name", async () => {
    vi.spyOn(api, "fetchVolume").mockResolvedValue({ ...detail, used_by: [] });
    const move = vi.spyOn(api, "moveVolume").mockResolvedValue(ok);
    open("/storage/volumes/web/local/data?member=m1");
    fireEvent.click(await screen.findByRole("button", { name: "Move…" }));
    await waitFor(() => expect(within(dialog().getByLabelText("Pool")).getAllByRole("option")).toHaveLength(2));
    expect(dialog().queryByLabelText(/Leave out/)).toBeNull();
    fireEvent.click(dialog().getByRole("button", { name: "Move" }));
    expect(dialog().getByRole("alert")).toHaveTextContent("Choose another pool, project or name.");
    fireEvent.change(dialog().getByLabelText("Name"), { target: { value: "-x" } });
    fireEvent.click(dialog().getByRole("button", { name: "Move" }));
    expect(dialog().getByRole("alert")).toHaveTextContent(/Names start/);
    fireEvent.change(dialog().getByLabelText("Name"), { target: { value: "data2" } });
    fireEvent.change(dialog().getByLabelText("Pool"), { target: { value: "remote" } });
    fireEvent.click(dialog().getByRole("button", { name: "Move" }));
    expect(move).toHaveBeenCalledWith("web", "local", "data", { name: "data2", pool: "remote" }, "m1");
    await waitFor(() => expect(api.fetchVolume).toHaveBeenLastCalledWith("web", "remote", "data2", undefined));
  });

  it("says the instances using it follow it", async () => {
    vi.spyOn(api, "fetchVolume").mockResolvedValue({ ...detail, used_by: ["/1.0/instances/c1?project=web"] });
    vi.spyOn(api, "fetchInstance").mockReturnValue(new Promise(() => {}));
    open("/storage/volumes/web/local/data?member=m1");
    fireEvent.click(await screen.findByRole("button", { name: "Move…" }));
    expect(dialog().getByText(/points their devices at its new place/)).toBeInTheDocument();
    fireEvent.click(dialog().getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
