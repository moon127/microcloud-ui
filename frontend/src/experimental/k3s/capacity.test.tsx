import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderAt } from "../../test/render";
import * as api from "./api";
import Capacity from "./Capacity";

afterEach(() => vi.restoreAllMocks());

const GIB = 1024 ** 3;
const room = (over: Partial<api.NodeRoom>): api.NodeRoom => ({
  name: "dev-1",
  ready: true,
  schedulable: true,
  cpu: 2,
  memory: 4 * GIB,
  pods_max: 110,
  cpu_requests: 0.75,
  cpu_limits: 3,
  memory_requests: GIB,
  memory_limits: 0,
  pods: 12,
  unlimited: 4,
  ...over,
});

describe("k3s room for pods (D102, K5k)", () => {
  it("shows each node's requests against what it can give, and the total", async () => {
    vi.spyOn(api, "fetchCapacity").mockResolvedValue({
      nodes: [room({}), room({ name: "dev-2", schedulable: false, cpu_requests: 0, cpu_limits: 0 })],
      total: room({}),
      pending: [],
      pending_elsewhere: 0,
      pending_more: 0,
    });
    renderAt(<Capacity project="lab" />);
    const t = within(await screen.findByRole("table", { name: "Room for pods" }));
    expect(t.getAllByText("0.75 / 2")).toHaveLength(2); // dev-1 and All (Ready, schedulable)
    expect(t.getByRole("meter", { name: "dev-1 CPU requested" })).toHaveValue(37.5);
    expect(t.getAllByText(/limits 3, 150%/)).toHaveLength(2); // over-committed: said
    expect(t.getAllByText("1.0 GiB / 4.0 GiB")).toHaveLength(3);
    expect(t.getAllByText(/4 without a memory limit/)).toHaveLength(3);
    expect(t.getByText("(cordoned)")).toBeInTheDocument();
    expect(t.getByText("All")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("names the pods that can't be placed, and counts the rest", async () => {
    vi.spyOn(api, "fetchCapacity").mockResolvedValue({
      nodes: [room({ ready: false })],
      total: room({}),
      pending: [{ namespace: "shop", name: "web-x", why: "0/1 nodes are available: 1 Insufficient memory." }],
      pending_elsewhere: 1,
      pending_more: 2,
    });
    renderAt(<Capacity project="lab" />);
    const a = within(await screen.findByRole("alert"));
    expect(a.getByText(/shop\/web-x: 0\/1 nodes are available: 1 Insufficient memory/)).toBeInTheDocument();
    expect(a.getByText("and 2 more")).toBeInTheDocument();
    expect(a.getByText(/1 outside the app's stacks/)).toBeInTheDocument();
    expect(screen.getByText("(not Ready)")).toBeInTheDocument();
    expect(screen.queryByText("All")).toBeNull(); // one node: no total row
  });

  it("says when the cluster can't be asked", async () => {
    vi.spyOn(api, "fetchCapacity").mockRejectedValue(new Error("the cluster's API can't be reached"));
    renderAt(<Capacity project="lab" />);
    expect(await screen.findByRole("alert")).toHaveTextContent("can't be reached");
  });
});
