import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../../api";
import type { ProjectReplication } from "../../api";
import { resetInstanceName } from "../../serverInfo";
import { renderAt } from "../../test/render";
import Failover from "./Failover";
import { typeToConfirm } from "../../test/confirm";

const NOW = 1_800_000_000;
const rep = {
  name: "to-site-b",
  link: "site-b",
  schedule: "@hourly",
  interval: 3600,
  last_run_at: NOW,
  last_run_status: "Completed",
  failed: false,
  warning: "",
  last_success_at: NOW,
  oldest_snapshot_at: NOW,
};
const proj = (over: Partial<ProjectReplication>): ProjectReplication => ({
  project: "web",
  role: "leader",
  link: "site-b",
  replicators: [rep],
  state: "ok",
  last_good: NOW,
  age: 60,
  interval: 3600,
  copies: null,
  checks: [],
  ...over,
});
const OP = { operation: null, metadata: null } as unknown as api.Started;

beforeEach(() => {
  resetInstanceName();
  vi.spyOn(api, "fetchCopyAge").mockResolvedValue({ as_of: NOW - 1380, age: 1380, instances: 2, unknown: [] });
});
afterEach(() => vi.restoreAllMocks());

const dialog = () => screen.getByRole("dialog");

describe("Failover and failback (D114, R3)", () => {
  it("takes over a standby whose other side doesn't answer, starting its instances, and says to move traffic", async () => {
    const take = vi.spyOn(api, "takeOver").mockResolvedValue({ project: "web", warning: "Move your traffic to this MicroCloud's addresses: LXD doesn't." });
    renderAt(<Failover p={proj({ role: "standby", state: "standby", replicators: [], peer: { link: "site-b", role: "" } })} />);
    fireEvent.click(screen.getByRole("button", { name: "Take over here" }));
    expect(dialog()).toHaveTextContent("doesn't answer. Make sure it's really down");
    expect(within(dialog()).getByRole("checkbox", { name: /Take over even if/ })).not.toBeChecked();
    expect(within(dialog()).getByRole("checkbox", { name: /Start its instances/ })).toBeChecked();
    // what's lost, from the copy here (U1.2): asked when the dialog opens
    expect(await within(dialog()).findByText(/The copy here is 23m 0s old: anything written on site-b since then is lost/)).toBeInTheDocument();
    const go = within(dialog()).getByRole("button", { name: "Take over" });
    expect(go).toHaveClass("danger"); // always: it drops the other side's latest changes
    expect(go).toBeDisabled(); // until the project's name is typed
    typeToConfirm(dialog());
    fireEvent.click(go);
    await waitFor(() => expect(take).toHaveBeenCalledWith("web", true, false));
    expect(await screen.findByText(/Move your traffic/)).toBeInTheDocument();
  });

  it("warns while the other side is live: start unticked, confirmation offered", async () => {
    const take = vi.spyOn(api, "takeOver").mockResolvedValue({ project: "web", warning: "" });
    renderAt(<Failover p={proj({ role: "standby", state: "standby", replicators: [], peer: { link: "site-b", role: "leader" } })} />);
    fireEvent.click(screen.getByRole("button", { name: "Take over here" }));
    expect(within(dialog()).getByRole("alert")).toHaveTextContent("still live there");
    expect(within(dialog()).getByRole("checkbox", { name: /Start its instances/ })).not.toBeChecked();
    typeToConfirm(dialog());
    expect(within(dialog()).getByRole("button", { name: "Take over" })).toBeDisabled(); // live there: force first
    fireEvent.click(within(dialog()).getByRole("checkbox", { name: /Take over even if/ }));
    fireEvent.click(within(dialog()).getByRole("button", { name: "Take over" }));
    await waitFor(() => expect(take).toHaveBeenCalledWith("web", false, true));
  });

  it("stands down a leader with a last copy, or without", async () => {
    const stand = vi.spyOn(api, "standDown").mockResolvedValue({ project: "web", copied: true });
    renderAt(<Failover p={proj({ peer: { link: "site-b", role: "standby" } })} />);
    fireEvent.click(screen.getByRole("button", { name: "Stand down here" }));
    expect(dialog()).toHaveTextContent("a last copy is made to site-b, and it becomes the standby");
    expect(dialog()).toHaveTextContent("with nothing lost");
    fireEvent.click(within(dialog()).getByRole("button", { name: "Stand down" }));
    await waitFor(() => expect(stand).toHaveBeenCalledWith("web", true, false, false));
    fireEvent.click(screen.getByRole("button", { name: "Stand down here" }));
    fireEvent.click(within(dialog()).getByRole("checkbox", { name: /Make a last copy/ }));
    fireEvent.click(within(dialog()).getByRole("checkbox", { name: /without a clean shutdown/ }));
    fireEvent.click(within(dialog()).getByRole("button", { name: "Stand down" }));
    await waitFor(() => expect(stand).toHaveBeenLastCalledWith("web", false, true, false));
  });

  it("guides a failback on the original side: copy back once the other has stopped", async () => {
    const back = vi.spyOn(api, "copyBack").mockResolvedValue(OP);
    const p = proj({ role: "standby", state: "standby", peer: { link: "site-b", role: "leader", running: 2 } });
    const { unmount } = renderAt(<Failover p={p} />);
    const steps = screen.getByRole("region", { name: "Fail back web" });
    expect(steps).toHaveTextContent("its instances are still running");
    expect(within(steps).getByRole("button", { name: "Copy back from site-b" })).toBeDisabled();
    unmount();
    renderAt(<Failover p={{ ...p, peer: { link: "site-b", role: "leader", running: 0 } }} />);
    const ready = screen.getByRole("region", { name: "Fail back web" });
    expect(ready).toHaveTextContent("done: its instances are stopped");
    fireEvent.click(within(ready).getByRole("button", { name: "Copy back from site-b" }));
    expect(dialog()).toHaveTextContent("is overwritten");
    fireEvent.click(within(dialog()).getByRole("button", { name: "Copy back" }));
    await waitFor(() => expect(back).toHaveBeenCalledWith("web"));
  });

  it("guides the hand-back on the side that took over", async () => {
    const stop = vi.spyOn(api, "stopForHandBack").mockResolvedValue({ project: "web" });
    renderAt(<Failover p={proj({ replicators: [], state: "unprotected", peer: { link: "site-b", role: "standby", running: 0 } })} />);
    const steps = screen.getByRole("region", { name: "Hand web back" });
    expect(steps).toHaveTextContent("On site-b: Copy back");
    fireEvent.click(within(steps).getByRole("button", { name: "Stop for hand-back" }));
    fireEvent.click(within(dialog()).getByRole("button", { name: "Stop its instances" }));
    await waitFor(() => expect(stop).toHaveBeenCalledWith("web", false));
  });

  it("says loudly when a project is live on both sides, and which side usually stands down", () => {
    const { unmount } = renderAt(<Failover p={proj({ peer: { link: "site-b", role: "leader" } })} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Live on both site-b says web is live there too (split brain)");
    expect(screen.getByRole("alert")).toHaveTextContent("This is the original side");
    // standing down here: no last copy (it would be refused), stopped at once
    fireEvent.click(screen.getByRole("button", { name: "Stand down here" }));
    expect(within(dialog()).getByRole("checkbox", { name: /Make a last copy/ })).not.toBeChecked();
    expect(within(dialog()).getByRole("checkbox", { name: /without a clean shutdown/ })).toBeChecked();
    expect(dialog()).not.toHaveTextContent("nothing lost");
    unmount();
    renderAt(<Failover p={proj({ replicators: [], peer: { link: "site-b", role: "leader" } })} />);
    expect(screen.getAllByRole("alert")[0]).toHaveTextContent("This side took over: usually site-b");
  });

  it("stands down the side that took over only once the copy back is confirmed", async () => {
    const stand = vi.spyOn(api, "standDown").mockResolvedValue({ project: "web", copied: false });
    renderAt(<Failover p={proj({ replicators: [], peer: { link: "site-b", role: "standby", running: 0 } })} />);
    fireEvent.click(screen.getByRole("button", { name: "Stand down here" }));
    expect(within(dialog()).getByRole("alert")).toHaveTextContent("only after site-b has copied back");
    const go = within(dialog()).getByRole("button", { name: "Stand down" });
    expect(go).toBeDisabled();
    fireEvent.click(within(dialog()).getByRole("checkbox", { name: /has copied back/ }));
    fireEvent.click(go);
    await waitFor(() => expect(stand).toHaveBeenCalledWith("web", false, false, true));
  });

  it("doesn't call the other side stopped when its microcloud-ui doesn't say", () => {
    renderAt(<Failover p={proj({ role: "standby", state: "standby", peer: { link: "site-b", role: "leader", running: null } })} />);
    const steps = screen.getByRole("region", { name: "Fail back web" });
    expect(steps).toHaveTextContent("not known: its microcloud-ui doesn't say");
    expect(within(steps).getByRole("button", { name: "Copy back from site-b" })).toBeDisabled();
  });

  it("words the take-over for a link made elsewhere, or a side that doesn't hold it", () => {
    const { unmount } = renderAt(<Failover p={proj({ role: "standby", state: "standby", replicators: [], peer: undefined })} />);
    fireEvent.click(screen.getByRole("button", { name: "Take over here" }));
    expect(dialog()).toHaveTextContent("isn't linked from microcloud-ui here, so the page can't ask it");
    unmount();
    renderAt(<Failover p={proj({ role: "standby", state: "standby", replicators: [], peer: { link: "site-b", role: "absent" } })} />);
    fireEvent.click(screen.getByRole("button", { name: "Take over here" }));
    expect(dialog()).toHaveTextContent("answers, but doesn't hold web as protected");
  });

  it("stands down without offering a last copy when nothing is copied from here", () => {
    renderAt(<Failover p={proj({ replicators: [], peer: { link: "site-b", role: "standby" } })} />);
    fireEvent.click(screen.getByRole("button", { name: "Stand down here" }));
    expect(within(dialog()).queryByRole("checkbox", { name: /Make a last copy/ })).toBeNull();
    expect(dialog()).not.toHaveTextContent("with nothing lost");
  });

  it("says when nothing has been copied here, names instances not copied, or that it couldn't tell", async () => {
    const age = vi.spyOn(api, "fetchCopyAge").mockResolvedValue({ as_of: null, age: null, instances: 1, unknown: ["c1"] });
    const standby = proj({ role: "standby", state: "standby", replicators: [], peer: { link: "site-b", role: "" } });
    const { unmount } = renderAt(<Failover p={standby} />);
    fireEvent.click(screen.getByRole("button", { name: "Take over here" }));
    expect(await within(dialog()).findByText(/No copy time here for any of its instances/)).toBeInTheDocument();
    unmount();
    age.mockResolvedValue({ as_of: NOW - 60, age: 60, instances: 2, unknown: ["c3"] });
    const two = renderAt(<Failover p={standby} />);
    fireEvent.click(screen.getByRole("button", { name: "Take over here" }));
    expect(await within(dialog()).findByText(/No copy time for c3 \(never copied here, or its snapshots expired\)/)).toBeInTheDocument();
    two.unmount();
    age.mockRejectedValue(new Error("LXD is down"));
    renderAt(<Failover p={standby} />);
    fireEvent.click(screen.getByRole("button", { name: "Take over here" }));
    expect(await within(dialog()).findByText(/Couldn't tell how old the copy here is \(LXD is down\)/)).toBeInTheDocument();
  });
});
