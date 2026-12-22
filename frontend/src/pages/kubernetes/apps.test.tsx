import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderAt, session } from "../../test/render";
import * as api from "./api";
import AppPage from "./AppPage";
import ClusterPage from "./ClusterPage";
import DeployPage, { EditPage } from "./DeployPage";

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
    volume: { size_gib: 10, mount_path: "/var/lib/postgresql/data", storage_class: "ceph", claim: "" },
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
      { name: "shop", managed: true, claims: ["web-data"] },
      { name: "old", managed: true, claims: ["db-data"] },
      { name: "gone", managed: true, claims: [], terminating: true },
      { name: "default", managed: false, claims: [] },
    ]);
  });

  it("lists a cluster's apps by stack, and offers deploying and deleting a stack", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
    vi.spyOn(api, "fetchApps").mockResolvedValue([DB, WEB, { ...WEB, name: "theirs", managed: false }]);
    const del = vi.spyOn(api, "deleteStack").mockResolvedValue({ status: "deleted" });
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=apps", path: "/kubernetes/:project" });
    const table = within(await screen.findByRole("table", { name: "Apps" }));
    expect(table.getByRole("link", { name: "web" })).toHaveAttribute("href", "/kubernetes/lab/apps/shop/web");
    expect(table.getByText(/not ours: shown only/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Deploy an app" })).toHaveAttribute("href", "/kubernetes/lab/deploy");
    // one button, a stack chosen in the dialog; none for one that isn't ours or is going
    expect(screen.getAllByRole("button", { name: /stack/i })).toHaveLength(1);
    expect(await screen.findByText("Being deleted: gone.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete a stack…" }));
    let d = within(screen.getByRole("dialog"));
    expect(d.getAllByRole("option").map((o) => o.textContent)).toEqual(["Choose one", "shop", "old"]);
    expect(d.getByRole("button", { name: "Delete" })).toBeDisabled();
    // its kept volume isn't lost by a click (D102 review): said, and asked for
    fireEvent.change(d.getByLabelText("Stack"), { target: { value: "old" } });
    expect(d.getByText(/It keeps volumes: db-data/)).toBeInTheDocument();
    expect(d.getByRole("button", { name: "Delete" })).toBeDisabled();
    fireEvent.click(d.getByLabelText("Delete its volumes too"));
    expect(d.getByRole("button", { name: "Delete" })).toBeEnabled();
    fireEvent.click(d.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("lab", "old", false, true));
    // a stack with apps and a volume: both asked for; ticks reset on another choice
    fireEvent.click(screen.getByRole("button", { name: "Delete a stack…" }));
    d = within(screen.getByRole("dialog"));
    fireEvent.change(d.getByLabelText("Stack"), { target: { value: "shop" } });
    expect(d.getByText(/It has apps: .*web.*Deleting the stack deletes them/)).toBeInTheDocument();
    expect(d.getByText(/theirs \(not ours\)/)).toBeInTheDocument();
    fireEvent.click(d.getByLabelText("Delete its apps too"));
    expect(d.getByRole("button", { name: "Delete" })).toBeDisabled(); // its volume too
    fireEvent.change(d.getByLabelText("Stack"), { target: { value: "old" } });
    fireEvent.change(d.getByLabelText("Stack"), { target: { value: "shop" } });
    expect(d.getByLabelText("Delete its apps too")).not.toBeChecked();
    fireEvent.click(d.getByLabelText("Delete its apps too"));
    fireEvent.click(d.getByLabelText("Delete its volumes too"));
    fireEvent.click(d.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("lab", "shop", true, true));
  });

  it("says when the cluster's API can't be reached, and shows viewers no actions", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
    vi.spyOn(api, "fetchApps").mockRejectedValue(new Error("the cluster's API at https://192.0.2.10:6443 can't be reached from the app"));
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=apps", path: "/kubernetes/:project", s: session({ user: { username: "vic", role: "viewer" } }) });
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
        ports: [{ port: 8080, protocol: "TCP", name: "", public: false, host: "" }],
        address: "",
        kind: "deployment",
        tls: "",
        tls_cert: "",
        tls_key: "",
        volume: { size_gib: 5, mount_path: "/data", storage_class: "ceph", claim: "" },
        files: [],
        mounts: [],
        cpu: "",
        memory: "",
        command: [],
        args: [],
        check: { kind: "http", port: 8080, path: "/", restart: false }, // Ready only, unless ticked
        pull: "",
        registry: "",
        registry_username: "",
        registry_password: "",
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
    expect(String(fetchMock.mock.calls[0][0])).toBe("/api/kubernetes/projects/lab/apps/shop/db/pods/db-7d4b9c6f5-x2kq9/logs?container=db");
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

  it("edits an app: the form filled in, secret values kept unless typed, and saved as an update", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({
      ...DETAIL,
      form: { ...DETAIL.form!, files: [{ path: "/etc/pg.conf", content: "x=1" }], registry: "ghcr.io" },
    });
    vi.spyOn(api, "fetchApps").mockResolvedValue([DB]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: ["db-password"] });
    const edit = vi.spyOn(api, "editApp").mockResolvedValue({ status: "updated", notes: [] });
    renderAt(<EditPage />, { url: "/kubernetes/lab/apps/shop/db/edit", path: "/kubernetes/:project/apps/:stack/:app/edit" });
    const form = within(await screen.findByRole("form", { name: "Edit db" }));
    expect(form.getByLabelText("Image")).toHaveValue("postgres:17");
    expect(form.queryByLabelText("Name")).toBeNull(); // a name and stack don't change
    expect(form.getByLabelText("Variable 1 stack secret")).toHaveValue("db-password");
    const kept = form.getByLabelText("Variable 2 value");
    expect(kept).toHaveAttribute("placeholder", "set: empty keeps it");
    expect(kept).not.toBeRequired();
    expect(form.getByLabelText("File 1 content")).toHaveValue("x=1");
    expect(form.getByLabelText("Size (GiB)")).toHaveAttribute("min", "10"); // grows, never shrinks
    fireEvent.change(form.getByLabelText("Image"), { target: { value: "postgres:18" } });
    fireEvent.click(form.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(edit).toHaveBeenCalled());
    const [p, st, app, body] = edit.mock.calls[0];
    expect([p, st, app]).toEqual(["lab", "shop", "db"]);
    expect(body).toEqual(
      expect.objectContaining({
        image: "postgres:18",
        secret_env: { EXTRA: "" }, // kept
        files: [{ path: "/etc/pg.conf", content: "x=1" }],
        registry: "ghcr.io",
        registry_password: "", // kept
      }),
    );
  });

  it("keeps a template's Ready-only health check, and shows it (owner, 2026-12-21)", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({
      ...DETAIL,
      form: { ...DETAIL.form!, check: { kind: "tcp", port: 5432, path: "/", restart: false } },
    });
    vi.spyOn(api, "fetchApps").mockResolvedValue([DB]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: ["db-password"] });
    const edit = vi.spyOn(api, "editApp").mockResolvedValue({ status: "updated", notes: [] });
    renderAt(<EditPage />, { url: "/kubernetes/lab/apps/shop/db/edit", path: "/kubernetes/:project/apps/:stack/:app/edit" });
    const form = within(await screen.findByRole("form", { name: "Edit db" }));
    const box = form.getByRole("checkbox", { name: /Also restart it when the check keeps failing/ });
    expect(box).not.toBeChecked();
    fireEvent.change(form.getByLabelText("Health check port"), { target: { value: "5433" } });
    fireEvent.click(form.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(edit).toHaveBeenCalled());
    expect(edit.mock.calls[0][3].check).toEqual({ kind: "tcp", port: 5433, path: "/", restart: false });
  });

  it("an older app's check keeps restarting when edited (owner, 2026-12-22)", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({ ...DETAIL, form: { ...DETAIL.form!, check: { kind: "tcp", port: 5432, path: "/" } } });
    vi.spyOn(api, "fetchApps").mockResolvedValue([DB]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: ["db-password"] });
    const edit = vi.spyOn(api, "editApp").mockResolvedValue({ status: "updated", notes: [] });
    renderAt(<EditPage />, { url: "/kubernetes/lab/apps/shop/db/edit", path: "/kubernetes/:project/apps/:stack/:app/edit" });
    const form = within(await screen.findByRole("form", { name: "Edit db" }));
    expect(form.getByRole("checkbox", { name: /Also restart it/ })).toBeChecked();
    fireEvent.click(form.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(edit).toHaveBeenCalled());
    expect(edit.mock.calls[0][3].check).toEqual({ kind: "tcp", port: 5432, path: "/", restart: true });
  });

  it("lets go of the claim a volume's first files came from (D116)", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({
      ...DETAIL,
      form: { ...DETAIL.form!, volume: { ...DETAIL.form!.volume!, seed: "old-world" } },
    });
    vi.spyOn(api, "fetchApps").mockResolvedValue([DB]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: ["db-password"] });
    const edit = vi.spyOn(api, "editApp").mockResolvedValue({ status: "updated", notes: [] });
    renderAt(<EditPage />, { url: "/kubernetes/lab/apps/shop/db/edit", path: "/kubernetes/:project/apps/:stack/:app/edit" });
    const form = within(await screen.findByRole("form", { name: "Edit db" }));
    const keep = form.getByRole("checkbox", { name: /Keep mounting old-world/ });
    expect(keep).toBeChecked();
    fireEvent.click(keep);
    expect(form.queryByRole("checkbox", { name: /Keep mounting/ })).toBeNull();
    fireEvent.click(form.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(edit).toHaveBeenCalled());
    expect(edit.mock.calls[0][3].volume).toEqual(expect.objectContaining({ seed: "" }));
  });

  it("updates an app's image, pulls a moving tag again, and shows its YAML (editable by cluster admins)", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({ ...DETAIL, form: { ...DETAIL.form!, image: "nginx:latest", volume: null } });
    const img = vi.spyOn(api, "setImage").mockResolvedValue({ status: "updating" });
    const restart = vi.spyOn(api, "restartApp").mockResolvedValue({ status: "restarting" });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(""));
    vi.spyOn(api, "fetchYaml").mockResolvedValue({ kind: "Deployment", spec: { replicas: 1 } });
    const put = vi.spyOn(api, "putYaml").mockResolvedValue({ status: "applied" });
    const view = renderAt(<AppPage />, { url: "/kubernetes/lab/apps/shop/db", path: "/kubernetes/:project/apps/:stack/:app" });
    expect(await screen.findByRole("link", { name: "Edit" })).toHaveAttribute("href", "/kubernetes/lab/apps/shop/db/edit");
    fireEvent.click(screen.getByRole("button", { name: "Pull again" })); // latest moves
    await waitFor(() => expect(restart).toHaveBeenCalledWith("lab", "shop", "db"));
    fireEvent.click(screen.getByRole("button", { name: "Update image" }));
    const d = within(screen.getByRole("dialog"));
    expect(d.getByRole("button", { name: "Update" })).toBeDisabled(); // unchanged
    fireEvent.change(d.getByLabelText("Image"), { target: { value: "nginx:1.27" } });
    fireEvent.click(d.getByRole("button", { name: "Update" }));
    await waitFor(() => expect(img).toHaveBeenCalledWith("lab", "shop", "db", "nginx:1.27"));
    fireEvent.click(screen.getByRole("button", { name: "Show its YAML" }));
    const yaml = await screen.findByRole("textbox", { name: "YAML" });
    expect((yaml as HTMLTextAreaElement).value).toContain('"replicas": 1');
    fireEvent.change(yaml, { target: { value: "{not json" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(await screen.findByText(/Not valid JSON/)).toBeInTheDocument();
    expect(put).not.toHaveBeenCalled();
    fireEvent.change(yaml, { target: { value: '{"kind": "Deployment", "spec": {"replicas": 2}}' } });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(put).toHaveBeenCalledWith("lab", "shop", "db", { kind: "Deployment", spec: { replicas: 2 } }));
    view.unmount();
    // a fixed tag: no Pull again; a project admin sees the YAML, can't change it
    vi.spyOn(api, "fetchApp").mockResolvedValue(DETAIL);
    renderAt(<AppPage />, {
      url: "/kubernetes/lab/apps/shop/db",
      path: "/kubernetes/:project/apps/:stack/:app",
      s: session({ user: { username: "pa", role: "project", grants: { lab: "admin" } } }),
    });
    await screen.findByText(/In the stack/);
    expect(screen.queryByRole("button", { name: "Pull again" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show its YAML" }));
    await screen.findByRole("region", { name: "YAML" });
    expect(screen.queryByRole("textbox", { name: "YAML" })).toBeNull();
  });

  it("K3b review: a new registry host needs credentials, a re-ticked volume is the app's own, a secret switched back stays set", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({
      ...DETAIL,
      form: { ...DETAIL.form!, volume: { size_gib: 10, mount_path: "/pg", storage_class: "cephfs", claim: "" }, registry: "ghcr.io" },
    });
    vi.spyOn(api, "fetchApps").mockResolvedValue([DB]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    renderAt(<EditPage />, { url: "/kubernetes/lab/apps/shop/db/edit", path: "/kubernetes/:project/apps/:stack/:app/edit" });
    const form = within(await screen.findByRole("form", { name: "Edit db" }));
    expect(form.getByLabelText("Username")).not.toBeRequired(); // same host: kept
    fireEvent.change(form.getByLabelText("Private registry"), { target: { value: "quay.io" } });
    expect(form.getByLabelText("Username")).toBeRequired();
    expect(form.getByLabelText("Password or token")).toBeRequired();
    const box = form.getByLabelText(/Keep data on a volume/);
    fireEvent.click(box);
    fireEvent.click(box);
    expect(form.getByLabelText("Size (GiB)")).toHaveValue(10);
    expect(form.getByLabelText("Mounted at")).toHaveValue("/pg");
    fireEvent.change(form.getByLabelText("Variable 2 kind"), { target: { value: "plain" } });
    fireEvent.change(form.getByLabelText("Variable 2 kind"), { target: { value: "secret" } });
    expect(form.getByLabelText("Variable 2 value")).not.toBeRequired(); // EXTRA is set
  });

  it("shows an edit's notes once, and a viewer no Edit, image or YAML", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue(DETAIL);
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(""));
    const first = renderAt(<AppPage />, {
      url: "/kubernetes/lab/apps/shop/db",
      path: "/kubernetes/:project/apps/:stack/:app",
      state: { notes: ["its volume db-data is kept: delete it with the app"] },
    });
    expect(await screen.findByRole("status")).toHaveTextContent("its volume db-data is kept");
    first.unmount();
    vi.restoreAllMocks();
    vi.spyOn(api, "fetchApp").mockResolvedValue(DETAIL);
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(""));
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/shop/db", path: "/kubernetes/:project/apps/:stack/:app", s: session({ user: { username: "vic", role: "viewer" } }) });
    await screen.findByText(/In the stack/);
    expect(screen.queryByRole("link", { name: "Edit" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Update image" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Show its YAML" })).toBeNull();
  });

  it("says what stops a deploy, opening the section it's in (owner, 2026-11-29)", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    const deploy = vi.spyOn(api, "deployApp").mockResolvedValue({ status: "deployed" });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    const form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "uptime-kuma" } });
    fireEvent.change(form.getByLabelText("Image"), { target: { value: "louislam/uptime-kuma:nightly" } });
    fireEvent.change(form.getByLabelText("Private registry"), { target: { value: "docker.io" } });
    const more = form.getByText(/More: command/).closest("details")!;
    more.open = false; // closed again: its required fields can't show their own message
    fireEvent.click(form.getByRole("button", { name: "Deploy" }));
    const alert = await screen.findByText(/Not deployed. Fix these fields:/);
    expect(alert.parentElement).toHaveTextContent("Username:");
    expect(alert.parentElement).toHaveTextContent("Password or token:");
    expect(more.open).toBe(true);
    expect(deploy).not.toHaveBeenCalled();
  });

  it("every pattern compiles as Chrome compiles it (the v flag)", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    const form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    fireEvent.click(form.getByLabelText(/A new one, named/)); // its name's pattern applies then
    fireEvent.click(form.getByRole("button", { name: "Add a file" }));
    fireEvent.change(form.getByLabelText("Health check"), { target: { value: "http" } });
    const patterns = [...document.querySelectorAll<HTMLInputElement>("input[pattern]")].map((el) => el.pattern);
    expect(patterns.length).toBeGreaterThanOrEqual(4);
    for (const p of patterns) expect(() => new RegExp(`^(?:${p})$`, "v")).not.toThrow();
    expect(new RegExp("^(?:/.*[^\\/])$", "v").test("/app/")).toBe(false);
  });

  it("typing a new stack's name chooses it, and a greyed Deploy says what's missing (owner, 2026-11-29)", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    const form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    expect(form.getByText("Needs the app's name and an image.")).toBeInTheDocument(); // stack: shop
    expect(form.getByRole("button", { name: "Deploy" })).toHaveAccessibleDescription("Needs the app's name and an image.");
    fireEvent.click(form.getByLabelText(/A new one, named/));
    expect(form.getByText("Needs the new stack's name, the app's name and an image.")).toBeInTheDocument();
    fireEvent.click(form.getByLabelText(/An existing one/));
    const box = form.getByLabelText("New stack");
    expect(box).toBeEnabled();
    fireEvent.change(box, { target: { value: "monitoring" } });
    expect(form.getByLabelText(/A new one, named/)).toBeChecked();
    expect(form.getByText("Needs the app's name and an image.")).toBeInTheDocument(); // the stack's set
    // a bad name left behind doesn't block a deploy into an existing stack
    fireEvent.change(box, { target: { value: "My Stack" } });
    fireEvent.click(form.getByLabelText(/An existing one/));
    expect(box).toBeValid();
  });

  it("puts a port on a MicroCloud address and shows where it's reached (K4a)", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([DB]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: "203.0.113.17", why: "" });
    const deploy = vi.spyOn(api, "deployApp").mockResolvedValue({ status: "deployed" });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    const form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "kuma" } });
    fireEvent.change(form.getByLabelText("Image"), { target: { value: "louislam/uptime-kuma:2" } });
    fireEvent.click(form.getByRole("button", { name: "Add a port" }));
    fireEvent.change(form.getByLabelText("Port 1"), { target: { value: "3001" } });
    expect(form.queryByLabelText(/The address/)).toBeNull();
    fireEvent.click(form.getByLabelText("Port 1 on a MicroCloud address"));
    const address = await form.findByLabelText(/The address/);
    expect(address).toHaveAttribute("placeholder", "203.0.113.17");
    fireEvent.change(address, { target: { value: "203.0.113.20" } });
    fireEvent.click(form.getByRole("button", { name: "Deploy" }));
    await waitFor(() => expect(deploy).toHaveBeenCalled());
    expect(deploy.mock.calls[0][1]).toEqual(
      expect.objectContaining({ ports: [{ port: 3001, protocol: "TCP", name: "", public: true, host: "" }], address: "203.0.113.20" }),
    );
  });

  it("says when there's no free address", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: null, why: "uplink UP has no services pool" });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    const form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    fireEvent.click(form.getByRole("button", { name: "Add a port" }));
    fireEvent.click(form.getByLabelText("Port 1 on a MicroCloud address"));
    expect(await form.findByRole("note")).toHaveTextContent("No free address yet: uplink UP has no services pool");
  });

  it("shows an app's address, or why it has none, and the cluster's addresses", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({ ...DETAIL, public: { service: "db-public", address: "203.0.113.17", ports: ["5432/TCP", "53/UDP"] } });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/shop/db", path: "/kubernetes/:project/apps/:stack/:app" });
    const at = within(await screen.findByRole("region", { name: "Reached at" }));
    expect(at.getByText("203.0.113.17:5432, 203.0.113.17:53 (UDP)")).toBeInTheDocument();
  });

  it("an app waiting for its address says why", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({ ...DETAIL, public: { service: "db-public", address: "", ports: ["5432/TCP"], error: "203.0.113.20 is in use" } });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/shop/db", path: "/kubernetes/:project/apps/:stack/:app" });
    expect(await screen.findByText("No MicroCloud address yet: 203.0.113.20 is in use.")).toBeInTheDocument();
  });

  it("lists the cluster's addresses", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
    vi.spyOn(api, "fetchApps").mockResolvedValue([DB]);
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({
      at: 1,
      error: "",
      services: [
        { namespace: "shop", name: "db-public", ports: ["5432/tcp"], address: "203.0.113.17", error: "" },
        { namespace: "shop", name: "cache", ports: ["6379/tcp"], address: "", error: "no node is ready to take its traffic" },
      ],
      next: "203.0.113.18",
      why: "",
    });
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=networking", path: "/kubernetes/:project" });
    const t = within(await screen.findByRole("table", { name: "Addresses" }));
    expect(t.getByText("203.0.113.17")).toBeInTheDocument();
    expect(t.getByText(/no node is ready/)).toBeInTheDocument();
    expect(screen.getByText(/Next free address: 203.0.113.18/)).toBeInTheDocument();
  });

  it("an empty cluster says how to get an address", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 0, error: "LXDError: busy", services: [], next: null, why: "LXD is busy" });
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=networking", path: "/kubernetes/:project" });
    const r = within(await screen.findByRole("region", { name: "Addresses" }));
    expect(await r.findByText(/No app on a MicroCloud address yet/)).toBeInTheDocument();
    expect(r.getByRole("alert")).toHaveTextContent("Not looked at just now: LXDError: busy");
    expect(r.getByText(/No free address: LXD is busy/)).toBeInTheDocument();
  });

  it("edits an app's public ports and address", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([DB]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: "203.0.113.18", why: "" });
    const form = { ...DETAIL.form!, ports: [{ port: 5432, protocol: "TCP" as const, name: "", public: true }], address: "203.0.113.17" };
    vi.spyOn(api, "fetchApp").mockResolvedValue({ ...DETAIL, form });
    const edit = vi.spyOn(api, "editApp").mockResolvedValue({ status: "updated", notes: [] });
    renderAt(<EditPage />, { url: "/kubernetes/lab/apps/shop/db/edit", path: "/kubernetes/:project/apps/:stack/:app/edit" });
    const f = within(await screen.findByRole("form", { name: "Edit db" }));
    expect(f.getByLabelText("Port 1 on a MicroCloud address")).toBeChecked();
    const address = f.getByLabelText(/keep the one it has/);
    expect(address).toHaveValue("203.0.113.17");
    for (const bad of ["01.2.3.4", "1.2.3", "256.1.1.1"]) {
      fireEvent.change(address, { target: { value: bad } });
      expect(address).toBeInvalid();
    }
    fireEvent.change(address, { target: { value: "203.0.113.20" } });
    expect(address).toBeValid();
    // no port public any more: no address sent
    fireEvent.click(f.getByLabelText("Port 1 on a MicroCloud address"));
    fireEvent.click(f.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(edit).toHaveBeenCalled());
    expect(edit.mock.calls[0][3]).toEqual(expect.objectContaining({ ports: [{ port: 5432, protocol: "TCP", name: "", public: false, host: "" }], address: "" }));
  });

  it("gives a port a host name with HTTPS from the cluster's CA, or a certificate of mine (K4b)", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: null, why: "" });
    const deploy = vi.spyOn(api, "deployApp").mockResolvedValue({ status: "deployed" });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    const form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "wiki" } });
    fireEvent.change(form.getByLabelText("Image"), { target: { value: "ghcr.io/example/wiki:1" } });
    fireEvent.click(form.getByRole("button", { name: "Add a port" }));
    expect(form.queryByLabelText("HTTPS for its host names")).toBeNull();
    const host = form.getByLabelText("Port 1 host name");
    fireEvent.change(host, { target: { value: "bad_name" } });
    expect(host).toBeInvalid();
    fireEvent.change(host, { target: { value: " Wiki.lab.internal " } });
    fireEvent.change(form.getByLabelText("HTTPS for its host names"), { target: { value: "cluster" } });
    // a public port has no host name
    fireEvent.click(form.getByLabelText("Port 1 on a MicroCloud address"));
    expect(form.queryByLabelText("Port 1 host name")).toBeNull();
    expect(form.queryByLabelText("HTTPS for its host names")).toBeNull(); // its host isn't sent
    fireEvent.click(form.getByLabelText("Port 1 on a MicroCloud address"));
    fireEvent.click(form.getByRole("button", { name: "Deploy" }));
    await waitFor(() => expect(deploy).toHaveBeenCalledTimes(1));
    expect(deploy.mock.calls[0][1]).toEqual(
      expect.objectContaining({ ports: [{ port: 80, protocol: "TCP", name: "", public: false, host: "wiki.lab.internal" }], tls: "cluster", tls_cert: "" }),
    );
  });

  it("takes a certificate of mine for a host name", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: null, why: "" });
    const deploy = vi.spyOn(api, "deployApp").mockResolvedValue({ status: "deployed" });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    const form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "wiki" } });
    fireEvent.change(form.getByLabelText("Image"), { target: { value: "ghcr.io/example/wiki:1" } });
    fireEvent.click(form.getByRole("button", { name: "Add a port" }));
    fireEvent.change(form.getByLabelText("Port 1 host name"), { target: { value: "wiki.example.com" } });
    fireEvent.change(form.getByLabelText("HTTPS for its host names"), { target: { value: "upload" } });
    expect(form.getByLabelText(/^Certificate/)).toBeRequired();
    fireEvent.change(form.getByLabelText(/^Certificate/), { target: { value: "-----BEGIN CERTIFICATE-----" } });
    fireEvent.change(form.getByLabelText(/private key/), { target: { value: "-----BEGIN PRIVATE KEY-----" } });
    fireEvent.click(form.getByRole("button", { name: "Deploy" }));
    await waitFor(() => expect(deploy).toHaveBeenCalledTimes(1));
    expect(deploy.mock.calls[0][1]).toEqual(expect.objectContaining({ tls: "upload", tls_cert: "-----BEGIN CERTIFICATE-----", tls_key: "-----BEGIN PRIVATE KEY-----" }));
  });

  it("shows an app's host names", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({ ...DETAIL, web: [{ host: "db.lab.internal", port: 5432, https: true }] });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/shop/db", path: "/kubernetes/:project/apps/:stack/:app" });
    const w = within(await screen.findByRole("region", { name: "Web" }));
    expect(w.getByRole("link", { name: "https://db.lab.internal/" })).toHaveAttribute("href", "https://db.lab.internal/");
  });

  it("switches the cluster's web address on, with a CA, and offers its certificate", async () => {
    const on = { ...CLUSTER, web: 1, web_address: "", ca_domain: "lab.internal", web_step: "", web_error: "", web_ready: true };
    const fc = vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: { ...CLUSTER, web: 0, ca_domain: "" } });
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({
      at: 1,
      error: "",
      services: [{ namespace: "kube-system", name: "traefik", ports: ["80/TCP", "443/TCP"], address: "203.0.113.17", error: "" }],
      next: null,
      why: "",
    });
    const set = vi.spyOn(api, "setWeb").mockResolvedValue({ status: "set" });
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=networking", path: "/kubernetes/:project" });
    const w = within(await screen.findByRole("region", { name: "Web address" }));
    expect(w.getByText(/^Off/)).toBeInTheDocument();
    fireEvent.click(w.getByRole("button", { name: "Switch on" }));
    const domain = w.getByLabelText(/The cluster's CA/);
    fireEvent.change(domain, { target: { value: "not a domain" } });
    expect(domain).toBeInvalid();
    fireEvent.change(domain, { target: { value: "Lab.Internal" } });
    expect(domain).toHaveValue("lab.internal");
    fc.mockResolvedValue({ cluster: on });
    fireEvent.click(w.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith("lab", { enabled: true, address: "", ca_domain: "lab.internal" }));
    expect(await w.findByText("203.0.113.17")).toBeInTheDocument();
    expect(w.getByRole("link", { name: "Download its certificate" })).toHaveAttribute("href", "/api/kubernetes/projects/lab/cluster/ca.crt");
    // a new domain: a new CA, said
    fireEvent.click(w.getByRole("button", { name: "Change" }));
    fireEvent.change(w.getByLabelText(/The cluster's CA/), { target: { value: "home.internal" } });
    expect(w.getByRole("note")).toHaveTextContent("A new domain makes a new CA");
    fireEvent.change(w.getByLabelText(/The cluster's CA/), { target: { value: "" } });
    expect(w.queryByRole("note")).toBeNull(); // cleared: no new CA
    // switching off: said, its fields set aside
    fireEvent.click(w.getByLabelText("On"));
    expect(w.getByRole("note")).toHaveTextContent("apps' host names stop answering");
    expect(w.getByLabelText(/The cluster's CA/)).toBeDisabled();
    fireEvent.click(w.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(set).toHaveBeenLastCalledWith("lab", { enabled: false, address: "", ca_domain: "" }));
  });

  it("says where the web address's setup is", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({
      cluster: { ...CLUSTER, web: 1, ca_domain: "lab.internal", web_step: "installing cert-manager v1.21.3", web_error: "KubeError: no" },
    });
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({
      at: 1,
      error: "",
      services: [{ namespace: "kube-system", name: "traefik", ports: ["80/TCP"], address: "", error: "no free address" }],
      next: null,
      why: "",
    });
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=networking", path: "/kubernetes/:project" });
    const w = within(await screen.findByRole("region", { name: "Web address" }));
    expect(await w.findByText(/No address yet: no free address/)).toBeInTheDocument();
    expect(w.getByText(/installing cert-manager/)).toBeInTheDocument();
    expect(w.queryByRole("link", { name: "Download its certificate" })).toBeNull(); // not made yet
    expect(w.getByRole("alert")).toHaveTextContent("KubeError: no");
  });

  it("shows a viewer the web address and its certificate, no buttons", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: { ...CLUSTER, web: 1, ca_domain: "lab.internal", web_step: "", web_error: "", web_ready: true } });
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: null, why: "" });
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=networking", path: "/kubernetes/:project", s: session({ user: { username: "vic", role: "viewer" } }) });
    const w = within(await screen.findByRole("region", { name: "Web address" }));
    expect(w.getByRole("link", { name: "Download its certificate" })).toBeInTheDocument();
    expect(w.queryByRole("button")).toBeNull();
  });

  it("sets up Let's Encrypt for the cluster (K4b-2)", async () => {
    const base = { ...CLUSTER, web: 1, ca_domain: "", web_step: "", web_error: "", web_ready: true };
    const fc = vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: base });
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: null, why: "" });
    const set = vi.spyOn(api, "setAcme").mockResolvedValue({ status: "set" });
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=networking", path: "/kubernetes/:project" });
    const le = within(await screen.findByRole("group", { name: "Let's Encrypt" }));
    expect(le.getByText(/Not set up/)).toBeInTheDocument();
    fireEvent.click(le.getByRole("button", { name: "Set up Let's Encrypt" }));
    fireEvent.change(le.getByLabelText(/^Email/), { target: { value: "ops@example.org" } });
    fireEvent.click(le.getByLabelText(/Let's Encrypt fetches a file/));
    expect(le.queryByLabelText(/Zone it updates/)).toBeNull(); // DNS-01 off
    fireEvent.click(le.getByLabelText("A zone and key of mine"));
    fireEvent.change(le.getByLabelText(/DNS server/), { target: { value: "192.0.2.53:53" } });
    fireEvent.change(le.getByLabelText(/Zone it updates/), { target: { value: "apps.example.org" } });
    fireEvent.change(le.getByLabelText(/TSIG key name/), { target: { value: "mcui-acme" } });
    expect(le.getByLabelText(/Its secret/)).toBeRequired();
    fireEvent.change(le.getByLabelText(/Its secret/), { target: { value: "c2VjcmV0" } });
    fc.mockResolvedValue({
      cluster: { ...base, acme_email: "ops@example.org", acme_server: "staging", acme_http: 1, dns_server: "192.0.2.53:53", dns_zone: "apps.example.org", dns_key_name: "mcui-acme", dns_key_secret_set: true, acme_state: "invalidContact" },
    });
    fireEvent.click(le.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(set).toHaveBeenCalledWith("lab", {
        email: "ops@example.org",
        server: "staging",
        http: true,
        dns_server: "192.0.2.53:53",
        dns_zone: "apps.example.org",
        dns_key_name: "mcui-acme",
        dns_key_alg: "hmac-sha256",
        dns_key_secret: "c2VjcmV0",
        shared: false,
        wildcard: false,
      }),
    );
    expect(await le.findByText(/DNS-01 for names in apps.example.org, through 192.0.2.53:53/)).toBeInTheDocument();
    expect(le.getByRole("alert")).toHaveTextContent("Its account: invalidContact");
    // editing: the secret kept when empty
    fireEvent.click(le.getByRole("button", { name: "Change Let's Encrypt" }));
    expect(le.getByLabelText(/Its secret/)).not.toBeRequired();
    expect(le.getByLabelText(/set: empty keeps it/)).toHaveValue("");
    // the server's field says what clearing it does; DNS-01 off: its fields go
    fireEvent.change(le.getByLabelText(/Its algorithm/), { target: { value: "hmac-sha512" } });
    expect(le.getByLabelText(/DNS server/)).toHaveAccessibleName(/its key forgotten/);
    fireEvent.click(le.getByLabelText("Off"));
    expect(le.queryByLabelText(/DNS server/)).toBeNull();
    expect(le.queryByLabelText(/set: empty keeps it/)).toBeNull();
    fireEvent.change(le.getByLabelText(/^Server/), { target: { value: "production" } });
    fireEvent.click(le.getByRole("button", { name: "Cancel" }));
  });

  it("shows an app's certificate when it isn't ready", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({ ...DETAIL, web: [{ host: "db.example.org", port: 5432, https: true }], certificate: "HTTP-01 challenge for db.example.org: pending, connection refused", certificate_hint: "port 80 hint" });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/shop/db", path: "/kubernetes/:project/apps/:stack/:app" });
    expect(await screen.findByText(/Its certificate: HTTP-01 challenge for db.example.org: pending, connection refused\. Look at: port 80 hint\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Retry it on the cluster's Addresses and web tab" })).toHaveAttribute("href", "/kubernetes/lab?tab=networking");
  });

  it("shows Let's Encrypt's progress as status, not an alert", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({
      cluster: { ...CLUSTER, web: 1, ca_domain: "", web_step: "", web_error: "", web_ready: true, acme_http: 1, acme_server: "production", acme_state: "registering with Let's Encrypt" },
    });
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: null, why: "" });
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=networking", path: "/kubernetes/:project" });
    const le = within(await screen.findByRole("group", { name: "Let's Encrypt" }));
    expect(le.getByText(/^Production/)).toBeInTheDocument();
    expect(le.getByRole("status")).toHaveTextContent("registering with Let's Encrypt");
    expect(le.queryByRole("alert")).toBeNull();
  });

  it("uses the MicroCloud's zone, with a wildcard, and shows its bind9 lines to cluster admins (K4b-3)", async () => {
    const base = { ...CLUSTER, web: 1, ca_domain: "", web_step: "", web_error: "", web_ready: true, dns_shared_zone: "lab.k3s.example.com" };
    const fc = vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: base });
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: null, why: "" });
    const set = vi.spyOn(api, "setAcme").mockResolvedValue({ status: "set" });
    const text = vi.spyOn(api, "fetchText").mockResolvedValue('key "k3s-lab." { ... };');
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=networking", path: "/kubernetes/:project" });
    const le = within(await screen.findByRole("group", { name: "Let's Encrypt" }));
    fireEvent.click(le.getByRole("button", { name: "Set up Let's Encrypt" }));
    expect(le.getByLabelText(/wildcard for the zone/)).toBeDisabled(); // DNS-01 off
    fireEvent.click(le.getByLabelText(/The MicroCloud's zone/));
    expect(le.getByText("lab.k3s.example.com")).toBeInTheDocument();
    expect(le.queryByLabelText(/DNS server/)).toBeNull(); // not asked for: the MicroCloud's
    fireEvent.click(le.getByLabelText(/wildcard for the zone/));
    fc.mockResolvedValue({ cluster: { ...base, acme_server: "staging", dns_shared: 1, acme_wildcard: 1, dns_zone: "lab.k3s.example.com", dns_server: "192.0.2.53:53", dns_key_name: "k3s-lab", acme_state: "" } });
    fireEvent.click(le.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith("lab", expect.objectContaining({ shared: true, wildcard: true, dns_server: "" })));
    expect(await le.findByText(/Its wildcard \*\.lab\.k3s\.example\.com is served by default/)).toBeInTheDocument();
    fireEvent.click(le.getByRole("button", { name: "Its key for bind9" }));
    await waitFor(() => expect(text).toHaveBeenCalledWith("/api/kubernetes/projects/lab/cluster/bind"));
    expect(await le.findByText(/key "k3s-lab\."/)).toBeInTheDocument();
    fireEvent.click(le.getByRole("button", { name: "Hide it" }));
    expect(le.queryByText(/key "k3s-lab\."/)).toBeNull();
    // to a key of mine: the made one isn't carried over, its secret asked for (review)
    fireEvent.click(le.getByRole("button", { name: "Change Let's Encrypt" }));
    fireEvent.click(le.getByLabelText("A zone and key of mine"));
    expect(le.getByLabelText(/Zone it updates/)).toHaveValue("");
    fireEvent.change(le.getByLabelText(/DNS server/), { target: { value: "192.0.2.54" } });
    expect(le.getByLabelText(/Its secret/)).toBeRequired();
    expect(le.queryByLabelText(/set: empty keeps it/)).toBeNull();
    fireEvent.click(le.getByRole("button", { name: "Cancel" }));
    // switching DNS-01 off clears the wildcard
    fireEvent.click(le.getByRole("button", { name: "Change Let's Encrypt" }));
    fireEvent.click(le.getByLabelText("Off"));
    expect(le.getByLabelText(/wildcard for the zone/)).not.toBeChecked();
    fireEvent.click(le.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(set).toHaveBeenLastCalledWith("lab", expect.objectContaining({ shared: false, dns_server: "", wildcard: false })));
  });

  it("offers the cluster's wildcard by its zone, or not at all (K4b-3)", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: null, why: "" });
    const fc = vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: { ...CLUSTER, default_zone: "" } });
    const view = renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    let form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    fireEvent.click(form.getByRole("button", { name: "Add a port" }));
    fireEvent.change(form.getByLabelText("Port 1 host name"), { target: { value: "wiki.lab.example.org" } });
    expect(await form.findByRole("option", { name: "The cluster's wildcard certificate (none yet)" })).toBeDisabled();
    view.unmount();
    fc.mockResolvedValue({ cluster: { ...CLUSTER, default_zone: "lab.example.org" } });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    fireEvent.click(form.getByRole("button", { name: "Add a port" }));
    fireEvent.change(form.getByLabelText("Port 1 host name"), { target: { value: "wiki.lab.example.org" } });
    expect(await form.findByRole("option", { name: "The cluster's wildcard certificate (*.lab.example.org)" })).toBeEnabled();
  });

  it("deploys a StatefulSet, a volume each, on local storage only where the cluster has it (K5a)", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: null, why: "" });
    const fc = vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: { ...CLUSTER, local_pool: "" } });
    const deploy = vi.spyOn(api, "deployApp").mockResolvedValue({ status: "deployed" });
    const view = renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    let form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    fireEvent.click(form.getByLabelText(/Keep data on a volume/));
    await waitFor(() => expect(fc).toHaveBeenCalled());
    expect(form.queryByRole("option", { name: /^local/ })).toBeNull(); // no local pool
    view.unmount();
    fc.mockResolvedValue({ cluster: { ...CLUSTER, local_pool: "local-zfs" } });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "pg" } });
    fireEvent.change(form.getByLabelText("Image"), { target: { value: "postgres:17" } });
    fireEvent.click(form.getByLabelText(/Keep data on a volume/));
    fireEvent.change(await form.findByRole("combobox", { name: "On" }), { target: { value: "local" } });
    expect(form.getByText(/Local volumes keep one copy/)).toBeInTheDocument();
    expect(form.getByLabelText("Replicas")).toHaveAttribute("max", "1"); // a Deployment: one writer
    fireEvent.click(form.getByLabelText(/A volume for each replica/));
    expect(form.getByLabelText("Replicas")).toHaveAttribute("max", "20");
    expect(form.getByText(/data-pg-0/)).toBeInTheDocument();
    fireEvent.change(form.getByLabelText("Replicas"), { target: { value: "3" } });
    // unticked: a Deployment again, its one writer
    fireEvent.click(form.getByLabelText(/A volume for each replica/));
    expect(form.getByLabelText("Replicas")).toHaveValue(1);
    // no volume: no StatefulSet
    fireEvent.click(form.getByLabelText(/A volume for each replica/));
    fireEvent.click(form.getByLabelText(/Keep data on a volume/));
    expect(form.queryByLabelText(/A volume for each replica/)).toBeNull();
    fireEvent.click(form.getByLabelText(/Keep data on a volume/));
    fireEvent.change(form.getByRole("combobox", { name: "On" }), { target: { value: "local" } });
    fireEvent.click(form.getByLabelText(/A volume for each replica/));
    fireEvent.change(form.getByLabelText("Replicas"), { target: { value: "3" } });
    fireEvent.click(form.getByRole("button", { name: "Deploy" }));
    await waitFor(() => expect(deploy).toHaveBeenCalled());
    expect(deploy.mock.calls[0][1]).toMatchObject({ kind: "statefulset", replicas: 3, volume: { storage_class: "local" } });
  });

  it("edits a StatefulSet: its volumes' size and class kept", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: null, why: "" });
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: { ...CLUSTER, local_pool: "" } });
    const sts: api.AppDetail = {
      ...DETAIL,
      kind: "StatefulSet",
      replicas: 3,
      form: { ...DETAIL.form!, replicas: 3, kind: "statefulset", volume: { ...DETAIL.form!.volume!, storage_class: "local" } },
    };
    vi.spyOn(api, "fetchApp").mockResolvedValue(sts);
    renderAt(<EditPage />, { url: "/kubernetes/lab/apps/shop/db/edit", path: "/kubernetes/:project/apps/:stack/:name/edit" });
    expect(await screen.findByText(/keep their size and class here/)).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "On" })).toBeDisabled();
    expect(screen.getByRole("option", { name: /^local/ })).toBeInTheDocument(); // its own, though the pool's gone
    expect(screen.queryByLabelText(/A volume for each replica/)).toBeNull();
    expect(screen.getByLabelText(/Keep data on a volume/)).toBeDisabled();
    expect(screen.getByLabelText(/Size/)).toBeDisabled();
  });

  it("mounts other claims of the stack too, read-only by default (K5c)", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    const deploy = vi.spyOn(api, "deployApp").mockResolvedValue({ status: "deployed" });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    const form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "jf" } });
    fireEvent.change(form.getByLabelText("Image"), { target: { value: "jellyfin/jellyfin:12" } });
    fireEvent.click(form.getByRole("button", { name: "Also mount another claim" }));
    fireEvent.click(form.getByRole("button", { name: "Also mount another claim" }));
    fireEvent.change(form.getByLabelText("Other claim 1"), { target: { value: "web-data" } });
    fireEvent.change(form.getByLabelText("Other claim 1 path"), { target: { value: "/media" } });
    fireEvent.click(form.getByRole("button", { name: "Remove other claim 2" }));
    expect(form.getByText(/a network share \(any number of apps\)/)).toBeInTheDocument();
    fireEvent.click(form.getByRole("button", { name: "Deploy" }));
    await waitFor(() => expect(deploy).toHaveBeenCalled());
    expect(deploy.mock.calls[0][1].mounts).toEqual([{ claim: "web-data", mount_path: "/media", read_only: true }]);
  });

  it("says an app's volume is a network share (K5c)", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({
      ...DETAIL,
      share: "NFS share nas.lan:/volume1/films (read-only)",
      form: { ...DETAIL.form!, volume: { size_gib: 1, mount_path: "/media", storage_class: "cephfs", claim: "films" } },
    });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/shop/db", path: "/kubernetes/:project/apps/:stack/:app" });
    expect(await screen.findByText("Volume: NFS share nas.lan:/volume1/films (read-only) at /media (claim films)")).toBeInTheDocument();
  });

  it("shows a StatefulSet's claims, scales it past one, and asks about all its volumes", async () => {
    const sts: api.AppDetail = {
      ...DETAIL,
      kind: "StatefulSet",
      replicas: 3,
      form: { ...DETAIL.form!, replicas: 3, kind: "statefulset" },
    };
    vi.spyOn(api, "fetchApp").mockResolvedValue(sts);
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/shop/db", path: "/kubernetes/:project/apps/:stack/:app" });
    expect(await screen.findByText(/claims data-db-0, data-db-1…, one per replica/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Scale" }));
    expect(screen.getByRole("spinbutton")).toHaveAttribute("max", "20");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(screen.getByLabelText(/Keep its volumes/)).toBeInTheDocument();
  });

  it("sets the cluster's local storage (cluster admins; K5a)", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: null, why: "" });
    vi.spyOn(api, "fetchStorage").mockResolvedValue({ local_pool: "", choices: ["local-zfs"] });
    const set = vi.spyOn(api, "setStorage").mockResolvedValue({ status: "set" });
    const view = renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=storage", path: "/kubernetes/:project" });
    const st = within(await screen.findByRole("region", { name: "Storage" }));
    expect(st.getByText(/No local storage/)).toBeInTheDocument();
    fireEvent.click(st.getByRole("button", { name: "Set up local storage" }));
    await st.findByRole("option", { name: "local-zfs" });
    fireEvent.change(st.getByLabelText("Local LXD pool"), { target: { value: "local-zfs" } });
    fireEvent.click(st.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith("lab", "local-zfs"));
    await waitFor(() => expect(st.queryByRole("button", { name: "Save" })).toBeNull());
    view.unmount();
    vi.spyOn(api, "fetchStorage").mockResolvedValue({ local_pool: "", choices: [] });
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: { ...CLUSTER, local_pool: "gone" } });
    const v2 = renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=storage", path: "/kubernetes/:project" });
    const st2 = within(await screen.findByRole("region", { name: "Storage" }));
    expect(st2.getByText(/on LXD pool gone/)).toBeInTheDocument();
    fireEvent.click(st2.getByRole("button", { name: "Change local storage" }));
    expect(await st2.findByRole("option", { name: "gone" })).toBeInTheDocument();
    fireEvent.click(st2.getByRole("button", { name: "Cancel" }));
    v2.unmount();
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=storage", path: "/kubernetes/:project", s: session({ user: { username: "bob", role: "viewer" } }) });
    const st3 = within(await screen.findByRole("region", { name: "Storage" }));
    expect(st3.queryByRole("button")).toBeNull();
  });

  it("lists the cluster's certificates, retries a stuck one, and tests the DNS-01 key (K4b-4)", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({
      cluster: { ...CLUSTER, web: 1, ca_domain: "", web_step: "waiting for the wildcard certificate (its DNS-01 key in bind9?)", web_error: "", web_ready: false, dns_zone: "dev.example.org", dns_server: "192.0.2.53:53", dns_key_name: "acme", acme_state: "" },
    });
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: null, why: "" });
    vi.spyOn(api, "fetchCertificates").mockResolvedValue([
      { namespace: "kube-system", name: "mcui-le-wildcard", names: ["dev.example.org", "*.dev.example.org"], issuer: "mcui-letsencrypt", ready: false, expires: "", since: "", reason: "DNS-01 challenge for dev.example.org: pending, DNS update failed: dns: bad authentication", hint: "the DNS server doesn't accept the key", retry: true },
      { namespace: "monitoring", name: "byhand", names: ["grafana.example.org"], issuer: "byhand-issuer", ready: false, expires: "", since: "", reason: "being issued", hint: "", retry: false },
      { namespace: "shop", name: "web-tls", names: ["shop.example.org"], issuer: "mcui-ca", ready: true, expires: "2027-02-28T10:00:00Z", since: "", reason: "", hint: "", retry: true },
    ]);
    const retry = vi.spyOn(api, "retryCertificate").mockResolvedValue({ status: "retrying", removed: [] });
    const tst = vi.spyOn(api, "testDnsKey").mockResolvedValue({ ok: false, zone: "example.org", step: "adding a test TXT record", says: "REFUSED", hint: "update-policy" });
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=networking", path: "/kubernetes/:project" });
    // the wildcard's wait is said even without a CA domain
    expect(await screen.findByText(/waiting for the wildcard certificate/)).toBeInTheDocument();
    const t = within(await screen.findByRole("table", { name: "Certificates" }));
    expect(t.getByText(/dev\.example\.org, \*\.dev\.example\.org/)).toBeInTheDocument();
    expect(t.getByText("(the cluster's)")).toBeInTheDocument();
    expect(t.getByText(/bad authentication/)).toBeInTheDocument();
    expect(t.getByText(/Look at: the DNS server doesn't accept the key/)).toBeInTheDocument();
    expect(t.getByText(/Ready, valid until 2027-02-28/)).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Certificates" })).getByRole("status")).toHaveTextContent("2 certificates aren't ready.");
    // only one offered: the ready one has none, nor the one made by hand
    expect(t.getAllByRole("button", { name: /^Retry / })).toHaveLength(1);
    fireEvent.click(t.getByRole("button", { name: "Retry dev.example.org now" }));
    await waitFor(() => expect(retry).toHaveBeenCalledWith("lab", "kube-system", "mcui-le-wildcard"));
    const le = within(screen.getByRole("group", { name: "Let's Encrypt" }));
    fireEvent.click(le.getByRole("button", { name: "Test the key" }));
    await waitFor(() => expect(tst).toHaveBeenCalledWith("lab"));
    const res = within(await le.findByRole("alert", { name: "The key's test" }));
    expect(res.getByText(/adding a test TXT record/)).toBeInTheDocument();
    expect(res.getByText(/server answered for zone example\.org/)).toBeInTheDocument();
    tst.mockResolvedValue({ ok: true, zone: "dev.example.org", step: "done", says: "the key may write TXT records in dev.example.org", hint: "" });
    fireEvent.click(res.getByRole("button", { name: "Dismiss" }));
    fireEvent.click(le.getByRole("button", { name: "Test the key" }));
    expect(await le.findByRole("status", { name: "The key's test" })).toHaveTextContent("The key works");
  });
});
