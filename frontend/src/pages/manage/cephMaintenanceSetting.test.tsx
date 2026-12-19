import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../../api";
import * as serverInfo from "../../serverInfo";
import { renderAt, session } from "../../test/render";
import SettingsPage from "./SettingsPage";

beforeEach(() => {
  vi.spyOn(api, "fetchAlertSettings").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchNotifyKinds").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchSignInSettings").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchGeneralSettings").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchChannels").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchHostDeviceSettings").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchKubernetesSetting").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchReplicationSetting").mockReturnValue(new Promise(() => {}));
});
afterEach(() => vi.restoreAllMocks());

const region = async () => within(await screen.findByRole("region", { name: "Ceph maintenance" }));

describe("Ceph maintenance on Settings (D111)", () => {
  it("switches it on, says what beta means, and the tab follows", async () => {
    vi.spyOn(api, "fetchCephMaintenanceSetting").mockResolvedValue({ enabled: false, locked: "" });
    const put = vi.spyOn(api, "updateCephMaintenanceSetting").mockResolvedValue({ enabled: true, locked: "" });
    const tab = vi.spyOn(serverInfo, "setCephMaintenance");
    renderAt(<SettingsPage />, { s: session(), url: "/settings#features" });
    const s = await region();
    expect(s.getByRole("heading")).toHaveTextContent("beta");
    expect(s.getByText(/^Beta: supported/)).toHaveTextContent(/needs a second key/);
    const box = await s.findByRole("checkbox", { name: /Health & space tab on the Ceph page/ });
    expect(box).not.toBeChecked();
    fireEvent.click(box);
    await waitFor(() => expect(put).toHaveBeenCalledWith(true));
    await waitFor(() => expect(tab).toHaveBeenCalledWith(true));
  });

  it("can't be switched off while it has something to undo", async () => {
    vi.spyOn(api, "fetchCephMaintenanceSetting").mockResolvedValue({
      enabled: true,
      locked: "it has the balancer turned off: undo that action first",
    });
    renderAt(<SettingsPage />, { s: session(), url: "/settings#features" });
    const s = await region();
    const box = await s.findByRole("checkbox");
    expect(box).toBeChecked();
    expect(box).toBeDisabled();
    expect(s.getByText(/can't be switched off now: it has the balancer turned off: undo that action first/)).toBeInTheDocument();
  });

  it("switches it off when there's nothing to undo", async () => {
    vi.spyOn(api, "fetchCephMaintenanceSetting").mockResolvedValue({ enabled: true, locked: "" });
    const put = vi.spyOn(api, "updateCephMaintenanceSetting").mockResolvedValue({ enabled: false, locked: "" });
    const tab = vi.spyOn(serverInfo, "setCephMaintenance");
    renderAt(<SettingsPage />, { s: session(), url: "/settings#features" });
    const box = await (await region()).findByRole("checkbox");
    expect(box).toBeEnabled();
    fireEvent.click(box);
    await waitFor(() => expect(put).toHaveBeenCalledWith(false));
    await waitFor(() => expect(tab).toHaveBeenCalledWith(false));
  });

  it("says why it couldn't be read", async () => {
    vi.spyOn(api, "fetchCephMaintenanceSetting").mockRejectedValue(new api.ApiError(500, "boom"));
    renderAt(<SettingsPage />, { s: session(), url: "/settings#features" });
    expect(await (await region()).findByRole("alert")).toHaveTextContent("boom");
  });
});
