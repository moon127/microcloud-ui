import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderAt, session } from "../../test/render";
import * as api from "./api";
import AppPage from "./AppPage";
import PodShell from "./PodShell";

// the terminal is the instance one (tested there): here, what it's started with
const terms = vi.hoisted(() => [] as { label: string; endLine?: boolean; start: (s: { cols: number; rows: number }) => Promise<unknown> }[]);
vi.mock("../instance/TerminalView", () => ({
  default: (props: (typeof terms)[number]) => {
    terms.push(props);
    return <div data-testid="terminal">{props.label}</div>;
  },
}));

afterEach(() => {
  vi.restoreAllMocks();
  terms.length = 0;
});

const POD: api.PodRow = { name: "web-1", phase: "Running", reason: "", ready: true, restarts: 0, node: "dev-1", containers: ["web", "side"], started: "" };

describe("a shell in a pod (D112)", () => {
  it("opens one in the container picked, or in a debug container", async () => {
    const start = vi.spyOn(api, "startPodShell").mockResolvedValue({ id: "k1", kind: "pod-shell", container: "web" });
    const close = vi.fn();
    renderAt(<PodShell project="lab" stack="shop" app="web" pod={POD} onClose={close} />);
    const s = within(screen.getByRole("region", { name: "Shell in web-1" }));
    expect(s.getByRole("heading", { name: "Shell in web-1" })).toHaveFocus(); // it opens below: go there
    expect(screen.queryByTestId("terminal")).toBeNull(); // nothing until asked
    expect(s.getByText(/bash if the container has it, else sh/)).toBeInTheDocument();
    fireEvent.change(s.getByLabelText("Container"), { target: { value: "side" } });
    fireEvent.click(s.getByRole("button", { name: "Open shell" }));
    expect(await screen.findByTestId("terminal")).toHaveTextContent("Terminal in web-1");
    expect(terms.at(-1)!.endLine).toBe(false); // the server says how it ended
    await terms.at(-1)!.start({ cols: 90, rows: 20 });
    expect(start).toHaveBeenLastCalledWith("lab", "shop", "web", "web-1", { container: "side", debug: false, debug_image: "", cols: 90, rows: 20 });
    // changing the form doesn't touch the open terminal; "Open another" does
    fireEvent.click(s.getByLabelText(/In a debug container/));
    expect(s.getByText(/A debug container runs busybox:1\.37 beside side/)).toBeInTheDocument();
    expect(s.getByText(/Permission denied otherwise/)).toBeInTheDocument(); // live: not root's to read
    fireEvent.change(s.getByLabelText("Image"), { target: { value: " nicolaka/netshoot " } });
    expect(s.getByText(/runs nicolaka\/netshoot beside side/)).toBeInTheDocument();
    fireEvent.click(s.getByRole("button", { name: "Open another" }));
    await waitFor(() => expect(terms.length).toBeGreaterThan(1));
    await terms.at(-1)!.start({ cols: 80, rows: 24 });
    expect(start).toHaveBeenLastCalledWith("lab", "shop", "web", "web-1", { container: "side", debug: true, debug_image: "nicolaka/netshoot", cols: 80, rows: 24 });
    fireEvent.click(s.getByRole("button", { name: "Close" }));
    expect(close).toHaveBeenCalled();
  });

  it("Close and Open another wait while a shell starts (a debug container's pull)", async () => {
    let done!: (v: { id: string; kind: "pod-shell"; container: string }) => void;
    vi.spyOn(api, "startPodShell").mockReturnValue(new Promise((r) => (done = r)));
    renderAt(<PodShell project="lab" stack="shop" app="web" pod={POD} onClose={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Open shell" }));
    await waitFor(() => expect(terms).toHaveLength(1));
    const started = terms[0].start({ cols: 80, rows: 24 });
    await waitFor(() => expect(screen.getByRole("button", { name: "Close" })).toBeDisabled());
    expect(screen.getByRole("button", { name: "Open another" })).toBeDisabled();
    done({ id: "k1", kind: "pod-shell", container: "web" });
    await started;
    await waitFor(() => expect(screen.getByRole("button", { name: "Close" })).toBeEnabled());
  });

  it("one container: no choice to make", () => {
    renderAt(<PodShell project="lab" stack="shop" app="web" pod={{ ...POD, containers: ["web"] }} onClose={() => {}} />);
    expect(screen.queryByLabelText("Container")).toBeNull();
  });

  const detail = (pods: api.PodRow[]) =>
    ({
      kind: "Deployment", stack: "shop", name: "web", images: ["nginx"], ports: [], replicas: 1, ready: 1, updated: 1, managed: true,
      form: null, secret_keys_set: [], events: [], pods,
    }) as unknown as api.AppDetail;

  it("the app's page: Shell on each running pod, for operators and up", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue(detail([POD, { ...POD, name: "web-2", phase: "Pending", ready: false }]));
    vi.spyOn(api, "fetchText").mockResolvedValue("");
    vi.spyOn(api, "fetchPodUsage").mockResolvedValue({ available: true, why: "", rows: [], more: 0 });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/shop/web", path: "/kubernetes/:project/apps/:stack/:app" });
    const t = within(await screen.findByRole("table", { name: "Pods" }));
    expect(t.queryByRole("button", { name: "Shell in web-2" })).toBeNull(); // not running
    fireEvent.click(t.getByRole("button", { name: "Shell in web-1" }));
    expect(screen.getByRole("region", { name: "Shell in web-1" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("region", { name: "Shell in web-1" })).toBeNull();
  });

  it("project operators get no Shell: clusters' projects are unrestricted (review)", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue(detail([POD]));
    vi.spyOn(api, "fetchText").mockResolvedValue("");
    vi.spyOn(api, "fetchPodUsage").mockResolvedValue({ available: true, why: "", rows: [], more: 0 });
    renderAt(<AppPage />, {
      url: "/kubernetes/lab/apps/shop/web",
      path: "/kubernetes/:project/apps/:stack/:app",
      s: session({ user: { username: "pat", role: "project", grants: { lab: "operator" } } }),
    });
    const t = within(await screen.findByRole("table", { name: "Pods" }));
    expect(t.queryByRole("button", { name: /Shell/ })).toBeNull();
  });

  it("an app microcloud-ui didn't deploy: no Shell (the server refuses its namespace)", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({ ...detail([POD]), managed: false });
    vi.spyOn(api, "fetchText").mockResolvedValue("");
    vi.spyOn(api, "fetchPodUsage").mockResolvedValue({ available: true, why: "", rows: [], more: 0 });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/default/theirs", path: "/kubernetes/:project/apps/:stack/:app" });
    const t = within(await screen.findByRole("table", { name: "Pods" }));
    expect(t.queryByRole("button", { name: /Shell/ })).toBeNull();
  });

  it("viewers get no Shell", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue(detail([POD]));
    vi.spyOn(api, "fetchText").mockResolvedValue("");
    vi.spyOn(api, "fetchPodUsage").mockResolvedValue({ available: true, why: "", rows: [], more: 0 });
    renderAt(<AppPage />, {
      url: "/kubernetes/lab/apps/shop/web",
      path: "/kubernetes/:project/apps/:stack/:app",
      s: session({ user: { username: "val", role: "viewer" } }),
    });
    const t = within(await screen.findByRole("table", { name: "Pods" }));
    expect(t.queryByRole("button", { name: /Shell/ })).toBeNull();
  });
});
