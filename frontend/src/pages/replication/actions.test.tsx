import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { typeToConfirm } from "../../test/confirm";
import * as api from "../../api";
import type { ProjectReplication, ReplicationView } from "../../api";
import { resetInstanceName } from "../../serverInfo";
import { renderAt, session } from "../../test/render";
import ProjectProtection from "./ProjectProtection";
import ReplicationPage from "./ReplicationPage";

const NOW = 1_800_000_000;
const OP = { operation: null, metadata: null } as unknown as api.Started;

const rep = {
  name: "to-site-b",
  link: "site-b",
  schedule: "@hourly",
  interval: 3600,
  last_run_at: NOW - 60,
  last_run_status: "Completed",
  failed: false,
  warning: "",
  last_success_at: NOW - 60,
  oldest_snapshot_at: NOW - 60,
};

const proj = (over: Partial<ProjectReplication>): ProjectReplication => ({
  project: "web",
  role: "leader",
  link: "site-b",
  replicators: [rep],
  state: "ok",
  last_good: NOW - 60,
  age: 60,
  interval: 3600,
  copies: null,
  checks: [],
  ...over,
});

const VIEW: ReplicationView = {
  supported: true,
  read_at: NOW,
  links: [{ name: "site-b", description: "", type: "bidirectional", addresses: ["192.0.2.12:8443"], projects: ["web"], replicators: 1 }],
  peers: { "site-b": { state: "error", error: "not reachable at https://b.example.org: ConnectError" } },
  offers: [{ link: "site-b", project: "lab", role: "" }],
  projects: [
    proj({
      missing: [
        { instance: "c2", reasons: ["profile gpu isn't in the project there"] },
        { instance: "c3", reasons: [] },
      ],
    }),
    proj({ project: "shop", role: "", state: "never", peer: { link: "site-b", role: "standby" } }),
    proj({ project: "blog", role: "", state: "never", peer: { link: "site-b", role: "absent" } }),
    proj({ project: "db", role: "standby", state: "standby", replicators: [], copies: 2 }),
  ],
};

const LINKS: api.ReplicationLinkRow[] = [
  {
    name: "site-b",
    type: "bidirectional",
    pairing: { link: "site-b", peer_url: "https://b.example.org", pinned: false, state: "active", created_at: NOW, created_by: "admin" },
  },
  { name: "site-c", type: "bidirectional", pairing: null },
];

beforeEach(() => {
  resetInstanceName();
  vi.spyOn(api, "queryMetric").mockResolvedValue({ series: [] } as unknown as api.QueryResult);
  vi.spyOn(api, "fetchReplicationLinks").mockResolvedValue(LINKS);
});
afterEach(() => vi.restoreAllMocks());

const viewer = () => session({ user: { username: "v", role: "viewer" } });

