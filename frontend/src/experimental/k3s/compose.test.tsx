import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderAt, session } from "../../test/render";
import * as api from "./api";
import ComposePage from "./ComposePage";

afterEach(() => vi.restoreAllMocks());

const form = (over: Partial<api.ComposeService["form"]> = {}): api.ComposeService["form"] => ({
  name: "x",
  image: "x",
  replicas: 1,
  env: [],
  secret_env: {},
  ports: [],
  volume: null,
  files: [],
  cpu: "",
  memory: "",
  command: [],
  args: [],
  check: null,
  pull: "",
  registry: "",
  ...over,
});

const SERVICES: api.ComposeService[] = [
  {
    service: "db",
    name: "db",
    form: form({ name: "db", image: "mariadb:11", env: [{ name: "MARIADB_ROOT_PASSWORD", value: "pw", from_secret: "" }], volume: { size_gib: 5, mount_path: "/var/lib/mysql", storage_class: "ceph", claim: "" } }),
    notes: ["MARIADB_ROOT_PASSWORD looks secret: made secret values (write-only)"],
    refused: "",
    after: [],
    secret_like: ["MARIADB_ROOT_PASSWORD"],
    unset: [],
  },
  {
    service: "wordpress",
    name: "wordpress",
    form: form({
      name: "wordpress",
      image: "wordpress:6.7",
      env: [{ name: "WORDPRESS_DB_HOST", value: "db:3306", from_secret: "" }],
      files: [{ path: "/etc/php.ini", content: "" }],
      ports: [{ port: 80, protocol: "TCP", name: "", public: true }],
    }),
    notes: ["published (8080): starts on a MicroCloud address at the container's port (80/TCP), from the cluster's services pool; untick it to keep it inside"],
    refused: "",
    after: ["db"],
    secret_like: [],
    unset: [],
  },
  { service: "builder", name: "builder", form: form({ name: "builder", image: "" }), notes: [], refused: "it builds its image: build and push it first", after: [], secret_like: [], unset: [] },
];

