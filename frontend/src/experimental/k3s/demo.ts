import type { Cluster } from "./api";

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

export const K3S_DEMO: Record<string, unknown> = {
  "/api/experimental/k3s/clusters": [LAB],
  "/api/experimental/k3s/projects/lab/cluster": { cluster: LAB },
};