describe("Disaster recovery actions (D114, R2)", () => {
  it("shows a viewer what isn't copied and why, with no buttons", async () => {
    vi.spyOn(api, "fetchReplication").mockResolvedValue(VIEW);
    renderAt(<ReplicationPage />, { s: viewer() });
    const web = await screen.findByRole("article", { name: "Project web" });
    const list = within(web).getByRole("list", { name: "Instances of web not copied" });
    expect(list).toHaveTextContent("c2: profile gpu isn't in the project there");
    expect(list).toHaveTextContent("c3: nothing it needs is missing there");
    expect(web).toHaveTextContent("2 of its instances aren't on site-b");
    expect(screen.queryByRole("button", { name: /Copy now|Link another|Accept/ })).toBeNull();
    expect(screen.queryByRole("region", { name: "Waiting to be accepted" })).toBeNull();
    const links = screen.getByRole("region", { name: "Linked MicroClouds" });
    expect(await within(links).findByText("https://b.example.org")).toBeInTheDocument();
    expect(within(links).getByRole("alert")).toHaveTextContent("Not answering: not reachable");
  });

  it("lets an admin link another MicroCloud and shows its code once", async () => {
    vi.spyOn(api, "fetchReplication").mockResolvedValue({ ...VIEW, links: [] });
    const make = vi.spyOn(api, "createReplicationLink").mockResolvedValue({ link: "site-b", code: "mcui-link:abc", expires_at: "2027-01-29T08:00:00Z" });
    renderAt(<ReplicationPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Link another MicroCloud" }));
    const dialog = screen.getByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: "Get a link code" });
    fireEvent.change(within(dialog).getByRole("textbox"), { target: { value: "Site B" } });
    expect(confirm).toBeDisabled();
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Lower-case letters");
    fireEvent.change(within(dialog).getByRole("textbox"), { target: { value: "site-b" } });
    fireEvent.click(confirm);
    await waitFor(() => expect(make).toHaveBeenCalledWith("site-b"));
    const code = await screen.findByRole("textbox", { name: "Link code" });
    expect(code).toHaveValue("mcui-link:abc");
    expect(screen.getByRole("dialog")).toHaveTextContent("works like a password");
    const write = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText: write } });
    fireEvent.click(screen.getByRole("button", { name: "Copy" }));
    await waitFor(() => expect(write).toHaveBeenCalledWith("mcui-link:abc"));
    expect(await screen.findByText("Copied.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("textbox", { name: "Link code" })).toBeNull();
  });

  it("offers Unlink only on links made from microcloud-ui, and on pairings whose link is gone", async () => {
    vi.mocked(api.fetchReplicationLinks).mockResolvedValue([
      ...LINKS,
      { name: "site-x", type: "", pairing: { ...LINKS[0].pairing!, link: "site-x" } },
    ]);
    vi.spyOn(api, "fetchReplication").mockResolvedValue({
      ...VIEW,
      links: [...VIEW.links, { name: "site-c", description: "", type: "bidirectional", addresses: [], projects: [], replicators: 0 }],
    });
    renderAt(<ReplicationPage />);
    const links = await screen.findByRole("region", { name: "Linked MicroClouds" });
    const row = async (name: string) => within(links).findByRole("row", { name: new RegExp(`^${name}`) });
    expect(within(await row("site-c")).queryByRole("button", { name: "Unlink" })).toBeNull();
    expect(await row("site-c")).toHaveTextContent("made with lxc");
    const gone = await row("site-x");
    expect(gone).toHaveTextContent("its LXD link is gone");
    expect(within(gone).getByRole("button", { name: "Unlink" })).toBeInTheDocument();
  });

  it("joins with a link code, and unlinks", async () => {
    vi.spyOn(api, "fetchReplication").mockResolvedValue(VIEW);
    const join = vi.spyOn(api, "joinReplicationLink").mockResolvedValue({ link: "site-a", peer_url: "x", other_name: "y" });
    const del = vi.spyOn(api, "deleteReplicationLink").mockResolvedValue({ link: "site-b" });
    renderAt(<ReplicationPage />);
    fireEvent.click(await screen.findByRole("button", { name: "I have a link code" }));
    const d = screen.getByRole("dialog");
    const [name, code] = within(d).getAllByRole("textbox");
    fireEvent.change(name, { target: { value: "site-a" } });
    fireEvent.change(code, { target: { value: "not a code" } });
    expect(within(d).getByRole("button", { name: "Link" })).toBeDisabled();
    fireEvent.change(code, { target: { value: " mcui-link:xyz\n" } });
    fireEvent.click(within(d).getByRole("button", { name: "Link" }));
    await waitFor(() => expect(join).toHaveBeenCalledWith("site-a", "mcui-link:xyz"));
    const links = screen.getByRole("region", { name: "Linked MicroClouds" });
    fireEvent.click(within(links).getByRole("button", { name: "Unlink" }));
    typeToConfirm(screen.getByRole("dialog"));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Unlink" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("site-b"));
  });

  it("offers a linked project to accept, and says what LXD refused once the offer has gone", async () => {
    // once accepted, the page reads again and the offer is gone (review: the message went with it)
    vi.spyOn(api, "fetchReplication").mockResolvedValueOnce(VIEW).mockResolvedValue({ ...VIEW, offers: [] });
    const accept = vi.spyOn(api, "acceptOffer").mockResolvedValue({ project: "lab", problems: ["profile gpu: Device validation failed"] });
    renderAt(<ReplicationPage />);
    const offers = await screen.findByRole("region", { name: "Waiting to be accepted" });
    expect(offers).toHaveTextContent("lab from site-b");
    fireEvent.click(within(offers).getByRole("button", { name: "Accept as a standby" }));
    const d = screen.getByRole("dialog");
    expect(within(d).getByRole("alert")).toHaveTextContent("reaches this MicroCloud's hosts");
    expect(within(d).getByRole("alert")).toHaveTextContent("can't keep a restricted standby up to date");
    fireEvent.click(within(d).getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(accept).toHaveBeenCalledWith("site-b", "lab"));
    expect(await screen.findByText(/LXD refused some of its profiles here: profile gpu: Device validation failed/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("region", { name: "Waiting to be accepted" })).toBeNull());
    expect(screen.getByText(/LXD refused some of its profiles here/)).toBeInTheDocument();
  });

  it("finishes a project the other side has accepted, and waits for one it hasn't", async () => {
    vi.spyOn(api, "fetchReplication").mockResolvedValue(VIEW);
    const activate = vi.spyOn(api, "activateProject").mockResolvedValue(OP);
    renderAt(<ReplicationPage />);
    const shop = await screen.findByRole("article", { name: "Project shop" });
    fireEvent.click(within(shop).getByRole("button", { name: /Finish: make this the live copy/ }));
    await waitFor(() => expect(activate).toHaveBeenCalledWith("shop"));
    // the steps across the two sites (D115 U2.11): where it's got to
    const blog = within(screen.getByRole("list", { name: "Protecting blog" }));
    const [one, two, three] = blog.getAllByRole("listitem");
    expect(one).toHaveTextContent("Done: Protected here, to copy to site-b");
    expect(two).toHaveAttribute("aria-current", "step");
    expect(two).toHaveTextContent("Next: On site-b: Accept as a standby");
    expect(three).toHaveTextContent("Here: finish, once it's accepted");
    // accepted: step two done, Finish is the current step
    const shopSteps = within(within(shop).getByRole("list", { name: "Protecting shop" })).getAllByRole("listitem");
    expect(shopSteps[1]).toHaveTextContent("Done: Accepted as a standby on site-b");
    expect(shopSteps[2]).toHaveAttribute("aria-current", "step");
    // waiting: only Stop protecting in its row
    expect(within(screen.getByRole("toolbar", { name: "Actions for blog" })).getAllByRole("button").map((b) => b.textContent)).toEqual(["Stop protecting"]);
  });

  it("protects a project from the Disaster recovery page too (U2.11)", async () => {
    vi.spyOn(api, "fetchReplication").mockResolvedValue(VIEW);
    const own = { "features.profiles": "true", "features.storage.volumes": "true" };
    vi.spyOn(api, "fetchProjects").mockResolvedValue([
      { name: "default", config: own }, { name: "web", config: own }, { name: "lab", config: own }, { name: "shared", config: {} },
    ] as unknown as api.Project[]);
    vi.spyOn(api, "fetchProject").mockReturnValue(new Promise(() => {}));
    const links = vi.spyOn(api, "fetchReplicationLinks").mockResolvedValue([{ name: "site-b", type: "bidirectional", pairing: { state: "pending" } }] as api.ReplicationLinkRow[]);
    const a = renderAt(<ReplicationPage />);
    expect(await screen.findByText(/Link another MicroCloud \(above\) to protect a project/)).toBeInTheDocument();
    a.unmount();
    links.mockResolvedValue([{ name: "site-b", type: "bidirectional", pairing: { state: "active" } }] as api.ReplicationLinkRow[]);
    renderAt(<ReplicationPage />);
    const pick = await screen.findByRole("combobox", { name: "Protect a project" });
    // not default, nor one sharing default's profiles and volumes, nor one protected already
    expect(within(pick).getAllByRole("option").map((o) => o.textContent)).toEqual(["choose one…", "lab"]);
    fireEvent.change(pick, { target: { value: "lab" } });
    fireEvent.click(screen.getByRole("button", { name: "Protect…" }));
    expect(screen.getByRole("dialog", { name: /lab/ })).toBeInTheDocument();
  });

  it("keeps each project's actions in one row, the dangerous last, with the familiar words", async () => {
    vi.spyOn(api, "fetchReplication").mockResolvedValue(VIEW);
    renderAt(<ReplicationPage />);
    const web = await screen.findByRole("article", { name: "Project web" });
    const row = within(within(web).getByRole("toolbar", { name: "Actions for web" }));
    expect(row.getAllByRole("button").map((b) => b.textContent)).toEqual(["Copy now", "Change schedule", "Stand down here", "Stop protecting"]);
    expect(web).toHaveTextContent("the first step of a planned move or a failback");
    const db = await screen.findByRole("article", { name: "Project db" });
    expect(within(within(db).getByRole("toolbar", { name: "Actions for db" })).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "Take over here",
      "Stop being a standby",
    ]);
  });

  it("copies now, changes the schedule and stops protecting", async () => {
    vi.spyOn(api, "fetchReplication").mockResolvedValue(VIEW);
    const copy = vi.spyOn(api, "copyProjectNow").mockResolvedValue(OP);
    const sched = vi.spyOn(api, "setReplicationSchedule").mockResolvedValue({ schedule: "" });
    const stop = vi.spyOn(api, "unprotectProject").mockResolvedValue({ project: "web" });
    renderAt(<ReplicationPage />);
    const web = await screen.findByRole("article", { name: "Project web" });
    fireEvent.click(within(web).getByRole("button", { name: "Copy now" }));
    await waitFor(() => expect(copy).toHaveBeenCalledWith("web"));
    fireEvent.click(within(web).getByRole("button", { name: "Change schedule" }));
    let d = screen.getByRole("dialog");
    fireEvent.change(within(d).getByRole("combobox"), { target: { value: "custom" } });
    fireEvent.change(within(d).getByRole("textbox"), { target: { value: "30 2 * * *" } });
    fireEvent.click(within(d).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sched).toHaveBeenCalledWith("web", "to-site-b", "30 2 * * *"));
    fireEvent.click(within(web).getByRole("button", { name: "Change schedule" }));
    d = screen.getByRole("dialog");
    fireEvent.change(within(d).getByRole("combobox"), { target: { value: "" } });
    fireEvent.click(within(d).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sched).toHaveBeenLastCalledWith("web", "to-site-b", ""));
    fireEvent.click(within(web).getByRole("button", { name: "Stop protecting" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("No more copies go to site-b");
    expect(typeToConfirm(screen.getByRole("dialog"))).toBe("web");
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Stop protecting" }));
    await waitFor(() => expect(stop).toHaveBeenCalledWith("web"));
    const db = screen.getByRole("article", { name: "Project db" });
    fireEvent.click(within(db).getByRole("button", { name: "Stop being a standby" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("make sure the other side isn't live too");
  });

  it("protects a project from its own page", async () => {
    vi.spyOn(api, "fetchProjectReplication").mockResolvedValue({ ...proj({ state: "none", role: "", replicators: [] }), supported: true });
    const protect = vi.spyOn(api, "protectProject").mockResolvedValue({ project: "lab", replicator: "to-site-b" });
    vi.spyOn(api, "fetchProject").mockResolvedValue({ name: "lab", description: "", config: {}, used_by: [] });
    renderAt(<ProjectProtection project="lab" />);
    fireEvent.click(await screen.findByRole("button", { name: "Protect this project" }));
    const d = screen.getByRole("dialog");
    expect(await within(d).findByText(/lab isn't restricted/)).toBeInTheDocument();
    const to = await within(d).findByRole("combobox", { name: "To" });
    expect(within(to).getAllByRole("option").map((o) => o.textContent)).toEqual(["site-b (https://b.example.org)"]);
    fireEvent.change(within(d).getByRole("combobox", { name: "Copy" }), { target: { value: "@daily" } });
    fireEvent.click(within(d).getByRole("button", { name: "Protect" }));
    await waitFor(() => expect(protect).toHaveBeenCalledWith("lab", "site-b", "@daily", false));
  });

  it("warns when it can't tell whether the project is restricted", async () => {
    vi.spyOn(api, "fetchProject").mockRejectedValue(new Error("LXD timed out"));
    vi.spyOn(api, "fetchProjectReplication").mockResolvedValue({ ...proj({ state: "none", role: "", replicators: [] }), supported: true });
    renderAt(<ProjectProtection project="lab" />);
    fireEvent.click(await screen.findByRole("button", { name: "Protect this project" }));
    expect(await within(screen.getByRole("dialog")).findByText(/Couldn't check whether lab is restricted/)).toBeInTheDocument();
  });

  it("offers to restrict an unrestricted project when protecting it", async () => {
    const protect = vi.spyOn(api, "protectProject").mockResolvedValue({ project: "lab", replicator: "to-site-b" });
    vi.spyOn(api, "fetchProjectReplication").mockResolvedValue({ ...proj({ state: "none", role: "", replicators: [] }), supported: true });
    renderAt(<ProjectProtection project="lab" config={{}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Protect this project" }));
    const d = screen.getByRole("dialog");
    const box = within(d).getByRole("checkbox", { name: /Restrict it first, with its snapshots allowed/ });
    expect(box).not.toBeChecked();
    expect(within(d).getByText(/lab isn't restricted/)).toBeInTheDocument();
    fireEvent.click(box);
    expect(within(d).queryByText(/lab isn't restricted/)).toBeNull();
    await within(d).findByRole("combobox", { name: "To" });
    fireEvent.click(within(d).getByRole("button", { name: "Protect" }));
    await waitFor(() => expect(protect).toHaveBeenCalledWith("lab", "site-b", "@hourly", true));
  });

  it("refuses up front a restricted project with snapshots blocked, unless they're allowed", async () => {
    vi.spyOn(api, "fetchProjectReplication").mockResolvedValue({ ...proj({ state: "none", role: "", replicators: [] }), supported: true });
    renderAt(<ProjectProtection project="lab" config={{ restricted: "true" }} />);
    fireEvent.click(await screen.findByRole("button", { name: "Protect this project" }));
    const d = screen.getByRole("dialog");
    expect(within(d).getByRole("alert")).toHaveTextContent("snapshots blocked: every copy would fail");
    await within(d).findByRole("combobox", { name: "To" });
    expect(within(d).getByRole("button", { name: "Protect" })).toBeDisabled();
    fireEvent.click(within(d).getByRole("checkbox", { name: /Allow its snapshots/ }));
    expect(within(d).getByRole("button", { name: "Protect" })).toBeEnabled();
  });

  it("still warns after ticking restrict when leftovers would reach the host, and offers nothing that changes nothing", async () => {
    vi.spyOn(api, "fetchProjectReplication").mockResolvedValue({ ...proj({ state: "none", role: "", replicators: [] }), supported: true });
    const { unmount } = renderAt(<ProjectProtection project="lab" config={{ "restricted.devices.disk": "allow" }} />);
    fireEvent.click(await screen.findByRole("button", { name: "Protect this project" }));
    let d = screen.getByRole("dialog");
    fireEvent.click(within(d).getByRole("checkbox", { name: /Restrict it first/ }));
    expect(within(d).getByText(/lab would be restricted but allows disk devices/)).toHaveTextContent(
      "which the linked MicroCloud's right to manage its instances would reach: Protect refuses that",
    );
    await within(d).findByRole("combobox", { name: "To" });
    expect(within(d).getByRole("button", { name: "Protect" })).toBeDisabled();
    unmount();
    // restricted with snapshots allowed, allowing a host route: no checkbox (it wouldn't help)
    renderAt(<ProjectProtection project="lab" config={{ restricted: "true", "restricted.snapshots": "allow", "restricted.containers.privilege": "allow" }} />);
    fireEvent.click(await screen.findByRole("button", { name: "Protect this project" }));
    d = screen.getByRole("dialog");
    expect(within(d).queryByRole("checkbox")).toBeNull();
    expect(within(d).getByText(/is restricted but allows container privilege/)).toBeInTheDocument();
  });

  it("doesn't warn about a confined project, with no flash while loading", async () => {
    vi.spyOn(api, "fetchProject").mockResolvedValue({ name: "lab", description: "", config: {}, used_by: [] });
    vi.spyOn(api, "fetchProjectReplication").mockResolvedValue({ ...proj({ state: "none", role: "", replicators: [] }), supported: true });
    renderAt(<ProjectProtection project="lab" config={{ restricted: "true", "restricted.snapshots": "allow" }} />);
    fireEvent.click(await screen.findByRole("button", { name: "Protect this project" }));
    expect(within(screen.getByRole("dialog")).queryByRole("alert")).toBeNull(); // first render: no flash
    await within(screen.getByRole("dialog")).findByRole("combobox", { name: "To" });
    expect(api.fetchProject).not.toHaveBeenCalled(); // the page's own config
    expect(within(screen.getByRole("dialog")).queryByRole("alert")).toBeNull();
  });

  it("says when nothing is linked from here to protect to, and offers no button to viewers", async () => {
    vi.spyOn(api, "fetchProject").mockResolvedValue({ name: "lab", description: "", config: { restricted: "true", "restricted.snapshots": "allow" }, used_by: [] });
    vi.mocked(api.fetchReplicationLinks).mockResolvedValue([{ name: "site-c", type: "bidirectional", pairing: null }]);
    vi.spyOn(api, "fetchProjectReplication").mockResolvedValue({ ...proj({ state: "none", role: "", replicators: [] }), supported: true });
    const { unmount } = renderAt(<ProjectProtection project="lab" />);
    fireEvent.click(await screen.findByRole("button", { name: "Protect this project" }));
    expect(await within(screen.getByRole("dialog")).findByText(/No MicroCloud is linked/)).toBeInTheDocument();
    expect(within(screen.getByRole("dialog")).getByRole("button", { name: "Protect" })).toBeDisabled();
    unmount();
    renderAt(<ProjectProtection project="lab" />, { s: viewer() });
    expect(await screen.findByText(/Not protected/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Protect this project" })).toBeNull();
  });
});
