# microcloud-ui

**A web UI for [Canonical MicroCloud](https://canonical.com/microcloud), with the metrics
built in.** Run your virtual machines and containers, see how your storage, network and
servers are doing (minute by minute for two weeks, hourly for a year), get told when something needs you, and (new,
in beta) run Kubernetes apps such as Nextcloud, Immich or Plex on the same hardware.

![The Overview page: hosts, members, the busiest instances](docs/screenshots/overview.png)

> **What you need first:** a working MicroCloud. MicroCloud is Canonical's small private
> cloud: three or more Ubuntu machines clustered together, running
> [LXD](https://canonical.com/lxd) (virtual machines and containers),
> [MicroCeph](https://canonical.com/microcloud) (storage shared across the machines) and
> MicroOVN (networking). microcloud-ui doesn't install MicroCloud for you: set it up with
> [MicroCloud's tutorial](https://documentation.ubuntu.com/microcloud/latest/microcloud/tutorial/get_started/)
> first, then add microcloud-ui. New to the words? See the [glossary](docs/GLOSSARY.md).

**Is this for you?** MicroCloud runs on one machine for trying it out, but it's built for
three or more (a home lab of mini PCs, say): each with a spare empty disk for its shared
storage, and at least 8 GiB of memory (more if you'll run Kubernetes and apps).
[MicroCloud's requirements](https://documentation.ubuntu.com/microcloud/latest/microcloud/reference/requirements/)
have the details. If you have one machine and only want an app or two such as Plex,
plain Docker is simpler. This is for when you have, or want, a small cluster that keeps
running when one machine is off.

microcloud-ui is one small service, installed on Ubuntu or run as a container. There's no
database server, Prometheus or Grafana to run: it collects its own metrics and keeps them
in SQLite.

## What it does

- **Instances** (LXD's virtual machines and containers): create them (from images or your own ISO), start, stop,
  snapshot, back up and restore, move between members, projects and storage pools. A
  console and terminal in the browser, files, logs, and CPU, memory, disk and network
  graphs for each one.
- **Storage and networks:** storage pools and volumes (copy, move, snapshot, back up),
  OVN networks with ACLs, forwards, load balancers and peers, and host folders and USB
  devices attached to instances.
- **Cluster health:** a Ceph page (OSDs and their balance, pools, monitors, the busiest
  disks mapped to instances), an OVN page, and each host's disks, memory and network.
  Members can be [taken down for maintenance](docs/WORKFLOWS.md#take-a-member-down-for-maintenance):
  evacuated and restored, with Ceph's `noout` on their disks meanwhile.
- **Alerts:** a Ceph OSD nearly full, a pool or host disk filling, a member offline,
  instances out of memory, certificates expiring and more. Shown on every page, and sent
  to Slack, Teams, Discord, Mattermost, Telegram, ntfy, email or any webhook.
  [Alerts](docs/ALERTS.md)
- **People and access:** local accounts or single sign-on (Google, Microsoft Entra ID,
  any OpenID Connect provider), two-factor sign-in with authenticator apps or security
  keys, and roles per LXD project (viewer, operator, admin). Every change is in an audit
  log. [Users and project access](docs/USERS.md)
- **Kubernetes (beta):** Kubernetes clusters on your MicroCloud, with apps deployed from a
  form, a ready-made template or a Docker Compose file. [Below](#kubernetes-beta).
- **Disaster recovery (beta):** link a second MicroCloud and protect projects from the page: LXD copies them on a schedule, and the page shows how fresh each copy is, which instances couldn't be copied and why, and alerts you when copies fail or fall behind. Switched on by an admin on **Settings → Features (beta)**. [Guide](docs/DISASTER-RECOVERY.md)
- **Ceph maintenance (beta):** Ceph's warnings explained in plain words, with what to do about each, and why one disk fills before the others, and the commands to fix it. You run them yourself, unless you give it a second, narrow key that lets cluster admins run them from the page. Switched on by an admin on **Settings → Features (beta)**. [Guide](docs/CEPH-MAINTENANCE.md)

How-tos with screenshots: [workflows](docs/WORKFLOWS.md).

## Get started

1. **Install it** on an Ubuntu machine that can reach your MicroCloud's machines (one of them is fine): the
   [latest release](https://github.com/moon127/microcloud-ui/releases/latest) has an
   offline bundle for Ubuntu 26.04 and 24.04, or use the container image
   `ghcr.io/moon127/microcloud-ui` with Podman.
2. **Let it into LXD** with a certificate of its own.
3. **Sign in** at `https://<machine>:8843/`.

[Getting started](docs/GETTING-STARTED.md) walks through it in about half an hour.
[Running it in production](docs/DEPLOY.md) covers HTTPS, reverse proxies, backups and
upgrades.

> **Security:** whoever controls the machine running microcloud-ui, or an admin account
> in it, controls your whole MicroCloud. Run it on a machine you trust, and don't put it
> straight on the internet.
> [Why, and what follows from it](docs/USERS.md#read-this-before-deploying-one-admin-connection-to-lxd).

## Kubernetes (beta)

**Your MicroCloud can run Kubernetes too.** Switch it on in **Settings → Features (beta)**, pick a project, and a
few minutes later you have a Kubernetes cluster ([k3s](https://k3s.io)) running on your
MicroCloud's virtual machines. Then run apps on it without writing YAML: fill in a form,
import a `docker-compose.yml`, install a Helm chart, or pick a template, grouped by what
it's for (media, files, developer tools, games and more; hide the ones you don't need):
**Nextcloud, Immich, Jellyfin, Plex, Paperless-ngx, Vaultwarden, Forgejo, WordPress,
Uptime Kuma, Minecraft Bedrock and Java** (bring your existing world), Grafana, ntfy,
AdGuard Home, Mosquitto, Mealie, LubeLogger, Audiobookshelf, Navidrome, PostgreSQL,
MariaDB and Valkey.

- **Apps get their own address on your network**, and web apps a name such as
  `photos.home.example.com` with HTTPS (a padlock in the browser).
- **Their data lives on your MicroCloud's shared storage** (three copies, on different
  machines), with snapshots, and media apps can read your NAS's shares. Each app's page
  shows how full its volumes are and when they may fill, with an alert before they do.
  Back up to somewhere else as well:
  [storage](docs/kubernetes/storage.md#backing-up-your-apps-data).
- **Upgrades, backups of the cluster, and more machines** are a click each.
- **A shell in your apps' pods** from their pages, in the browser, for cluster admins: to
  look around inside a running app, even when its image has no shell.
- **Graphs** show what each machine and each app uses, so you can find the busy ones, and
  an alert says when a node runs hot and the cluster needs scaling. Known k3s bugs are
  worked round for you.
- Everyone you give access to gets their own `kubectl` login, limited to their role.
- Not yet: GPUs, so media apps transcode in software.

<p>
  <img src="docs/screenshots/k3s-cluster.png" alt="A cluster's page: its nodes and health" width="49%">
  <img src="docs/screenshots/k3s-templates.png" alt="App templates" width="49%">
</p>

**What it needs:** microcloud-ui set up first ([above](#get-started)), MicroCloud 3.4 LTS
(LXD 6.6 or newer), an LXD project of its own, and a few spare addresses on your network.
[The Kubernetes guide](docs/KUBERNETES.md) has a checklist and a walkthrough.

It's off until a cluster admin switches it on, and the rest of the app works the same
either way. *Beta* means reviewed and tested like the rest of microcloud-ui, but used less
on real clusters so far, and the app templates less still (each says how far it's been
tested). [Tell us](https://github.com/moon127/microcloud-ui/issues) what you find.

## Supported MicroCloud releases

Works with **MicroCloud 3.4 LTS** (LXD 6.10) and **MicroCloud 2.x** (LXD 5.21). On 2.x,
Kubernetes and a few LXD 6 features aren't available; `mcui check` lists what your cluster
can't do. [Details](docs/DEPLOY.md#supported-releases).

## Screenshots

From an invented demo cluster, in the dark theme (there's a light one too, and it can
follow your system).

**An instance:** actions, tabs and history graphs
![Instance page](docs/screenshots/instance.png)

**Ceph:** health, monitors, OSDs with their balance, pools, the busiest disks
![Ceph](docs/screenshots/ceph.png)

**A host:** hardware and graphs
![Member page](docs/screenshots/member.png)

More:
[instances](docs/screenshots/instances.png) ·
[create an instance](docs/screenshots/create-instance.png) ·
[storage](docs/screenshots/storage.png) ·
[networks](docs/screenshots/networks.png) ·
[OVN](docs/screenshots/ovn.png) ·
[alerts](docs/screenshots/alerts.png) ·
[users](docs/screenshots/users.png) ·
[audit log](docs/screenshots/audit.png) ·
[backups](docs/screenshots/backups.png) ·
[a VM from an ISO](docs/screenshots/create-vm-iso.png) ·
[host devices](docs/screenshots/host-devices.png) ·
[settings](docs/screenshots/settings.png) ·
[a project user's view](docs/screenshots/project-user.png) ·
[light theme](docs/screenshots/overview-light.png).
Kubernetes:
[deploy an app](docs/screenshots/k3s-deploy.png) ·
[an app](docs/screenshots/k3s-app.png) ·
[a shell in a pod](docs/screenshots/k3s-shell.png) ·
[what pods use](docs/screenshots/k3s-hotpods.png) ·
[volumes](docs/screenshots/k3s-storage.png) ·
[NAS shares](docs/screenshots/k3s-shares.png) ·
[Helm](docs/screenshots/k3s-helm.png).

## Documentation

Everything is in [the docs](docs/README.md): getting started, running it in production,
configuration, users, alerts, workflows, metrics, Kubernetes, and a
[glossary](docs/GLOSSARY.md).

Security issues: [SECURITY.md](SECURITY.md). **For contributors:**
[DEVELOPMENT.md](docs/dev/DEVELOPMENT.md) sets up a development copy; the project's design
log and working rules are in [`agents.md`](agents.md) and [`CLAUDE.md`](CLAUDE.md).

## Licence

MIT, see [`LICENSE`](LICENSE).
