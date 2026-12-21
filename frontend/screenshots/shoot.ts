// Screenshots of the built UI against the invented demo cluster (D59).
// Usage (from frontend/, after `npm run build`):
//   node screenshots/shoot.ts [out-dir] [--light] [--only=overview,member]
// Dark by default (the README's theme); --light writes *-light.png.
// Uses the installed Google Chrome (or $CHROME_PATH); nothing reaches a real LXD.
import { mkdir } from "node:fs/promises";
import { resolve } from "node:path";
import { chromium, type Page, type Route } from "playwright-core";
import { preview } from "vite";
import { NOW, answer, signIn } from "./demo.ts";
import { DEMO_SHELL } from "../src/pages/kubernetes/demo.ts";

const args = process.argv.slice(2);
const LIGHT = args.includes("--light");
const ONLY = args.find((a) => a.startsWith("--only="))?.slice(7).split(",");
const OUT = resolve(args.find((a) => !a.startsWith("--")) ?? "../docs/screenshots");

export const PAGES: {
  file: string;
  path: string;
  /** not signed in: the sign-in page */
  anonymous?: boolean;
  wait?: string;
  full?: boolean;
  /** a phone or tablet instead of the desktop window (D115 U4.21) */
  viewport?: { width: number; height: number };
  /** taken as this demo user (default: the admin) */
  user?: string;
  /** experimental features switched on for this shot only (D101) */
  experimental?: string[];
  /** Kubernetes (beta) switched on for this shot only (D105) */
  kubernetes?: boolean;
  /** disaster recovery (beta, D114) switched on for this shot */
  replication?: boolean;
  /** Ceph maintenance (beta, D111) switched on for this shot */
  cephMaintenance?: boolean;
  prepare?: (p: Page) => Promise<void>;
}[] = [
  { file: "overview.png", path: "/?range=86400", wait: "Hosts", full: true },
  { file: "instances.png", path: "/instances", wait: "db-primary" },
  // on a phone (D115 U4.21): Alerts, for someone on call
  { file: "phone-alerts.png", path: "/alerts", wait: "Active", viewport: { width: 390, height: 844 }, full: true },
  // the jump box (D115 U3.18): Ctrl+K (⌘K on a Mac), then part of a name
  {
    file: "jump.png",
    path: "/instances",
    wait: "db-primary",
    prepare: async (p) => {
      await p.keyboard.press("ControlOrMeta+k");
      await p.getByRole("combobox", { name: /^Go to:/ }).fill("db-");
      await p.getByRole("listbox").getByRole("option").first().waitFor();
    },
  },
  { file: "instance.png", path: "/instances/web/db-primary?range=86400", wait: "CPU (% of its CPUs)", full: true },
  {
    file: "create-instance.png",
    path: "/instances/new",
    wait: "noble",
    full: true,
    prepare: async (p) => {
      await p.getByLabel("Name", { exact: true }).fill("web-3");
      await p.getByRole("button", { name: "Use" }).first().click();
    },
  },
  { file: "member.png", path: "/members/node-2?range=86400", wait: "Host (node_exporter)", full: true },
  { file: "storage.png", path: "/storage?range=86400", wait: "remote", full: true },
  { file: "ceph.png", path: "/ceph?range=86400", wait: "HEALTH_OK", full: true, cephMaintenance: true },
  { file: "networks.png", path: "/networks?range=86400", wait: "UPLINK", full: true },
  { file: "ovn.png", path: "/ovn", wait: "UPLINK", full: true },
  // LXD 6 (MicroCloud 3.4) only
  { file: "placement-groups.png", path: "/placement-groups", wait: "infra-spread" },
  { file: "load-balancers.png", path: "/networks/default/default", wait: "198.51.100.10", full: true },
  // workflows (docs/WORKFLOWS.md): backups, ISOs, moves, copies, peers, restrictions
  { file: "backups.png", path: "/instances/web/db-primary?tab=backups", wait: "weekly-2026-11-09" },
  {
    file: "import-backup.png",
    path: "/instances",
    wait: "db-primary",
    prepare: async (p) => {
      await p.getByRole("button", { name: "Import backup" }).click();
      await p.getByRole("dialog").getByLabel(/^Name/).fill("db-restored");
    },
  },
  { file: "volumes.png", path: "/storage/volumes", wait: "ubuntu-26.04-live-server-amd64" },
  {
    file: "create-vm-iso.png",
    path: "/instances/new",
    wait: "noble",
    prepare: async (p) => {
      await p.getByLabel("Name", { exact: true }).fill("installer-test");
      await p.getByLabel("VM", { exact: true }).check();
      await p.getByLabel("Boot from an ISO").selectOption({ label: "ubuntu-26.04-live-server-amd64 (remote)" });
      await p.getByLabel(/No image: an empty/).check();
    },
  },
  {
    // a member's maintenance (D115, U1.1): evacuating sets Ceph's noout on its disks too
    file: "member-maintenance.png",
    path: "/members/node-2",
    wait: "Host (node_exporter)",
    prepare: async (p) => {
      await p.getByRole("button", { name: "Evacuate" }).click();
      await p.getByRole("dialog").getByRole("checkbox", { name: /noout/ }).waitFor();
    },
    cephMaintenance: true,
  },
  {
    file: "move-to-local.png",
    path: "/instances/lab/k8s-test",
    wait: "k8s-test",
    prepare: async (p) => {
      await p.getByRole("button", { name: "Move", exact: true }).click();
      const d = p.getByRole("dialog");
      await d.getByLabel("To member").selectOption("node-1");
      await d.getByLabel("To storage pool").selectOption("local");
    },
  },
  {
    file: "volume-copy.png",
    path: "/storage/volumes/default/remote/grafana-data",
    wait: "Used by",
    prepare: async (p) => {
      await p.getByRole("button", { name: "Copy…" }).click();
      await p.getByRole("dialog").getByLabel("Project").selectOption("lab");
    },
  },
  {
    file: "peers.png",
    path: "/networks/default/default",
    wait: "to-web-backend",
    prepare: async (p) => {
      await p.getByRole("region", { name: "Peers" }).evaluate((el) => el.scrollIntoView({ block: "start" }));
    },
  },
  { file: "restrictions.png", path: "/projects/web", wait: "Restrictions", full: true },
  // host paths and USB devices (D86)
  { file: "host-devices.png", path: "/instances/default/build-runner?tab=host", wait: "signing-token" },
  {
    file: "host-usb.png",
    path: "/instances/default/build-runner?tab=host",
    wait: "signing-token",
    prepare: async (p) => {
      await p.getByRole("button", { name: "Add USB device" }).click();
      await p.getByRole("dialog").getByLabel(/Serial console adapter/).check();
    },
  },
  {
    file: "host-browse.png",
    path: "/instances/default/build-runner?tab=host",
    wait: "signing-token",
    prepare: async (p) => {
      await p.getByRole("button", { name: "Add host path" }).click();
      const d = p.getByRole("dialog");
      await d.getByRole("button", { name: "Browse node-3…" }).click();
      await d.getByRole("button", { name: "📁 srv/" }).click();
      await d.getByRole("button", { name: "📁 nfs/" }).click();
      await d.getByText("README.txt").waitFor();
    },
  },
  { file: "settings.png", path: "/settings#host-devices", wait: "How it works", full: true },
  // sending alerts out (D94): the channels, and adding one
  { file: "notifications.png", path: "/settings#notifications", wait: "on-call phone" },
  {
    file: "notification-channel.png",
    path: "/settings#notifications",
    wait: "on-call phone",
    prepare: async (p) => {
      await p.getByRole("button", { name: "Add channel" }).click();
      const d = p.getByRole("dialog");
      await d.getByLabel("Kind").selectOption("telegram");
      await d.getByLabel("Name", { exact: true }).fill("ops-telegram");
      await d.getByLabel("Chat ID").fill("-1001234567890");
      await d.getByLabel("Bot token (from @BotFather)").fill("1234567890:demo");
    },
  },
  // ntfy: the topic's link and QR code for a phone, and rules picked from a list (D115 U3.16)
  {
    file: "notification-ntfy.png",
    path: "/settings#notifications",
    wait: "on-call phone",
    prepare: async (p) => {
      await p.getByRole("button", { name: "Add channel" }).click();
      const d = p.getByRole("dialog");
      await d.getByLabel("Kind").selectOption("ntfy");
      await d.getByLabel("Name", { exact: true }).fill("ops-phone");
      const topic = d.getByLabel("Topic");
      await topic.fill("mcui-3f9a1c7e5b2d8a6c4e");
      // the narrow field shows the topic from its start, not the caret's end (review)
      await topic.blur();
      await topic.evaluate((el) => (el.scrollLeft = 0));
      await d.getByRole("img", { name: /QR code/ }).waitFor();
    },
  },
  // a channel's filters: some projects, and rules left out (D115 U3.16)
  {
    file: "notification-filters.png",
    path: "/settings#notifications",
    wait: "on-call phone",
    prepare: async (p) => {
      await p.getByRole("button", { name: "Add channel" }).click();
      const d = p.getByRole("dialog");
      await d.getByLabel("Kind").selectOption("ntfy");
      await d.getByLabel("Name", { exact: true }).fill("web-oncall");
      await d.getByLabel("Topic").fill("mcui-82f5a50be023de972d");
      const projects = d.getByRole("group", { name: /Only alerts about these projects/ });
      await projects.getByRole("checkbox", { name: /^web/ }).check();
      const rules = d.getByRole("group", { name: /Leave out these rules/ });
      // a rule that fires about a project: a cluster-wide one wouldn't reach this channel anyway (review)
      await rules.getByRole("checkbox", { name: /^instance_rootfs/ }).check();
      await projects.evaluate((el) => el.scrollIntoView({ block: "start" }));
    },
  },
  {
    file: "notification-email.png",
    path: "/settings#notifications",
    wait: "on-call phone",
    prepare: async (p) => {
      await p.getByRole("button", { name: "Add channel" }).click();
      const d = p.getByRole("dialog");
      await d.getByLabel("Kind").selectOption("smtp");
      await d.getByLabel("Name", { exact: true }).fill("ops-mail");
      await d.getByLabel("SMTP server").fill("mail.example.org");
      await d.getByLabel("Username (optional)").fill("alerts@example.org");
      await d.getByLabel("Password (with a username)").fill("demo-app-password");
      await d.getByLabel("From address").fill("alerts@example.org");
      await d.getByLabel(/^To/).fill("ops@example.org, oncall@example.org");
    },
  },
  {
    file: "notification-m365.png",
    path: "/settings#notifications",
    wait: "on-call phone",
    prepare: async (p) => {
      await p.getByRole("button", { name: "Add channel" }).click();
      const d = p.getByRole("dialog");
      await d.getByLabel("Kind").selectOption("smtp");
      await d.getByLabel("Sign-in").selectOption("microsoft");
      await d.getByLabel("Name", { exact: true }).fill("ops-m365");
      await d.getByLabel(/Mailbox/).fill("alerts@example.org");
      await d.getByLabel(/Tenant/).fill("example.org");
      await d.getByLabel(/Client \(application\) ID/).fill("00000000-0000-0000-0000-000000000000");
      await d.getByLabel("Client secret").fill("demo-client-secret");
      await d.getByLabel("From address").fill("alerts@example.org");
      await d.getByLabel(/^To/).fill("ops@example.org");
    },
  },
  // two-factor sign-in (D99): setting it up, and the second step of signing in
  {
    file: "two-factor-setup.png",
    path: "/account",
    wait: "Your account must use it",
    prepare: async (p) => {
      await p.getByRole("button", { name: "Add an authenticator app" }).click();
      await p.getByRole("button", { name: "Set up an authenticator app" }).click();
      await p.getByRole("img", { name: "QR code for an authenticator app" }).waitFor();
      await p.getByLabel("Enter the six-digit code it shows").fill("492 039");
    },
  },
  {
    file: "security-keys.png",
    path: "/account",
    wait: "YubiKey 5 NFC",
    user: "auditor",
  },
  {
    file: "sign-in.png",
    path: "/",
    anonymous: true,
    wait: "Sign in with Example Ltd (Google)",
  },
  {
    file: "sign-in-provider.png",
    path: "/settings#sign-in",
    wait: "Single sign-on",
    prepare: async (p) => {
      await p.getByRole("button", { name: "Add a sign-in provider" }).click();
      const d = p.getByRole("dialog");
      await d.getByLabel(/Name/).fill("Example Ltd (Google)");
      await d.getByLabel("Client ID").fill("1234-demo.apps.googleusercontent.com");
      await d.getByLabel("Client secret").fill("demo-client-secret");
      await d.getByLabel(/primary domain/).fill("example.org");
    },
  },
  {
    file: "sign-in-code.png",
    path: "/",
    anonymous: true,
    wait: "Username",
    prepare: async (p) => {
      await p.getByLabel("Username").fill("admin");
      await p.getByLabel("Password").fill("demo-password");
      await p.getByRole("button", { name: "Sign in", exact: true }).click();
      await p.getByLabel("The code from your authenticator app").fill("492039");
    },
  },
  // alerts (D91): the page, the bell and the critical banner
  { file: "alerts.png", path: "/alerts", wait: "An OSD is nearly full" },
  // users and project access (D81)
  { file: "users.png", path: "/users", wait: "ops-oncall" },
  // create a project user and their first project at once; who has access to a project (D115 U3.15)
  {
    file: "create-user.png",
    path: "/users",
    wait: "ops-oncall",
    prepare: async (p) => {
      await p.getByRole("button", { name: "Create user" }).click();
      const d = p.getByRole("dialog");
      await d.getByLabel("Username").fill("sam");
      await d.getByLabel("Password").fill("a-long-passphrase");
      await d.getByRole("option", { name: "web (restricted)" }).waitFor({ state: "attached" });
      await d.getByLabel(/^Project/).selectOption("web");
      await d.getByLabel("Role in the project").selectOption("operator");
    },
  },
  {
    file: "who-has-access.png",
    path: "/projects/web",
    wait: "Who has access",
    prepare: async (p) => {
      await p.getByRole("cell", { name: "ops-oncall" }).waitFor();
      // the section ends the page, so it can't scroll to the top: show it under the title alone
      await p.getByRole("region", { name: "Who has access" }).evaluate((el) => {
        for (const sib of Array.from(el.parentElement?.children ?? []))
          if (sib !== el && sib.tagName !== "H1") (sib as HTMLElement).style.display = "none";
      });
    },
  },
  { file: "audit.png", path: "/audit", wait: "before-upgrade" },
  { file: "k3s-cluster.png", path: "/kubernetes/lab", wait: "apps-3", full: true, kubernetes: true },
  { file: "k3s-letsencrypt.png", path: "/kubernetes/lab?tab=networking", wait: "Addresses and web", prepare: async (t) => { await t.getByRole("button", { name: "Change Let's Encrypt" }).click(); await t.getByRole("region", { name: "Web address" }).evaluate((el) => el.scrollIntoView({ block: "start" })); }, kubernetes: true },
  { file: "k3s-restore.png", path: "/kubernetes/lab?tab=maintenance", wait: "Addresses and web", prepare: async (t) => { await t.getByText("etcd snapshots and restoring one").click(); await t.getByRole("table", { name: "etcd snapshots" }).getByRole("button", { name: "Restore" }).nth(1).click(); await t.getByRole("dialog").waitFor(); }, kubernetes: true },
  { file: "ceph-maintenance-health.png", path: "/ceph/maintenance", wait: "Right now", cephMaintenance: true },
  { file: "ceph-maintenance-space.png", path: "/ceph/maintenance", wait: "Space and balance", prepare: async (t) => { await t.getByRole("region", { name: "Space and balance" }).evaluate((el) => el.scrollIntoView({ block: "start" })); }, cephMaintenance: true },
  { file: "ceph-maintenance-suggest.png", path: "/ceph/maintenance", wait: "Suggestions", user: "auditor", prepare: async (t) => { await t.getByRole("heading", { name: "Suggestions" }).evaluate((el) => el.scrollIntoView({ block: "start" })); }, cephMaintenance: true },
  { file: "ceph-maintenance-actions.png", path: "/ceph/maintenance", wait: "Run it from here", prepare: async (t) => { await t.getByRole("region", { name: "Actions" }).evaluate((el) => el.scrollIntoView({ block: "center" })); }, cephMaintenance: true },
  { file: "ceph-maintenance-connection.png", path: "/ceph/maintenance", wait: "HEALTH_WARN, running", prepare: async (t) => { await t.getByRole("region", { name: "Connection" }).evaluate((el) => el.scrollIntoView({ block: "end" })); }, cephMaintenance: true },
  { file: "k3s-health.png", path: "/kubernetes/lab", wait: "apps-3", prepare: async (t) => { await t.getByRole("region", { name: "Health" }).evaluate((el) => el.scrollIntoView({ block: "start" })); }, kubernetes: true },
  { file: "k3s-capacity.png", path: "/kubernetes/lab?tab=capacity", wait: "Addresses and web", prepare: async (t) => { await t.getByRole("region", { name: "Capacity" }).getByText("Insufficient memory", { exact: false }).waitFor(); await t.getByRole("region", { name: "Capacity" }).evaluate((el) => el.scrollIntoView({ block: "start" })); }, kubernetes: true },
  { file: "k3s-hotpods.png", path: "/kubernetes/lab?tab=capacity", wait: "Addresses and web", prepare: async (t) => { const s = t.getByRole("region", { name: "What pods use" }); await s.getByText("near its limit").waitFor(); await s.evaluate((el) => el.scrollIntoView({ block: "start" })); }, kubernetes: true },
  { file: "k3s-app-usage.png", path: "/kubernetes/lab/apps/shop/web", wait: "listening on :8080", prepare: async (t) => { await t.getByText("Use over time").last().click(); await t.getByRole("figure", { name: "Memory (working set)" }).waitFor(); await t.getByRole("table", { name: "Pods" }).evaluate((el) => el.scrollIntoView({ block: "start" })); }, kubernetes: true },
  { file: "k3s-clusters.png", path: "/kubernetes?tab=setup", wait: "203.0.113.65", full: true, kubernetes: true },
  { file: "k3s-app.png", path: "/kubernetes/lab/apps/shop/web", wait: "listening on :8080", kubernetes: true },
  { file: "k3s-job.png", path: "/kubernetes/lab/apps/shop/backup", wait: "wrote /backups", kubernetes: true },
  { file: "k3s-helm.png", path: "/kubernetes/lab/helm", wait: "podinfo", prepare: async (t) => { await t.getByRole("button", { name: "hello" }).click(); await t.getByText("Happy Helming!", { exact: false }).waitFor(); }, kubernetes: true },
  { file: "k3s-deploy.png", path: "/kubernetes/lab/deploy", wait: "Add a variable", prepare: async (t) => { await t.getByRole("button", { name: "Add a port" }).click(); await t.getByLabel("Port 1", { exact: true }).fill("8080"); await t.getByLabel("Port 1 on a MicroCloud address").check(); await t.getByText(/The address/).waitFor(); }, kubernetes: true },
  { file: "k3s-statefulset.png", path: "/kubernetes/lab/deploy", wait: "Add a variable", prepare: async (t) => { await t.getByLabel("Name", { exact: true }).fill("pg"); await t.getByLabel("Image", { exact: true }).fill("postgres:17"); await t.getByLabel(/Keep data on a volume/).check(); await t.getByRole("combobox", { name: "On" }).selectOption("local"); await t.getByLabel(/A volume for each replica/).check(); await t.getByLabel("Replicas", { exact: true }).fill("3"); await t.getByLabel("Name", { exact: true }).evaluate((el) => el.scrollIntoView({ block: "start" })); }, kubernetes: true },
  {
    file: "k3s-shell.png",
    path: "/kubernetes/lab/apps/shop/web",
    wait: "listening on :8080",
    prepare: async (t) => {
      await t.getByRole("button", { name: "Shell in web-5c9f8d7b6d-q4xzt" }).click();
      await t.getByRole("button", { name: "Open shell" }).click();
      await t.getByText("Connected.").waitFor();
      await t.waitForTimeout(3000); // the demo session types its lines in
      await t.getByRole("table", { name: "Pods" }).evaluate((el) => el.scrollIntoView({ block: "start" }));
    },
    kubernetes: true,
  },
  { file: "dr-overview.png", path: "/disaster-recovery", wait: "Linked MicroClouds", full: true, replication: true },
  { file: "dr-protect.png", path: "/projects/media", wait: "Protect this project", prepare: async (t) => { await t.getByRole("button", { name: "Protect this project" }).click(); await t.getByRole("combobox", { name: "To" }).waitFor(); }, replication: true },
  { file: "dr-link.png", path: "/disaster-recovery", wait: "Linked MicroClouds", prepare: async (t) => { await t.getByRole("button", { name: "Link another MicroCloud" }).click(); await t.getByRole("dialog").getByRole("textbox").fill("site-c"); await t.getByRole("button", { name: "Get a link code" }).click(); await t.getByRole("textbox", { name: "Link code" }).waitFor(); }, replication: true },
  { file: "dr-takeover.png", path: "/disaster-recovery", wait: "Linked MicroClouds", prepare: async (t) => { await t.getByRole("article", { name: "Project lab" }).getByRole("button", { name: "Take over here" }).click(); await t.getByRole("dialog").getByText(/The copy here is/).waitFor(); }, replication: true },
  { file: "dr-project.png", path: "/projects/web", wait: "Copied to site-b", prepare: async (t) => { await t.getByRole("figure", { name: "Age of web's last good copy" }).waitFor(); await t.getByRole("region", { name: "Disaster recovery" }).evaluate((el) => el.scrollIntoView({ block: "start" })); }, replication: true },
  { file: "k3s-app-storage.png", path: "/kubernetes/lab/apps/shop/web", wait: "listening on :8080", prepare: async (t) => { await t.getByRole("region", { name: "Storage" }).evaluate((el) => el.scrollIntoView({ block: "start" })); }, kubernetes: true },
  { file: "k3s-storage.png", path: "/kubernetes/lab/storage", wait: "wiki-data-before-upgrade", kubernetes: true },
  { file: "k3s-shares.png", path: "/kubernetes/lab/storage", wait: "wiki-data-before-upgrade", prepare: async (t) => { await t.getByRole("button", { name: "Add a network share" }).click(); const f = t.getByRole("form", { name: "Add a network share" }); await f.getByLabel("Name", { exact: true }).fill("tv"); await f.getByLabel("Kind").selectOption("smb"); await f.getByLabel(/^Server/).fill("nas.home.example.com"); await f.getByLabel(/^Share/).fill("media/tv"); await f.getByLabel("Username").fill("k3s-media"); await t.getByRole("region", { name: "Network shares" }).evaluate((el) => el.scrollIntoView({ block: "start" })); }, kubernetes: true },
  { file: "k3s-templates.png", path: "/kubernetes/lab/templates", wait: "Paperless-ngx", kubernetes: true },
  { file: "k3s-minecraft.png", path: "/kubernetes/lab/templates", wait: "Minecraft Bedrock", prepare: async (t) => { await t.getByRole("button", { name: "Use Minecraft Bedrock" }).click(); const f = t.getByRole("form", { name: "Deploy Minecraft Bedrock" }); await f.getByRole("option", { name: "old-minecraft" }).waitFor({ state: "attached" }); await f.getByLabel("New stack's name").fill("games"); await f.getByRole("checkbox", { name: /End User License Agreement/ }).check(); await f.getByLabel(/^Start from an existing/).selectOption("old-minecraft"); await f.getByLabel(/^Server name/).fill("The family server"); await f.getByLabel(/^World name/).fill("Our world"); }, kubernetes: true },
  { file: "k3s-template.png", path: "/kubernetes/lab/templates", wait: "Paperless-ngx", prepare: async (t) => { await t.getByRole("button", { name: "Use Jellyfin" }).click(); const f = t.getByRole("form", { name: "Deploy Jellyfin" }); await f.getByRole("option", { name: "films" }).waitFor({ state: "attached" }); await f.getByLabel(/^Stack/).selectOption("media"); await f.getByLabel(/^Media/).selectOption("films"); await f.getByLabel(/^Host name/).fill("media.apps.k3s.example.com"); await f.getByLabel(/^HTTPS/).selectOption("default"); }, kubernetes: true },
  { file: "k3s-edit.png", path: "/kubernetes/lab/apps/shop/web/edit", wait: "Add a file", kubernetes: true },
  { file: "k3s-compose.png", path: "/kubernetes/lab/compose", wait: "Read it", prepare: async (t) => { await t.getByRole("textbox", { name: "Compose file" }).fill("services:\n  db:\n    image: mariadb:11\n  wordpress:\n    image: wordpress:6.7\n"); await t.getByRole("button", { name: "Read it" }).click(); await t.getByLabel(/Into the stack/).fill("blog"); await t.getByText("After db.").waitFor(); }, kubernetes: true },
  // what a project user sees: ops-oncall, operator in web and lab
  { file: "project-user.png", path: "/?range=86400", wait: "web-1", full: true, user: "ops-oncall" },
  { file: "project-user-instance.png", path: "/instances/web/web-1?range=86400", wait: "Console", user: "ops-oncall" },
];

