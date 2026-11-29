import type { Cluster, Uplink } from "./api";

/** The invented demo cluster's k3s pages, for the screenshots (D59): documentation
 * addresses only. Here so that removing the feature removes them too (D101). */
const LAB: Cluster = {
  project: "lab",
  name: "apps",
  nodes: 3,
  cpu: 4,
  memory_gib: 8,
  disk_gib: 50,
  pool: "remote",
  network: "default",
  version: "v1.37.2+k3s1",
  dns: [],
  api_address: "198.51.100.20",
  upgrades: ["v1.37.4+k3s1", "v1.38.2+k3s1"],
  state: "ready",
  step: "",
  error: "",
  note: "",
  kubeconfig_set: true,
  created_by: "admin",
  created_at: 1_762_800_000,
  nodes_live: [1, 2, 3].map((i) => ({
    name: `apps-${i}`,
    status: "Running",
    location: `node-${i}`,
    address: `192.0.2.${40 + i}`,
    ready: "yes" as const,
    version: "v1.37.2+k3s1",
    roles: "control-plane,etcd",
  })),
};

const pool = (id: number, first: string, last: string, use: "api" | "services", project: string, next: string) => ({
  id,
  uplink: "UPLINK",
  first,
  last,
  use,
  project,
  created_by: "admin",
  next,
  error: "",
});

const UPLINK: Uplink = {
  name: "UPLINK",
  missing: false,
  error: "",
  gateway: "198.51.100.1",
  subnet: "198.51.100.0/24",
  ovn_ranges: "198.51.100.50-198.51.100.254",
  routes: "198.51.100.0/24, 203.0.113.0/24",
  bgp: true,
  pools: [
    pool(1, "198.51.100.11", "198.51.100.49", "api", "", "198.51.100.21"),
    pool(2, "203.0.113.1", "203.0.113.62", "services", "", "203.0.113.1"),
    pool(3, "203.0.113.65", "203.0.113.126", "services", "lab", "203.0.113.65"),
  ],
};

export const K3S_DEMO: Record<string, unknown> = {
  "/api/experimental/k3s/clusters": [LAB],
  "/api/experimental/k3s/uplinks": [UPLINK],
  "/api/experimental/k3s/projects/lab/cluster": { cluster: LAB },
};
