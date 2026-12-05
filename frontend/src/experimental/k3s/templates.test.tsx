import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderAt, session } from "../../test/render";
import * as api from "./api";
import TemplatesPage from "./TemplatesPage";

afterEach(() => vi.restoreAllMocks());

const CLUSTER = { project: "lab", name: "dev", state: "ready", default_zone: "apps.example.com", local_pool: "local-zfs" } as unknown as api.Cluster;
const JELLYFIN: api.TemplateCard = {
  id: "jellyfin",
  name: "Jellyfin",
  version: 1,
  summary: "A media server.",
  notes: "Add the media share first.",
  apps: [{ name: "jellyfin", image: "jellyfin/jellyfin:12", when: "" }],
  questions: [
    { id: "media", kind: "share", label: "Media", default: null, required: true, help: "" },
    { id: "host", kind: "host", label: "Host name", default: null, required: false, help: "e.g. media.example.com" },
    { id: "public", kind: "bool", label: "Or on a MicroCloud address", default: null, required: false, help: "" },
    { id: "admin_password", kind: "password", label: "Admin password", default: null, required: true, help: "" },
    { id: "size", kind: "size", label: "Config (GiB)", default: 10, required: false, help: "" },
  ],
};
const at = { url: "/kubernetes/lab/templates", path: "/kubernetes/:project/templates" };