async function main() {
  const server = await preview({ preview: { port: 4174, strictPort: false }, logLevel: "warn" });
  const base = server.resolvedUrls?.local[0];
  if (!base) throw new Error("vite preview did not start");
  const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: "chrome" });
  const missing = new Set<string>();
  let anonymous = false;
  let experimental: string[] = [];
  let kubernetes = false;
  let cephMaintenance = false;
  let replication = false;
  try {
    const ctx = await browser.newContext({ viewport: { width: 1680, height: 1000 }, colorScheme: LIGHT ? "light" : "dark", timezoneId: "UTC", locale: "en-GB" });
    await ctx.addInitScript(`{ const t = ${NOW * 1000}; Date.now = () => t; }`);
    await ctx.route("**/api/**", (route: Route) => {
      const req = route.request();
      if (anonymous && new URL(req.url()).pathname === "/api/auth/me")
        return route.fulfill({ status: 401, json: { detail: "not logged in" } });
      let body = answer(req.method(), new URL(req.url()));
      if (new URL(req.url()).pathname === "/api/health") body = { ...(body as object), experimental, kubernetes, ceph_maintenance: cephMaintenance, replication };
      if (body === undefined) {
        missing.add(new URL(req.url()).pathname);
        return route.fulfill({ status: 404, json: { detail: "not in the demo" } });
      }
      // a log and the like: plain text, not a JSON string
      if (typeof body === "string") return route.fulfill({ body, contentType: "text/plain; charset=utf-8" });
      return route.fulfill({ json: body });
    });
    // a pod shell's terminal (D112): a canned session, as the cluster would send it
    await ctx.routeWebSocket("**/api/streams/**", (ws) => {
      ws.send(Buffer.from(DEMO_SHELL));
    });
    await mkdir(OUT, { recursive: true });
    for (const page of PAGES.filter((p) => !ONLY || ONLY.includes(p.file.replace(/\.png$/, "")))) {
      signIn(page.user ?? "admin");
      anonymous = page.anonymous ?? false;
      experimental = page.experimental ?? [];
      kubernetes = !!page.kubernetes;
      cephMaintenance = !!page.cephMaintenance;
      replication = !!page.replication;
      const tab = await ctx.newPage();
      if (page.viewport) await tab.setViewportSize(page.viewport);
      await tab.goto(base.replace(/\/$/, "") + page.path, { waitUntil: "networkidle" });
      if (page.wait) await tab.getByText(page.wait).first().waitFor();
      if (page.prepare) await page.prepare(tab);
      await tab.waitForTimeout(800); // charts draw after a resize tick
      const file = LIGHT ? page.file.replace(/\.png$/, "-light.png") : page.file;
      await tab.screenshot({ path: resolve(OUT, file), fullPage: page.full ?? false });
      console.log(`wrote ${file}`);
      await tab.close();
    }
  } finally {
    await browser.close();
    await new Promise<void>((done) => server.httpServer.close(() => done()));
  }
  if (missing.size) console.warn(`not in the demo (404): ${[...missing].join(", ")}`);
}

if (import.meta.url === `file://${process.argv[1]}`) await main();
