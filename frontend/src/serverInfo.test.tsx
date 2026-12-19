import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Route, Routes } from "react-router";
import * as api from "./api";
import Layout from "./Layout";
import Login from "./Login";
import { resetInstanceName, setInstanceName } from "./serverInfo";
import SettingsPage from "./pages/manage/SettingsPage";
import { renderAt } from "./test/render";

beforeEach(() => resetInstanceName());
afterEach(() => vi.restoreAllMocks());

const inLayout = () => (
  <Routes>
    <Route element={<Layout />}>
      <Route path="*" element={<p>child</p>} />
    </Route>
  </Routes>
);

describe("the instance's name (D100)", () => {
  it("is in the header and the tab's title once loaded, and the default stays plain", async () => {
    const health = vi.spyOn(api, "fetchHealth").mockResolvedValue({ status: "ok", version: "1", name: "Home lab" });
    renderAt(inLayout());
    expect(await screen.findByText("Home lab")).toBeInTheDocument();
    expect(document.title).toBe("Home lab · microcloud-ui");
    act(() => setInstanceName(""));
    expect(document.title).toBe("microcloud-ui");
    expect(screen.queryByText("Home lab")).toBeNull();
    expect(health).toHaveBeenCalledTimes(1);
  });

  it("names the sign-in page; a failed load keeps the default", async () => {
    vi.spyOn(api, "fetchSignInProviders").mockResolvedValue([]);
    const health = vi.spyOn(api, "fetchHealth").mockRejectedValueOnce(new Error("down"));
    const view = render(<Login onLogin={vi.fn()} />);
    await waitFor(() => expect(health).toHaveBeenCalled());
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("microcloud-ui");
    view.unmount();
    resetInstanceName();
    health.mockResolvedValue({ status: "ok", version: "1", name: "London DC" });
    render(<Login onLogin={vi.fn()} />);
    expect(await screen.findByRole("heading", { name: "London DC · microcloud-ui" })).toBeInTheDocument();
  });

  it("is set on Settings, and the page follows at once", async () => {
    for (const f of ["fetchAlertSettings", "fetchNotifyKinds", "fetchSignInSettings", "fetchChannels", "fetchHostDeviceSettings", "fetchProjects"] as const)
      vi.spyOn(api, f).mockReturnValue(new Promise(() => {}) as never);
    vi.spyOn(api, "fetchHealth").mockResolvedValue({ status: "ok", version: "1" });
    vi.spyOn(api, "fetchGeneralSettings").mockResolvedValue({ name: "microcloud-ui", default: "microcloud-ui" });
vi.spyOn(api, "fetchKubernetesSetting").mockReturnValue(new Promise(() => {}));
    const save = vi.spyOn(api, "updateGeneralSettings").mockResolvedValue({ name: "Home lab", default: "microcloud-ui" });
    renderAt(
      <Routes>
        <Route element={<Layout />}>
          <Route path="*" element={<SettingsPage />} />
        </Route>
      </Routes>,
    );
    const section = within(await screen.findByRole("region", { name: "General" }));
    const input = await section.findByLabelText("Name of this instance");
    expect(input).toHaveValue("");
    const saveButton = section.getByRole("button", { name: "Save" });
    expect(saveButton).toBeDisabled();
    // what the server would keep as it is: the default by name, extra spaces (D100 review)
    fireEvent.change(input, { target: { value: " microcloud-ui " } });
    expect(saveButton).toBeDisabled();
    fireEvent.change(input, { target: { value: "Home  lab" } });
    expect(saveButton).toBeEnabled();
    fireEvent.change(input, { target: { value: "Home lab" } });
    fireEvent.click(section.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("Home lab"));
    await waitFor(() => expect(document.title).toBe("Home lab · microcloud-ui"));
    expect(screen.getByText(/on the sign-in page, which anyone/)).toBeInTheDocument();
    expect(screen.getByRole("complementary")).toHaveTextContent("Home lab · microcloud-ui"); // the sidebar's top
  });
});