describe("k3s templates (D102, K5c)", () => {
  beforeEach(() => {
    vi.spyOn(api, "fetchTemplates").mockResolvedValue([JELLYFIN, { ...JELLYFIN, id: "x", name: "Other", apps: [{ name: "a", image: "a:1", when: "office" }] }]);
    vi.spyOn(api, "fetchStacks").mockResolvedValue([
      { name: "media", managed: true, claims: ["films"] },
      { name: "default", managed: false, claims: ["theirs"] },
    ]);
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
  });

  it("asks a template's questions, checks it, then deploys it", async () => {
    const preview = vi.spyOn(api, "previewTemplate").mockResolvedValue({
      apps: [
        {
          name: "jellyfin",
          image: "jellyfin/jellyfin:12",
          ports: [{ port: 8096, protocol: "TCP", public: false, host: "media.example.com" }],
          volume: { size_gib: 10, mount_path: "/config", storage_class: "local", claim: "" },
          mounts: [{ claim: "films", mount_path: "/media", read_only: true }],
          secret_values: [],
        },
      ],
      secrets: ["x-password"],
    });
    const deploy = vi.spyOn(api, "deployTemplate").mockResolvedValue({ deployed: ["jellyfin"], failed: null });
    renderAt(<TemplatesPage />, at);
    const cards = within(await screen.findByRole("list", { name: "Templates" }));
    expect(cards.getByText(/a \(a:1\) optional/)).toBeInTheDocument();
    fireEvent.click(cards.getByRole("button", { name: "Use Jellyfin" }));
    const form = within(screen.getByRole("form", { name: "Deploy Jellyfin" }));
    expect(form.getByText("Add the media share first.")).toBeInTheDocument();
    expect(form.getByRole("button", { name: "Deploy" })).toBeDisabled(); // checked first
    fireEvent.change(form.getByLabelText(/^Stack/), { target: { value: "media" } });
    await form.findByRole("option", { name: "films" }); // the stack's claims
    fireEvent.change(form.getByLabelText(/^Media/), { target: { value: "films" } });
    expect(form.queryByRole("option", { name: "theirs" })).toBeNull();
    fireEvent.change(form.getByLabelText(/Host name/), { target: { value: "media.example.com" } });
    fireEvent.change(form.getByLabelText(/HTTPS/), { target: { value: "default" } });
    fireEvent.change(await form.findByLabelText(/^New volumes on/), { target: { value: "local" } });
    fireEvent.change(form.getByLabelText("Admin password"), { target: { value: "s3cret" } });
    expect(form.getByLabelText("Admin password")).toHaveAttribute("type", "password");
    fireEvent.click(form.getByLabelText(/Or on a MicroCloud address/));
    fireEvent.change(form.getByLabelText(/Config/), { target: { value: "12" } });
    fireEvent.click(form.getByRole("button", { name: "Check it" }));
    await waitFor(() => expect(preview).toHaveBeenCalled());
    const all = { media: "films", host: "media.example.com", public: true, admin_password: "s3cret", size: 12, _tls: "default", _class: "local" };
    expect(preview.mock.calls[0]).toEqual(["lab", "jellyfin", "media", all]);
    const what = within(await screen.findByRole("group", { name: "What it deploys" }));
    expect(what.getByText(/media.example.com \(port 8096\)/)).toBeInTheDocument();
    expect(what.getByText(/films at \/media \(read-only\)/)).toBeInTheDocument();
    expect(what.getByText(/x-password/)).toBeInTheDocument();
    fireEvent.click(form.getByRole("button", { name: "Deploy" }));
    await waitFor(() => expect(deploy).toHaveBeenCalledWith("lab", "jellyfin", "media", all));
    expect(await screen.findByText(/Deployed into media: jellyfin/)).toBeInTheDocument();
  });

  it("says why a check fails, unsets the check when an answer changes, and shows a partial deploy", async () => {
    vi.spyOn(api, "previewTemplate").mockRejectedValueOnce(new Error("Media: needed")).mockResolvedValue({ apps: [], secrets: [] });
    vi.spyOn(api, "deployTemplate").mockResolvedValue({ deployed: [], failed: { app: "jellyfin", error: "no claim films" } });
    renderAt(<TemplatesPage />, at);
    fireEvent.click(await screen.findByRole("button", { name: "Use Jellyfin" }));
    const form = within(screen.getByRole("form", { name: "Deploy Jellyfin" }));
    expect(form.getByText(/The stack has no claims/)).toBeInTheDocument(); // a new stack
    fireEvent.click(form.getByRole("button", { name: "Check it" }));
    expect(await form.findByRole("alert")).toHaveTextContent("Media: needed");
    fireEvent.click(form.getByRole("button", { name: "Check it" }));
    await waitFor(() => expect(form.getByRole("button", { name: "Deploy" })).toBeEnabled());
    fireEvent.change(form.getByLabelText(/Config/), { target: { value: "3" } });
    expect(form.getByRole("button", { name: "Deploy" })).toBeDisabled(); // check again
    fireEvent.click(form.getByRole("button", { name: "Check it" }));
    await waitFor(() => expect(form.getByRole("button", { name: "Deploy" })).toBeEnabled());
    fireEvent.click(form.getByRole("button", { name: "Deploy" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("jellyfin wasn't deployed: no claim films");
    fireEvent.click(screen.getByRole("link", { name: /Kubernetes in lab/ }));
  });

  it("asks for an address once ticked, the next free one filled in; a new stack clears shares; HTTPS required", async () => {
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 1, error: "", services: [], next: "192.0.2.77", why: "" });
    vi.spyOn(api, "fetchTemplates").mockResolvedValue([
      {
        ...JELLYFIN,
        https: true,
        questions: [
          ...JELLYFIN.questions,
          { id: "address", kind: "address", label: "The address", default: null, required: false, help: "", when: "public" },
        ],
      },
    ]);
    const preview = vi.spyOn(api, "previewTemplate").mockResolvedValue({ apps: [], secrets: [] });
    renderAt(<TemplatesPage />, at);
    fireEvent.click(await screen.findByRole("button", { name: "Use Jellyfin" }));
    const form = within(screen.getByRole("form", { name: "Deploy Jellyfin" }));
    expect(form.queryByLabelText(/The address/)).toBeNull();
    await waitFor(() => expect(api.fetchAddresses).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 0));
    fireEvent.click(form.getByLabelText(/Or on a MicroCloud address/));
    expect(form.getByLabelText(/The address/)).toHaveValue("192.0.2.77");
    // a share chosen, then another stack: cleared
    fireEvent.change(form.getByLabelText(/^Stack/), { target: { value: "media" } });
    await form.findByRole("option", { name: "films" });
    fireEvent.change(form.getByLabelText(/^Media/), { target: { value: "films" } });
    fireEvent.change(form.getByLabelText(/^Stack/), { target: { value: "other" } });
    fireEvent.change(form.getByLabelText(/Host name/), { target: { value: "m.example.com" } });
    expect(form.queryByRole("option", { name: "None: plain http" })).toBeNull(); // HTTPS required
    fireEvent.click(form.getByRole("button", { name: "Check it" }));
    await waitFor(() => expect(preview).toHaveBeenCalled());
    expect(preview.mock.calls[0][3]).toMatchObject({ media: "", address: "192.0.2.77" });
  });

  it("goes back to the list, and tells a viewer it needs manage", async () => {
    const view = renderAt(<TemplatesPage />, at);
    fireEvent.click(await screen.findByRole("button", { name: "Use Jellyfin" }));
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByRole("list", { name: "Templates" })).toBeInTheDocument();
    view.unmount();
    renderAt(<TemplatesPage />, { ...at, s: session({ user: { username: "vic", role: "viewer" } }) });
    expect(await screen.findByText(/Deploying needs manage in lab/)).toBeInTheDocument();
  });
});
