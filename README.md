# microcloud-ui

A web UI for Canonical MicroCloud (LXD, MicroCeph, MicroOVN) with built-in
metrics: per-instance CPU/memory/disk/network history, Ceph and local storage
usage, and OVN network visibility.

**Status:** Phases 0–7 are done, and production packaging (the bundle and
container image) is too. Checked live on a three-member MicroCloud 3.4 cluster; MicroCloud
2.x (LXD 5.21) is still supported. It covers:
- **Connectivity and metrics:** live metrics, history and graphs, a Hosts view (optional
  node_exporter, [`docs/HOST-METRICS.md`](docs/HOST-METRICS.md)), Ceph and OVN dashboards.
- **Management:** instances (create, lifecycle, config, snapshots, terminal, consoles,
  files), profiles, images, projects, networks (ACLs, forwards, load balancers), storage
  pools and custom volumes, cluster members (evacuate/restore).
- **MicroCloud 3.4 LTS:** placement groups, image registries, load-balancer pools,
  multi-volume snapshots and the rest of LXD 6 (Phase 5).
- **Users:** local sign-in with cluster roles and users limited to LXD projects, plus an
  audit log (Phase 6, [`docs/USERS.md`](docs/USERS.md)).
- **Backups, moves and ISOs:** instance and volume backups (make, download, import), moving
  instances between projects, ISO upload to install VMs from, and a project's restrictions
  as a form (Phase 7); OVN network peers, copying or moving volumes (Phase 10a), and
  moving instances between Ceph and local storage. How-tos with screenshots:
  [`docs/WORKFLOWS.md`](docs/WORKFLOWS.md).
- **Alerts:** Ceph's health checks (an OSD nearly full and the rest), storage pools, host
  disks and memory, members, instances out of memory or disk, project limits, network
  addresses and OVN ranges, certificates; critical, warning or info (such as a newer
  release to upgrade to). A bell, toasts and a banner on every page, an
  Alerts page with history, thresholds on Settings (Phase 8a,
  [`docs/ALERTS.md`](docs/ALERTS.md)). Sent out to Slack, Mattermost, Discord, Teams,
  Telegram, ntfy, email (SMTP, with OAuth2 for Microsoft 365 and Google) or any webhook, for the cluster or per project (info only to channels that ask), with reminders of
  critical alerts nobody has acknowledged (Phase 8b). Each message names the instance
  (set on Settings), so several clouds can share a channel.
