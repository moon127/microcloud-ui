import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../../api";
import * as serverInfo from "../../serverInfo";
import { renderAt, session } from "../../test/render";
import Layout from "../../Layout";
import SettingsPage from "./SettingsPage";

beforeEach(() => {
  vi.spyOn(api, "fetchAlertSettings").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchNotifyKinds").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchSignInSettings").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchGeneralSettings").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchChannels").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchHostDeviceSettings").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchCephMaintenanceSetting").mockReturnValue(new Promise(() => {}));
  vi.spyOn(api, "fetchReplicationSetting").mockReturnValue(new Promise(() => {}));
});
afterEach(() => vi.restoreAllMocks());

describe("Kubernetes on Settings (D105)", () => {
  it("switches it on, says what beta means, and the menu follows", async () => {
    vi.spyOn(api, "fetchKubernetesSetting").mockResolvedValue({ enabled: false, clusters: [] });
    const put = vi.spyOn(api, "updateKubernetesSetting").mockResolvedValue({ enabled: true, clusters: [] });
    const menu = vi.spyOn(serverInfo, "setKubernetes");
    renderAt(<SettingsPage />, { s: session(), url: "/settings#features" });
    const s = within(await screen.findByRole("region", { name: "Kubernetes" }));
    expect(s.getByRole("heading")).toHaveTextContent("beta");
    // the section's text comes after its setting loads: wait for it (flaky under load)
    expect(await s.findByText(/^Beta: supported/)).toBeInTheDocument();
    const box = await s.findByRole("checkbox", { name: /Kubernetes clusters \(k3s\)/ });
    expect(box).not.toBeChecked();
    fireEvent.click(box);
    await waitFor(() => expect(put).toHaveBeenCalledWith(true));
    await waitFor(() => expect(menu).toHaveBeenCalledWith(true));
  });

  it("can't be switched off while there are clusters", async () => {
    vi.spyOn(api, "fetchKubernetesSetting").mockResolvedValue({ enabled: true, clusters: ["lab", "web"] });
    renderAt(<SettingsPage />, { s: session(), url: "/settings#features" });
    const s = within(await screen.findByRole("region", { name: "Kubernetes" }));
    const box = await s.findByRole("checkbox");
    expect(box).toBeChecked();
    expect(box).toBeDisabled();
    expect(s.getByText(/while there are clusters \(in lab, web\): delete them first/)).toBeInTheDocument();
  });

  it("switches it off when there are none", async () => {
    vi.spyOn(api, "fetchKubernetesSetting").mockResolvedValue({ enabled: true, clusters: [] });
    const put = vi.spyOn(api, "updateKubernetesSetting").mockResolvedValue({ enabled: false, clusters: [] });
    renderAt(<SettingsPage />, { s: session(), url: "/settings#features" });
    const box = await within(await screen.findByRole("region", { name: "Kubernetes" })).findByRole("checkbox");
    expect(box).toBeEnabled();
    fireEvent.click(box);
    await waitFor(() => expect(put).toHaveBeenCalledWith(false));
  });

  it("a refusal is said, the box stays, the menu doesn't change, and the section reloads", async () => {
    const get = vi.spyOn(api, "fetchKubernetesSetting").mockResolvedValue({ enabled: true, clusters: [] });
    const put = vi.spyOn(api, "updateKubernetesSetting").mockRejectedValue(new api.ApiError(409, "delete its clusters first (in lab)"));
    const menu = vi.spyOn(serverInfo, "setKubernetes");
    renderAt(<SettingsPage />, { s: session(), url: "/settings#features" });
    const box = await within(await screen.findByRole("region", { name: "Kubernetes" })).findByRole("checkbox");
    expect(box).toHaveAccessibleDescription(/^Beta: supported/);
    get.mockResolvedValue({ enabled: true, clusters: ["lab"] }); // made meanwhile elsewhere
    fireEvent.click(box);
    await waitFor(() => expect(put).toHaveBeenCalledWith(false));
    expect(await screen.findByText(/delete its clusters first \(in lab\)/)).toBeInTheDocument();
    expect(menu).not.toHaveBeenCalled();
    const after = await within(screen.getByRole("region", { name: "Kubernetes" })).findByText(/while there are clusters \(in lab\)/);
    expect(after).toBeInTheDocument();
    const locked = within(screen.getByRole("region", { name: "Kubernetes" })).getByRole("checkbox");
    expect(locked).toBeChecked();
    expect(locked).toBeDisabled();
    expect(locked).toHaveAccessibleDescription(/delete them first/);
  });
});

