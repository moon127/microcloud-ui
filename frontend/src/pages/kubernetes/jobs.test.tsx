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

const D1 = `sha256:${"1".repeat(64)}`;
const D2 = `sha256:${"2".repeat(64)}`;

const CRON: api.AppSummary = {
  kind: "CronJob",
  stack: "ops",
  name: "backup",
  images: ["alpine:3.21"],
  ports: [],
  replicas: 1,
  ready: 0,
  updated: 0,
  managed: true,
  state: "scheduled",
  schedule: "0 3 * * *",
  time_zone: "Europe/London",
  last_run: "2026-12-06T03:00:00Z",
  last_success: "2026-12-06T03:00:00Z",
};

const FORM: api.AppForm = {
  name: "backup",
  image: "alpine:3.21",
  replicas: 1,
  env: [],
  secret_env: [],
  ports: [],
  volume: null,
  cpu: "",
  memory: "",
  command: ["sh", "-c", "date"],
  args: [],
  check: null,
  kind: "cronjob",
  schedule: "0 3 * * *",
  time_zone: "Europe/London",
  concurrency: "forbid",
  suspend: false,
  retries: 1,
  timeout_minutes: 30,
};

const RUNS: api.RunRow[] = [
  { name: "backup-now-bcdfg", state: "running", reason: "", started: "2026-12-06T10:00:00Z", finished: "", manual: true, failed_pods: 0 },
  {
    name: "backup-29012345",
    state: "failed",
    reason: "BackoffLimitExceeded: Job has reached the specified backoff limit",
    started: "2026-12-05T03:00:00Z",
    finished: "2026-12-05T03:01:00Z",
    manual: false,
    failed_pods: 2,
  },
];

const DETAIL: api.AppDetail = {
  ...CRON,
  form: FORM,
  secret_keys_set: [],
  pods: [{ name: "backup-now-bcdfg-x2k9z", phase: "Running", reason: "", ready: true, restarts: 0, node: "dev-1", containers: ["backup"], started: "", job: "backup-now-bcdfg" }],
  events: [],
  runs: RUNS,
  update: null,
};

const UPDATE: api.ImageUpdate = {
  image: "alpine:3.21",
  state: "rebuilt",
  running: [D1],
  latest: D2,
  newer: "3.22",
  newer_major: "4.0",
  error: "",
  kind: "cronjob",
  pulls_always: false,
};

