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
  health: {
    fixes: [
      {
        chart: "gateway-api-crd",
        fix: "force-conflicts",
        title: "k3s's chart asks Helm for forceConflicts without server-side apply, which Helm refuses: forceConflicts turned off",
        link: "https://github.com/k3s-io/k3s/issues/15097",
      },
    ],
    failing: [],
    error: "",
  },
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
  // three servers and a worker (K5g)
  nodes_live: [1, 2, 3, 4].map((i) => ({
    name: `apps-${i}`,
    status: "Running",
    location: `node-${i === 4 ? 1 : i}`,
    address: `192.0.2.${40 + i}`,
    ready: "yes" as const,
    version: "v1.37.2+k3s1",
    roles: i === 4 ? "" : "control-plane,etcd",
  })),
  agent_names: ["apps-4"],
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
  // a scheduled job (K5d): the shop's nightly database dump
  {
    ...app("shop", "backup", "postgres:17", 1, 0),
    kind: "CronJob",
    ports: [],
    state: "scheduled",
    schedule: "30 2 * * *",
    time_zone: "Europe/London",
    last_run: "2026-11-11T02:30:00Z",
    last_success: "2026-11-11T02:30:00Z",
  },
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
const BACKUP: AppDetail = {
  ...APPS[3],
  form: {
    name: "backup",
    image: "postgres:17",
    replicas: 1,
    kind: "cronjob",
    schedule: "30 2 * * *",
    time_zone: "Europe/London",
    concurrency: "forbid",
    suspend: false,
    retries: 1,
    timeout_minutes: 60,
    env: [
      { name: "PGHOST", value: "db", from_secret: "" },
      { name: "PGPASSWORD", value: "", from_secret: "db-password" },
    ],
    secret_env: [],
    ports: [],
    volume: null,
    mounts: [{ claim: "backups", mount_path: "/backups", read_only: false }],
    cpu: "",
    memory: "",
    command: ["sh", "-c", "pg_dump -U shop shop | gzip > /backups/shop-$(date +%F).sql.gz"],
    args: [],
    check: null,
  },
  secret_keys_set: [],
  runs: [
    { name: "backup-29380350", state: "succeeded", reason: "", started: "2026-11-11T02:30:00Z", finished: "2026-11-11T02:31:12Z", manual: false, failed_pods: 0 },
    { name: "backup-now-k8x2z", state: "succeeded", reason: "", started: "2026-11-10T16:04:51Z", finished: "2026-11-10T16:05:58Z", manual: true, failed_pods: 0 },
    {
      name: "backup-29378910",
      state: "failed",
      reason: "BackoffLimitExceeded: Job has reached the specified backoff limit",
      started: "2026-11-10T02:30:00Z",
      finished: "2026-11-10T02:33:40Z",
      manual: false,
      failed_pods: 2,
    },
  ],
  pods: [
    { ...pod("backup-29380350-v6m2t", "apps-2"), phase: "Succeeded", ready: false, reason: "Completed", containers: ["backup"], job: "backup-29380350" },
    { ...pod("backup-now-k8x2z-q9t4d", "apps-1"), phase: "Succeeded", ready: false, reason: "Completed", containers: ["backup"], job: "backup-now-k8x2z" },
  ],
  events: [],
  update: null,
};
const HELMCHART = { name: "hello", namespace: "kube-system", stack: "tools", chart: "podinfo", repo: "https://stefanprodan.github.io/podinfo", version: "6.9.2", mine: true, job: "helm-install-hello", deleting: false };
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
  "/api/kubernetes/clusters": [LAB],
  "/api/kubernetes/uplinks": [UPLINK],
  "/api/kubernetes/dns": { dns: { server: "192.0.2.53:53", zone: "k3s.example.com", alg: "hmac-sha256" } },
  "/api/kubernetes/networks": [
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
  "/api/kubernetes/projects/lab/apps": APPS,
  "/api/kubernetes/projects/lab/stacks": [
    { name: "shop", managed: true, claims: ["db-data", "web-data"] },
    { name: "wiki", managed: true, claims: [] },
    { name: "media", managed: true, claims: ["films", "music"] },
    { name: "default", managed: false, claims: [] },
  ],
  "/api/kubernetes/projects/lab/stacks/shop/secrets": { keys: ["db-password"] },
  "/api/kubernetes/projects/lab/apps/shop/web": {
    ...WEB,
    // its image's last check (K5d)
    update: { image: "ghcr.io/example/shop:2.3", state: "current", running: [], latest: "", newer: "2.4", newer_major: "", error: "", kind: "deployment", pulls_always: false },
    // its claim, how full and when it fills (D112)
    volumes: [
      { namespace: "shop", name: "web-data", managed: true, class: "ceph", access: ["ReadWriteOnce"], phase: "Bound", size_gib: 5, capacity_gib: 5, growing: false, error: "", used_by: ["web"], volume: "csi-3d6f8a0c2e4b4d6f8a1c3e5b7d9f1a24", size_bytes: 5368709120, used_bytes: 4402341478, used_pct: 82, mounted: true, mounts: [{ container: "web", path: "/srv/uploads", read_only: false }], full_in_days: 9.2 },
    ],
  },
  "/api/kubernetes/projects/lab/apps/shop/backup": BACKUP,
  "/api/kubernetes/projects/lab/apps/shop/backup/pods/backup-29380350-v6m2t/logs": [
    "2026-11-11T02:30:04.211Z pg_dump: dumping shop",
    "2026-11-11T02:31:11.930Z wrote /backups/shop-2026-11-11.sql.gz (184 MiB)",
  ].join("\n"),
  // Helm (K5e): k3s's own, cert-manager, and a chart installed here
  "/api/kubernetes/projects/lab/helm": {
    releases: [
      { name: "cert-manager", namespace: "cert-manager", revision: 1, status: "deployed", chart: "cert-manager", chart_version: "v1.19.1", app_version: "v1.19.1", updated: "2026-11-10T08:12:40Z", description: "Install complete", helmchart: { name: "cert-manager", namespace: "kube-system", stack: "cert-manager", chart: "cert-manager", repo: "https://charts.jetstack.io", version: "v1.19.1", mine: false, job: "helm-install-cert-manager", deleting: false } },
      { name: "traefik", namespace: "kube-system", revision: 1, status: "deployed", chart: "traefik", chart_version: "37.1.1", app_version: "v3.5.1", updated: "2026-11-10T08:03:02Z", description: "Install complete", helmchart: { name: "traefik", namespace: "kube-system", stack: "", chart: "traefik", repo: "", version: "", mine: false, job: "helm-install-traefik", deleting: false } },
      { name: "hello", namespace: "tools", revision: 2, status: "deployed", chart: "podinfo", chart_version: "6.9.2", app_version: "6.9.2", updated: "2026-11-11T14:20:09Z", description: "Upgrade complete", helmchart: HELMCHART },
    ],
  },
  "/api/kubernetes/projects/lab/helm/hello": {
    ...HELMCHART,
    values: "replicaCount: 2\nui:\n  message: Hello from the lab\n",
    state: "succeeded",
    reason: "",
    log: [
      "Upgrading hello",
      "+ helm_v3 upgrade --namespace tools --version 6.9.2 hello podinfo/podinfo --values /config/values-01_HelmChart.yaml",
      "Release \"hello\" has been upgraded. Happy Helming!",
      "STATUS: deployed",
      "REVISION: 2",
    ].join("\n"),
  },
  // per-user kubeconfigs (K5f)
  "/api/kubernetes/projects/lab/cluster/kubeconfigs": {
    role: "cluster-admin",
    kubeconfigs: [
      { username: "admin", role: "cluster-admin", issued_at: 1762840800, expires_at: 1765432800 },
      { username: "dana", role: "view", issued_at: 1762844400, expires_at: 1763449200 },
      { username: "ops-bot", role: "cluster-admin", issued_at: 1762500000, expires_at: 1770276000 },
    ],
  },
  // what pods use now (K5m): the shop's, the wiki's, and namespaces outside the stacks
  "/api/kubernetes/projects/lab/pod-usage": (() => {
    const M = 1024 ** 2;
    const r = (namespace: string, pod: string, app: string, node: string, cpu: number, memory: number, cpu_request: number, memory_request: number, memory_limit: number, restarts = 0, pods = 1) => ({
      namespace, pod, app, node, pods, cpu, memory, cpu_request, cpu_limit: 0, memory_request, memory_limit, restarts,
      near_memory_limit: !!(pod && memory_limit && memory >= 0.9 * memory_limit),
      over_cpu_request: !!(pod && cpu_request && cpu > cpu_request),
    });
    return {
      available: true,
      why: "",
      more: 0,
      history: true,
      rows: [
        r("shop", "web-5c9f8d7b6d-q4xzt", "web", "apps-1", 0.82, 472 * M, 0.5, 256 * M, 512 * M),
        r("shop", "db-0", "db", "apps-1", 0.41, 1900 * M, 1, 2048 * M, 4096 * M),
        r("shop", "web-5c9f8d7b6d-w7rkm", "web", "apps-3", 0.31, 301 * M, 0.5, 256 * M, 512 * M),
        r("wiki", "wiki-6b7d9c8f5d-k2x8p", "wiki", "apps-2", 0.06, 180 * M, 0.25, 128 * M, 0),
        r("shop", "db-1", "db", "apps-2", 0.05, 1500 * M, 1, 2048 * M, 4096 * M),
        r("shop", "db-2", "db", "apps-3", 0.04, 1450 * M, 1, 2048 * M, 4096 * M),
        r("kube-system", "", "", "", 0.09, 420 * M, 0, 0, 0, 0, 7),
        r("monitoring", "", "", "", 0.12, 610 * M, 0, 0, 0, 0, 3),
      ],
    };
  })(),
  // etcd snapshots on the first server (K5l), newest first
  "/api/kubernetes/projects/lab/cluster/snapshots": {
    node: "apps-1",
    snapshots: [
      { name: "etcd-snapshot-apps-1-1762862400", size: 9_437_216, time: 1_762_862_400, kind: "scheduled" },
      { name: "mcui-manual-apps-1-1762851600", size: 9_402_400, time: 1_762_851_600, kind: "manual" },
      { name: "etcd-snapshot-apps-1-1762819200", size: 9_371_680, time: 1_762_819_200, kind: "scheduled" },
      { name: "mcui-before-v1-37-2-k3s1-apps-1-1762805400", size: 9_120_768, time: 1_762_805_400, kind: "upgrade" },
    ],
  },
  // Kubernetes' view of the room (K5k): allocatable a little under each VM's 4 CPU / 8 GiB
  "/api/kubernetes/projects/lab/capacity": (() => {
    const G = 1024 ** 3;
    const nodes = [
      [1.35, 2.6, 3.4 * G, 5.1 * G, 21, 6],
      [0.95, 1.9, 2.7 * G, 4.0 * G, 14, 3],
      [0.8, 1.6, 2.2 * G, 3.5 * G, 12, 2],
      [2.9, 5.5, 5.9 * G, 7.4 * G, 18, 4],
    ].map(([cr, cl, mr, ml, pods, unlimited], i) => ({
      name: `apps-${i + 1}`,
      ready: true,
      schedulable: true,
      cpu: 4,
      memory: 7.6 * G,
      pods_max: 110,
      cpu_requests: cr,
      cpu_limits: cl,
      memory_requests: mr,
      memory_limits: ml,
      pods,
      unlimited,
    }));
    const sum = (k: keyof (typeof nodes)[number]) => nodes.reduce((a, n) => a + (n[k] as number), 0);
    const keys = ["cpu", "memory", "pods_max", "cpu_requests", "cpu_limits", "memory_requests", "memory_limits", "pods", "unlimited"] as const;
    return {
      nodes,
      total: Object.fromEntries(keys.map((k) => [k, sum(k)])),
      pending: [{ namespace: "shop", name: "search-5f7d9c8b6-x2kq9", why: "0/4 nodes are available: 4 Insufficient memory. preemption: 0/4 nodes are available: 4 No preemption victims found for incoming pod." }],
      pending_elsewhere: 0,
      pending_more: 0,
    };
  })(),
  "/api/kubernetes/projects/lab/updates": {
    at: 1762840800,
    error: "",
    apps: {
      "shop/web": { image: "ghcr.io/example/shop:2.3", state: "current", running: [], latest: "", newer: "2.4", newer_major: "", error: "", kind: "deployment", pulls_always: false },
      "shop/db": { image: "postgres:17", state: "rebuilt", running: [], latest: "", newer: "", newer_major: "18", error: "", kind: "statefulset", pulls_always: false },
    },
  },
  "/api/kubernetes/projects/lab/apps/shop/web/yaml": {
    apiVersion: "apps/v1",
    kind: "Deployment",
    metadata: { name: "web", namespace: "shop", labels: { "app.kubernetes.io/name": "web", "app.kubernetes.io/managed-by": "microcloud-ui" } },
    spec: { replicas: 2, selector: { matchLabels: { "app.kubernetes.io/name": "web" } } },
  },
  "/api/kubernetes/projects/lab/apps/shop/web/pods/web-5c9f8d7b6d-q4xzt/logs": LOG,
  "/api/kubernetes/projects/lab/cluster": { cluster: LAB },
  // the shipped templates' cards, as GET /templates gives them (K5c)
  "/api/kubernetes/projects/lab/templates": [{"id": "mariadb", "name": "MariaDB", "version": 1, "summary": "A MariaDB 11.8 (LTS) database on its own volume, for other apps in the stack.", "category": "building-blocks", "category_name": "Building blocks", "tested": "untried", "community": "", "icon": "mariadb.svg", "notes": "Other apps in the stack reach it as mariadb:3306. Its passwords are the generated stack\nsecrets mariadb-password (the user's) and mariadb-root-password.\n", "https": false, "apps": [{"name": "mariadb", "image": "mariadb:11.8", "when": ""}], "questions": [{"id": "database", "kind": "text", "label": "Database name", "default": "app", "required": true, "help": "", "when": "", "link": ""}, {"id": "user", "kind": "text", "label": "User", "default": "app", "required": true, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Volume (GiB)", "default": 10, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "mongodb", "name": "MongoDB", "version": 1, "summary": "A MongoDB 8.0 document database on its own volume, for other apps in the stack.", "category": "building-blocks", "category_name": "Building blocks", "tested": "deployed", "community": "", "icon": "mongodb.svg", "notes": "Other apps in the stack reach it as mongodb:27017, signed in as root with the stack\nsecret mongodb-root-password (generated). It isn't on a MicroCloud address.\n", "https": false, "apps": [{"name": "mongodb", "image": "mongo:8.0", "when": ""}], "questions": [{"id": "size", "kind": "size", "label": "Volume (GiB)", "default": 10, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "nats", "name": "NATS", "version": 1, "summary": "A NATS 2.15 messaging server with JetStream (kept messages), for other apps in the stack.", "category": "building-blocks", "category_name": "Building blocks", "tested": "deployed", "community": "", "icon": "", "notes": "Other apps in the stack reach it as nats:4222. It has no password and isn't on a\nMicroCloud address, but any app on this cluster can reach it (as nats.<stack>), so use\nit only on a cluster whose apps you trust. JetStream keeps its streams on the volume.\n", "https": false, "apps": [{"name": "nats", "image": "nats:2.15-alpine", "when": ""}], "questions": [{"id": "size", "kind": "size", "label": "Volume (GiB)", "default": 5, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "postgresql", "name": "PostgreSQL", "version": 1, "summary": "A PostgreSQL 18 database on its own volume, for other apps in the stack.", "category": "building-blocks", "category_name": "Building blocks", "tested": "untried", "community": "", "icon": "postgresql.svg", "notes": "Other apps in the stack reach it as postgresql:5432. Its password is the stack secret\npostgresql-password (generated; use it from an app as a stack secret).\n", "https": false, "apps": [{"name": "postgresql", "image": "postgres:18", "when": ""}], "questions": [{"id": "database", "kind": "text", "label": "Database name", "default": "app", "required": true, "help": "", "when": "", "link": ""}, {"id": "user", "kind": "text", "label": "User", "default": "app", "required": true, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Volume (GiB)", "default": 10, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "rabbitmq", "name": "RabbitMQ", "version": 1, "summary": "A RabbitMQ 4.3 message broker for other apps in the stack, with its management page.", "category": "building-blocks", "category_name": "Building blocks", "tested": "deployed", "community": "", "icon": "rabbitmq.svg", "notes": "Other apps in the stack reach it as rabbitmq:5672, signed in as admin with the password\nyou give here (set on the first start only: change it later in the management page).\nIts management page is on port 15672, by host name or MicroCloud address.\n", "https": false, "apps": [{"name": "rabbitmq", "image": "rabbitmq:4.3-management-alpine", "when": ""}], "questions": [{"id": "password", "kind": "password", "label": "The admin password", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "host", "kind": "host", "label": "Host name for its management page (optional)", "default": null, "required": false, "help": "e.g. mq.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or its management page on a MicroCloud address (port 15672)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "size", "kind": "size", "label": "Volume (GiB)", "default": 5, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "valkey", "name": "Valkey", "version": 1, "summary": "Valkey 9 (Redis-compatible), with a password and its data kept on a volume.", "category": "building-blocks", "category_name": "Building blocks", "tested": "untried", "community": "", "icon": "valkey.svg", "notes": "Other apps in the stack reach it as valkey:6379, with the stack secret valkey-password\n(generated). Most apps that take Redis take Valkey.\n", "https": false, "apps": [{"name": "valkey", "image": "valkey/valkey:9", "when": ""}], "questions": [{"id": "size", "kind": "size", "label": "Volume (GiB)", "default": 2, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "ghost", "name": "Ghost", "version": 1, "summary": "Ghost 6, a website, blog and newsletter, with its own MySQL.", "category": "websites", "category_name": "Websites", "tested": "deployed", "community": "", "icon": "ghost.png", "notes": "Open /ghost on its address straight after deploying to make the owner account: until\nthen, anyone who reaches it can. Newsletters and staff invitations need email set up\nin Ghost's own settings; then turn on its new-device check too\n(security__staffDeviceVerification, Edit the app), which is off until mail works. The database password is a generated stack secret.\n", "https": false, "apps": [{"name": "ghost-db", "image": "mysql:8.4", "when": ""}, {"name": "ghost", "image": "ghost:6", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. blog.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 2368)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "size", "kind": "size", "label": "Its images and themes (GiB)", "default": 5, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "static-site", "name": "Static website", "version": 1, "summary": "A website of plain files (HTML, CSS, pictures) from a network share, served by nginx.", "category": "websites", "category_name": "Websites", "tested": "deployed", "community": "", "icon": "nginx.svg", "notes": "Choose the network share holding your site: its top level is the site's root, with\nindex.html there. It only reads the share (read-only is enough), and changes there\nshow at once. It serves files only, no PHP or other code, and never hidden files such\nas .git or .env (except .well-known/, for security.txt and app links).\n", "https": false, "apps": [{"name": "static-site", "image": "nginx:1.30", "when": ""}], "questions": [{"id": "site", "kind": "share", "label": "Your site's files (a network share)", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. www.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 80)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}], "hidden": false}, {"id": "umami", "name": "Umami", "version": 1, "summary": "Umami 3, privacy-friendly website statistics, with its own PostgreSQL.", "category": "websites", "category_name": "Websites", "tested": "deployed", "community": "", "icon": "umami.svg", "notes": "Sign in first as admin with the password umami, then change it at once. Add your\nwebsites in its settings and put its tracking script on their pages: the address they\nload it from must be reachable by your visitors. Passwords are generated stack secrets.\n", "https": false, "apps": [{"name": "umami-db", "image": "postgres:18", "when": ""}, {"name": "umami", "image": "ghcr.io/umami-software/umami:3.5.1", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. stats.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 3000)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}], "hidden": false}, {"id": "wordpress", "name": "WordPress", "version": 1, "summary": "WordPress 7 with its own MariaDB, by host name and/or on a MicroCloud address.", "category": "websites", "category_name": "Websites", "tested": "deployed", "community": "", "icon": "wordpress.svg", "notes": "Its first page sets up the site and its admin account. The database's passwords are\ngenerated stack secrets (wordpress-db-password, wordpress-db-root-password).\n", "https": false, "apps": [{"name": "wordpress-db", "image": "mariadb:11.8", "when": ""}, {"name": "wordpress", "image": "wordpress:7", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. blog.example.com, through the cluster's web address", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 80)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "size", "kind": "size", "label": "Its files (GiB)", "default": 10, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "bookstack", "name": "BookStack", "version": 1, "summary": "BookStack, a wiki for documentation organised as shelves, books and pages, with its own MariaDB.", "category": "productivity", "category_name": "Files and productivity", "tested": "deployed", "community": "linuxserver.io (BookStack publishes no image of its own)", "icon": "bookstack.svg", "notes": "Sign in first as admin@admin.com with the password \"password\", then change both at\nonce. Its address is part of its links: give the host name (or address) people will\nuse, and change it only with care. Passwords and its key are generated stack secrets.\n", "https": false, "apps": [{"name": "bookstack-db", "image": "mariadb:11.8", "when": ""}, {"name": "bookstack", "image": "lscr.io/linuxserver/bookstack:v26.12.1-ls306", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. wiki.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 80)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "tz", "kind": "text", "label": "Time zone", "default": "Etc/UTC", "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its uploads (GiB)", "default": 5, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "freshrss", "name": "FreshRSS", "version": 1, "summary": "FreshRSS, a news and blog feed reader, with apps for your phone.", "category": "productivity", "category_name": "Files and productivity", "tested": "deployed", "community": "", "icon": "freshrss.svg", "notes": "Open it straight after deploying: its first page sets it up and makes the admin\naccount, and until then anyone who reaches it can. It fetches feeds every 20 minutes.\nPhone apps connect through its API, which you turn on in its settings.\n", "https": false, "apps": [{"name": "freshrss", "image": "freshrss/freshrss:1.31.0", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. news.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 80)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "tz", "kind": "text", "label": "Time zone", "default": "Etc/UTC", "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its feeds and articles (GiB)", "default": 2, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "karakeep", "name": "Karakeep", "version": 1, "summary": "Karakeep, bookmarks, notes and pictures saved for later, with full-text search.", "category": "productivity", "category_name": "Files and productivity", "tested": "deployed", "community": "", "icon": "karakeep-dark.svg", "notes": "Make your account at once: the first becomes the admin, and anyone who reaches it\ncan sign up until you turn sign-ups off (Edit the app: DISABLE_SIGNUPS to true). It\nkeeps a copy of each page you save (through a headless Chrome in the stack) and\nsearches them. Phone apps and browser extensions connect to its address.\n", "https": false, "apps": [{"name": "karakeep-meili", "image": "getmeili/meilisearch:v1.60.2", "when": ""}, {"name": "karakeep-chrome", "image": "ghcr.io/karakeep-app/karakeep-chrome:159.0.8154.112-r1", "when": ""}, {"name": "karakeep", "image": "ghcr.io/karakeep-app/karakeep:0.36.0", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. keep.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 3000)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "size", "kind": "size", "label": "Its saved pages and pictures (GiB)", "default": 10, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "nextcloud", "name": "Nextcloud", "version": 1, "summary": "Nextcloud 35 with MariaDB and Valkey (files, calendars, contacts).", "category": "productivity", "category_name": "Files and productivity", "tested": "deployed", "community": "", "icon": "nextcloud.svg", "notes": "Its first start installs it, which takes a few minutes: the admin account is the one\nasked for here. Nextcloud upgrades one major version at a time (35, then 36): use\nUpdate image one step at a time. Database and Valkey passwords are generated stack\nsecrets.\n", "https": false, "apps": [{"name": "nextcloud-db", "image": "mariadb:11.8", "when": ""}, {"name": "nextcloud-valkey", "image": "valkey/valkey:9", "when": ""}, {"name": "nextcloud", "image": "nextcloud:35-apache", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. cloud.example.com, through the cluster's web address", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 80)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "admin_user", "kind": "text", "label": "Admin user", "default": "admin", "required": true, "help": "", "when": "", "link": ""}, {"id": "admin_password", "kind": "password", "label": "Admin password", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its files (GiB)", "default": 50, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "paperless", "name": "Paperless-ngx", "version": 1, "summary": "Paperless-ngx 3.5, scanned documents made searchable, with PostgreSQL and Valkey.", "category": "productivity", "category_name": "Files and productivity", "tested": "deployed", "community": "", "icon": "paperless-ngx.svg", "notes": "Documents are kept on its volume, or on a read-write network share. A share as its\nconsume folder takes in files dropped there (a scanner's folder, say). Office documents\nand email need Gotenberg and Tika (ticked below). Passwords other than the admin's are\ngenerated stack secrets.\n", "https": false, "apps": [{"name": "paperless-db", "image": "postgres:17", "when": ""}, {"name": "paperless-valkey", "image": "valkey/valkey:9", "when": ""}, {"name": "paperless-gotenberg", "image": "gotenberg/gotenberg:8", "when": "office"}, {"name": "paperless-tika", "image": "apache/tika:3.3.1.0", "when": "office"}, {"name": "paperless", "image": "ghcr.io/paperless-ngx/paperless-ngx:3.5", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. docs.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 8000)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "admin_user", "kind": "text", "label": "Admin user", "default": "admin", "required": true, "help": "", "when": "", "link": ""}, {"id": "admin_password", "kind": "password", "label": "Admin password", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its data (GiB)", "default": 20, "required": false, "help": "", "when": "", "link": ""}, {"id": "documents", "kind": "share", "label": "Documents on a network share (read-write; empty: its volume)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "consume", "kind": "share", "label": "A consume folder on a network share (read-write, optional)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "office", "kind": "bool", "label": "Office documents and email (Gotenberg and Tika)", "default": null, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "stirling-pdf", "name": "Stirling-PDF", "version": 1, "summary": "Stirling-PDF 3, merge, split, convert, compress and OCR PDFs in your browser.", "category": "productivity", "category_name": "Files and productivity", "tested": "deployed", "community": "", "icon": "stirling-pdf.svg", "notes": "Anyone who can reach it can use it: it keeps no documents (each is processed and\nhanded back), but keep it on your own network or behind a host name only your people\nknow. Converting office documents and OCR take a lot of CPU and memory.\n", "https": false, "apps": [{"name": "stirling-pdf", "image": "ghcr.io/stirling-tools/stirling-pdf:3.6.2", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. pdf.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 8080)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}], "hidden": false}, {"id": "syncthing", "name": "Syncthing", "version": 1, "summary": "Syncthing 2, keeps folders in sync between your computers, phones and the cluster.", "category": "productivity", "category_name": "Files and productivity", "tested": "deployed", "community": "", "icon": "syncthing.svg", "notes": "Open its web page straight after deploying and set its sign-in (it says so at the\ntop): until then, anyone who reaches it can see and change what you sync. It's plain\nhttp on its address, so turn on Use HTTPS for GUI in its settings too. Your\ndevices connect to its MicroCloud address on port 22000; local discovery doesn't\ncross the cluster's load balancer, so add it on each device by address. To sync onto\nyour NAS, choose a read-write network share: it's at /var/syncthing/share.\n", "https": false, "apps": [{"name": "syncthing", "image": "syncthing/syncthing:2.2", "when": ""}], "questions": [{"id": "address", "kind": "address", "label": "Its MicroCloud address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "share", "kind": "share", "label": "A network share to sync into (read-write; optional)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its settings and folders (GiB)", "default": 20, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "vikunja", "name": "Vikunja", "version": 1, "summary": "Vikunja 2, to-do lists and projects (lists, kanban, Gantt) for you or a team.", "category": "productivity", "category_name": "Files and productivity", "tested": "deployed", "community": "", "icon": "vikunja.svg", "notes": "Anyone who reaches it can make an account while sign-ups are on: make yours, then turn\nthem off (Edit the app: VIKUNJA_SERVICE_ENABLEREGISTRATION to false), or keep it on\nyour own network. Its signing key is a\ngenerated stack secret.\n", "https": false, "apps": [{"name": "vikunja", "image": "vikunja/vikunja:2.9.1", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. tasks.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 3456)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "signups", "kind": "bool", "label": "Anyone who reaches it may make an account", "default": true, "required": false, "help": "", "when": "", "link": ""}, {"id": "tz", "kind": "text", "label": "Time zone", "default": "Etc/UTC", "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its tasks and attachments (GiB)", "default": 5, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "actual-budget", "name": "Actual Budget", "version": 2, "summary": "Actual Budget, envelope budgeting for the household, synced between your devices.", "category": "home-life", "category_name": "Home life", "tested": "deployed", "community": "", "icon": "actual-budget.svg", "notes": "Needs a host name with HTTPS your browsers trust: its web app won't load over plain\nhttp. Open it straight after deploying to set its server password: until then, anyone\nwho reaches it can. Each device keeps a copy of your budgets and syncs through it.\n", "https": true, "apps": [{"name": "actual-budget", "image": "actualbudget/actual-server:26.12.0", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": true, "help": "e.g. budget.example.com", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its budgets (GiB)", "default": 2, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "grocy", "name": "Grocy", "version": 1, "summary": "Grocy 4, what's in the cupboards, shopping lists, chores and meal plans for the household.", "category": "home-life", "category_name": "Home life", "tested": "deployed", "community": "linuxserver.io (Grocy publishes no image of its own)", "icon": "grocy.svg", "notes": "Sign in first as admin with the password admin, then change it at once (top right,\nuser settings). Phones can use it in the browser, or with a Grocy app pointed at its\naddress.\n", "https": false, "apps": [{"name": "grocy", "image": "lscr.io/linuxserver/grocy:v4.8.0-ls355", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. grocy.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 80)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "tz", "kind": "text", "label": "Time zone", "default": "Etc/UTC", "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its data and pictures (GiB)", "default": 2, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "lubelogger", "name": "LubeLogger", "version": 1, "summary": "LubeLogger, a log of your vehicles' mileage, fuel, services and running costs.", "category": "home-life", "category_name": "Home life", "tested": "deployed", "community": "", "icon": "lubelogger.png", "notes": "Anyone who can open it can use it until you turn on its sign-in (Settings, then\nEnable Authentication) and make a password. Its sign-in keys aren't kept over a\nrestart, so you sign in again after one.\n", "https": false, "apps": [{"name": "lubelogger", "image": "ghcr.io/hargata/lubelogger:v1.7.5", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. garage.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 8080)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "size", "kind": "size", "label": "Its records and documents (GiB)", "default": 2, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "mealie", "name": "Mealie", "version": 1, "summary": "Mealie 3, recipes, meal plans and shopping lists for the household.", "category": "home-life", "category_name": "Home life", "tested": "deployed", "community": "", "icon": "mealie.svg", "notes": "Sign in first as changeme@example.com with the password MyPassword, then change both\nat once. It imports a recipe from a web page's address. Sign-ups are off: invite your\nhousehold from its settings.\n", "https": false, "apps": [{"name": "mealie", "image": "ghcr.io/mealie-recipes/mealie:v3.33.0", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. recipes.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 9000)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "tz", "kind": "text", "label": "Time zone", "default": "Etc/UTC", "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its recipes and pictures (GiB)", "default": 5, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "teslamate", "name": "TeslaMate", "version": 1, "summary": "TeslaMate 4, logs your Tesla's drives, charging, efficiency and battery health, with Grafana dashboards.", "category": "home-life", "category_name": "Home life", "tested": "untried", "community": "", "icon": "teslamate.svg", "notes": "TeslaMate's own page has no sign-in: anyone who reaches it sees where your car has\nbeen, and can change its settings. Keep it on your own network, on its MicroCloud\naddress, never forwarded from the internet. Sign in to Tesla on its page (port 4000)\nwith tokens from a token app. Its dashboards are Grafana, on a second address\n(port 3000): sign in as admin with the password you give here (set on its first\nstart: change it later in Grafana). Passwords and its encryption key are generated\nstack secrets.\n", "https": false, "apps": [{"name": "teslamate-db", "image": "postgres:18", "when": ""}, {"name": "teslamate", "image": "teslamate/teslamate:4.5.0", "when": ""}, {"name": "teslamate-grafana", "image": "teslamate/grafana:4.5.0", "when": ""}], "questions": [{"id": "address", "kind": "address", "label": "TeslaMate's MicroCloud address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "grafana_address", "kind": "address", "label": "Grafana's MicroCloud address (another one; empty for the next free)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "grafana_password", "kind": "password", "label": "Grafana's admin password", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "tz", "kind": "text", "label": "Time zone", "default": "Etc/UTC", "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its history (GiB)", "default": 10, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "traccar", "name": "Traccar", "version": 1, "summary": "Traccar 6, GPS tracking for your vehicles and phones, with trips, distances and mileage reports.", "category": "home-life", "category_name": "Home life", "tested": "deployed", "community": "", "icon": "traccar.svg", "notes": "Open it straight after deploying to make the first account, which becomes the admin:\nuntil then, anyone who reaches it can. Phones report with the Traccar Client app, to\nthis address on port 5055 (its page names it); cheap GPS trackers use other ports,\nadded by editing the app. It holds where your family's devices have been, over plain\nhttp on its address: give it a strong password, and keep it on your own network.\n", "https": false, "apps": [{"name": "traccar", "image": "traccar/traccar:6.18", "when": ""}], "questions": [{"id": "address", "kind": "address", "label": "Its MicroCloud address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its positions and reports (GiB)", "default": 10, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "audiobookshelf", "name": "Audiobookshelf", "version": 1, "summary": "Audiobookshelf 2, audiobooks and podcasts from a network share, with your place kept on every device.", "category": "media", "category_name": "Media", "tested": "deployed", "community": "", "icon": "audiobookshelf.svg", "notes": "Choose your audiobooks: one of the cluster's network shares (read-only is fine). Its\nfirst page creates the admin account; add a library from /audiobooks. Podcasts it\ndownloads need a share it can write to, or go on its own volume.\n", "https": false, "apps": [{"name": "audiobookshelf", "image": "ghcr.io/advplyr/audiobookshelf:2.39.0", "when": ""}], "questions": [{"id": "books", "kind": "share", "label": "Audiobooks (a network share)", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "podcasts", "kind": "share", "label": "Podcasts on a network share (read-write; optional)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. books.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 80)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "size", "kind": "size", "label": "Its settings, covers and progress (GiB)", "default": 5, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "calibre-web", "name": "Calibre-Web", "version": 1, "summary": "Calibre-Web, your Calibre e-book library in a browser, with downloads to e-readers.", "category": "media", "category_name": "Media", "tested": "deployed", "community": "linuxserver.io (Calibre-Web publishes no image of its own)", "icon": "calibre-web.svg", "notes": "Choose the network share holding your Calibre library (the folder with\nmetadata.db); read-write if you want to upload books. Sign in first as admin with the\npassword admin123, change it at once, then point it at /books.\n", "https": false, "apps": [{"name": "calibre-web", "image": "lscr.io/linuxserver/calibre-web:0.6.28", "when": ""}], "questions": [{"id": "books", "kind": "share", "label": "Your Calibre library (a network share)", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. books.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 8083)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "tz", "kind": "text", "label": "Time zone", "default": "Etc/UTC", "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its settings (GiB)", "default": 1, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "immich", "name": "Immich", "version": 1, "summary": "Immich 3, photos and videos, with machine learning, its own PostgreSQL and Valkey.", "category": "media", "category_name": "Media", "tested": "untried", "community": "", "icon": "immich.svg", "notes": "Heavy: machine learning wants 2 to 4 GiB of memory. Uploads go on a new volume, or on a\nread-write network share. Existing photos on a share can be added as an external\nlibrary (read-only, at /mnt/photos: add that path in Immich's admin settings). Its first\npage creates the admin account. Passwords are generated stack secrets.\n", "https": false, "apps": [{"name": "immich-db", "image": "ghcr.io/immich-app/postgres:14-vectorchord0.4.3-pgvectors0.2.0", "when": ""}, {"name": "immich-valkey", "image": "valkey/valkey:9", "when": ""}, {"name": "immich-ml", "image": "ghcr.io/immich-app/immich-machine-learning:v3", "when": ""}, {"name": "immich", "image": "ghcr.io/immich-app/immich-server:v3", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. photos.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 2283)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "library", "kind": "share", "label": "Uploads on a network share (read-write; empty: a new volume)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "A new volume for uploads, if not on a share (GiB)", "default": 50, "required": false, "help": "", "when": "", "link": ""}, {"id": "photos", "kind": "share", "label": "Existing photos, read-only (optional)", "default": null, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "jellyfin", "name": "Jellyfin", "version": 1, "summary": "Jellyfin 12, a free media server, reading your media from a network share.", "category": "media", "category_name": "Media", "tested": "deployed", "community": "", "icon": "jellyfin.svg", "notes": "Choose your media: one of the cluster's network shares (a cluster admin adds them once,\non the Volumes page; read-only is fine). It's at /media in Jellyfin. Its first page creates the admin account. No hardware transcoding (no GPU in\nthe cluster yet); DLNA and network discovery don't cross load balancers: connect by\nhost name or address.\n", "https": false, "apps": [{"name": "jellyfin", "image": "jellyfin/jellyfin:12", "when": ""}], "questions": [{"id": "media", "kind": "share", "label": "Media (a network share)", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. media.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 8096)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "size", "kind": "size", "label": "Its configuration and metadata (GiB)", "default": 10, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "navidrome", "name": "Navidrome", "version": 1, "summary": "Navidrome, your music collection from a network share, streamed to a browser or Subsonic apps.", "category": "media", "category_name": "Media", "tested": "deployed", "community": "", "icon": "navidrome.svg", "notes": "Choose your music: one of the cluster's network shares (read-only is fine). Its first\npage creates the admin account. Phone apps that speak Subsonic connect to the same\naddress.\n", "https": false, "apps": [{"name": "navidrome", "image": "deluan/navidrome:0.65.0", "when": ""}], "questions": [{"id": "music", "kind": "share", "label": "Music (a network share)", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. music.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 4533)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "size", "kind": "size", "label": "Its database and covers (GiB)", "default": 5, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "plex", "name": "Plex", "version": 1, "summary": "Plex Media Server, reading your media from a network share, on a MicroCloud address.", "category": "media", "category_name": "Media", "tested": "end-to-end", "community": "", "icon": "plex.svg", "notes": "Choose your media: one of the cluster's network shares (a cluster admin adds them once,\non the Volumes page; read-only is fine). Get a claim token at\nhttps://plex.tv/claim just before deploying: it expires after 4 minutes, and links the\nserver to your Plex account. Clients find it through plex.tv, at the address it's given\nhere (the form fills in the next free one). No hardware transcoding (no GPU yet).\n", "https": false, "apps": [{"name": "plex", "image": "plexinc/pms-docker:public", "when": ""}], "questions": [{"id": "media", "kind": "share", "label": "Media (a network share)", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "Its MicroCloud address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "claim", "kind": "password", "label": "Claim token from plex.tv/claim (optional)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "tz", "kind": "text", "label": "Time zone", "default": "Etc/UTC", "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its library data (GiB)", "default": 20, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "vinylflow", "name": "VinylFlow", "version": 2, "summary": "VinylFlow, splits a recording of a record side into tagged tracks, saved to your NAS.", "category": "media", "category_name": "Media", "tested": "untried", "community": "microcloud-ui's build (VinylFlow publishes no image)", "icon": "", "notes": "Upload a WAV or AIFF of a record side (or pick one from the import share); VinylFlow\nfinds the tracks, fetches the tracklist and cover from Discogs, and saves tagged FLAC,\nMP3 or AIFF in the albums share as \"Artist - Album/A1-Track.flac\". The albums share\nmust be read-write: SMB is easiest, with Read-only unticked and its user and group\nleft at 1000. For NFS, the NAS must let user 1000 write, or squash all users to one\nthat can. VinylFlow has no sign-in: anyone who reaches it can use it, write anywhere\nin the albums share and use your Discogs token. Keep it on your own network.\n", "https": false, "apps": [{"name": "vinylflow", "image": "ghcr.io/moon127/vinylflow:0.2.0-beta19", "when": ""}], "questions": [{"id": "albums", "kind": "share", "label": "Albums share (read-write: untick Read-only when adding it)", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "incoming", "kind": "share", "label": "Recordings to import (optional, a read-only share)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "token", "kind": "password", "label": "Discogs token (optional)", "default": null, "required": false, "help": "discogs.com → Settings → Developers → Generate new token; or leave empty and paste it on VinylFlow's first page", "when": "", "link": ""}, {"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "needs the cluster's web address set up; e.g. vinyl.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 8000)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "size", "kind": "size", "label": "Its settings and uploaded recordings (GiB)", "default": 20, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "code-server", "name": "code-server", "version": 1, "summary": "code-server 4, Visual Studio Code in your browser, with a terminal, on its own volume.", "category": "developer", "category_name": "Developer tools", "tested": "deployed", "community": "", "icon": "code-server.png", "notes": "Signed in with the password you give here. Anyone who signs in gets a terminal in the\napp, and its files: keep it behind a host name with HTTPS, and never share the\npassword. Your projects live in /home/coder, on its volume.\n", "https": false, "apps": [{"name": "code-server", "image": "codercom/code-server:4.151.0", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. code.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 8080; plain http: the password travels unencrypted)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "password", "kind": "password", "label": "Its password", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Your projects (GiB)", "default": 10, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "registry", "name": "Container registry", "version": 1, "summary": "A private container registry (CNCF Distribution 3) for your own images, behind a user name and password.", "category": "developer", "category_name": "Developer tools", "tested": "deployed", "community": "", "icon": "distribution.svg", "notes": "Push and pull with the user name and password you give here (the password is kept\nonly as a hash, in its write-only secret values). Docker and Podman want HTTPS: give it a host name with HTTPS they\ntrust. On a MicroCloud address it's plain http, and each client must be told to allow\nit (an \"insecure registry\"). Deleting images doesn't free space until a garbage\ncollection is run from a shell in its pod.\n", "https": false, "apps": [{"name": "registry", "image": "registry:3", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. registry.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 5000; plain http: clients must allow it as insecure)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "user", "kind": "text", "label": "User name", "default": "admin", "required": true, "help": "", "when": "", "link": ""}, {"id": "password", "kind": "password", "label": "Password", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its images (GiB)", "default": 50, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "forgejo", "name": "Forgejo", "version": 1, "summary": "Forgejo 15 (LTS), Git hosting, with its own PostgreSQL; Git over HTTPS and SSH.", "category": "developer", "category_name": "Developer tools", "tested": "untried", "community": "", "icon": "forgejo.svg", "notes": "Its first page finishes the setup (the database is filled in already) and creates the\nadmin account. Git over SSH needs a MicroCloud address (port 22). The database password\nis a generated stack secret.\n", "https": false, "apps": [{"name": "forgejo-db", "image": "postgres:17", "when": ""}, {"name": "forgejo", "image": "codeberg.org/forgejo/forgejo:15", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. git.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 3000)", "default": null, "required": false, "help": "and SSH on port 22", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "size", "kind": "size", "label": "Repositories (GiB)", "default": 20, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "jupyterlab", "name": "JupyterLab", "version": 1, "summary": "JupyterLab 4 with Python's scientific libraries, for notebooks in your browser.", "category": "developer", "category_name": "Developer tools", "tested": "deployed", "community": "", "icon": "jupyter.svg", "notes": "Sign in with the token you give here. Anyone who signs in can run any code in the app,\nwith a terminal: give it a host name with HTTPS, and share the token only with people\nyou'd trust with that. Your notebooks are kept in work/, on its volume; the rest of\nthe home folder is lost when the app restarts.\n", "https": false, "apps": [{"name": "jupyterlab", "image": "quay.io/jupyter/scipy-notebook:lab-4.7.0", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. notebooks.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 8888; plain http: the token travels unencrypted)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "token", "kind": "password", "label": "Its sign-in token (a long password)", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Your notebooks (GiB)", "default": 10, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "n8n", "name": "n8n", "version": 1, "summary": "n8n 2, workflow automation that connects your apps and services, on its own volume.", "category": "developer", "category_name": "Developer tools", "tested": "deployed", "community": "", "icon": "n8n.svg", "notes": "Open it straight after deploying to make the owner account: until then, anyone who\nreaches it can. Its workflows can run code (the Code node) and reach anything the\ncluster can: share it only with people you'd trust with that. Webhooks from outside\nneed a host name the senders can reach. Its encryption key (for stored credentials) is\na generated stack secret: keep the stack's secrets if you redeploy.\n", "https": false, "apps": [{"name": "n8n", "image": "n8nio/n8n:2.50.17", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. automate.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 5678; set it up at once: its first visitor owns it)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "tz", "kind": "text", "label": "Time zone", "default": "Etc/UTC", "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its workflows and data (GiB)", "default": 5, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "gatus", "name": "Gatus", "version": 1, "summary": "Gatus 5, a status page that checks your sites and services, configured in one file.", "category": "monitoring", "category_name": "Monitoring", "tested": "deployed", "community": "", "icon": "gatus.svg", "notes": "It starts by watching one address; add the rest by editing the app's config file\n(Edit the app, Config files: /config/config.yaml), as Gatus's own docs show. Its\nhistory is kept on its volume. The status page has no sign-in: anyone who reaches it\nsees what you watch.\n", "https": false, "apps": [{"name": "gatus", "image": "twinproduction/gatus:v5.38.0", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. status.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 8080)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "watch", "kind": "text", "label": "An address to watch first", "default": "https://example.org", "required": true, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its history (GiB)", "default": 1, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "grafana", "name": "Grafana", "version": 1, "summary": "Grafana 13, dashboards for your own data sources (Prometheus, databases, and more).", "category": "monitoring", "category_name": "Monitoring", "tested": "deployed", "community": "", "icon": "grafana.svg", "notes": "Sign in as admin with the password you give here. It's set on the first start only:\nchange it later in Grafana itself. Add your data sources in its\nsettings; PostgreSQL or MariaDB in the same stack are reached by their app names.\nmicrocloud-ui's own charts don't need it.\n", "https": false, "apps": [{"name": "grafana", "image": "grafana/grafana:13.3", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. dashboards.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 3000)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "admin_password", "kind": "password", "label": "Admin password", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its dashboards and settings (GiB)", "default": 2, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "healthchecks", "name": "Healthchecks", "version": 1, "summary": "Healthchecks 5, alerts you when your backups, cron jobs and scripts stop checking in.", "category": "monitoring", "category_name": "Monitoring", "tested": "deployed", "community": "", "icon": "healthchecks.svg", "notes": "Make your account from a shell in its pod: /opt/healthchecks/manage.py\ncreatesuperuser, then sign in with that email and password. Sign-ups are off (they\nemail a link, which needs its EMAIL_* settings). Your scripts ping its address when\nthey run; it alerts you when one misses. Its signing key is a generated stack secret.\n", "https": false, "apps": [{"name": "healthchecks", "image": "healthchecks/healthchecks:v5.1", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. checks.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 8000)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "size", "kind": "size", "label": "Its data (GiB)", "default": 1, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "ntfy", "name": "ntfy", "version": 1, "summary": "ntfy 2, push notifications to your phone from scripts, apps and microcloud-ui's own alerts.", "category": "monitoring", "category_name": "Monitoring", "tested": "deployed", "community": "", "icon": "ntfy.svg", "notes": "Phones subscribe to a topic with the ntfy app, pointed at this server. Tick \"Only\nsigned-in users\" to keep strangers from reading or sending: then add users from a\nshell in its pod (ntfy user add --role=admin <name>). microcloud-ui can send its\nalerts here: a cluster channel on Settings, Notifications (with a user's access token\nwhen it's private).\n", "https": false, "apps": [{"name": "ntfy", "image": "binwiederhier/ntfy:v2", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. ntfy.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 80)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "private", "kind": "bool", "label": "Only signed-in users may read or send", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its message cache and attachments (GiB)", "default": 2, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "prometheus", "name": "Prometheus", "version": 1, "summary": "Prometheus 3, metrics collected from your own exporters and apps, kept for a month.", "category": "monitoring", "category_name": "Monitoring", "tested": "deployed", "community": "", "icon": "prometheus.svg", "notes": "It starts by collecting its own metrics; add your exporters by editing the app's\nconfig file (Edit the app, Config files: /etc/prometheus/prometheus.yml). It has no\nsign-in: keep it on your own network. Grafana in the same stack reaches it as\nhttp://prometheus:9090. microcloud-ui's own charts don't need it.\n", "https": false, "apps": [{"name": "prometheus", "image": "prom/prometheus:v3.17.0", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. metrics.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 9090)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "retention", "kind": "text", "label": "How long to keep metrics (e.g. 30d)", "default": "30d", "required": true, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its metrics (GiB)", "default": 20, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "uptime-kuma", "name": "Uptime Kuma", "version": 1, "summary": "Uptime Kuma 2, a status page and monitor, on its own volume.", "category": "monitoring", "category_name": "Monitoring", "tested": "deployed", "community": "", "icon": "uptime-kuma.svg", "notes": "Its first page creates the admin account.\n", "https": false, "apps": [{"name": "uptime-kuma", "image": "louislam/uptime-kuma:2", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. status.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 3001)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "size", "kind": "size", "label": "Its data (GiB)", "default": 2, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "authentik", "name": "Authentik", "version": 1, "summary": "Authentik 2026, single sign-on and user management for your apps (OpenID Connect, SAML, LDAP).", "category": "security", "category_name": "Security and sign-in", "tested": "untried", "community": "", "icon": "authentik.svg", "notes": "Needs a host name with HTTPS your browsers trust. Sign in as akadmin with the password\nyou give here (set on its first start, so nobody can claim it before you). Then add\nyour apps as Applications with their\nproviders. microcloud-ui itself can sign in through it (Settings, Sign-in). Uploaded\nicons and custom templates aren't kept over a restart. Passwords are generated stack\nsecrets.\n", "https": true, "apps": [{"name": "authentik-db", "image": "postgres:18", "when": ""}, {"name": "authentik-worker", "image": "ghcr.io/goauthentik/server:2026.11.1", "when": ""}, {"name": "authentik", "image": "ghcr.io/goauthentik/server:2026.11.1", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": true, "help": "e.g. auth.example.com", "when": "", "link": ""}, {"id": "admin_password", "kind": "password", "label": "The akadmin account's password", "default": null, "required": true, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "keycloak", "name": "Keycloak", "version": 1, "summary": "Keycloak 26, single sign-on for your apps (OpenID Connect and SAML), with its own PostgreSQL.", "category": "security", "category_name": "Security and sign-in", "tested": "untried", "community": "", "icon": "keycloak.svg", "notes": "Needs a host name with HTTPS your browsers trust. Sign in to its admin console as\nadmin with the password you give here, then make a realm for your apps (leave\n\"master\" for administration). The admin account is a temporary one: make a permanent\nadmin, then delete it; changing its password by editing the app does nothing.\nmicrocloud-ui itself can sign in through it (Settings, Sign-in): Keycloak marks\nemail addresses unverified by default, so a rule by email domain refuses everyone\nuntil you mark them verified. The first start takes a minute or two.\n", "https": true, "apps": [{"name": "keycloak-db", "image": "postgres:18", "when": ""}, {"name": "keycloak", "image": "quay.io/keycloak/keycloak:26.8", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": true, "help": "e.g. sso.example.com", "when": "", "link": ""}, {"id": "admin_password", "kind": "password", "label": "Admin password", "default": null, "required": true, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "pocket-id", "name": "Pocket ID", "version": 1, "summary": "Pocket ID 2, simple single sign-on with passkeys (OpenID Connect) for your apps.", "category": "security", "category_name": "Security and sign-in", "tested": "untried", "community": "", "icon": "pocket-id.svg", "notes": "Needs a host name with HTTPS your browsers trust: passkeys work only there. Open\n/setup straight after deploying to make the admin account and its passkey: until\nthen, anyone who reaches it can. microcloud-ui itself can sign in through it\n(Settings, Sign-in).\n", "https": true, "apps": [{"name": "pocket-id", "image": "ghcr.io/pocket-id/pocket-id:v2.5.0", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": true, "help": "e.g. id.example.com", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its users and keys (GiB)", "default": 1, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "vaultwarden", "name": "Vaultwarden", "version": 1, "summary": "Vaultwarden, a Bitwarden-compatible password manager; needs a host name with HTTPS.", "category": "security", "category_name": "Security and sign-in", "tested": "untried", "community": "", "icon": "vaultwarden.svg", "notes": "Bitwarden apps and the web vault need HTTPS with a certificate the devices trust: Let's\nEncrypt, or the cluster's CA installed on them. Accounts can be made by anyone until\nyou set SIGNUPS_ALLOWED to false (Edit the app) once yours exist.\n", "https": true, "apps": [{"name": "vaultwarden", "image": "vaultwarden/server:1.37.5", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": true, "help": "e.g. vault.example.com", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its data (GiB)", "default": 2, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "matrix", "name": "Matrix (Synapse and Element)", "version": 1, "summary": "Matrix chat of your own, Synapse with the Element web app, for a family or a team.", "category": "communication", "category_name": "Communication", "tested": "untried", "community": "", "icon": "element.svg", "notes": "Needs two host names with HTTPS your browsers trust: one for the server (its address\nin user names, @you:<server name>) and one for Element, the web app. Nobody can sign\nup: make accounts from a shell in the synapse pod with register_new_matrix_user -c\n/data/homeserver.yaml http://localhost:8008. Talking to other Matrix servers\n(federation) needs more set up than this. Its settings are /data/homeserver.yaml, made\non the first start; chat is kept on its volume.\n", "https": true, "apps": [{"name": "synapse", "image": "matrixdotorg/synapse:v1.167.1", "when": ""}, {"name": "element", "image": "vectorim/element-web:v1.12.38", "when": ""}], "questions": [{"id": "server", "kind": "host", "label": "The server's host name (its users are @name:this)", "default": null, "required": true, "help": "e.g. matrix.example.com", "when": "", "link": ""}, {"id": "web", "kind": "host", "label": "Element's host name", "default": null, "required": true, "help": "e.g. chat.example.com", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its chat and media (GiB)", "default": 20, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "mattermost", "name": "Mattermost", "version": 1, "summary": "Mattermost 11 (Team Edition), team chat with channels and threads, with its own PostgreSQL.", "category": "communication", "category_name": "Communication", "tested": "deployed", "community": "", "icon": "mattermost.svg", "notes": "Open it straight after deploying to make the first account, which becomes the system\nadmin: until then, anyone who reaches it can. Its settings are kept in its database.\nPhone and desktop apps connect to the same address; push notifications to phones go\nthrough Mattermost's own service (System Console, Push Notifications). The database\npassword is a generated stack secret.\n", "https": false, "apps": [{"name": "mattermost-db", "image": "postgres:18", "when": ""}, {"name": "mattermost", "image": "mattermost/mattermost-team-edition:11.11", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. chat.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 8065)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "size", "kind": "size", "label": "Its files and attachments (GiB)", "default": 20, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "adguard-home", "name": "AdGuard Home", "version": 1, "summary": "AdGuard Home 1.0, a DNS server that blocks ads and trackers for your whole network.", "category": "network", "category_name": "Network", "tested": "deployed", "community": "", "icon": "adguard-home.svg", "notes": "It answers DNS on port 53 (UDP and TCP) at its MicroCloud address. Set it up straight\nafter deploying: until then, anyone on your network who opens the setup page can make\nthe admin account. Open http://<address>:3000: keep its DNS on port 53, and put the admin page on\nport 80; the setup makes the admin account. Then point your router's DHCP (or a\ndevice) at the address for DNS. It sees every query as coming from one of the\ncluster's nodes, not from each device, so per-device statistics and rules don't work.\nIt answers anyone who reaches its address: never put it on one the internet can reach.\n", "https": false, "apps": [{"name": "adguard-home", "image": "adguard/adguardhome:v1.0.3", "when": ""}], "questions": [{"id": "address", "kind": "address", "label": "Its MicroCloud address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its settings and query log (GiB)", "default": 2, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "pi-hole", "name": "Pi-hole", "version": 1, "summary": "Pi-hole, a DNS server that blocks ads and trackers for your whole network.", "category": "network", "category_name": "Network", "tested": "deployed", "community": "", "icon": "pi-hole.svg", "notes": "It answers DNS on port 53 (UDP and TCP) at its MicroCloud address; its admin page is\nhttp://<address>/admin, with the password you give here. It sees every query as coming\nfrom one of the cluster's nodes, not from each device, so per-device statistics and\nrules don't work, and its rate limit is off. It answers anyone who reaches its address:\nnever put it on one the internet can reach. Try it on one device before your router.\n", "https": false, "apps": [{"name": "pi-hole", "image": "pihole/pihole:2026.12.0", "when": ""}], "questions": [{"id": "address", "kind": "address", "label": "Its MicroCloud address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "password", "kind": "password", "label": "The admin page's password", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "tz", "kind": "text", "label": "Time zone", "default": "Etc/UTC", "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its settings and query log (GiB)", "default": 2, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "unbound", "name": "Unbound", "version": 1, "summary": "Unbound, a private DNS resolver that asks the internet's root servers itself, not your provider.", "category": "network", "category_name": "Network", "tested": "deployed", "community": "klutchell (not NLnet Labs)", "icon": "unbound.svg", "notes": "It answers DNS on port 53 at its MicroCloud address, to anyone who reaches it: never\nput it on an address the internet can reach. Point\nPi-hole or AdGuard Home at it as their upstream server (in the same stack:\nunbound:53), or your devices straight at it.\n", "https": false, "apps": [{"name": "unbound", "image": "klutchell/unbound:1.26.3", "when": ""}], "questions": [{"id": "address", "kind": "address", "label": "Its MicroCloud address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "esphome", "name": "ESPHome", "version": 1, "summary": "ESPHome's dashboard, to build and update firmware for your ESP32 and ESP8266 devices.", "category": "home-automation", "category_name": "Home automation", "tested": "deployed", "community": "", "icon": "esphome.svg", "notes": "Sign in with admin and the password you give here. It finds devices by pinging them\n(network discovery doesn't cross the cluster's load balancer), and updates them over\nthe network; a device's first flash is over USB from your own computer. Building\nfirmware takes a lot of CPU and memory for a minute or two.\n", "https": false, "apps": [{"name": "esphome", "image": "esphome/esphome:2026.12.2", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. esphome.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 6052)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "password", "kind": "password", "label": "The dashboard's password", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its device configs and builds (GiB)", "default": 5, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "evcc", "name": "evcc", "version": 1, "summary": "evcc, charges your electric car from solar surplus or cheap tariffs, and logs each session.", "category": "home-automation", "category_name": "Home automation", "tested": "deployed", "community": "", "icon": "evcc.svg", "notes": "Open it straight after deploying to set its admin password: until then, anyone who\nreaches it can. Then add your charger, meters and car in its own setup pages. It\nreaches them over your network by their addresses (it can't discover them through the\ncluster's load balancer).\n", "https": false, "apps": [{"name": "evcc", "image": "evcc/evcc:0.321.1", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. charging.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 7070)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "size", "kind": "size", "label": "Its settings and history (GiB)", "default": 1, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "mosquitto", "name": "Mosquitto", "version": 1, "summary": "Eclipse Mosquitto 2, an MQTT broker for your home automation devices.", "category": "home-automation", "category_name": "Home automation", "tested": "deployed", "community": "", "icon": "mosquitto.svg", "notes": "Devices connect to its MicroCloud address on port 1883. It takes connections without\na password (Mosquitto's own no-authentication setup) and keeps no messages over a\nrestart: keep it on your own network, never forward it from the internet. Other apps in\nthe stack reach it as mosquitto:1883.\n", "https": false, "apps": [{"name": "mosquitto", "image": "eclipse-mosquitto:2", "when": ""}], "questions": [{"id": "address", "kind": "address", "label": "Its MicroCloud address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "node-red", "name": "Node-RED", "version": 1, "summary": "Node-RED 4, flow-based automation for your devices and services, its editor behind a password.", "category": "home-automation", "category_name": "Home automation", "tested": "deployed", "community": "", "icon": "node-red.svg", "notes": "Sign in to its editor as admin with the password you give here (kept only as a hash,\nin its write-only secret values). Its flows can run code (the function node) and reach\nanything the cluster can: share the password only with people you'd trust with that.\nMosquitto in the same stack is reached as mosquitto:1883.\n", "https": false, "apps": [{"name": "node-red", "image": "nodered/node-red:4.1.20-22", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. flows.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 1880; plain http: the password travels unencrypted)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "password", "kind": "password", "label": "The editor's password", "default": null, "required": true, "help": "", "when": "", "link": ""}, {"id": "tz", "kind": "text", "label": "Time zone", "default": "Etc/UTC", "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its flows and add-ons (GiB)", "default": 2, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "zigbee2mqtt", "name": "Zigbee2MQTT", "version": 1, "summary": "Zigbee2MQTT 2, your Zigbee devices on MQTT, through a network Zigbee coordinator.", "category": "home-automation", "category_name": "Home automation", "tested": "deployed", "community": "", "icon": "zigbee2mqtt.svg", "notes": "Needs a Zigbee coordinator on your network (one with Ethernet or Wi-Fi, such as an\nSLZB-06), as the cluster has no USB, and an MQTT broker (Mosquitto in the same stack\nis mosquitto:1883). Its first page walks you through both: open it straight after\ndeploying. Its web page has no sign-in until you set one (an auth token in its\nsettings): until then, anyone who reaches it can change your devices.\n", "https": false, "apps": [{"name": "zigbee2mqtt", "image": "koenkk/zigbee2mqtt:2.14.4", "when": ""}], "questions": [{"id": "host", "kind": "host", "label": "Host name", "default": null, "required": false, "help": "e.g. zigbee.example.com", "when": "", "link": ""}, {"id": "public", "kind": "bool", "label": "Or, without a host name, on a MicroCloud address (port 8080)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "address", "kind": "address", "label": "The address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "public", "link": ""}, {"id": "tz", "kind": "text", "label": "Time zone", "default": "Etc/UTC", "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its settings and device list (GiB)", "default": 1, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "factorio", "name": "Factorio", "version": 1, "summary": "A Factorio 2.1 headless server on a MicroCloud address, its map made on the first start.", "category": "games", "category_name": "Games", "tested": "deployed", "community": "factoriotools (not Wube)", "icon": "factorio.png", "notes": "Players connect to its address on UDP port 34197, with their own copy of the game (the\nserver itself is free). It makes a new map on its first start; to bring a save, copy it\ninto saves/ on its volume and name it with SAVE_NAME (and LOAD_LATEST_SAVE false) by\nediting the app: the guide says how. Its server settings are in config/.\n", "https": false, "apps": [{"name": "factorio", "image": "factoriotools/factorio:2.1.28", "when": ""}], "questions": [{"id": "address", "kind": "address", "label": "Its MicroCloud address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its saves and mods (GiB)", "default": 5, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "minecraft-bedrock", "name": "Minecraft Bedrock", "version": 2, "summary": "A Minecraft Bedrock Edition server on a MicroCloud address, new or started from an existing server's world.", "category": "games", "category_name": "Games", "tested": "deployed", "community": "itzg (not Mojang or Microsoft)", "icon": "minecraft.svg", "notes": "It downloads Mojang's Bedrock server on every start (the latest release), so the\nserver keeps up with players' devices. Players connect to its address on port 19132.\nTo bring an existing server, put its files (worlds, server.properties, allowlist.json,\npermissions.json) in a folder on a network share and choose it below: they're copied\ninto the new volume once, before the first start. The answers below still set the\nserver's name, world name, game mode, difficulty and most players: give your old\nserver's. Add the share at that folder itself (its path on the Volumes page): its\ntop level is what's copied.\n", "https": false, "apps": [{"name": "minecraft-bedrock", "image": "itzg/minecraft-bedrock-server:2026.12.1", "when": ""}], "questions": [{"id": "eula", "kind": "agree", "label": "I accept the Minecraft End User License Agreement", "default": null, "required": false, "help": "Running the server means accepting it.", "when": "", "link": "https://www.minecraft.net/en-us/eula"}, {"id": "address", "kind": "address", "label": "Its MicroCloud address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "world", "kind": "share", "label": "Start from an existing server's files (a network share)", "default": null, "required": false, "help": "copied in once; the share isn't changed", "when": "", "link": ""}, {"id": "server_name", "kind": "text", "label": "Server name", "default": "Minecraft on MicroCloud", "required": true, "help": "", "when": "", "link": ""}, {"id": "level_name", "kind": "text", "label": "World name (the folder under worlds/)", "default": "Bedrock level", "required": true, "help": "", "when": "", "link": ""}, {"id": "gamemode", "kind": "text", "label": "Game mode (survival, creative or adventure)", "default": "survival", "required": true, "help": "", "when": "", "link": ""}, {"id": "difficulty", "kind": "text", "label": "Difficulty (peaceful, easy, normal or hard)", "default": "easy", "required": true, "help": "", "when": "", "link": ""}, {"id": "max_players", "kind": "text", "label": "Most players at once", "default": "10", "required": true, "help": "", "when": "", "link": ""}, {"id": "allow", "kind": "bool", "label": "Only players on an allow list may join", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "players", "kind": "text", "label": "Players allowed (gamertag:XUID, comma-separated; or your copied allowlist.json)", "default": null, "required": false, "help": "", "when": "allow", "link": ""}, {"id": "tz", "kind": "text", "label": "Time zone", "default": "Etc/UTC", "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its worlds and settings (GiB)", "default": 10, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}, {"id": "minecraft-java", "name": "Minecraft Java", "version": 1, "summary": "A Minecraft Java Edition server on a MicroCloud address, new or started from an existing server's world.", "category": "games", "category_name": "Games", "tested": "deployed", "community": "itzg (not Mojang or Microsoft)", "icon": "minecraft.svg", "notes": "It downloads Mojang's Java server on every start (the latest release). Players connect\nto its address on port 25565. To bring an existing server, put its files (the world\nfolder, server.properties, ops.json, whitelist.json) in a folder on a network share and\nchoose it below: they're copied into the new volume once, before the first start. Add\nthe share at that folder itself: its top level is what's copied. The answers below\nstill set the world name, game mode, difficulty and most players: give your old\nserver's. The node needs memory for the Java heap below, plus about 1 GiB.\n", "https": false, "apps": [{"name": "minecraft-java", "image": "itzg/minecraft-server:2026.12.0", "when": ""}], "questions": [{"id": "eula", "kind": "agree", "label": "I accept the Minecraft End User License Agreement", "default": null, "required": false, "help": "Running the server means accepting it.", "when": "", "link": "https://www.minecraft.net/en-us/eula"}, {"id": "address", "kind": "address", "label": "Its MicroCloud address (empty for the next free one)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "world", "kind": "share", "label": "Start from an existing server's files (a network share)", "default": null, "required": false, "help": "copied in once; the share isn't changed", "when": "", "link": ""}, {"id": "motd", "kind": "text", "label": "Server description", "default": "A Minecraft server on MicroCloud", "required": true, "help": "", "when": "", "link": ""}, {"id": "level", "kind": "text", "label": "World name (its folder)", "default": "world", "required": true, "help": "", "when": "", "link": ""}, {"id": "mode", "kind": "text", "label": "Game mode (survival, creative, adventure or spectator)", "default": "survival", "required": true, "help": "", "when": "", "link": ""}, {"id": "difficulty", "kind": "text", "label": "Difficulty (peaceful, easy, normal or hard)", "default": "easy", "required": true, "help": "", "when": "", "link": ""}, {"id": "max_players", "kind": "text", "label": "Most players at once", "default": "10", "required": true, "help": "", "when": "", "link": ""}, {"id": "whitelist", "kind": "text", "label": "Only these players may join (names, comma-separated; empty: anyone)", "default": null, "required": false, "help": "", "when": "", "link": ""}, {"id": "memory", "kind": "text", "label": "Java heap (e.g. 2G)", "default": "2G", "required": true, "help": "", "when": "", "link": ""}, {"id": "tz", "kind": "text", "label": "Time zone", "default": "Etc/UTC", "required": false, "help": "", "when": "", "link": ""}, {"id": "size", "kind": "size", "label": "Its worlds and settings (GiB)", "default": 10, "required": false, "help": "", "when": "", "link": ""}], "hidden": false}],
  "/api/kubernetes/projects/lab/storage": {
    claims: [
      { namespace: "shop", name: "data-db-0", managed: true, class: "local", access: ["ReadWriteOnce"], phase: "Bound", size_gib: 20, capacity_gib: 20, growing: false, error: "", used_by: ["db"], volume: "csi-4f1c2a9e0b7d4e6a8c3f5b1d2e9a7c40" , size_bytes: 21474836480, used_bytes: 14066017894, used_pct: 65.5, mounted: true },
      { namespace: "shop", name: "data-db-1", managed: true, class: "local", access: ["ReadWriteOnce"], phase: "Bound", size_gib: 20, capacity_gib: 20, growing: false, error: "", used_by: ["db"], volume: "csi-7a2e9c41d3b84f0e9d6a1c5b8e2f3a71" , size_bytes: 21474836480, used_bytes: 13958643712, used_pct: 65.0, mounted: true },
      { namespace: "shop", name: "data-db-2", managed: true, class: "local", access: ["ReadWriteOnce"], phase: "Bound", size_gib: 20, capacity_gib: 20, growing: false, error: "", used_by: ["db"], volume: "csi-9c5b1e7a2d4f4c8b8a3e6d0f1b2c7e95" , size_bytes: 21474836480, used_bytes: 19542101196, used_pct: 91.0, mounted: true },
      { namespace: "wiki", name: "wiki-data", managed: true, class: "ceph", access: ["ReadWriteOnce"], phase: "Bound", size_gib: 5, capacity_gib: 5, growing: false, error: "", used_by: ["wiki"], volume: "csi-2b8d4f6a1c3e4a5b9d7f0e2c4a6b8d13" , size_bytes: 5368709120, used_bytes: 3865470566, used_pct: 72.0, mounted: true },
      { namespace: "media", name: "films", managed: true, class: "", access: ["ReadOnlyMany"], phase: "Bound", size_gib: 1024, capacity_gib: 1024, growing: false, error: "", used_by: ["jellyfin", "plex"], volume: "", share: "nfs", source: "nas.home.example.com:/volume1/films (read-only)", cluster_share: "films" },
      { namespace: "media", name: "music", managed: true, class: "", access: ["ReadOnlyMany"], phase: "Bound", size_gib: 1024, capacity_gib: 1024, growing: false, error: "", used_by: ["jellyfin"], volume: "", share: "smb", source: "//192.0.2.40/music (read-only)", cluster_share: "music" },
      { namespace: "wiki", name: "wiki-data-restored", managed: true, class: "ceph", access: ["ReadWriteOnce"], phase: "Bound", size_gib: 5, capacity_gib: 5, growing: false, error: "", used_by: [], volume: "csi-5e7a9c1b3d5f4e6a8c0b2d4f6a8c0e27" , size_bytes: 5368709120, used_bytes: null, used_pct: null, mounted: false },
    ],
    snapshots: [
      { namespace: "wiki", name: "wiki-data-before-upgrade", managed: true, deleting: false, claim: "wiki-data", ready: true, size_gib: 5, created: "2026-11-30T09:12:00Z", error: "" },
      { namespace: "shop", name: "data-db-0-20261130-1015", managed: true, deleting: false, claim: "data-db-0", ready: false, size_gib: 0, created: "", error: "" },
    ],
    snapshots_supported: true,
  },
  // the cluster's network shares (K5c part 3)
  "/api/kubernetes/projects/lab/shares": [
    { name: "films", kind: "nfs", server: "nas.home.example.com", path: "/volume1/films", source: "nas.home.example.com:/volume1/films", read_only: true, nfs_version: "4.1", uid: 1000, gid: 1000, username: "", domain: "", password_set: false, stacks: ["media"] },
    { name: "music", kind: "smb", server: "192.0.2.40", path: "music", source: "//192.0.2.40/music", read_only: true, nfs_version: "4.1", uid: 1000, gid: 1000, username: "k3s-media", domain: "", password_set: true, stacks: ["media"] },
    { name: "old-minecraft", kind: "smb", server: "192.0.2.40", path: "games/minecraft", source: "//192.0.2.40/games/minecraft", read_only: true, nfs_version: "4.1", uid: 1000, gid: 1000, username: "k3s-games", domain: "", password_set: true, stacks: [] },
    { name: "photos", kind: "smb", server: "192.0.2.40", path: "photos", source: "//192.0.2.40/photos", read_only: false, nfs_version: "4.1", uid: 1000, gid: 1000, username: "k3s-photos", domain: "", password_set: true, stacks: [] },
  ],
  "/api/kubernetes/projects/lab/certificates": [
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
  "/api/kubernetes/projects/lab/addresses": {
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
  "/api/kubernetes/projects/lab/compose": COMPOSE,
  // a shell in one of web's pods (D112): the terminal then gets DEMO_SHELL
  "/api/kubernetes/projects/lab/apps/shop/web/pods/web-5c9f8d7b6d-q4xzt/shell": { id: "demo-shell", kind: "pod-shell", container: "web" },
};

/** What the demo's pod shell shows: a look round the shop's container. */
export const DEMO_SHELL = [
  "/app $ df -h /data",
  "Filesystem                Size      Used Available Use% Mounted on",
  "/dev/rbd0                 9.8G      8.8G      1.0G  90% /data",
  "/app $ ps",
  "PID   USER     TIME  COMMAND",
  "    1 app       0:42 /app/shop --listen :8080",
  "   41 app       0:00 sh",
  "   47 app       0:00 ps",
  "/app $ wget -qO- localhost:8080/healthz",
  "ok",
  "/app $ ",
].join("\r\n");

// the node VMs' metrics (K5j): 4 CPU, 8 GiB, a 50 GiB root disk each, as the cluster says;
// only for queries in its project, so the core pages' numbers don't change
const GIB = 1024 ** 3;
const VM_USE = [
  { cpu: 0.22, mem: 0.58, disk: 0.26 },
  { cpu: 0.14, mem: 0.46, disk: 0.24 },
  { cpu: 0.11, mem: 0.44, disk: 0.22 },
  { cpu: 0.41, mem: 0.71, disk: 0.2 },
];
const vm = (i: number) => ({ member: `node-${i === 3 ? 1 : i + 1}`, project: "lab", name: `apps-${i + 1}`, type: "virtual-machine" });
const each = (f: (u: (typeof VM_USE)[number]) => number, wobble = 0.1) => VM_USE.map((u, i) => ({ labels: vm(i), value: f(u), wobble }));
export const K3S_NODE_METRICS: Record<string, { labels: Record<string, string>; value: number; wobble: number }[]> = {
  mcui_instance_cpu_busy_seconds_total: each((u) => u.cpu * 4),
  mcui_instance_cpus: each(() => 4, 0),
  mcui_instance_memory_used_bytes: each((u) => u.mem * 8 * GIB),
  lxd_memory_MemTotal_bytes: each(() => 8 * GIB, 0),
  mcui_instance_rootfs_size_bytes: each(() => 50 * GIB, 0),
  mcui_instance_rootfs_avail_bytes: each((u) => (1 - u.disk) * 50 * GIB, 0.01),
  // the web app's two pods over time (K5m)
  mcui_pod_cpu_cores: [
    { labels: { project: "lab", namespace: "shop", app: "web", pod: "web-5c9f8d7b6d-q4xzt" }, value: 0.78, wobble: 0.3 },
    { labels: { project: "lab", namespace: "shop", app: "web", pod: "web-5c9f8d7b6d-w7rkm" }, value: 0.3, wobble: 0.3 },
  ],
  // the web app's claim filling over the week (D112)
  mcui_claim_used_bytes: [{ labels: { project: "lab", namespace: "shop", claim: "web-data" }, value: 4.0 * GIB, wobble: 0.02 }],
  mcui_pod_memory_bytes: [
    { labels: { project: "lab", namespace: "shop", app: "web", pod: "web-5c9f8d7b6d-q4xzt" }, value: 470 * 1024 ** 2, wobble: 0.05 },
    { labels: { project: "lab", namespace: "shop", app: "web", pod: "web-5c9f8d7b6d-w7rkm" }, value: 300 * 1024 ** 2, wobble: 0.05 },
  ],
};