describe("Compose files into a stack (D102, K3c)", () => {
  beforeEach(() => {
    vi.spyOn(api, "fetchStacks").mockResolvedValue([{ name: "shop", managed: true, claims: [] }]);
  });

  it("reads a file, lets each service be checked, and deploys them in order", async () => {
    const read = vi.spyOn(api, "readCompose").mockResolvedValue({ services: SERVICES });
    const deploy = vi.spyOn(api, "deployApp").mockResolvedValue({ status: "deployed" });
    renderAt(<ComposePage />, { url: "/kubernetes/lab/compose", path: "/kubernetes/:project/compose" });
    const r = within(await screen.findByRole("form", { name: "Read a Compose file" }));
    expect(r.getByRole("button", { name: "Read it" })).toBeDisabled();
    fireEvent.change(r.getByLabelText("Compose file"), { target: { value: "services: {}" } });
    fireEvent.click(r.getByRole("button", { name: "Read it" }));
    await waitFor(() => expect(read).toHaveBeenCalledWith("lab", "services: {}"));
    const s = within(await screen.findByRole("form", { name: "The services" }));
    // the refused one: said, not offered
    const builder = within(s.getByRole("group", { name: "Service builder" }));
    expect(builder.getByRole("alert")).toHaveTextContent("Can't be deployed here: it builds its image");
    expect(builder.getByRole("checkbox")).toBeDisabled();
    expect(s.getByText(/published \(8080\)/)).toBeInTheDocument();
    // published: on a MicroCloud address, unless unticked (K4a)
    const pub = s.getByLabelText("wordpress port 80/TCP on a MicroCloud address");
    expect(pub).toBeChecked();
    fireEvent.click(pub);
    fireEvent.click(pub);
    expect(s.getByText("After db.")).toBeInTheDocument();
    // a variable made secret, a volume's size, a config file's content
    // a password-looking one starts secret (write-only)
    expect(s.getByLabelText("db MARIADB_ROOT_PASSWORD is secret")).toBeChecked();
    expect(s.getByLabelText("db MARIADB_ROOT_PASSWORD")).toHaveAttribute("type", "password");
    fireEvent.change(s.getByLabelText("db volume size"), { target: { value: "20" } });
    fireEvent.change(s.getByLabelText("wordpress file /etc/php.ini"), { target: { value: "upload_max_filesize = 64M" } });
    expect(s.getByRole("button", { name: "Deploy 2 apps" })).toBeDisabled(); // no stack yet
    fireEvent.change(s.getByLabelText(/Into the stack/), { target: { value: "blog" } });
    fireEvent.click(s.getByRole("button", { name: "Deploy 2 apps into blog" }));
    await waitFor(() => expect(deploy).toHaveBeenCalledTimes(2));
    const [first, second] = deploy.mock.calls.map((c) => c[1]);
    expect(first).toEqual(
      expect.objectContaining({
        name: "db",
        stack: "blog",
        env: [],
        secret_env: { MARIADB_ROOT_PASSWORD: "pw" }, // write-only now
        volume: expect.objectContaining({ size_gib: 20 }),
      }),
    );
    expect(second).toEqual(
      expect.objectContaining({
        name: "wordpress",
        files: [{ path: "/etc/php.ini", content: "upload_max_filesize = 64M" }],
        ports: [{ port: 80, protocol: "TCP", name: "", public: true }],
      }),
    );
  });

  it("says why a file can't be read, and asks a viewer nothing", async () => {
    vi.spyOn(api, "readCompose").mockRejectedValue(new Error("not YAML: bad"));
    const view = renderAt(<ComposePage />, { url: "/kubernetes/lab/compose", path: "/kubernetes/:project/compose" });
    const r = within(await screen.findByRole("form", { name: "Read a Compose file" }));
    fireEvent.change(r.getByLabelText("Compose file"), { target: { value: "{" } });
    fireEvent.click(r.getByRole("button", { name: "Read it" }));
    expect(await r.findByRole("alert")).toHaveTextContent("not YAML: bad");
    view.unmount();
    renderAt(<ComposePage />, { url: "/kubernetes/lab/compose", path: "/kubernetes/:project/compose", s: session({ user: { username: "vic", role: "viewer" } }) });
    expect(await screen.findByText("Deploying needs manage in lab.")).toBeInTheDocument();
  });

  it("reads a chosen file", async () => {
    renderAt(<ComposePage />, { url: "/kubernetes/lab/compose", path: "/kubernetes/:project/compose" });
    const r = within(await screen.findByRole("form", { name: "Read a Compose file" }));
    const file = new File(["services:\n  a:\n    image: x\n"], "docker-compose.yml", { type: "text/yaml" });
    fireEvent.change(r.getByLabelText("The file"), { target: { files: [file] } });
    await waitFor(() => expect(r.getByLabelText("Compose file")).toHaveValue("services:\n  a:\n    image: x\n"));
  });

  it("carries on after a failure, never twice at once, and an unticked service holds nothing up", async () => {
    vi.spyOn(api, "readCompose").mockResolvedValue({
      services: [
        SERVICES[0],
        { ...SERVICES[1], form: { ...SERVICES[1].form, env: [{ name: "DB_PASSWORD", value: "", from_secret: "" }] }, unset: ["DB_PASSWORD"] },
      ],
    });
    const deploy = vi.spyOn(api, "deployApp").mockResolvedValueOnce({ status: "deployed" }).mockRejectedValueOnce(new Error("quota"));
    renderAt(<ComposePage />, { url: "/kubernetes/lab/compose", path: "/kubernetes/:project/compose" });
    const r = within(await screen.findByRole("form", { name: "Read a Compose file" }));
    fireEvent.change(r.getByLabelText("Compose file"), { target: { value: "x" } });
    fireEvent.click(r.getByRole("button", { name: "Read it" }));
    const s = within(await screen.findByRole("form", { name: "The services" }));
    fireEvent.change(s.getByLabelText(/Into the stack/), { target: { value: "blog" } });
    // wordpress's DB_PASSWORD isn't set in the file: needed
    expect(s.getByLabelText("wordpress DB_PASSWORD")).toBeRequired();
    fireEvent.click(s.getByRole("button", { name: "Deploy 2 apps into blog" }));
    expect(await s.findByText(/Not deployed. Fix these fields/)).toBeInTheDocument();
    expect(deploy).not.toHaveBeenCalled();
    fireEvent.change(s.getByLabelText("wordpress DB_PASSWORD"), { target: { value: "pw" } });
    fireEvent.click(s.getByRole("button", { name: "Deploy 2 apps into blog" }));
    await waitFor(() => expect(deploy).toHaveBeenCalledTimes(2)); // db deployed, wordpress refused
    expect(await s.findByText("Deployed.")).toBeInTheDocument();
    expect(s.getByLabelText(/Into the stack/)).toBeDisabled(); // the rest go where db went
    // untick wordpress: nothing left to deploy
    fireEvent.click(within(s.getByRole("group", { name: "Service wordpress" })).getAllByRole("checkbox")[0]);
    expect(s.getByRole("button", { name: "Deploy 0 apps into blog" })).toBeDisabled();
    fireEvent.click(within(s.getByRole("group", { name: "Service wordpress" })).getAllByRole("checkbox")[0]);
    fireEvent.click(s.getByRole("button", { name: "Deploy 1 app into blog" }));
    await waitFor(() => expect(deploy).toHaveBeenCalledTimes(3));
    expect(deploy.mock.calls[2][1]).toEqual(expect.objectContaining({ name: "wordpress", secret_env: {}, env: [{ name: "DB_PASSWORD", value: "pw", from_secret: "" }] }));
  });
});