describe("k3s jobs and image updates (D102, K5d)", () => {
  beforeEach(() => {
    vi.spyOn(api, "fetchStacks").mockResolvedValue([{ name: "ops", managed: true, claims: [] }]);
    vi.spyOn(api, "fetchStackSecrets").mockResolvedValue({ keys: [] });
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: null, why: "" });
  });

  it("deploys a scheduled job: its schedule, time zone and overlaps; no replicas, ports or health check", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    const deploy = vi.spyOn(api, "deployApp").mockResolvedValue({ status: "deployed" });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    const form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "backup" } });
    fireEvent.change(form.getByLabelText("Image"), { target: { value: "alpine:3.21" } });
    fireEvent.click(form.getByRole("button", { name: "Add a port" })); // dropped for a job
    fireEvent.change(form.getByLabelText("It runs"), { target: { value: "cronjob" } });
    expect(form.queryByLabelText("Replicas")).toBeNull();
    expect(form.queryByLabelText("Health check")).toBeNull();
    expect(form.queryByRole("button", { name: "Add a port" })).toBeNull();
    fireEvent.change(form.getByLabelText(/When \(cron/), { target: { value: "*/15 * * * *" } });
    fireEvent.change(form.getByLabelText(/Time zone/), { target: { value: "Europe/London" } });
    fireEvent.change(form.getByLabelText(/the last is still going/), { target: { value: "replace" } });
    fireEvent.change(form.getByLabelText(/Retries/), { target: { value: "0" } });
    fireEvent.change(form.getByLabelText(/Time limit/), { target: { value: "45" } });
    fireEvent.click(form.getByLabelText(/Keep data on a volume/));
    expect(form.queryByLabelText(/A volume for each replica/)).toBeNull();
    fireEvent.click(form.getByLabelText(/Keep data on a volume/)); // off again: still a job
    expect(form.getByLabelText("It runs")).toHaveValue("cronjob");
    fireEvent.click(form.getByRole("button", { name: "Deploy" }));
    await waitFor(() => expect(deploy).toHaveBeenCalled());
    expect(deploy.mock.calls[0][1]).toMatchObject({
      kind: "cronjob",
      replicas: 1,
      ports: [],
      check: null,
      schedule: "*/15 * * * *",
      time_zone: "Europe/London",
      concurrency: "replace",
      suspend: false,
      retries: 0,
      timeout_minutes: 45,
    });
  });

  it("deploys a job to run once, and back to an app", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    const deploy = vi.spyOn(api, "deployApp").mockResolvedValue({ status: "deployed" });
    renderAt(<DeployPage />, { url: "/kubernetes/lab/deploy", path: "/kubernetes/:project/deploy" });
    const form = within(await screen.findByRole("form", { name: "Deploy an app" }));
    fireEvent.change(form.getByLabelText("Name"), { target: { value: "migrate" } });
    fireEvent.change(form.getByLabelText("Image"), { target: { value: "example/migrate:1" } });
    fireEvent.change(form.getByLabelText("It runs"), { target: { value: "app" } });
    expect(form.getByLabelText("Replicas")).toBeInTheDocument();
    fireEvent.change(form.getByLabelText("It runs"), { target: { value: "job" } });
    expect(form.queryByLabelText(/When \(cron/)).toBeNull();
    expect(form.getByText(/kept until it's run again/)).toBeInTheDocument();
    fireEvent.click(form.getByRole("button", { name: "Deploy and run" }));
    await waitFor(() => expect(deploy).toHaveBeenCalled());
    const body = deploy.mock.calls[0][1];
    expect(body).toMatchObject({ kind: "job", retries: 2, timeout_minutes: 0 });
    expect(body).not.toHaveProperty("schedule");
  });

  it("edits a scheduled job: its kind fixed, paused kept", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([CRON]);
    vi.spyOn(api, "fetchApp").mockResolvedValue({ ...DETAIL, form: { ...FORM, suspend: true } });
    const edit = vi.spyOn(api, "editApp").mockResolvedValue({ status: "updated", notes: [] });
    renderAt(<EditPage />, { url: "/kubernetes/lab/apps/ops/backup/edit", path: "/kubernetes/:project/apps/:stack/:app/edit" });
    const form = within(await screen.findByRole("form", { name: "Edit backup" }));
    expect(form.getByText(/changes its next runs/)).toBeInTheDocument();
    expect(form.getByLabelText("It runs")).toBeDisabled();
    expect(form.getByLabelText(/When \(cron/)).toHaveValue("0 3 * * *");
    fireEvent.click(form.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(edit).toHaveBeenCalled());
    expect(edit.mock.calls[0][3]).toMatchObject({ kind: "cronjob", suspend: true, retries: 1, timeout_minutes: 30 });
  });

  it("says a job's edit runs it again", async () => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchApp").mockResolvedValue({ ...DETAIL, kind: "Job", name: "migrate", form: { ...FORM, kind: "job", name: "migrate" } });
    renderAt(<EditPage />, { url: "/kubernetes/lab/apps/ops/migrate/edit", path: "/kubernetes/:project/apps/:stack/:app/edit" });
    expect(await screen.findByText(/Saving runs it again with the new form/)).toBeInTheDocument();
  });

  it("shows a scheduled job: its runs and their pods; run now, pause, no restart or scale", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue(DETAIL);
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("done\n"));
    const run = vi.spyOn(api, "runJob").mockResolvedValue({ status: "started", run: "backup-now-x" });
    const pause = vi.spyOn(api, "pauseJob").mockResolvedValue({ status: "paused" });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/ops/backup", path: "/kubernetes/:project/apps/:stack/:app" });
    expect(await screen.findByText(/a scheduled job, scheduled/)).toBeInTheDocument();
    expect(screen.getByText(/Runs/, { selector: "li" })).toHaveTextContent("0 3 * * * (Europe/London)");
    expect(screen.getByText(/tried 1 more time; stopped after 30 minutes/)).toBeInTheDocument();
    const runs = within(screen.getByRole("table", { name: "Runs" }));
    expect(runs.getByText("(by hand)")).toBeInTheDocument();
    expect(runs.getByText(/BackoffLimitExceeded/)).toBeInTheDocument();
    expect(runs.getByText(/2 failed attempts/)).toBeInTheDocument();
    expect(within(screen.getByRole("table", { name: "Pods" })).getByText("backup-now-bcdfg")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Restart" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Scale" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Run now" }));
    await waitFor(() => expect(run).toHaveBeenCalledWith("lab", "ops", "backup"));
    fireEvent.click(screen.getByRole("button", { name: "Pause its schedule" }));
    await waitFor(() => expect(pause).toHaveBeenCalledWith("lab", "ops", "backup", true));
    fireEvent.click(screen.getByRole("button", { name: "Update image" }));
    expect(within(screen.getByRole("dialog")).getByText("Its next runs use it.")).toBeInTheDocument();
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(within(screen.getByRole("dialog")).getByText(/Its runs \(pods and logs\)/)).toBeInTheDocument();
  });

  it("resumes a paused one; a job runs again once asked", async () => {
    const f = vi.spyOn(api, "fetchApp").mockResolvedValue({ ...DETAIL, state: "paused", form: { ...FORM, suspend: true }, runs: [] });
    const pause = vi.spyOn(api, "pauseJob").mockResolvedValue({ status: "resumed" });
    const run = vi.spyOn(api, "runJob").mockResolvedValue({ status: "started", run: "migrate" });
    const view = renderAt(<AppPage />, { url: "/kubernetes/lab/apps/ops/backup", path: "/kubernetes/:project/apps/:stack/:app" });
    expect(await screen.findByText(/None yet: the first comes at its scheduled time/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Resume its schedule" }));
    await waitFor(() => expect(pause).toHaveBeenCalledWith("lab", "ops", "backup", false));
    view.unmount();
    f.mockResolvedValue({
      ...DETAIL,
      kind: "Job",
      name: "migrate",
      state: "running",
      form: { ...FORM, kind: "job", name: "migrate", timeout_minutes: 0, retries: 2 },
      runs: [{ ...RUNS[0], name: "migrate", manual: false }],
      pods: [],
    });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/ops/migrate", path: "/kubernetes/:project/apps/:stack/:app" });
    expect(await screen.findByText(/a job, running/)).toBeInTheDocument();
    expect(screen.getByText(/None: a run's pods are kept with it/)).toBeInTheDocument();
    expect(screen.getByText(/tried 2 more times$/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Run again" }));
    const d = within(screen.getByRole("dialog"));
    expect(d.getByText(/it's still running, and is stopped/)).toBeInTheDocument();
    fireEvent.click(d.getByRole("button", { name: "Run again" }));
    await waitFor(() => expect(run).toHaveBeenCalledWith("lab", "ops", "migrate"));
    fireEvent.click(screen.getByRole("button", { name: "Update image" }));
    expect(within(screen.getByRole("dialog")).getByText(/It runs again with it/)).toBeInTheDocument();
  });

  it("says a new build and newer versions, and updates to them", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({ ...DETAIL, kind: "Deployment", runs: null, form: { ...FORM, kind: "deployment" }, update: UPDATE });
    const set = vi.spyOn(api, "setImage").mockResolvedValue({ status: "updating" });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/ops/backup", path: "/kubernetes/:project/apps/:stack/:app" });
    const note = within(await screen.findByRole("region", { name: "Image updates" }));
    expect(note.getByText(/alpine:3.21 has a new build \(sha256:222222222222…\)\./)).toBeInTheDocument();
    fireEvent.click(note.getByRole("button", { name: "Use this build" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith("lab", "ops", "backup", `alpine:3.21@${D2}`));
    fireEvent.click(note.getByRole("button", { name: "Use 3.22" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith("lab", "ops", "backup", "alpine:3.22"));
    expect(note.getByText(/A newer major version: 4.0/)).toBeInTheDocument();
  });

  it("pulls a moving tag again, a scheduled job's next run pulls it, an error is said", async () => {
    const f = vi.spyOn(api, "fetchApp").mockResolvedValue({
      ...DETAIL,
      kind: "Deployment",
      runs: null,
      form: { ...FORM, kind: "deployment", image: "nginx:latest" },
      update: { ...UPDATE, image: "nginx:latest", newer: "", newer_major: "", pulls_always: true },
    });
    const restart = vi.spyOn(api, "restartApp").mockResolvedValue({ status: "restarting" });
    let view = renderAt(<AppPage />, { url: "/kubernetes/lab/apps/ops/web", path: "/kubernetes/:project/apps/:stack/:app" });
    let note = within(await screen.findByRole("region", { name: "Image updates" }));
    fireEvent.click(note.getByRole("button", { name: "Pull again" }));
    await waitFor(() => expect(restart).toHaveBeenCalledWith("lab", "ops", "backup"));
    view.unmount();
    f.mockResolvedValue({ ...DETAIL, update: { ...UPDATE, newer: "", newer_major: "", pulls_always: true } });
    view = renderAt(<AppPage />, { url: "/kubernetes/lab/apps/ops/backup", path: "/kubernetes/:project/apps/:stack/:app" });
    note = within(await screen.findByRole("region", { name: "Image updates" }));
    expect(note.getByText(/its next run pulls it/)).toBeInTheDocument();
    expect(note.queryByRole("button")).toBeNull();
    view.unmount();
    f.mockResolvedValue({ ...DETAIL, update: { ...UPDATE, state: "error", error: "r.example.com: HTTP 500", newer: "", newer_major: "" } });
    view = renderAt(<AppPage />, { url: "/kubernetes/lab/apps/ops/backup", path: "/kubernetes/:project/apps/:stack/:app" });
    expect(await screen.findByText(/Its registry couldn't say: r.example.com: HTTP 500/)).toBeInTheDocument();
    view.unmount();
    f.mockResolvedValue({ ...DETAIL, update: { ...UPDATE, state: "current", newer: "", newer_major: "" } });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/ops/backup", path: "/kubernetes/:project/apps/:stack/:app" });
    await screen.findByRole("table", { name: "Runs" });
    expect(screen.queryByRole("region", { name: "Image updates" })).toBeNull();
  });

  it("lists jobs and updates on the cluster's page, and checks images now", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
    const web: api.AppSummary = { ...CRON, kind: "Deployment", name: "web", images: ["nginx:1.27"], state: undefined, replicas: 2, ready: 2 };
    const job: api.AppSummary = { ...CRON, kind: "Job", name: "migrate", state: "succeeded" };
    vi.spyOn(api, "fetchApps").mockResolvedValue([CRON, job, web, { ...web, name: "db" }, { ...web, name: "cache" }]);
    vi.spyOn(api, "fetchUpdates").mockResolvedValue({
      at: 1765000000,
      error: "",
      apps: {
        "ops/backup": UPDATE,
        "ops/web": { ...UPDATE, state: "current", newer: "1.29.0" },
        "ops/db": { ...UPDATE, state: "current", newer: "", newer_major: "18" },
        "ops/cache": { ...UPDATE, state: "current", newer: "", newer_major: "" },
      },
    });
    const check = vi.spyOn(api, "checkUpdates").mockResolvedValue({ at: 1, apps: {}, error: "" });
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=apps", path: "/kubernetes/:project" });
    const table = within(await screen.findByRole("table", { name: "Apps" }));
    expect(table.getByText("(0 3 * * *)")).toBeInTheDocument();
    expect(table.getByText("succeeded")).toBeInTheDocument();
    expect(table.getByText(/a new build/)).toBeInTheDocument();
    expect(await table.findByText(/1.29.0 out/)).toBeInTheDocument();
    expect(table.getByText(/18 out \(a new major\)/)).toBeInTheDocument();
    expect(screen.getByText(/Images last checked for newer ones/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Check images now" }));
    await waitFor(() => expect(check).toHaveBeenCalledWith("lab"));
  });

  it("says when images haven't been checked yet", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
    vi.spyOn(api, "fetchApps").mockResolvedValue([CRON]);
    vi.spyOn(api, "fetchUpdates").mockResolvedValue({ at: 0, error: "", apps: {} });
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=apps", path: "/kubernetes/:project" });
    expect(await screen.findByText(/Images not checked for newer ones yet/)).toBeInTheDocument();
  });

  it("builds image references", () => {
    expect(api.withTag("ghcr.io/org/app:1.4", "1.5")).toBe("ghcr.io/org/app:1.5");
    expect(api.withTag(`localhost:5000/app@${D1}`, "2")).toBe("localhost:5000/app:2");
    expect(api.withTag(`postgres:17@${D1}`, "17.2")).toBe("postgres:17.2");
    expect(api.withDigest(`postgres:17@${D1}`, D2)).toBe(`postgres:17@${D2}`);
  });

  it("asks before a job runs again with a newer image (review)", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({ ...DETAIL, kind: "Job", name: "migrate", form: { ...FORM, kind: "job", name: "migrate" }, update: UPDATE });
    const set = vi.spyOn(api, "setImage").mockResolvedValue({ status: "updating" });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/ops/migrate", path: "/kubernetes/:project/apps/:stack/:app" });
    const note = within(await screen.findByRole("region", { name: "Image updates" }));
    fireEvent.click(note.getByRole("button", { name: "Use 3.22" }));
    const d = within(screen.getByRole("dialog"));
    expect(d.getByText(/its last run \(and its logs\) goes/)).toBeInTheDocument();
    expect(set).not.toHaveBeenCalled();
    fireEvent.click(d.getByRole("button", { name: "Cancel" }));
    fireEvent.click(note.getByRole("button", { name: "Use this build" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Run again" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith("lab", "ops", "migrate", `alpine:3.21@${D2}`));
  });

  it("shows a viewer a job's runs and updates, but nothing to do (review)", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({ ...DETAIL, update: UPDATE });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/ops/backup", path: "/kubernetes/:project/apps/:stack/:app", s: session({ user: { username: "vic", role: "viewer" } }) });
    await screen.findByRole("table", { name: "Runs" });
    for (const name of ["Run now", "Pause its schedule", "Edit", "Update image", "Delete"]) expect(screen.queryByRole("button", { name })).toBeNull();
    expect(screen.queryByRole("region", { name: "Image updates" })).toBeNull();
  });
});
