import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderAt } from "../../test/render";
import * as cc from "./api";
import CephCarePage from "./CephCarePage";
import cephcare from ".";

const connected: cc.CephCareStatus = {
  command: "ceph",
  caps: "mon 'allow r' mgr 'allow command \"osd df\"'",
  keyring: { path: "/etc/mcui/ceph/mcui.keyring", ok: true, client: "client.mcui", problem: "" },
  client_version: "20.2.0 tentacle",
  mons: 3,
  connected: true,
  error: "",
  cluster: { fsid: "f-1", health: "HEALTH_WARN", versions: ["ceph version 20.2.1 (6a49aff) tentacle (stable)"] },
};

afterEach(() => vi.restoreAllMocks());

const check = (label: string) => screen.getByText(`${label}:`).closest("li") as HTMLElement;

describe("Ceph care (experimental)", () => {
  it("is one page for cluster roles", () => {
    expect(cephcare.nav).toEqual({ to: "/ceph-care", label: "Ceph care", who: "cluster" });
    expect(cephcare.routes.map((r) => r.path)).toEqual(["ceph-care"]);
  });

  it("shows the connection when it's all there", async () => {
    vi.spyOn(cc, "fetchCephCareStatus").mockResolvedValue(connected);
    renderAt(<CephCarePage />);
    expect(await screen.findByText(/HEALTH_WARN, running 20.2.1 tentacle/)).toBeInTheDocument();
    expect(within(check("The key")).getByText("client.mcui")).toBeInTheDocument();
    expect(within(check("The monitors")).getByText(/3, from the Ceph mgr/)).toBeInTheDocument();
    expect(within(check("The ceph command")).getByText(/version 20.2.0 tentacle/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Set it up" })).toBeNull();
  });

  it("says what's missing and how to set it up", async () => {
    vi.spyOn(cc, "fetchCephCareStatus").mockResolvedValue({
      ...connected,
      keyring: { path: "/etc/mcui/ceph/mcui.keyring", ok: false, client: "", problem: "no key at /etc/mcui/ceph/mcui.keyring" },
      mons: 0,
      connected: false,
      cluster: null,
    });
    renderAt(<CephCarePage />);
    expect(await screen.findByRole("heading", { name: "Set it up" })).toBeInTheDocument();
    expect(within(check("The key")).getByText(/no key at/)).toBeInTheDocument();
    expect(within(check("The key")).getByLabelText("missing")).toBeInTheDocument();
    expect(within(check("The monitors")).getByText(/not known yet/)).toBeInTheDocument();
    expect(within(check("The cluster")).getByText("not tried yet")).toBeInTheDocument();
    expect(screen.getByText(/install -o mcui -g mcui -m 600 mcui.keyring \/etc\/mcui\/ceph\/mcui.keyring/)).toBeInTheDocument();
    // the key's rights come from the server, named command by command
    expect(screen.getByText(/auth get-or-create client\.mcui mon 'allow r' mgr 'allow command "osd df"'/)).toBeInTheDocument();
  });

  it("without the command, or failing to reach the cluster, says why", async () => {
    const f = vi.spyOn(cc, "fetchCephCareStatus").mockResolvedValue({
      ...connected,
      client_version: "",
      connected: false,
      cluster: null,
      error: "no `ceph` command on this server: install ceph-common (sudo apt install ceph-common)",
    });
    const { unmount } = renderAt(<CephCarePage />);
    expect(await within(await screen.findByText("The ceph command:").then((e) => e.closest("li") as HTMLElement)).findByText(/install ceph-common/)).toBeInTheDocument();
    unmount();
    f.mockResolvedValue({ ...connected, connected: false, cluster: null, error: "Error EACCES: access denied" });
    renderAt(<CephCarePage />);
    expect(await screen.findByText("Error EACCES: access denied")).toBeInTheDocument();
  });

  it("shows a failed request", async () => {
    vi.spyOn(cc, "fetchCephCareStatus").mockRejectedValue(new Error("boom"));
    renderAt(<CephCarePage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("boom");
  });
});
