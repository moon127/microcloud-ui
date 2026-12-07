import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as root from "../../api";
import { renderAt } from "../../test/render";
import { plots } from "../../test/uplotMock";
import * as api from "./api";
import AppPage from "./AppPage";
import HotPods from "./HotPods";

afterEach(() => vi.restoreAllMocks());

const MIB = 2 ** 20;
const row = (over: Partial<api.PodUsage>): api.PodUsage => ({
  namespace: "shop",
  pod: "web-1",
  app: "web",
  node: "dev-1",
  pods: 1,
  cpu: 0.75,
  memory: 470 * MIB,
  cpu_request: 0.5,
  cpu_limit: 0,
  memory_request: 256 * MIB,
  memory_limit: 512 * MIB,
  restarts: 3,
  near_memory_limit: true,
  over_cpu_request: true,
  ...over,
});
const ROWS = [
  row({}),
  row({ pod: "db-0", app: "db", cpu: 0.05, memory: 900 * MIB, memory_limit: 0, memory_request: 0, cpu_request: 0.1, restarts: 0, near_memory_limit: false, over_cpu_request: false }),
  row({ namespace: "kube-system", pod: "", app: "", node: "", pods: 4, cpu: 0.02, memory: 60 * MIB, cpu_request: 0, memory_request: 0, memory_limit: 0, restarts: 0, near_memory_limit: false, over_cpu_request: false }),
];

