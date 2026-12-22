import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderAt, session } from "../../test/render";
import * as api from "./api";
import TemplatesPage from "./TemplatesPage";
import { runs } from "./portRuns";

afterEach(() => vi.restoreAllMocks());

const CLUSTER = { project: "lab", name: "dev", state: "ready", default_zone: "apps.example.com", local_pool: "local-zfs" } as unknown as api.Cluster;
const JELLYFIN: api.TemplateCard = {
  id: "jellyfin",
  name: "Jellyfin",
  version: 1,
  summary: "A media server.",
  category: "media",
  category_name: "Media",
  tested: "deployed",
  community: "",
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
    vi.spyOn(api, "fetchClusterShares").mockResolvedValue([]);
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
    const cards = within(await screen.findByRole("list", { name: "Media templates" }));
    expect(await cards.findByText(/a \(a:1\) optional/)).toBeInTheDocument(); // its card fills in after the list
    fireEvent.click(cards.getByRole("button", { name: "Use Jellyfin" }));
    const form = within(screen.getByRole("form", { name: "Deploy Jellyfin" }));
    expect(form.getByText("Add the media share first.")).toBeInTheDocument();
    expect(form.getByRole("button", { name: "Deploy" })).toBeDisabled(); // checked first
    expect(form.getByLabelText("New stack's name")).toHaveValue("jellyfin"); // new, by default
    await form.findByRole("option", { name: "media" });
    fireEvent.change(form.getByLabelText(/^Stack/), { target: { value: "media" } });
    expect(form.queryByLabelText("New stack's name")).toBeNull();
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
    expect(form.getByText(/No network shares yet/)).toBeInTheDocument(); // a new stack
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
    fireEvent.change(form.getByLabelText(/^Stack/), { target: { value: "\u0000new" } });
    fireEvent.change(form.getByLabelText("New stack's name"), { target: { value: "other" } });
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
    expect(screen.getByRole("list", { name: "Media templates" })).toBeInTheDocument();
    view.unmount();
    renderAt(<TemplatesPage />, { ...at, s: session({ user: { username: "vic", role: "viewer" } }) });
    expect(await screen.findByText(/Deploying needs manage in lab/)).toBeInTheDocument();
  });

  it("offers the cluster's shares, kept when the stack changes, and says it adds them (K5c part 3)", async () => {
    vi.spyOn(api, "fetchClusterShares").mockResolvedValue([
      { name: "tv", kind: "nfs", server: "nas.example.com", path: "/tv", source: "nas.example.com:/tv", read_only: true, nfs_version: "4.1", uid: 1000, gid: 1000, username: "", domain: "", password_set: false, stacks: [] },
      { name: "films", kind: "nfs", server: "nas.example.com", path: "/films", source: "nas.example.com:/films", read_only: true, nfs_version: "4.1", uid: 1000, gid: 1000, username: "", domain: "", password_set: false, stacks: ["media"] },
    ]);
    const preview = vi.spyOn(api, "previewTemplate").mockResolvedValue({ apps: [], secrets: [], shares: ["tv"] });
    vi.spyOn(api, "deployTemplate").mockResolvedValue({ deployed: ["jellyfin"], failed: null, shares: ["tv"] });
    renderAt(<TemplatesPage />, at);
    fireEvent.click(await screen.findByRole("button", { name: "Use Jellyfin" }));
    const form = within(screen.getByRole("form", { name: "Deploy Jellyfin" }));
    const shares = within(await form.findByRole("group", { name: "The cluster's network shares" }));
    expect(shares.getByRole("option", { name: "tv" })).toBeInTheDocument();
    fireEvent.change(form.getByLabelText(/^Media/), { target: { value: "tv" } });
    // into media: its copy of films is listed once, as the cluster's
    fireEvent.change(form.getByLabelText(/^Stack/), { target: { value: "media" } });
    expect(form.getByLabelText(/^Media/)).toHaveValue("tv"); // kept
    expect(form.getAllByRole("option", { name: "films" })).toHaveLength(1);
    expect(form.queryByRole("group", { name: "This stack's claims" })).toBeNull();
    fireEvent.click(form.getByRole("button", { name: "Check it" }));
    await waitFor(() => expect(preview).toHaveBeenCalled());
    expect(await form.findByText(/the cluster's share tv added to media/)).toBeInTheDocument();
    fireEvent.click(form.getByRole("button", { name: "Deploy" }));
    expect(await screen.findByText(/Added to media: the cluster's share tv/)).toBeInTheDocument();
  });

  it("groups the cards by category, says what's been tried and whose images, and finds them (D116)", async () => {
    vi.spyOn(api, "fetchTemplates").mockResolvedValue([
      { ...JELLYFIN, icon: "jellyfin.svg" },
      { ...JELLYFIN, id: "pg", name: "PostgreSQL", summary: "A database.", category: "building-blocks", category_name: "Building blocks", tested: "untried", apps: [{ name: "postgresql", image: "postgres:18", when: "" }] },
      { ...JELLYFIN, id: "mc", name: "Minecraft", summary: "A game server.", category: "games", category_name: "Games", tested: "end-to-end", community: "itzg (not Mojang)", hidden: true },
      { ...JELLYFIN, id: "lm", name: "Luanti", summary: "Another game.", category: "games", category_name: "Games", hidden: true },
    ]);
    renderAt(<TemplatesPage />, { ...at, s: session() });
    const media = within(await screen.findByRole("region", { name: "Media" }));
    expect(media.getByRole("heading", { name: "Media" })).toBeInTheDocument();
    const jellyfin = within(media.getByRole("listitem", { name: "Jellyfin" }));
    // its icon, served by the app (decorative: the name follows); none: its first letter
    expect(media.getByRole("listitem", { name: "Jellyfin" }).querySelector("img")).toHaveAttribute("src", "/template-icons/jellyfin.svg");
    expect(screen.getByRole("listitem", { name: "PostgreSQL" }).querySelector(".template-letter")).toHaveTextContent("P");
    expect(jellyfin.getByText("Deployed, not checked end to end")).toBeInTheDocument();
    expect(jellyfin.getByText("Official image")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Building blocks" })).toHaveTextContent("Not yet tried on a real cluster");
    // games hidden on Settings: not listed, named once, and a cluster admin can change it
    expect(screen.queryByRole("region", { name: "Games" })).toBeNull();
    expect(screen.getByText(/Hidden on Settings: Games\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Change it" })).toHaveAttribute("href", "/settings#kubernetes");
    // a search: by name, what it does, its category or an image
    const find = screen.getByLabelText("Find a template");
    fireEvent.change(find, { target: { value: "POSTGRES" } });
    expect(screen.queryByRole("region", { name: "Media" })).toBeNull();
    expect(screen.getByRole("listitem", { name: "PostgreSQL" })).toBeInTheDocument();
    fireEvent.change(find, { target: { value: "minecraft" } }); // hidden: not found, but said
    expect(screen.getByText("No template matches.")).toBeInTheDocument();
    expect(screen.getByText("1 more matches in the hidden categories.")).toBeInTheDocument();
    fireEvent.change(find, { target: { value: "game" } });
    expect(screen.getByText("2 more match in the hidden categories.")).toBeInTheDocument();
  });

  it("tells a project admin who can unhide a category, and when everything is hidden", async () => {
    vi.spyOn(api, "fetchTemplates").mockResolvedValue([{ ...JELLYFIN, hidden: true }]);
    renderAt(<TemplatesPage />, { ...at, s: session({ user: { username: "pat", role: "project", grants: { lab: "admin" } } }) });
    expect(await screen.findByText("Every category is hidden.")).toBeInTheDocument();
    expect(screen.getByText(/A cluster admin can change it\./)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Change it" })).toBeNull();
  });

  it("a licence to accept is the user's to tick, with a link to read it, before Check it (D116)", async () => {
    const MC: api.TemplateCard = {
      ...JELLYFIN,
      id: "mc",
      name: "Minecraft",
      community: "itzg (not Mojang)",
      // a default in the file is ignored: never ticked for them (review)
      questions: [{ id: "eula", kind: "agree", label: "I accept the Minecraft EULA", default: true, required: true, link: "https://www.minecraft.net/eula", help: "Running the server means accepting it." }],
    };
    vi.spyOn(api, "fetchTemplates").mockResolvedValue([MC]);
    const preview = vi.spyOn(api, "previewTemplate").mockResolvedValue({ apps: [], secrets: [] });
    renderAt(<TemplatesPage />, at);
    fireEvent.click(await screen.findByRole("button", { name: "Use Minecraft" }));
    const form = within(screen.getByRole("form", { name: "Deploy Minecraft" }));
    expect(form.getByText("Community image: itzg (not Mojang)")).toBeInTheDocument();
    expect(form.getByText(/not from the software's own makers/)).toBeInTheDocument();
    const box = form.getByRole("checkbox", { name: "I accept the Minecraft EULA" });
    expect(box).toHaveAccessibleDescription("Running the server means accepting it.");
    expect(box).not.toBeChecked(); // never ticked for them
    expect(form.getByRole("link", { name: "Read the licence (opens in a new tab)" })).toHaveAttribute("href", "https://www.minecraft.net/eula");
    const check = form.getByRole("button", { name: "Check it" });
    expect(check).toBeDisabled();
    fireEvent.click(box);
    expect(check).toBeEnabled();
    fireEvent.click(check);
    await waitFor(() => expect(preview).toHaveBeenCalledWith("lab", "mc", "mc", expect.objectContaining({ eula: true })));
  });

  it("says a game's many ports briefly, on the address it was given, and its seed (D116)", async () => {
    expect(runs([80, 443, 8080])).toBe("80, 443, 8080");
    expect(runs([19140, 19141, 19142, 19143])).toBe("19140 to 19143");
    expect(runs([1, 2, 5, 6, 7])).toBe("1, 2, 5 to 7");
    const ports = [
      { port: 19132, protocol: "TCP", public: true, host: "" },
      ...[0, 1, 2].map((i) => ({ port: 19140 + i, protocol: "UDP", public: true, host: "" })),
    ];
    vi.spyOn(api, "previewTemplate").mockResolvedValue({
      apps: [{ name: "mc", image: "mc:1", address: "192.0.2.77", ports, volume: { size_gib: 10, mount_path: "/data", storage_class: "ceph", claim: "", seed: "old-world" }, mounts: [], secret_values: [] }],
      secrets: [],
    });
    renderAt(<TemplatesPage />, at);
    fireEvent.click(await screen.findByRole("button", { name: "Use Jellyfin" }));
    const form = within(screen.getByRole("form", { name: "Deploy Jellyfin" }));
    fireEvent.click(form.getByRole("button", { name: "Check it" }));
    const what = within(await form.findByRole("group", { name: "What it deploys" }));
    expect(what.getByText(/TCP 19132 and UDP 19140 to 19142 on 192\.0\.2\.77/)).toBeInTheDocument();
    expect(what.getByText(/starting from old-world's files/)).toBeInTheDocument();
  });
});
