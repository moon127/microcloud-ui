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
  web: 1,
  web_address: "",
  ca_domain: "lab.internal",
  web_step: "",
  web_error: "",
  web_ready: true,
  acme_email: "ops@example.com",
  acme_server: "production",
  acme_http: 1,
  dns_server: "192.0.2.53:53",
  dns_zone: "apps.k3s.example.com",
  dns_key_name: "k3s-apps",
  dns_shared: 1,
  acme_wildcard: 1,
  local_pool: "local",
  dns_shared_zone: "apps.k3s.example.com",
  default_zone: "apps.k3s.example.com",
  dns_key_alg: "hmac-sha256",
  dns_key_secret_set: true,
  acme_state: "",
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
  { ...app("shop", "db", "postgres:17", 3), kind: "StatefulSet" },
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
    ports: [
      { port: 8080, protocol: "TCP", name: "", public: true },
      { port: 8081, protocol: "TCP", name: "", host: "shop.lab.internal" },
    ],
    tls: "cluster",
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
  public: { service: "web-public", address: "203.0.113.65", ports: ["8080/TCP"], error: "" },
  web: [{ host: "shop.lab.internal", port: 8081, https: true }],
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

const COMPOSE_FORM = {
  replicas: 1,
  secret_env: {},
  files: [],
  cpu: "",
  memory: "",
  command: [],
  args: [],
  check: null,
  pull: "" as const,
  registry: "",
};
const COMPOSE = {
  services: [
    {
      service: "db",
      name: "db",
      form: {
        ...COMPOSE_FORM,
        name: "db",
        image: "mariadb:11",
        env: [
          { name: "MARIADB_ROOT_PASSWORD", value: "", from_secret: "" },
          { name: "MARIADB_DATABASE", value: "wordpress", from_secret: "" },
        ],
        ports: [{ port: 3306, protocol: "TCP", name: "" }],
        volume: { size_gib: 5, mount_path: "/var/lib/mysql", storage_class: "ceph", claim: "" },
      },
      notes: [
        "its health check isn't taken: add one in the form if you want one",
        "${DB_ROOT_PASSWORD} isn't set here: give its value",
        "MARIADB_ROOT_PASSWORD looks secret: made secret values (write-only)",
        "volume db becomes 5 GiB on Ceph: set its size",
      ],
      refused: "",
      after: [],
      secret_like: ["MARIADB_ROOT_PASSWORD"],
      unset: ["MARIADB_ROOT_PASSWORD"],
    },
    {
      service: "wordpress",
      name: "wordpress",
      form: {
        ...COMPOSE_FORM,
        name: "wordpress",
        image: "wordpress:6.7",
        env: [
          { name: "WORDPRESS_DB_HOST", value: "db:3306", from_secret: "" },
          { name: "WORDPRESS_DB_NAME", value: "wordpress", from_secret: "" },
        ],
        ports: [{ port: 80, protocol: "TCP", name: "", public: true }],
        volume: { size_gib: 5, mount_path: "/var/www/html", storage_class: "ceph", claim: "" },
        files: [{ path: "/usr/local/etc/php/conf.d/uploads.ini", content: "upload_max_filesize = 64M" }],
      },
      notes: ["published (8080): starts on a MicroCloud address at the container's port (80/TCP), from the cluster's services pool; untick it to keep it inside"],
      refused: "",
      after: ["db"],
      secret_like: [],
      unset: [],
    },
  ],
};

