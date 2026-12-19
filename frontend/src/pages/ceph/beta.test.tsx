import { fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as rootApi from "../../api";
import { AppRoutes } from "../../App";
import { resetInstanceName } from "../../serverInfo";
import { renderAt } from "../../test/render";
import * as cc from "./api";

const status: cc.CephCareStatus = {
  command: "ceph",
  caps: "",
  keyring: { path: "/etc/mcui/ceph/mcui.keyring", ok: true, client: "client.mcui", problem: "" },
  client_version: "20.2.0 tentacle",
  mons: 3,
  connected: true,
  error: "",
  cluster: { fsid: "f-1", health: "HEALTH_OK", versions: [] },
};

beforeEach(() => {
  resetInstanceName();
  vi.spyOn(rootApi, "fetchProjects").mockReturnValue(new Promise(() => {}));
  vi.spyOn(rootApi, "fetchAlerts").mockReturnValue(new Promise(() => {}));
  vi.spyOn(rootApi, "fetchCeph").mockReturnValue(new Promise(() => {}));
  vi.spyOn(rootApi, "fetchMembers").mockReturnValue(new Promise(() => {}));
  vi.spyOn(cc, "fetchCephCareStatus").mockResolvedValue(status);
  vi.spyOn(cc, "fetchCephCareHealth").mockReturnValue(new Promise(() => {}));
  vi.spyOn(cc, "fetchCephCareCapacity").mockReturnValue(new Promise(() => {}));
  vi.spyOn(cc, "fetchCephCareActions").mockReturnValue(new Promise(() => {}));
});
afterEach(() => vi.restoreAllMocks());

const on = () => vi.spyOn(rootApi, "fetchHealth").mockResolvedValue({ status: "ok", version: "1", ceph_maintenance: true });

describe("Ceph maintenance, a tab of the Ceph page as a beta (D111)", () => {
  it("is a Health & space tab beside Status, marked beta, when it's on", async () => {
    on();
    renderAt(<AppRoutes />, { url: "/ceph" });
    const tab = await screen.findByRole("button", { name: /Health & space/ });
    expect(tab).toHaveTextContent("beta");
    expect(screen.getByRole("button", { name: "Status" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByRole("link", { name: /Ceph care/ })).toBeNull(); // no menu item of its own
    fireEvent.click(tab);
    expect(await screen.findByText(/HEALTH_OK, running/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Health & space/ })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Status" }));
    expect(await screen.findByRole("button", { name: "Status" })).toHaveAttribute("aria-pressed", "true");
  });

  it("takes the old address, and an alert's section, to the tab", async () => {
    on();
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    renderAt(<AppRoutes />, { url: "/ceph-care#cc-connection" });
    expect(await screen.findByText(/HEALTH_OK, running/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Health & space/ })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByText(/Experimental/)).toBeNull(); // a beta now
    await vi.waitFor(() => expect(scroll).toHaveBeenCalled());
    expect((scroll.mock.contexts[0] as Element).id).toBe("cc-connection");
  });

  it("has no tab or page when it's off", async () => {
    const health = vi.spyOn(rootApi, "fetchHealth").mockResolvedValue({ status: "ok", version: "1" });
    renderAt(<AppRoutes />, { url: "/ceph/maintenance" });
    expect(await screen.findByText("Page not found.")).toBeInTheDocument();
    await vi.waitFor(() => expect(health).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: /Health & space/ })).toBeNull();
  });
});