describe("what pods use (D107, K5m)", () => {
  it("lists the hottest first, flags the ones at risk, and sorts by memory too", async () => {
    // out of order: the page sorts (review)
    vi.spyOn(api, "fetchPodUsage").mockResolvedValue({ available: true, why: "", rows: [ROWS[2], ROWS[1], ROWS[0]], more: 3 });
    renderAt(<HotPods project="lab" />);
    const t = within(await screen.findByRole("table", { name: "Pods by use" }));
    const names = () => t.getAllByRole("row").slice(1).map((r) => (r as HTMLTableRowElement).cells[0].textContent);
    expect(names()[0]).toBe("web-1");
    expect(t.getByRole("link", { name: "web-1" })).toHaveAttribute("href", "/kubernetes/lab/apps/shop/web");
    expect(t.getByText(/over its request/)).toBeInTheDocument();
    expect(t.getByText(/near its limit/)).toBeInTheDocument();
    expect(t.getByRole("meter", { name: "web-1 memory" })).toHaveValue((470 / 512) * 100);
    expect(t.getByText(/4 pods, outside microcloud-ui's stacks/)).toBeInTheDocument(); // no names there
    expect(screen.getByText("And 3 more, using less of both.")).toBeInTheDocument();
    expect(t.getByText("750m")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Most memory" }));
    expect(names()[0]).toBe("db-0");
    fireEvent.click(screen.getByRole("button", { name: "Most CPU" }));
    expect(names()[0]).toBe("web-1");
  });

  it("shows the top 10, all on asking, and says when it can't ask", async () => {
    const many = Array.from({ length: 12 }, (_, i) => row({ pod: `p${i}`, cpu: 1 - i / 100 }));
    const f = vi.spyOn(api, "fetchPodUsage").mockResolvedValue({ available: true, why: "", rows: many, more: 0 });
    const view = renderAt(<HotPods project="lab" />);
    const t = within(await screen.findByRole("table", { name: "Pods by use" }));
    expect(t.getAllByRole("row")).toHaveLength(11); // header + 10
    fireEvent.click(screen.getByRole("button", { name: "Show all 12" }));
    expect(t.getAllByRole("row")).toHaveLength(13);
    view.unmount();
    f.mockRejectedValue(new Error("the cluster's API can't be reached"));
    renderAt(<HotPods project="lab" />);
    expect(await screen.findByRole("alert")).toHaveTextContent("can't be reached");
  });

  it("says when metrics-server can't", async () => {
    vi.spyOn(api, "fetchPodUsage").mockResolvedValue({ available: false, why: "the cluster's metrics-server isn't answering", rows: [], more: 0 });
    renderAt(<HotPods project="lab" />);
    expect(await screen.findByText(/metrics-server isn't answering/)).toBeInTheDocument();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("an app's pods: their use now, and graphs once asked", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({
      kind: "Deployment", stack: "shop", name: "web", images: ["nginx"], ports: [], replicas: 1, ready: 1, updated: 1, managed: true,
      form: null, secret_keys_set: [], events: [],
      pods: [{ name: "web-1", phase: "Running", reason: "", ready: true, restarts: 3, node: "dev-1", containers: ["web"], started: "" }],
    } as unknown as api.AppDetail);
    vi.spyOn(api, "fetchText").mockResolvedValue("");
    const use = vi.spyOn(api, "fetchPodUsage").mockResolvedValue({ available: true, why: "", rows: [ROWS[0]], more: 0 });
    const q = vi.spyOn(root, "queryMetric").mockResolvedValue({ name: "m", kind: "gauge", resolution: 0, fn: "value", start: 0, end: 1, series: [{ labels: { pod: "web-1" }, points: [[1, 0.5]] }] });
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/shop/web", path: "/kubernetes/:project/apps/:stack/:app" });
    const t = within(await screen.findByRole("table", { name: "Pods" }));
    expect(await t.findByText("750m")).toBeInTheDocument();
    expect(use).toHaveBeenCalledWith("lab", "shop", "web");
    expect(q).not.toHaveBeenCalled(); // graphs only when opened
    const d = screen.getByText("Use over time").closest("details")!;
    d.open = true;
    fireEvent(d, new Event("toggle"));
    await waitFor(() => expect(screen.getAllByTestId("uplot")).toHaveLength(2));
    expect(q.mock.calls[0][0].match).toEqual({ project: "lab", namespace: "shop", app: "web" });
    expect(plots[0].opts.series[1].label).toBe("web-1");
  });

  it("an app microcloud-ui didn't deploy: no usage asked, the page says where to look", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({
      kind: "Deployment", stack: "default", name: "theirs", images: ["nginx"], ports: [], replicas: 1, ready: 1, updated: 1, managed: false,
      form: null, secret_keys_set: [], events: [],
      pods: [{ name: "theirs-1", phase: "Running", reason: "", ready: true, restarts: 0, node: "dev-1", containers: ["c"], started: "" }],
    } as unknown as api.AppDetail);
    vi.spyOn(api, "fetchText").mockResolvedValue("");
    const use = vi.spyOn(api, "fetchPodUsage");
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/default/theirs", path: "/kubernetes/:project/apps/:stack/:app" });
    expect(await screen.findByText(/it isn't microcloud-ui's/)).toBeInTheDocument();
    expect(use).not.toHaveBeenCalled();
    expect(screen.queryByText("Use over time")).toBeNull();
  });

  it("history not kept: said instead of empty graphs", async () => {
    vi.spyOn(api, "fetchApp").mockResolvedValue({
      kind: "Deployment", stack: "shop", name: "web", images: ["nginx"], ports: [], replicas: 1, ready: 1, updated: 1, managed: true,
      form: null, secret_keys_set: [], events: [],
      pods: [{ name: "web-1", phase: "Running", reason: "", ready: true, restarts: 3, node: "dev-1", containers: ["web"], started: "" }],
    } as unknown as api.AppDetail);
    vi.spyOn(api, "fetchText").mockResolvedValue("");
    vi.spyOn(api, "fetchPodUsage").mockResolvedValue({ available: true, why: "", rows: [ROWS[0]], more: 0, history: false });
    const q = vi.spyOn(root, "queryMetric");
    renderAt(<AppPage />, { url: "/kubernetes/lab/apps/shop/web", path: "/kubernetes/:project/apps/:stack/:app" });
    await within(await screen.findByRole("table", { name: "Pods" })).findByText("750m");
    const d = screen.getByText("Use over time").closest("details")!;
    d.open = true;
    fireEvent(d, new Event("toggle"));
    expect(await screen.findByText(/Not kept: metric collection is off/)).toBeInTheDocument();
    expect(q).not.toHaveBeenCalled();
  });
});
