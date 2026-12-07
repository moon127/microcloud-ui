import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderAt, session } from "../../test/render";
import * as api from "./api";
import HelmPage from "./HelmPage";

afterEach(() => vi.restoreAllMocks());

const CHART: api.HelmChartRow = {
  name: "cache",
  namespace: "kube-system",
  stack: "web",
  chart: "redis",
  repo: "https://charts.example.com/stable",
  version: "20.1.0",
  mine: true,
  job: "helm-install-cache",
  deleting: false,
};

const RELEASES: api.HelmRelease[] = [
  {
    name: "traefik",
    namespace: "kube-system",
    revision: 1,
    status: "deployed",
    chart: "traefik",
    chart_version: "37.1.1",
    app_version: "v3.5.1",
    updated: "2026-12-01T10:00:00Z",
    description: "",
    helmchart: { ...CHART, name: "traefik", stack: "", chart: "traefik", mine: false },
  },
  { name: "cache", namespace: "web", revision: 2, status: "failed", chart: "redis", chart_version: "20.1.0", app_version: "7.4", updated: "", description: "Upgrade \"cache\" failed: timed out", helmchart: CHART },
  { name: "manual", namespace: "web", revision: 1, status: "deployed", chart: "nginx", chart_version: "1.0.0", app_version: "", updated: "", description: "", helmchart: null },
];

const ADMIN = session();
const VIEWER = session({ user: { username: "vic", role: "viewer" } });
const at = { url: "/kubernetes/lab/helm", path: "/kubernetes/:project/helm" };

