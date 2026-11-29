import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderAt, session } from "../../test/render";
import * as api from "./api";
import AppPage from "./AppPage";
import ClusterPage from "./ClusterPage";
import DeployPage from "./DeployPage";

afterEach(() => vi.restoreAllMocks());

const CLUSTER: api.Cluster = {
  project: "lab",
  name: "dev",
  nodes: 1,
  cpu: 2,
  memory_gib: 4,
  disk_gib: 20,
  pool: "remote",
  network: "ovn1",
  version: "v1.37.2+k3s1",
  dns: [],
  api_address: "192.0.2.20",
  state: "ready",
  step: "",
  error: "",
  note: "",
  kubeconfig_set: true,
  created_by: "admin",
  created_at: 0,
  nodes_live: [],
};

const WEB: api.AppSummary = { kind: "Deployment", stack: "shop", name: "web", images: ["ghcr.io/example/web:1.4"], ports: [8080], replicas: 2, ready: 1, updated: 2, managed: true };
const DB: api.AppSummary = { ...WEB, name: "db", images: ["postgres:17"], ports: [5432], replicas: 1, ready: 1 };

const DETAIL: api.AppDetail = {
  ...DB,
  form: {
    name: "db",
    image: "postgres:17",
    replicas: 1,
    env: [{ name: "POSTGRES_PASSWORD", value: "", from_secret: "db-password" }],
    secret_env: ["EXTRA"],
    ports: [{ port: 5432, protocol: "TCP", name: "" }],
    volume: { size_gib: 10, mount_path: "/var/lib/postgresql/data", storage_class: "ceph" },
    cpu: "",
    memory: "",
    command: [],
    args: [],
    check: null,
  },
  secret_keys_set: ["EXTRA"],
  pods: [{ name: "db-7d4b9c6f5-x2kq9", phase: "Running", reason: "", ready: true, restarts: 0, node: "dev-1", containers: ["db"], started: "" }],
  events: [{ time: "2026-11-29T10:00:00Z", type: "Normal", reason: "Pulled", object: "db-7d4b9c6f5-x2kq9", message: "Pulled postgres:17", count: 1 }],
};