describe("the menu follows the switch (D105)", () => {
  it("shows and hides Kubernetes without a reload", async () => {
    vi.spyOn(api, "fetchProjects").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "fetchAlerts").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "fetchHealth").mockResolvedValue({ status: "ok", version: "1", kubernetes: false });
    serverInfo.resetInstanceName();
    renderAt(<Layout />, { s: session() });
    await screen.findByRole("link", { name: "Overview" });
    expect(screen.queryByRole("link", { name: /^Kubernetes/ })).toBeNull();
    act(() => serverInfo.setKubernetes(true));
    expect(screen.getByRole("link", { name: /^Kubernetes/ })).toBeInTheDocument();
    act(() => serverInfo.setKubernetes(false));
    expect(screen.queryByRole("link", { name: /^Kubernetes/ })).toBeNull();
  });
});

describe("App template categories on Settings (D116)", () => {
  const CATS: api.TemplateCategory[] = [
    { id: "building-blocks", name: "Building blocks", hidden: false, templates: 3 },
    { id: "media", name: "Media", hidden: false, templates: 3 },
    { id: "developer", name: "Developer tools", hidden: true, templates: 1 },
    { id: "games", name: "Games", hidden: false, templates: 0 },
  ];

  it("hides and shows categories one by one, or by the Home and Work sets", async () => {
    vi.spyOn(api, "fetchKubernetesSetting").mockResolvedValue({ enabled: true, clusters: [], categories: CATS });
    const put = vi.spyOn(api, "updateTemplateCategories").mockResolvedValue({ enabled: true, clusters: [], categories: CATS });
    renderAt(<SettingsPage />, { s: session(), url: "/settings#kubernetes" });
    const g = within(await screen.findByRole("group", { name: "App template categories" }));
    expect(g.getByText(/only\s+tidies the list/)).toBeInTheDocument();
    expect(g.getByRole("checkbox", { name: /Media \(3 templates\)/ })).toBeChecked();
    expect(g.getByRole("checkbox", { name: /Developer tools \(1 template\)/ })).not.toBeChecked();
    fireEvent.click(g.getByRole("checkbox", { name: /Games/ })); // hide one more
    await waitFor(() => expect(put).toHaveBeenLastCalledWith(["developer", "games"]));
    await waitFor(() => expect(g.getByRole("checkbox", { name: /Developer tools/ })).toBeEnabled());
    fireEvent.click(g.getByRole("checkbox", { name: /Developer tools/ })); // show it again
    await waitFor(() => expect(put).toHaveBeenLastCalledWith([]));
    await waitFor(() => expect(g.getByRole("button", { name: "Home" })).toBeEnabled());
    fireEvent.click(g.getByRole("button", { name: "Home" }));
    await waitFor(() => expect(put).toHaveBeenLastCalledWith(["developer"]));
    await waitFor(() => expect(g.getByRole("button", { name: "Work" })).toBeEnabled());
    fireEvent.click(g.getByRole("button", { name: "Work" }));
    await waitFor(() => expect(put).toHaveBeenLastCalledWith(["media", "games"]));
    await waitFor(() => expect(g.getByRole("button", { name: "All" })).toBeEnabled());
    fireEvent.click(g.getByRole("button", { name: "All" }));
    await waitFor(() => expect(put).toHaveBeenLastCalledWith([]));
  });

  it("a second click builds on the first, even before the page reloads (review)", async () => {
    const get = vi.spyOn(api, "fetchKubernetesSetting").mockResolvedValueOnce({ enabled: true, clusters: [], categories: CATS });
    get.mockReturnValue(new Promise(() => {})); // the reload after a save never lands
    const games = CATS.map((c) => (c.id === "games" ? { ...c, hidden: true } : c));
    const put = vi.spyOn(api, "updateTemplateCategories").mockResolvedValue({ enabled: true, clusters: [], categories: games });
    renderAt(<SettingsPage />, { s: session(), url: "/settings#kubernetes" });
    const g = within(await screen.findByRole("group", { name: "App template categories" }));
    fireEvent.click(g.getByRole("checkbox", { name: /Games/ }));
    await waitFor(() => expect(put).toHaveBeenLastCalledWith(["developer", "games"]));
    await waitFor(() => expect(g.getByRole("checkbox", { name: /Media/ })).toBeEnabled());
    expect(g.getByRole("checkbox", { name: /Games/ })).not.toBeChecked();
    fireEvent.click(g.getByRole("checkbox", { name: /Media/ }));
    await waitFor(() => expect(put).toHaveBeenLastCalledWith(["developer", "games", "media"]));
  });

  it("isn't offered while Kubernetes is off", async () => {
    vi.spyOn(api, "fetchKubernetesSetting").mockResolvedValue({ enabled: false, clusters: [], categories: CATS });
    renderAt(<SettingsPage />, { s: session(), url: "/settings#kubernetes" });
    await within(await screen.findByRole("region", { name: "Kubernetes" })).findByRole("checkbox");
    expect(screen.queryByRole("group", { name: "App template categories" })).toBeNull();
  });
});