describe("k3s Helm charts (D102, K5e)", () => {
  beforeEach(() => {
    vi.spyOn(api, "fetchHelm").mockResolvedValue({ releases: RELEASES });
    vi.spyOn(api, "fetchStacks").mockResolvedValue([
      { name: "web", managed: true, claims: [] },
      { name: "default", managed: false, claims: [] },
    ]);
  });

  it("lists releases for a viewer, with nothing to change", async () => {
    renderAt(<HelmPage />, { ...at, s: VIEWER });
    const t = within(await screen.findByRole("table", { name: "Helm releases" }));
    expect(t.getByText(/the cluster's own/)).toBeInTheDocument();
    expect(t.getByText(/helm command/)).toBeInTheDocument();
    expect(t.getByText(/failed: timed out/)).toBeInTheDocument(); // why it failed
    expect(t.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("button", { name: "Install a chart" })).toBeNull();
    expect(screen.getByText(/Cluster admins install charts/)).toBeInTheDocument();
  });

  it("installs a chart into a stack, its versions from the repository", async () => {
    const install = vi.spyOn(api, "installChart").mockResolvedValue({ status: "installing" });
    const versions = vi.spyOn(api, "fetchChartVersions").mockResolvedValue({ versions: ["20.2.0", "20.1.0"] });
    renderAt(<HelmPage />, { ...at, s: ADMIN });
    fireEvent.click(await screen.findByRole("button", { name: "Install a chart" }));
    const form = within(screen.getByRole("form", { name: "Install a chart" }));
    fireEvent.change(form.getByLabelText("Release name"), { target: { value: "queue" } });
    await form.findByRole("option", { name: "web" });
    fireEvent.change(form.getByLabelText(/^Stack/), { target: { value: "web" } });
    fireEvent.change(form.getByLabelText(/^Chart/), { target: { value: "rabbitmq" } });
    fireEvent.change(form.getByLabelText(/^Repository/), { target: { value: " https://charts.example.com/stable " } });
    fireEvent.click(form.getByRole("button", { name: "Show its versions" }));
    await waitFor(() => expect(versions).toHaveBeenCalledWith("lab", "https://charts.example.com/stable", "rabbitmq"));
    expect(await form.findByText("Newest: 20.2.0, 20.1.0.")).toBeInTheDocument();
    fireEvent.change(form.getByLabelText(/^Version/), { target: { value: "20.2.0" } });
    fireEvent.change(form.getByLabelText(/^Values/), { target: { value: "auth:\n  enabled: true\n" } });
    fireEvent.click(form.getByRole("button", { name: "Install" }));
    await waitFor(() => expect(install).toHaveBeenCalled());
    expect(install.mock.calls[0][1]).toEqual({
      name: "queue",
      stack: "web",
      chart: "rabbitmq",
      repo: "https://charts.example.com/stable",
      version: "20.2.0",
      values: "auth:\n  enabled: true\n",
    });
  });

  it("an oci:// chart has no repository; a repository that can't say is said", async () => {
    const install = vi.spyOn(api, "installChart").mockResolvedValue({ status: "installing" });
    vi.spyOn(api, "fetchChartVersions").mockRejectedValue(new Error("the repository's index.yaml: HTTP 404"));
    renderAt(<HelmPage />, { ...at, s: ADMIN });
    fireEvent.click(await screen.findByRole("button", { name: "Install a chart" }));
    let form = within(screen.getByRole("form", { name: "Install a chart" }));
    fireEvent.change(form.getByLabelText(/^Chart/), { target: { value: "redis" } });
    fireEvent.change(form.getByLabelText(/^Repository/), { target: { value: "https://charts.example.com/x" } });
    fireEvent.click(form.getByRole("button", { name: "Show its versions" }));
    expect(await form.findByText(/HTTP 404/)).toBeInTheDocument();
    fireEvent.click(form.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Install a chart" }));
    form = within(screen.getByRole("form", { name: "Install a chart" }));
    fireEvent.change(form.getByLabelText("Release name"), { target: { value: "thing" } });
    await form.findByRole("option", { name: "web" });
    fireEvent.change(form.getByLabelText(/^Stack/), { target: { value: "web" } });
    fireEvent.change(form.getByLabelText(/^Chart/), { target: { value: "oci://registry.example.com/charts/thing" } });
    expect(form.queryByLabelText(/^Repository/)).toBeNull();
    expect(form.queryByRole("button", { name: "Show its versions" })).toBeNull();
    fireEvent.click(form.getByRole("button", { name: "Install" }));
    await waitFor(() => expect(install).toHaveBeenCalled());
    expect(install.mock.calls[0][1]).toMatchObject({ chart: "oci://registry.example.com/charts/thing", repo: "" });
  });

  it("shows a chart installed here: its job's log; upgrades and uninstalls it", async () => {
    vi.spyOn(api, "fetchHelmDetail").mockResolvedValue({
      ...CHART,
      values: "a: 1\n",
      state: "failed",
      reason: "BackoffLimitExceeded",
      log: "Error: INSTALLATION FAILED: services \"cache\" already exists",
    });
    const up = vi.spyOn(api, "upgradeChart").mockResolvedValue({ status: "upgrading" });
    const del = vi.spyOn(api, "uninstallChart").mockResolvedValue({ status: "uninstalling" });
    renderAt(<HelmPage />, { ...at, s: ADMIN });
    const t = within(await screen.findByRole("table", { name: "Helm releases" }));
    expect(t.queryByRole("button", { name: "traefik" })).toBeNull(); // not ours to change
    fireEvent.click(t.getByRole("button", { name: "cache" }));
    const d = within(await screen.findByRole("region", { name: "Chart cache" }));
    expect(await d.findByText(/already exists/)).toBeInTheDocument();
    expect(d.getByText(/helm-install-cache\): failed, BackoffLimitExceeded/)).toBeInTheDocument();
    fireEvent.click(d.getByRole("button", { name: "Change version or values" }));
    const form = within(screen.getByRole("form", { name: "Change cache" }));
    expect(form.getByLabelText(/^Values/)).toHaveValue("a: 1\n");
    fireEvent.change(form.getByLabelText(/^Version/), { target: { value: "20.2.0" } });
    fireEvent.click(form.getByRole("button", { name: "Upgrade" }));
    await waitFor(() => expect(up).toHaveBeenCalledWith("lab", { name: "cache", stack: "web", chart: "redis", repo: "https://charts.example.com/stable", version: "20.2.0", values: "a: 1\n" }));
    fireEvent.click(await d.findByRole("button", { name: "Uninstall" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Uninstall" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("lab", "cache"));
  });

  it("says when there are none, or the cluster can't say", async () => {
    vi.spyOn(api, "fetchHelm").mockResolvedValue({ releases: [] });
    const view = renderAt(<HelmPage />, { ...at, s: VIEWER });
    expect(await screen.findByText("No Helm releases.")).toBeInTheDocument();
    view.unmount();
    vi.spyOn(api, "fetchHelm").mockRejectedValue(new Error("the cluster's API can't be reached"));
    renderAt(<HelmPage />, { ...at, s: VIEWER });
    expect(await screen.findByRole("alert")).toHaveTextContent("can't be reached");
  });

  it("a chart's detail that can't be read says so, and closes", async () => {
    const f = vi.spyOn(api, "fetchHelmDetail").mockRejectedValue(new Error("cache wasn't installed here"));
    renderAt(<HelmPage />, { ...at, s: ADMIN });
    const t = within(await screen.findByRole("table", { name: "Helm releases" }));
    fireEvent.click(t.getByRole("button", { name: "cache" }));
    expect(await screen.findByText("cache wasn't installed here")).toBeInTheDocument();
    // what the backend gives with no job now: its name, gone (review)
    f.mockResolvedValue({ ...CHART, job: "helm-install-cache", values: "", state: "gone", reason: "", log: "", version: "", repo: "" });
    fireEvent.click(t.getByRole("button", { name: "cache" })); // closed
    fireEvent.click(t.getByRole("button", { name: "cache" }));
    const d = within(await screen.findByRole("region", { name: "Chart cache" }));
    expect(d.getByText(/has no job for it now/)).toBeInTheDocument();
    expect(d.getByText(/redis, the newest version, into stack web/)).toBeInTheDocument();
    fireEvent.click(d.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("region", { name: "Chart cache" })).toBeNull();
  });

  it("each form has its own versions, cleared when the chart changes (review)", async () => {
    vi.spyOn(api, "fetchHelmDetail").mockResolvedValue({ ...CHART, values: "", state: "", reason: "", log: "" });
    vi.spyOn(api, "fetchChartVersions").mockResolvedValue({ versions: ["20.2.0"] });
    renderAt(<HelmPage />, { ...at, s: ADMIN });
    const t = within(await screen.findByRole("table", { name: "Helm releases" }));
    fireEvent.click(t.getByRole("button", { name: "cache" }));
    fireEvent.click(await screen.findByRole("button", { name: "Change version or values" }));
    fireEvent.click(screen.getByRole("button", { name: "Install a chart" }));
    const change = within(screen.getByRole("form", { name: "Change cache" }));
    const add = within(screen.getByRole("form", { name: "Install a chart" }));
    expect(change.getByLabelText(/^Version/).getAttribute("list")).not.toBe(add.getByLabelText(/^Version/).getAttribute("list"));
    fireEvent.change(add.getByLabelText(/^Chart/), { target: { value: "redis" } });
    fireEvent.change(add.getByLabelText(/^Repository/), { target: { value: "https://charts.example.com/stable" } });
    fireEvent.click(add.getByRole("button", { name: "Show its versions" }));
    expect(await add.findByText("Newest: 20.2.0.")).toBeInTheDocument();
    fireEvent.change(add.getByLabelText(/^Chart/), { target: { value: "valkey" } });
    expect(add.queryByText(/^Newest/)).toBeNull();
  });
});