describe("k3s apps and stacks (D102, K3a)", () => {
  beforeEach(() => {
    vi.spyOn(api, "fetchStacks").mockResolvedValue([
      { name: "shop", managed: true, claims: [] },
      { name: "old", managed: true, claims: ["db-data"] },
      { name: "default", managed: false, claims: [] },
    ]);
  });

  it("lists a cluster's apps by stack, and offers deploying and empty stacks' removal", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
    vi.spyOn(api, "fetchApps").mockResolvedValue([DB, WEB, { ...WEB, stack: "default", name: "theirs", managed: false }]);
    const del = vi.spyOn(api, "deleteStack").mockResolvedValue({ status: "deleted" });
    renderAt(<ClusterPage />, { url: "/kubernetes/lab", path: "/kubernetes/:project" });
    const table = within(await screen.findByRole("table", { name: "Apps" }));
    expect(table.getByRole("link", { name: "web" })).toHaveAttribute("href", "/kubernetes/lab/apps/shop/web");
    expect(table.getByText(/not ours: shown only/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Deploy an app" })).toHaveAttribute("href", "/kubernetes/lab/deploy");
    fireEvent.click(screen.getByRole("button", { name: "Delete empty stack old" }));
    // its kept volume isn't lost by a click (D102 review): said, and asked for
    const d = within(screen.getByRole("dialog"));
    expect(d.getByRole("alert")).toHaveTextContent("It keeps volumes: db-data");
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(d.getByLabelText("Delete them too"));
    fireEvent.click(d.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("lab", "old", true));
    expect(screen.queryByRole("button", { name: /Delete empty stack shop/ })).toBeNull(); // has apps
  });

  it("says when the cluster's API can't be reached, and shows viewers no actions", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
    vi.spyOn(api, "fetchApps").mockRejectedValue(new Error("the cluster's API at https://192.0.2.10:6443 can't be reached from the app"));
    renderAt(<ClusterPage />, { url: "/kubernetes/lab", path: "/kubernetes/:project", s: session({ user: { username: "vic", role: "viewer" } }) });
    expect(await within(await screen.findByRole("region", { name: "Apps" })).findByRole("alert")).toHaveTextContent("can't be reached");
    expect(screen.queryByRole("link", { name: "Deploy an app" })).toBeNull();
  });

  it("deploys an app into a stack: env, a stack secret, another app's address, a port, a volume", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([DB]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: ["db-password"] });
    const set = vi.spyOn(api, "setStackSecrets").mockResolvedValue({ status: "set" });
    const deploy = vi.spyOn(api, "deployApp").mockResolvedValue({ status: "deployed" });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    const form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    expect(form.getByRole("combobox", { name: "Stack" })).toHaveValue("shop"); // ours only
    expect(form.queryByRole("option", { name: "default" })).toBeNull();
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "web" } });
    fireEvent.change(form.getByLabelText("Image"), { target: { value: " ghcr.io/example/web:1.4 " } });
    // a new stack secret, set at once (write-only)
    fireEvent.change(form.getByLabelText("New stack secret name"), { target: { value: "api-key" } });
    fireEvent.change(form.getByLabelText("New stack secret value"), { target: { value: "k3y" } });
    fireEvent.click(form.getByRole("button", { name: "Set" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith("lab", "shop", { "api-key": "k3y" }));
    for (let i = 0; i < 3; i++) fireEvent.click(form.getByRole("button", { name: "Add a variable" }));
    fireEvent.change(form.getByLabelText("Variable 1 name"), { target: { value: "DB_HOST" } });
    fireEvent.change(form.getByLabelText("Variable 1 another app"), { target: { value: "db:5432" } });
    fireEvent.change(form.getByLabelText("Variable 2 name"), { target: { value: "DB_PASSWORD" } });
    fireEvent.change(form.getByLabelText("Variable 2 kind"), { target: { value: "stack" } });
    fireEvent.change(form.getByLabelText("Variable 2 stack secret"), { target: { value: "db-password" } });
    fireEvent.change(form.getByLabelText("Variable 3 name"), { target: { value: "TOKEN" } });
    fireEvent.change(form.getByLabelText("Variable 3 kind"), { target: { value: "secret" } });
    expect(form.getByLabelText("Variable 3 value")).toHaveAttribute("type", "password");
    fireEvent.change(form.getByLabelText("Variable 3 value"), { target: { value: "t0k" } });
    fireEvent.click(form.getByRole("button", { name: "Add a port" }));
    fireEvent.change(form.getByLabelText("Port 1"), { target: { value: "8080" } });
    fireEvent.click(form.getByLabelText(/Keep data on a volume/));
    expect(form.getByLabelText("Replicas")).toHaveAttribute("max", "1"); // a ceph volume: one writer
    expect(form.getByText(/One replica at a time/)).toBeInTheDocument();
    fireEvent.change(form.getByLabelText("Health check"), { target: { value: "http" } });
    fireEvent.click(form.getByRole("button", { name: "Deploy" }));
    await waitFor(() => expect(deploy).toHaveBeenCalled());
    expect(deploy.mock.calls[0]).toEqual([
      "lab",
      {
        stack: "shop",
        name: "web",
        image: "ghcr.io/example/web:1.4",
        replicas: 1,
        env: [
          { name: "DB_HOST", value: "db:5432", from_secret: "" },
          { name: "DB_PASSWORD", value: "", from_secret: "db-password" },
        ],
        secret_env: { TOKEN: "t0k" },
        ports: [{ port: 8080, protocol: "TCP", name: "" }],
        volume: { size_gib: 5, mount_path: "/data", storage_class: "ceph" },
        cpu: "",
        memory: "",
        command: [],
        args: [],
        check: { kind: "http", port: 8080, path: "/" },
      },
    ]);
  });

  it("starts a new stack when there's none", async () => {
    vi.spyOn(api, "fetchStacks").mockResolvedValue([]);
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    const deploy = vi.spyOn(api, "deployApp").mockResolvedValue({ status: "deployed" });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    const form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    fireEvent.change(form.getByLabelText("New stack"), { target: { value: "blog" } });
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "ghost" } });
    fireEvent.change(form.getByLabelText("Image"), { target: { value: "ghost:5" } });
    fireEvent.click(form.getByRole("button", { name: "Deploy" }));
    await waitFor(() => expect(deploy).toHaveBeenCalled());
    expect(deploy.mock.calls[0][1]).toEqual(expect.objectContaining({ stack: "blog", name: "ghost", volume: null }));
  });

  it("shows an app: pods, logs and following them, events; restart, scale, delete", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue(DETAIL);
    const restart = vi.spyOn(api, "restartApp").mockResolvedValue({ status: "restarting" });
    const scale = vi.spyOn(api, "scaleApp").mockResolvedValue({ status: "scaled" });
    const del = vi.spyOn(api, "deleteApp").mockResolvedValue({ status: "deleted" });
    const enc = new TextEncoder();
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation((url) =>
      Promise.resolve(
        String(url).includes("/follow")
          ? new Response(new ReadableStream({ start: (c) => (c.enqueue(enc.encode("new line\n")), c.close()) }))
          : new Response("old line\n"),
      ),
    );
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/shop/db", path: "/kubernetes/:project/apps/:stack/:app" });
    expect(await screen.findByText(/In the stack: db:5432/)).toBeInTheDocument();
    expect(screen.getByText(/Secret values set: EXTRA/)).toBeInTheDocument();
    expect(screen.getByText(/POSTGRES_PASSWORD \(db-password\)/)).toBeInTheDocument();
    expect(within(screen.getByRole("table", { name: "Pods" })).getByText("Ready")).toBeInTheDocument();
    expect(within(screen.getByRole("table", { name: "Events" })).getByText("Pulled postgres:17")).toBeInTheDocument();
    const logs = within(screen.getByLabelText("Logs"));
    expect(await logs.findByText(/old line/)).toBeInTheDocument();
    expect(String(fetchMock.mock.calls[0][0])).toBe("/api/experimental/k3s/projects/lab/apps/shop/db/pods/db-7d4b9c6f5-x2kq9/logs?container=db");
    fireEvent.click(logs.getByRole("button", { name: "Follow" }));
    expect(await logs.findByText(/old line\s+new line/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Restart" }));
    await waitFor(() => expect(restart).toHaveBeenCalledWith("lab", "shop", "db"));
    fireEvent.click(screen.getByRole("button", { name: "Scale" }));
    const sd = within(screen.getByRole("dialog"));
    expect(sd.getByText(/0 or 1/)).toBeInTheDocument(); // a ceph volume
    fireEvent.change(sd.getByLabelText("Replicas"), { target: { value: "0" } });
    fireEvent.click(sd.getByRole("button", { name: "Scale" }));
    await waitFor(() => expect(scale).toHaveBeenCalledWith("lab", "shop", "db", 0));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    const dd = within(screen.getByRole("dialog"));
    fireEvent.click(dd.getByLabelText(/Keep its volume/)); // off: the claim goes too
    fireEvent.click(dd.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("lab", "shop", "db", false));
  });

  it("shows another's app read-only, and a viewer nothing to change", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({ ...DETAIL, managed: false, form: null, pods: [] });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/default/theirs", path: "/kubernetes/:project/apps/:stack/:app" });
    expect(await screen.findByText(/not deployed by microcloud-ui/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Restart" })).toBeNull();
    expect(screen.getByText("None running.")).toBeInTheDocument();
  });

  it("a new stack takes its first secret, Enter sets it, and apps without ports aren't offered", async () => {
    vi.spyOn(api, "fetchStacks").mockResolvedValue([]);
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    const set = vi.spyOn(api, "setStackSecrets").mockResolvedValue({ status: "set" });
    const deploy = vi.spyOn(api, "deployApp").mockResolvedValue({ status: "deployed" });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    const form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    expect(form.queryByLabelText("New stack secret name")).toBeNull(); // no stack name yet
    fireEvent.change(form.getByLabelText("New stack"), { target: { value: "blog" } });
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "db" } });
    fireEvent.change(form.getByLabelText("Image"), { target: { value: "postgres:17" } });
    fireEvent.change(form.getByLabelText("New stack secret name"), { target: { value: "db-password" } });
    fireEvent.change(form.getByLabelText("New stack secret value"), { target: { value: "pw" } });
    fireEvent.keyDown(form.getByLabelText("New stack secret value"), { key: "Enter" });
    await waitFor(() => expect(set).toHaveBeenCalledWith("lab", "blog", { "db-password": "pw" }));
    expect(deploy).not.toHaveBeenCalled(); // Enter set the secret; it didn't deploy
  });

  it("offers only apps with a port as another app's address", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([DB, { ...WEB, name: "worker", ports: [] }]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    const form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    fireEvent.click(form.getByRole("button", { name: "Add a variable" }));
    const pick = within(form.getByLabelText("Variable 1 another app"));
    expect(pick.getByRole("option", { name: "db:5432" })).toBeInTheDocument();
    expect(pick.queryByRole("option", { name: /worker/ })).toBeNull(); // no Service to reach
  });

  it("asks a viewer nothing, and won't scale to an empty number", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy", s: session({ user: { username: "vic", role: "viewer" } }) });
    expect(await screen.findByText("Deploying needs manage in lab.")).toBeInTheDocument();
    vi.spyOn(api, "fetchApp").mockResolvedValue({ ...DETAIL, form: { ...DETAIL.form!, volume: null } });
    const scale = vi.spyOn(api, "scaleApp").mockResolvedValue({ status: "scaled" });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/shop/db", path: "/kubernetes/:project/apps/:stack/:app" });
    fireEvent.click(await screen.findByRole("button", { name: "Scale" }));
    const d = within(screen.getByRole("dialog"));
    fireEvent.change(d.getByLabelText("Replicas"), { target: { value: "" } });
    expect(d.getByRole("button", { name: "Scale" })).toBeDisabled();
    expect(scale).not.toHaveBeenCalled();
  });
});