- **Kubernetes clusters (beta, switched on by an admin on Settings):** k3s on MicroCloud VMs, one or three nodes per project, Ceph volumes through LXD, the API on an OVN load balancer from address pools, rolling upgrades with an etcd snapshot, apps deployed in stacks with logs and secret values, edited, or imported from Docker Compose files, StatefulSets with a volume per replica on Ceph or on local storage for databases that replicate themselves, volumes grown, snapshotted and restored, NFS and SMB shares from your NAS defined once and used by any stack, twelve app templates (Nextcloud, Immich, Jellyfin, Plex, Paperless…), jobs and scheduled jobs (backups, clean-ups) with their runs and logs, Helm charts listed and installed through k3s's Helm controller, a kubeconfig of your own as your role allows, revocable, worker nodes added or removed and one node grown to three, each node VM's CPU, memory and disk use, Kubernetes' room for pods (requests against what each node can give, pods that can't be placed), what pods use now and over time (the hot ones first), etcd snapshots taken and restored, images checked for new builds and newer versions, and reached on MicroCloud addresses from pools on the uplink or a routed OVN network (OVN load balancers for Services) or by host name with HTTPS from the cluster's own CA or Let's Encrypt (HTTP-01, or DNS-01 through bind9's RFC2136, a subdomain and key per cluster, wildcards) ([`docs/KUBERNETES.md`](docs/KUBERNETES.md)).
- **Single sign-on:** Google Workspace, Microsoft Entra ID or any OpenID Connect provider,
  with password sign-in off for all but a break-glass account if you choose; new people
  arrive with no access until granted ([`docs/USERS.md`](docs/USERS.md#single-sign-on-with-openid-connect-041-d98)).
- **Two-factor sign-in:** authenticator apps (Google or Microsoft Authenticator, 1Password,
  YubiKey through Yubico Authenticator), security keys and passkeys (YubiKey, Windows
  Hello, Touch ID, phones), and recovery codes for local accounts, required for
  cluster admins or everyone if you choose, reset by a cluster admin; a break-glass admin
  whose every sign-in raises an alert ([`docs/USERS.md`](docs/USERS.md#two-factor-sign-in-041-d99)).
- **Host paths and USB devices:** attach a member's folders (an NFS mount, a SAN), disks and
  USB devices to an instance on it, with what that does to moves and evacuations. Pick a
  member's mounts from a list or, opt-in, browse its folders (through small helper
  containers kept on a current Alpine build). Cluster admins only, unless
  they give the right to a project's admins, who don't see the folders hidden on
  **Settings** ([`docs/WORKFLOWS.md`](docs/WORKFLOWS.md#attach-host-paths-and-usb-devices)).

Next in the plan: the rest of Phase 8 (a metric store evaluation, export, quota history,
sending alerts out). Owner live
checks: [`docs/LIVE-TESTS.md`](docs/LIVE-TESTS.md). See
[`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md), [`docs/PLAN.md`](docs/PLAN.md) and the
design log in [`agents.md`](agents.md).

**Running it for real:** an offline bundle (`make bundle`) installs on Ubuntu as a
hardened systemd service serving HTTPS. There's also a container image
(`ghcr.io/moon127/microcloud-ui`, or `make image`) for a Podman Quadlet or Docker Compose.
Releases attach the bundles and publish the image; `:edge` and the **edge** pre-release
follow `main` ([`docs/RELEASING.md`](docs/RELEASING.md)). Either can sit behind NGINX Proxy Manager, Cosmos, Caddy
or nginx, which then handle Let's Encrypt certificates. See [`docs/DEPLOY.md`](docs/DEPLOY.md).

**Supported releases:** both current LTS lines are fully supported.
- **MicroCloud 3.4 LTS** (LXD 6.10, Ceph Tentacle, MicroOVN 26.03).
- **MicroCloud 2.x** (LXD 5.21, Ceph Squid, MicroOVN 24.03).

The UI reads which LXD features the cluster has and shows only those. **On 2.x everything
works except the LXD 6 additions**, which simply don't appear:
- placement groups
- image registries (the image picker offers `images:` and `ubuntu:` instead)
- load-balancer pools and health checks (load balancers with named backends still work)
- multi-volume snapshots
- nested child operations
- the forced evacuation
- OVN DHCP ranges

`mcui check` lists what's hidden. Details: [`docs/DEPLOY.md`](docs/DEPLOY.md#supported-releases).

## Screenshots

From an invented demo cluster (`make screenshots`), not a real one. It runs MicroCloud
3.4 LTS, so the LXD 6 features show. On MicroCloud 2.x the pages look the same, without
those parts. Shown in the dark theme; the Theme menu in the top bar switches between
Light, Dark and System (follows the OS).

**Overview:** hosts (CPU, memory, disk, allocation), members, top instances, live table
![Overview](docs/screenshots/overview.png)

**Member:** hardware, host graphs from node_exporter, LXD graphs
![Member page](docs/screenshots/member.png)

**Instance:** actions, tabs, history graphs
![Instance page](docs/screenshots/instance.png)

**Ceph:** health, monitors and their disk space, OSDs (with balance and use by host), pools, history, busiest disks mapped to instances
![Ceph](docs/screenshots/ceph.png)

More: [instances](docs/screenshots/instances.png) ·
[create instance](docs/screenshots/create-instance.png) ·
[storage](docs/screenshots/storage.png) ·
[networks](docs/screenshots/networks.png) ·
[OVN](docs/screenshots/ovn.png) ·
[users and project grants](docs/screenshots/users.png) ·
[audit log](docs/screenshots/audit.png) ·
[backups](docs/screenshots/backups.png) ·
[importing one](docs/screenshots/import-backup.png) ·
[volumes with an ISO](docs/screenshots/volumes.png) ·
[a VM from an ISO](docs/screenshots/create-vm-iso.png) ·
[moving to a local pool](docs/screenshots/move-to-local.png) ·
[copying a volume](docs/screenshots/volume-copy.png) ·
[OVN peers](docs/screenshots/peers.png) ·
[project restrictions](docs/screenshots/restrictions.png) ·
[host paths and USB devices](docs/screenshots/host-devices.png) ·
[adding a USB device](docs/screenshots/host-usb.png) ·
[browsing a member's folders](docs/screenshots/host-browse.png) ·
[settings](docs/screenshots/settings.png) ·
[alerts](docs/screenshots/alerts.png) ·
a project user's [Overview](docs/screenshots/project-user.png) and
[instance page](docs/screenshots/project-user-instance.png) (an operator: only their projects,
no cluster pages, no rename or delete)

LXD 6 / MicroCloud 3.4 only: [placement groups](docs/screenshots/placement-groups.png) ·
[OVN load balancers with a health-checked pool](docs/screenshots/load-balancers.png) (the
image registries are the tabs in [create instance](docs/screenshots/create-instance.png))

**Light theme**
![Overview, light theme](docs/screenshots/overview-light.png)

## Development setup

Requires **Python 3.12+**, **Node 20+** (22 recommended) and `make`.
On macOS: `brew install python@3.12 node` (the bundled `python3` may be too old).

```bash
git clone <repo> microcloud-ui && cd microcloud-ui

# Python backend in a virtual environment (created at ./.venv)
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e "backend[dev]"          # editable install + test/lint tools

# Frontend
cd frontend && npm ci && cd ..

# or do both in one go:  make install

make hooks                             # optional: lint + tests run before every commit
```

**After pulling changes that add dependencies** (for example `webauthn` and `cryptography`
for security keys, 0.5.0), run `make install` again: it reinstalls the backend into
`.venv` from `backend/pyproject.toml` and the frontend from `package-lock.json`. Check with
`.venv/bin/pip show webauthn cryptography`; a missing one shows as "No module named …"
when `make serve` starts.

`make help` lists every target. The common ones:

| Command | What it does |
|---|---|
| `make test` | backend `pytest --cov` + frontend `vitest --coverage`; fails below 90% |
| `make lint` | ruff, ruff format check, mypy (strict), eslint, tsc, shellcheck |
| `make dev-backend` | API with auto-reload on http://127.0.0.1:8000 |
| `make dev-frontend` | Vite dev server on http://localhost:5173, proxying `/api` to :8000 |
| `make serve` | build the SPA and serve everything from the backend on :8000 |
| `make bundle` | offline Ubuntu install bundle in `dist/` ([`docs/DEPLOY.md`](docs/DEPLOY.md)) |
| `make image` / `make image-save` | container image with podman or docker; saved as a tarball in `dist/` |
| `make screenshots` | rebuild `docs/screenshots/` from the demo cluster (headless Google Chrome) |

Use a different venv location with `make test VENV=~/venvs/mcui`.

Leave the venv with `deactivate`.

## Manual run for development (macOS)

For prototyping only; production uses the systemd unit or container image (Phase 8).

```bash
source .venv/bin/activate

# Terminal 1: backend with auto-reload
mcui serve --reload                    # or: make dev-backend
curl http://127.0.0.1:8000/api/health  # {"status":"ok","version":"..."}

# Terminal 2: frontend with hot reload
cd frontend && npm run dev             # open http://localhost:5173

# Or a single process serving the built SPA:
make serve                             # open http://127.0.0.1:8000
```

Without a config file these run on built-in defaults: no cluster, no users (so the login
page can't be passed) and data in `./data`. `mcui serve` says which it's using on its
first line. To use the UI, connect it to your MicroCloud as below.

## Connecting to your MicroCloud

1. Create the certificates and trust them in LXD: [`docs/LXD-CREDENTIALS.md`](docs/LXD-CREDENTIALS.md).
2. Write a `config.toml` (git-ignored), e.g. `~/.config/mcui/config.toml`; see
   [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md). For plain-http local dev set
   `secure_cookies = false` under `[server]`.
3. Check it, create a login, and run. Every `mcui` command (so `make serve` and
   `make dev-backend` too) reads `-c <file>`, else `$MCUI_CONFIG`, else
   `~/.config/mcui/config.toml` if it exists. With the config there, nothing needs
   naming:

```bash
mcui check                             # endpoints, trust, members, metrics, features
mcui user add admin --role admin       # prompts for a password
make serve                             # or: make dev-backend (+ npm run dev for Vite)
```

Sign in at http://127.0.0.1:8000 (`make serve`) or http://localhost:5173 (Vite).
Pages:
- **Overview:** hosts, members, top instances and a live table.
- **Instances:** filters, bulk actions and the create wizard.
- **An instance page:** graphs, configuration, console and terminal, files, snapshots,
  backups, host devices and logs.
- **Profiles, Images and Projects.**
- **Member pages:** hardware, graphs, and evacuate/restore.
- **Storage:** pools with per-member capacity, and custom volumes with snapshots and
  attach/detach.
- **Ceph:** health, monitors (and which one is low on disk), OSDs with their balance and
  use by host, pools, latency and the busiest disks; balancing notes in
  [`docs/CEPH-METRICS.md`](docs/CEPH-METRICS.md#balance-and-capacity).
- **Networks:** create and edit per member, ACLs, forwards, load balancers, leases and the
  OVN overview.
- **Operations and Alerts** (with LXD's warnings).
- **Settings** (cluster admins): folders hidden from project admins, and the folder
  browser.

On LXD 6 (MicroCloud 3.4) there's more:
- a Placement groups page, and a placement group choice in the create wizard
- image registries on the Images page and in the image picker
- load-balancer pools with health checks
- multi-volume snapshots on the Snapshots tab
- child operations on the Operations page
- a forced evacuation when LXD refuses one for quorum (it doesn't always: see `docs/LIVE-TESTS.md` C2a)
- a DHCP ranges field for new OVN networks

**Who may do what:** cluster admins change anything and manage **Users**; cluster viewers
read everything. **Project users** see only the LXD projects granted to them, as viewer,
operator (lifecycle, consoles, files, snapshots) or admin of each. Operator and admin need
a restricted project, so LXD itself keeps them off the host. See
[`docs/USERS.md`](docs/USERS.md).

> **Security model:** microcloud-ui reaches LXD with one admin certificate for every user,
> so it enforces its users' rights itself rather than LXD doing it. Its host, config and
> certificate are as sensitive as LXD admin access, and LXD's own logs credit every change
> to microcloud-ui (who did it is in its **Audit** log). Read
> [Read this before deploying](docs/USERS.md#read-this-before-deploying-one-admin-connection-to-lxd)
> first.

Pick the time range (15 min to 1 year) above the graphs. History is collected in the background into `<data_dir>/metrics.db`.

Other user commands: `mcui user list`, `mcui user passwd <name>` (also signs the user
out), `mcui user delete <name>`, and for project users `mcui user add <name> --role
project`, `mcui user grant <name> <project> viewer|operator|admin` and `mcui user revoke
<name> <project>`. Cluster admins can do the same on the **Users** page or through the
`/api/users` endpoints ([`docs/USERS.md`](docs/USERS.md)). Users live in the config's `data_dir`, so a server started with another
config (or none) doesn't know them.

### Live tests and fixtures (run on a machine that reaches the cluster)

```bash
cd backend
MCUI_IT_CONFIG=~/.config/mcui/config.toml ../.venv/bin/pytest tests/integration -q --no-cov
../.venv/bin/mcui -c ~/.config/mcui/config.toml record-fixtures --out tests/fixtures/recorded
```

`record-fixtures` replaces IPs, MACs, fingerprints and certificates with
placeholders; review the files before committing them.

> If you copy `frontend/node_modules` between machines (e.g. from a Linux VM),
> delete it and run `npm ci` again: it contains platform-specific binaries.

### Moving development to a new machine

The repository holds no secrets. Everything reads one config file, kept outside the
repo at `~/.config/mcui/config.toml`:

- `mcui` (the server, `check`, `user`, `record-fixtures`, and so `make serve` and
  `make dev-backend`): `-c <file>`, else `$MCUI_CONFIG`, else
  `~/.config/mcui/config.toml` if it exists.
- `scripts/lxd_api.py`: `$MCUI_CONFIG`, else `~/.config/mcui/config.toml`.
- the integration tests: `$MCUI_IT_CONFIG`.

A new machine, or a new Claude Code session on it, picks everything up once those files
exist.

1. **Clone and install:** `git clone …`, then `make install`. This sets up `.venv` and
   `frontend/node_modules`; don't copy either between machines. Run `make hooks` if you
   want the pre-commit check.
2. **Copy from the old machine** (for example with `scp -r`):

   | What | Where |
   |---|---|
   | Config | `~/.config/mcui/config.toml` |
   | Cluster certificate (pinned) | `~/.config/mcui/certs/lxd-cluster.crt` |
   | Management certificate and key | `~/.config/mcui/certs/client.crt`, `client.key` |
   | Metrics certificate and key, if the config uses them | `~/.config/mcui/certs/metrics.crt`, `metrics.key` |
   | node_exporter password file and CA, if `[node_exporter]` uses HTTPS and auth | the paths named there |
   | Metric history and local users (optional) | `~/.local/share/mcui/` (the config's `data_dir`) |

3. **Fix the permissions**, because the app refuses keys that others can read:
   `chmod 700 ~/.config/mcui/certs && chmod 600 ~/.config/mcui/certs/*.key`.
4. **Check the paths** in the config. Paths written with `~/` carry over.
5. **Check the network:** the machine must reach every member on 8443, plus 9100
   (node_exporter) and 9283 (Ceph mgr) if you use them.
6. **Test it:**
   - `.venv/bin/mcui check` should be all OK.
   - `.venv/bin/python scripts/lxd_api.py GET "/1.0/instances?project=mcui-test"` should
     answer.
   - If you didn't copy `data_dir`, there are no users yet:
     `.venv/bin/mcui user add <name> --role admin`.
   - Then run `make serve`; its first line should name your config.

**Same certificates or new ones?** Copying the existing ones is simplest: LXD already
trusts them, so nothing changes on the cluster. If you'd rather keep keys on one machine,
make new ones on the new machine instead. Trust them in LXD
([`docs/LXD-CREDENTIALS.md`](docs/LXD-CREDENTIALS.md) §1–4), then revoke the old machine's
(§ Revoking).

A Claude Code session never needs a secret pasted into the chat. It uses these files
through the app and `scripts/lxd_api.py`. [`CLAUDE.md`](CLAUDE.md) briefs a new session on
the rules, the test cluster and the gotchas.

## LXD certificates

The backend talks to LXD with mutual TLS; browsers never need a certificate.
Step-by-step guide covering key generation on macOS, trusting the certs in
LXD, fetching the shared `cluster.crt` for verification, and testing with
curl: [`docs/LXD-CREDENTIALS.md`](docs/LXD-CREDENTIALS.md).
Configuration reference, including how to switch metrics to a dedicated port:
[`docs/CONFIGURATION.md`](docs/CONFIGURATION.md).
Never commit certs or keys (they are git-ignored).

## Licence

MIT, see [`LICENSE`](LICENSE).
