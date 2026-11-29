import type { AppDetail, AppSummary, Cluster, Uplink } from "./api";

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

const app = (stack: string, name: string, image: string, replicas: number, ready = replicas): AppSummary => ({
  kind: "Deployment",
  stack,
  name,
  images: [image],
  ports: name === "db" ? [5432] : [8080],
  replicas,
  ready,
  updated: replicas,
  managed: true,
});
const APPS: AppSummary[] = [
  app("shop", "db", "postgres:17", 1),
  app("shop", "web", "ghcr.io/example/shop:2.3", 2),
  app("wiki", "wiki", "ghcr.io/example/wiki:1.9", 1),
  { ...app("default", "whoami", "traefik/whoami:v1.10", 1), managed: false },
];
const pod = (name: string, node: string) => ({
  name,
  phase: "Running",
  reason: "",
  ready: true,
  restarts: 0,
  node,
  containers: ["web"],
  started: "2026-11-11T09:00:00Z",
});
const WEB: AppDetail = {
  ...APPS[1],
  form: {
    name: "web",
    image: "ghcr.io/example/shop:2.3",
    replicas: 2,
    env: [
      { name: "DB_HOST", value: "db:5432", from_secret: "" },
      { name: "DB_PASSWORD", value: "", from_secret: "db-password" },
    ],
    secret_env: ["STRIPE_KEY"],
    ports: [{ port: 8080, protocol: "TCP", name: "" }],
    volume: { size_gib: 5, mount_path: "/srv/uploads", storage_class: "cephfs", claim: "" },
    files: [{ path: "/etc/shop/shop.toml", content: "currency = \"GBP\"\n" }],
    pull: "",
    registry: "",
    cpu: "500m",
    memory: "256Mi",
    command: [],
    args: [],
    check: { kind: "http", port: 8080, path: "/healthz" },
  },
  secret_keys_set: ["STRIPE_KEY"],
  pods: [pod("web-5c9f8d7b6d-q4xzt", "apps-1"), pod("web-5c9f8d7b6d-w7rkm", "apps-3")],
  events: [
    { time: "2026-11-11T09:00:02Z", type: "Normal", reason: "Pulled", object: "web-5c9f8d7b6d-q4xzt", message: 'Container image "ghcr.io/example/shop:2.3" already present on machine', count: 1 },
    { time: "2026-11-11T09:00:03Z", type: "Normal", reason: "Started", object: "web-5c9f8d7b6d-q4xzt", message: "Started container web", count: 1 },
    { time: "2026-11-11T09:00:05Z", type: "Normal", reason: "Started", object: "web-5c9f8d7b6d-w7rkm", message: "Started container web", count: 1 },
  ],
};
const LOG = [
  "2026-11-11T09:00:03.120Z connecting to db:5432",
  "2026-11-11T09:00:03.402Z migrations: up to date (42)",
  "2026-11-11T09:00:03.415Z listening on :8080",
  "2026-11-11T09:01:17.880Z GET /healthz 200 0.4ms",
  "2026-11-11T09:02:41.006Z POST /cart 201 12.9ms",
].join("\n");

export const K3S_DEMO: Record<string, unknown> = {
  "/api/experimental/k3s/clusters": [LAB],
  "/api/experimental/k3s/uplinks": [UPLINK],
  "/api/experimental/k3s/projects/lab/apps": APPS,
  "/api/experimental/k3s/projects/lab/stacks": [
    { name: "shop", managed: true, claims: ["db-data", "web-data"] },
    { name: "wiki", managed: true, claims: [] },
    { name: "default", managed: false, claims: [] },
  ],
  "/api/experimental/k3s/projects/lab/stacks/shop/secrets": { keys: ["db-password"] },
  "/api/experimental/k3s/projects/lab/apps/shop/web": WEB,
  "/api/experimental/k3s/projects/lab/apps/shop/web/yaml": {
    apiVersion: "apps/v1",
    kind: "Deployment",
    metadata: { name: "web", namespace: "shop", labels: { "app.kubernetes.io/name": "web", "app.kubernetes.io/managed-by": "microcloud-ui" } },
    spec: { replicas: 2, selector: { matchLabels: { "app.kubernetes.io/name": "web" } } },
  },
  "/api/experimental/k3s/projects/lab/apps/shop/web/pods/web-5c9f8d7b6d-q4xzt/logs": LOG,
  "/api/experimental/k3s/projects/lab/cluster": { cluster: LAB },
};