export const K3S_DEMO: Record<string, unknown> = {
  "/api/experimental/k3s/clusters": [LAB],
  "/api/experimental/k3s/uplinks": [UPLINK],
  "/api/experimental/k3s/dns": { dns: { server: "192.0.2.53:53", zone: "k3s.example.com", alg: "hmac-sha256" } },
  "/api/experimental/k3s/networks": [
    {
      project: "default",
      name: "default",
      error: "",
      subnet: "192.0.2.0/24",
      router: "192.0.2.1",
      nat: false,
      dhcp: true,
      dhcp_ranges: "192.0.2.100-192.0.2.199",
      uplink: "UPLINK",
      suggest: "192.0.2.2",
      pools: [pool(4, "192.0.2.20", "192.0.2.39", "services", "lab", "192.0.2.20")],
    },
  ],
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
  "/api/experimental/k3s/projects/lab/storage": {
    claims: [
      { namespace: "shop", name: "data-db-0", managed: true, class: "local", access: ["ReadWriteOnce"], phase: "Bound", size_gib: 20, capacity_gib: 20, growing: false, error: "", used_by: ["db"], volume: "csi-4f1c2a9e0b7d4e6a8c3f5b1d2e9a7c40" },
      { namespace: "shop", name: "data-db-1", managed: true, class: "local", access: ["ReadWriteOnce"], phase: "Bound", size_gib: 20, capacity_gib: 20, growing: false, error: "", used_by: ["db"], volume: "csi-7a2e9c41d3b84f0e9d6a1c5b8e2f3a71" },
      { namespace: "shop", name: "data-db-2", managed: true, class: "local", access: ["ReadWriteOnce"], phase: "Bound", size_gib: 20, capacity_gib: 20, growing: false, error: "", used_by: ["db"], volume: "csi-9c5b1e7a2d4f4c8b8a3e6d0f1b2c7e95" },
      { namespace: "wiki", name: "wiki-data", managed: true, class: "ceph", access: ["ReadWriteOnce"], phase: "Bound", size_gib: 10, capacity_gib: 5, growing: true, error: "", used_by: ["wiki"], volume: "csi-2b8d4f6a1c3e4a5b9d7f0e2c4a6b8d13" },
      { namespace: "wiki", name: "wiki-data-restored", managed: true, class: "ceph", access: ["ReadWriteOnce"], phase: "Bound", size_gib: 5, capacity_gib: 5, growing: false, error: "", used_by: [], volume: "csi-5e7a9c1b3d5f4e6a8c0b2d4f6a8c0e27" },
    ],
    snapshots: [
      { namespace: "wiki", name: "wiki-data-before-upgrade", managed: true, deleting: false, claim: "wiki-data", ready: true, size_gib: 5, created: "2026-11-30T09:12:00Z", error: "" },
      { namespace: "shop", name: "data-db-0-20261130-1015", managed: true, deleting: false, claim: "data-db-0", ready: false, size_gib: 0, created: "", error: "" },
    ],
    snapshots_supported: true,
  },
  "/api/experimental/k3s/projects/lab/certificates": [
    {
      namespace: "wiki",
      name: "wiki-tls",
      names: ["wiki.example.com"],
      issuer: "mcui-letsencrypt",
      ready: false,
      expires: "",
      since: "",
      reason: "DNS-01 challenge for wiki.example.com: pending, DNS update failed. Server replied: REFUSED",
      hint: "the DNS server refused the update: its update-policy doesn't let this key write here, the zone is frozen, or the update went to the wrong zone (a resolver in between answered for it: give the cluster the DNS server's own address)",
    },
    {
      namespace: "kube-system",
      name: "mcui-le-wildcard",
      names: ["apps.k3s.example.com", "*.apps.k3s.example.com"],
      issuer: "mcui-letsencrypt",
      ready: true,
      expires: "2027-02-28T10:00:00Z",
      since: "",
      reason: "",
      hint: "",
    },
  ],
  "/api/experimental/k3s/projects/lab/addresses": {
    at: 1_762_800_000,
    error: "",
    services: [
      { namespace: "shop", name: "web-public", ports: ["8080/TCP"], address: "203.0.113.65", error: "" },
      { namespace: "wiki", name: "wiki-public", ports: ["3000/TCP"], address: "203.0.113.66", error: "" },
      { namespace: "monitoring", name: "grafana", ports: ["80/TCP"], address: "203.0.113.1", error: "" },
      { namespace: "kube-system", name: "traefik", ports: ["80/TCP", "443/TCP"], address: "203.0.113.64", error: "" },
    ],
    next: "203.0.113.67",
    why: "",
  },
};

/** Answers to POSTs the shots make (a Compose file read). */
export const K3S_DEMO_POST: Record<string, unknown> = {
  "/api/experimental/k3s/projects/lab/compose": COMPOSE,
};
