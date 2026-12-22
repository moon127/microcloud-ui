# Running microcloud-ui in production

There are two supported ways to run it. Both use the same config file and the same paths
(`/etc/mcui`, `/var/lib/mcui`) and serve HTTPS on port 8843.

| | **Ubuntu bundle + systemd** (§2–8) | **Container image** (§9) |
|---|---|---|
| What you copy | one tarball (about 11 MB) | an image (about 415 MB, or a 135 MB saved tarball) |
| Needs on the host | `python3-venv`, `openssl` from Ubuntu | Podman 4.4+ (or Docker on a non-member host) |
| Runs as | systemd unit, user `mcui` | Podman Quadlet (systemd) or Compose, uid 8843 |
| On a MicroCloud member | yes | Podman only, never Docker (§9) |
| HTTPS | built in (self-signed or your own certificate), or a reverse proxy (§10) | the same |
| Tested on | Ubuntu 26.04 and 24.04 VMs | Ubuntu 26.04 VM: Podman 5.7 Quadlet; Ubuntu 24.04 VM: Podman 4.9 Quadlet, Docker 29 Compose |

The bundle installs microcloud-ui as a systemd service on Ubuntu 26.04 or 24.04 (not
22.04: use the container image there). It is an
**offline bundle**: one tarball with the program, the web UI and every Python
dependency. The target machine needs only `python3`, `python3-venv` and `openssl`
from Ubuntu, and never contacts PyPI. The UI's links to this guide open it on GitHub, at
your version's tag; on a closed network, the same pages are the `docs/` folder of that
release's source.

For a development setup, see [DEVELOPMENT.md](dev/DEVELOPMENT.md) instead. New to it?
[Getting started](GETTING-STARTED.md) is the short version of this guide.

> **Before you deploy:** microcloud-ui uses **one LXD certificate with full cluster admin
> rights** for every user and enforces its users' rights itself. That makes the machine
> it runs on, its config, its data directory and that certificate as sensitive as LXD
> admin access. It's also why LXD's own logs credit every change to microcloud-ui.
> [`docs/USERS.md`](USERS.md#read-this-before-deploying-one-admin-connection-to-lxd)
> explains what follows from it.

## 1. Where to run it

Run **one** copy per cluster. It keeps its users, sessions and metric history in
SQLite and collects metrics in-process.

| Option | Good for | Watch out for |
|---|---|---|
| **On a cluster member** | Nothing extra to run; close to LXD | It shares the member's CPU and memory, and goes down with that member. Don't use ufw or the stock `nftables.conf` there ([HOST-METRICS.md](HOST-METRICS.md#lock-it-down)) |
| **A small Ubuntu VM or host alongside the cluster** | Stays up when a member is down; easy to firewall | One more machine to patch |
| **An Ubuntu instance on the cluster** | No extra hardware; can move between members | It can't show you the cluster if the cluster is what's broken. It needs a route to every member's 8443 |

The steps are the same for all three: inside an instance, run them in the instance.
This applies to both the bundle and the container image.

It needs to reach:

- every member's LXD API on **8443**, or the metrics port if you use one
- the Ceph mgr on **9283** and node_exporter on **9100**, if you use them

Browsers reach it on **8843** (HTTPS) by default. The history grows to roughly
0.5–0.7 GB a year for three members.

### Supported releases

| | MicroCloud 2.x | MicroCloud 3.4 LTS |
|---|---|---|
| LXD | 5.21 LTS (supported to June 2029) | 6.10 LTS (supported to June 2031) |
| Ceph | MicroCeph Squid (19.2) | MicroCeph Tentacle (20.2) |
| OVN | MicroOVN 24.03 | MicroOVN 26.03 |
| Kubernetes (beta) | no (needs LXD 6.6) | yes |
| Tested | live on a three-member cluster, and against its recorded API answers in every test run | live on a three-member cluster and in a single-machine VM |

Both are fully supported. The app reads each server's API extensions and shows only what
it supports, so MicroCloud 2.x gets everything except the LXD 6 additions:
- placement groups
- image registries in the image picker (6.10)
- OVN load-balancer pools with health checks (6.9/6.10)
- multi-volume snapshots
- nested child operations
- a forced evacuation when LXD refuses one for quorum
- OVN DHCP ranges (6.6)
- Kubernetes clusters (6.6: the volumes need LXD's guest API for storage)

`mcui check` lists anything hidden ("Unavailable") and warns about LXD releases missing the
October 2026 TLS security fix (update to 5.21.9 or 6.10.1).

**Evacuating members, two cautions** (seen on a three-member cluster):
- **Never evacuate a second member while one is out.** LXD 6.10 doesn't always refuse:
  on three members it let the second go, and every instance ran on one host.
- **On members with different CPUs, set `cluster.evacuate=migrate` on stateful VMs**
  (`migration.stateful=true`). A VM live-migrated to a newer CPU can't come back, and the
  restore then fails.

On **Ceph Tentacle** the mgr leaves out OSD performance counters by default, so the Ceph
page hides OSD used/size and per-operation latency until they're turned on
([CEPH-METRICS.md](CEPH-METRICS.md#ceph-tentacle-microcloud-34-lts)).

## 2. Get the bundle

Each [release](https://github.com/moon127/microcloud-ui/releases/latest) has four bundles
attached: Ubuntu 26.04 (`py3.14`) and 24.04 (`py3.12`), each for `x86_64` and `aarch64`
(check with `uname -m`). Pick the one whose Python matches the server's `python3`, and
download it on the server ([getting started](GETTING-STARTED.md#the-ubuntu-bundle-a-systemd-service)
has the command). Check it against the release's `SHA256SUMS` (from 0.6.3 on) with
`sha256sum -c SHA256SUMS --ignore-missing`: that catches a damaged or incomplete download.
It comes from the same release page, so it doesn't prove who made the bundle. The pre-release **edge** has the same four, built from the latest
development version (`X.Y.Z.devN`), for trying what's next.

**Or build your own,** from a copy of the repository with Python and Node installed:

```bash
make install          # once: venv + npm packages
make bundle           # Ubuntu 24.04 on x86_64
# make bundle PYVER=3.14            # Ubuntu 26.04
# make bundle ARCH=aarch64          # ARM servers
```

This writes `dist/mcui-<version>-py3.12-x86_64.tar.gz`, about 11 MB. It holds:

- the wheel, with the built web UI inside
- the dependency wheels for that Python and CPU
- `install.sh`, the systemd unit, the `mcui` admin wrapper, an example config, and this guide

The bundle fixes the exact dependency versions. Rebuild it to pick up updates.

Copy a bundle you built to the server:
```bash
scp dist/mcui-*-py3.12-x86_64.tar.gz <user>@<server>:/tmp/
```

## 3. Install

On the server:
```bash
sudo apt install python3-venv openssl        # python3 is already there on Ubuntu
cd /tmp && tar xzf mcui-*-py3.12-x86_64.tar.gz && cd mcui-*-py3.12-x86_64
sudo ./install.sh
```

`install.sh` is safe to run again. It stops with a clear message if the bundle was
built for a different Python version. It sets up the following:

| What | Where |
|---|---|
| System user and group `mcui`, uid/gid 8843 like the container image (any free id if 8843 is taken), no login shell | |
| Program: a virtualenv per install; `current` links to the one running | `/opt/mcui/<version>-<timestamp>`, `/opt/mcui/current` |
| Config: written once and never overwritten (root:mcui, 0640) | `/etc/mcui/config.toml` |
| Keys and certificates: owned by `mcui`, keys 0600 | `/etc/mcui/certs/` |
| Data: `mcui.db` (users, sessions, audit) and `metrics.db` (history) | `/var/lib/mcui/` |
| HTTPS certificate: self-signed for the host's names and IPs, made by the `mcui` user if either file is missing or empty (an incomplete pair is replaced; its key is kept as `ui.key.old`) | `/var/lib/mcui/tls/ui.{crt,key}` |
| systemd unit: enabled, then restarted | `/etc/systemd/system/mcui.service` |
| `mcui` admin command: runs as the `mcui` user with the system config | `/usr/local/bin/mcui` |

It finishes by checking that the service is running. If the service isn't running, it shows the
service status.

## 4. First-time setup

**An admin user:**
```bash
sudo mcui user add admin --role admin        # asks for the password twice
```

**LXD credentials.** Make the client keys on the server, so they never leave it:
```bash
sudo -u mcui bash -c 'cd /etc/mcui/certs &&
  openssl ecparam -name secp384r1 -genkey -noout -out client.key &&
  openssl req -new -x509 -sha384 -days 3650 -key client.key -subj /CN=microcloud-ui -out client.crt &&
  openssl ecparam -name secp384r1 -genkey -noout -out metrics.key &&
  openssl req -new -x509 -sha384 -days 3650 -key metrics.key -subj /CN=microcloud-ui-metrics -out metrics.crt &&
  chmod 600 *.key'
```
Then trust `client.crt` and `metrics.crt` in LXD, and fetch the cluster certificate
as `/etc/mcui/certs/lxd-cluster.crt`. Follow [LXD-CREDENTIALS.md](LXD-CREDENTIALS.md) §2–4.

If you install it on a member, you can read the cluster certificate directly:
```bash
sudo install -o mcui -g mcui -m 644 /var/snap/lxd/common/lxd/cluster.crt /etc/mcui/certs/lxd-cluster.crt
```

**Config.** Uncomment `[lxd]` (and `[metrics]`, if you made the metrics pair) in
`/etc/mcui/config.toml`, and fill in the member addresses and `server_name`. Every key is
described in [CONFIGURATION.md](CONFIGURATION.md). Then:
```bash
sudo mcui check                  # LXD reachable, cert trusted, metrics scrape per member
sudo systemctl restart mcui
```

Open `https://<server>:8843/`. Your browser will warn about the self-signed
certificate until you trust it (`/var/lib/mcui/tls/ui.crt`) or replace it (§5).

## 5. HTTPS

The service serves HTTPS itself, using `[server] tls_cert` and `tls_key`. Session cookies
are only sent over HTTPS (`secure_cookies = true`), so plain HTTP won't let you
sign in.

- **Your own certificate:** put it in `/etc/mcui/certs/` (for example `ui.crt` and `ui.key`).
  Point `tls_cert` and `tls_key` at those files, then run `sudo systemctl restart mcui`.
  Keep the key owned by `mcui` with mode 0600, or the service refuses to start. A certificate
  chain goes in the `.crt` file, server certificate first. The self-signed pair in
  `/var/lib/mcui/tls/` is then unused.
- **Port 443:** set `port = 443`, then run `sudo systemctl edit mcui` and add:
  ```ini
  [Service]
  AmbientCapabilities=CAP_NET_BIND_SERVICE
  CapabilityBoundingSet=CAP_NET_BIND_SERVICE
  ```
- **Behind a reverse proxy** that handles HTTPS and certificate renewal (Let's Encrypt)
  for you: NGINX Proxy Manager, Cosmos Cloud, Caddy or plain nginx. See §10.

## 6. Who can reach it

Anyone who signs in as an admin can manage the whole cluster. The server holds a
certificate with full LXD access, so treat the machine like LXD itself:

- Bind to the management network: set `host` to that address, not `0.0.0.0`, when the
  machine has other networks.
- Limit access to admins' networks, using a separate firewall or a dedicated nftables table.
  On cluster members, never use ufw or the stock `nftables.conf`
  ([HOST-METRICS.md](HOST-METRICS.md#lock-it-down)).
- Give people their own accounts (`sudo mcui user add <name>`, `--role viewer` for
  read-only). Every change is recorded in the audit log.

Every response carries a content security policy (own scripts only, no framing,
websockets only to the same host), `X-Content-Type-Options: nosniff`,
`X-Frame-Options: DENY` and `Referrer-Policy: same-origin`, and HSTS over HTTPS.
A reverse proxy needn't add them; if it does, keep its CSP at least as strict. The CSP
allows websockets to the `Host` the request arrived with; a proxy that rewrites `Host`
is fine, as `'self'` covers the browser's own origin.

**Sign-in throttling behind a proxy:** set `forwarded_allow_ips` to the proxy's address,
so the app sees each client's address. Otherwise every client shares the proxy's address,
and 30 failed sign-ins from anyone in 5 minutes hold up everyone's. Don't use `"*"` when
clients can reach the app directly: they could then claim any address (`mcui check` warns).

The systemd unit runs the service as the unprivileged `mcui` user, with no capabilities
and a read-only system. It can write only to `/var/lib/mcui`, has no access to home
directories, and has a private `/tmp` and devices. Check it with
`systemd-analyze security mcui`.

## 7. Day to day

```bash
systemctl status mcui
journalctl -u mcui -f                  # logs (requests, collector errors)
sudo mcui check                        # connectivity, certs, metrics, node_exporter
sudo mcui user list | add | passwd | delete
sudoedit /etc/mcui/config.toml && sudo systemctl restart mcui
```

A config error, or a database from a newer version (after going back to an older
one), stops the service with exit code 2 and doesn't restart it in a loop. The reason is in `journalctl -u mcui`, for example a key readable by others: run `chmod 600`.

**Upgrade:** download the new bundle (and check it, §2), unpack it and run `sudo ./install.sh`. The new version
goes into a new directory, and `current` is switched over. Read the release notes, and
[upgrading from older releases](#upgrading-from-older-releases) if you're skipping some.

**Roll back:** `install.sh` prints the previous directory, and the last three installs are kept:
```bash
ls /opt/mcui
sudo ln -sfn /opt/mcui/<previous> /opt/mcui/current && sudo systemctl restart mcui
```
A newer version may have changed the databases, so back up before upgrading (below): going
back past such a change needs that backup.

**Upgrading Ubuntu under the bundle** (for example 24.04 → 26.04 with
`do-release-upgrade`): the bundle is built for one Python, and the release upgrade
replaces it (3.12 → 3.14). After the reboot the service fails in a loop with
`ModuleNotFoundError: No module named 'mcui'`. Install the bundle for the new Python,
the py3.14 one for 26.04, with `sudo ./install.sh`; users, data, config and the
self-signed certificate are kept. Directories kept for rollback from before the upgrade
won't run any more, so roll back only to an install made after it. (Tested from 24.04.5 to
26.04.1 in a VM.)

**Backup:** copy `/etc/mcui` (config and keys) and `/var/lib/mcui`.

- `mcui.db` is small and holds the users and the audit log.
- `metrics.db` is only history; you can leave it out.

For a consistent copy without stopping the service:
```bash
sudo apt install sqlite3
sudo -u mcui sqlite3 /var/lib/mcui/mcui.db ".backup /var/lib/mcui/mcui-backup.db"
```
Or run `sudo systemctl stop mcui`, copy the files, then start it again.

**Instance and volume backups (LXD's, not the app's):** the Backups tab asks LXD to make
the tarball, and LXD keeps it on the member running the instance, under that member's
`storage.backups_volume` (by default its root disk: `/var/snap/lxd/common/lxd/backups`).
Big instances need room there; point `storage.backups_volume` at a volume if the root
disk is small. Downloads and imports stream through microcloud-ui without being held in
memory or written to its disk, so a reverse proxy in front needs a large enough body
size and long enough timeouts (§10).

**Uninstall:**

- `sudo ./install.sh --uninstall` removes the service and the program, and keeps the config and data.
- `--purge` also removes `/etc/mcui`, `/var/lib/mcui` and the `mcui` user.
- Revoke the certificates in LXD as well ([LXD-CREDENTIALS.md](LXD-CREDENTIALS.md#revoking)).

## 8. Troubleshooting

| Symptom | Cause |
|---|---|
| `this bundle is for Python 3.12 but python3 is 3.14` | Built for another Ubuntu (here 24.04, installing on 26.04). Use the bundle with the server's Python: py3.14 for 26.04, py3.12 for 24.04 (22.04 isn't supported) |
| Service stopped, journal says `config error: … chmod 600` | A key is readable by group or other, or not owned by `mcui` |
| Service stopped, journal says `the database … is from a newer microcloud-ui` | You went back to an older version after upgrading. Install the newer one again, or restore the database from a backup made before upgrading |
| Browser: certificate warning | The self-signed `ui.crt`. Trust it or install your own (§5) |
| Sign-in does nothing | You're on plain HTTP. Use `https://` (or the proxy's HTTPS) |
| Console or terminal: "cross-origin websocket refused" | A proxy changed the `Host` header (§5) |
| "LXD is not configured" | `[lxd]` is still commented out in the config |
| `mcui check`: certificate not trusted | `client.crt` isn't trusted in LXD yet ([LXD-CREDENTIALS.md](LXD-CREDENTIALS.md) §3) |

### After a reboot, instances on OVN get no network (MicroOVN 26.03)

On MicroOVN 26.03, a member that reboots (for example during `do-release-upgrade`) can
come back with OVS stuck in `flow-restore-wait`. ovn-controller is meant to clear it and
sometimes doesn't. OVS then forwards nothing: instances on OVN networks get no DHCP
address, can't ping their gateway even with a static IP, and no chassis claims the
gateway ports. The OVN page shows each network as having "no active gateway chassis"
(`ovn-sbctl: no row "" in table Chassis`). Check and clear it on each member:

```
sudo microovn.ovs-vsctl get open . other_config:flow-restore-wait   # "true" = stuck
sudo snap restart microovn.chassis                                  # try this first
sudo microovn.ovs-vsctl set open . other_config:flow-restore-wait=false
```

Seen after an upgrade to Ubuntu 26.04; clearing it on all three members brought DHCP,
gateways and external traffic back.

### The app says LXD can't be reached, or `lxc` hangs (an LXD update stuck partway)

LXD is installed as a *snap*: a package that updates itself in the background (snap calls
an update a *refresh*). In a cluster, a member that has refreshed waits for all the others
to reach the same version. Until then its API accepts connections but never replies:
`lxc` commands on it hang, and the app's pages time out or say LXD can't be reached. If
one member can't refresh, the others can wait for days, until snapd forces the refresh.

The usual reason is an `lxc` command still running on that member, such as a shell
opened with `lxc exec … bash` or `lxc shell` and left open, or a script or cron job
calling `lxc`: snapd won't refresh a snap while one of its commands is running.

Log in to each member (each machine in your MicroCloud) and run:

```
snap list lxd
snap warnings
```

Read the **Notes** column. A member that refreshed shows `waiting`; the stuck one shows
`error` and an older **Rev**:

```
Name  Version         Rev    Tracking   Publisher   Notes
lxd   6.10.3-294ca4a  41632  6/stable   canonical✓  in-cohort,waiting    (refreshed)
lxd   6.10.2-fa810fd  41487  6/stable   canonical✓  in-cohort,error      (stuck)
```

On the stuck member, `snap warnings` says `cannot refresh (lxd) due running apps`. (An
older snapd may not show these notes: the member whose Rev differs from the others is the
stuck one, and `snap changes lxd` shows its failed refresh.)

On the stuck member:

1. Close any terminal still running `lxc exec` or `lxc shell`. If you can't find it, list
   the `lxc` commands still running and stop them with `sudo kill <number>`, using the
   first column. Your instances keep running: this only ends those commands.

   ```
   pgrep -af '/snap/lxd/.*/lxc|lxc (exec|shell|console|monitor)'
   ```

2. Refresh LXD by hand. `--cohort=+` keeps every member on exactly the same version; it
   also sticks for later refreshes, which is what LXD advises for clusters
   (`--leave-cohort` undoes it).

   ```
   sudo snap refresh lxd --cohort=+
   ```

The other members carry on by themselves within a few minutes. From a member that answers
(`lxc` hangs on one still waiting), `lxc cluster list` shows every member ONLINE again.

**To keep refreshes out of working hours**, give every member the same maintenance window
(here Sundays 02:00 to 04:00). It applies to every snap on the machine, not just LXD.
Members don't refresh at the same moment, so a short wait inside the window is normal.
Keep every member on the same timezone.

```
sudo snap set system refresh.timer=sun,02:00-04:00
```

Or hold LXD and refresh it yourself, one member at a time. `--hold` stops LXD's
automatic updates until you refresh it, so remember to:

```
sudo snap refresh --hold lxd
sudo snap refresh lxd --cohort=+      # later, when you choose
```

## Upgrading from older releases

Upgrading usually needs nothing beyond the usual steps. Note:

- **Kubernetes apps' health checks, before 0.10.0:** they also restart the app when it
  keeps failing. From 0.10.0 a check only marks the app **Ready** unless you tick **Also
  restart it when the check keeps failing**. Apps made earlier keep restarting: **Edit**
  one and the box shows ticked; untick it to stop. A script that edits apps through the
  API should now send `"restart": true` in a check it wants restarting: left out, it's
  off.

- **Disaster recovery set up with LXD's commands from an earlier guide:** that guide gave
  the link's group `server admin`. It needs much less: give `dr-link` `can_view` and
  `operator` on each protected project (`lxc auth group permission add dr-link project
  <project> can_view`, and the same with `operator`), then `lxc auth group permission
  remove dr-link server admin`, on both sides.

- **To 0.7.0 or later:** the database moves on (Ceph care's history of actions joins the
  app's own tables), and older versions can't open it afterwards (going back, versions
  before 0.7.0 restart over and over with a traceback, rather than stopping). Back up first: the
  bundle as in [Day to day](#7-day-to-day), the container as in
  [Podman Quadlet](#92-podman-quadlet-recommended-fine-on-a-microcloud-member)
  (**Backup**).
- **To 0.7.0 or later, if you used Ceph care** (Ceph maintenance's name before 0.7.0,
  `[experimental] features = ["cephcare"]`): it's now **Ceph maintenance (beta)**, a
  **Maintenance** tab on the Ceph page (now **Health & space**), switched on once at the
  first start; after that the line is ignored and can be removed, and it's switched on or
  off on **Settings → Features (beta)**. Its keys stay where they are. Its alerts move from the rule *Experimental
  features* to *Ceph maintenance*: a config file that switches off `experimental` under
  `[alerts] disabled` should name `ceph_maintenance` too (a warning at start says so).
- **If you made Ceph care's key on an edge build before 0.6.5:** that key can also start
  Ceph's balancer, which moves data between disks. Check, on a member (the `grep` keeps
  the secret key off your screen): `sudo microceph.ceph auth get client.mcui | grep caps`.
  If its `caps mgr` line says `allow r`, narrow it with
  [one command](CEPH-MAINTENANCE.md#update-the-keys-rights); the key and the app keep
  working, with nothing to copy again or restart.
- **To 0.6.0 or later from 0.5.x or older:** the database moves on (Kubernetes' tables
  join the app's own), and older versions can't open it afterwards. Back up first.
  Kubernetes, if you used it as an experimental feature (`[experimental] features =
  ["k3s"]` in the config, or any clusters), is switched on once at the first start; after
  that the line is ignored and can be removed. Its alerts move from the rule
  *Experimental features* to *Kubernetes*: a config file that switches off
  `experimental` under `[alerts] disabled` should name `kubernetes` too (a warning at
  start says so).
- **Kubernetes clusters made before 0.5.5:** their workers joined with the cluster's
  server token, kept on each worker, so root on such a worker could join a server. Newer
  clusters give workers a token of their own. To change an older cluster, make it again.
- **To 0.3.3 or later, container installs:** older versions showed `mcui.service` as
  **failed** after a stop or restart (harmless). Don't add `PodmanArgs=--init`.
- **To 0.2.0 or later from 0.1.x:** users are migrated to the new roles
  ([users](USERS.md#upgrading-from-01x)).

## 9. Containers (Podman Quadlet, Docker, Compose)

The image (`deploy/container/Containerfile`) is built in three stages: the web UI with
Node 22, the program with its dependencies in a virtualenv, and an `ubuntu:26.04` runtime
with only `python3`, `openssl`, `ca-certificates` and `ceph-common` added (the last for
Ceph maintenance; it's most of the image's size).

- It runs as **uid/gid 8843** (`mcui`) and needs no capabilities.
- It works with a read-only root filesystem.
- It ships `deploy/config.example.toml` as `/etc/mcui/config.toml` and keeps its data in
  the `/var/lib/mcui` volume.
- On first start it makes a self-signed certificate in `/var/lib/mcui/tls`.
- Its health check calls `/api/health`.

### 9.1 Get the image

Releases are published to the GitHub Container Registry for amd64 and arm64
(the same releases as the bundles):
```bash
sudo podman pull ghcr.io/moon127/microcloud-ui:latest     # or :X.Y.Z
sudo podman tag ghcr.io/moon127/microcloud-ui:latest mcui:latest
```
Tagging it `mcui:latest` lets the Quadlet and Compose files below work unchanged. To
use the registry name directly, set `Image=ghcr.io/moon127/microcloud-ui:latest` in
the Quadlet; adding `AutoUpdate=registry` lets `podman auto-update` upgrade it.

**Following development instead:** `:edge` is the tip of `main`, rebuilt after every
push that passes CI (`:edge-<sha>` pins one build). It's for trying what's next, not for
production. In the Quadlet:
```ini
Image=ghcr.io/moon127/microcloud-ui:edge
AutoUpdate=registry
```
then `sudo systemctl enable --now podman-auto-update.timer` checks daily; run
`sudo podman auto-update` to update straight away. To go back to releases, set
`:latest` again. Going back from edge to an older release isn't tested, so back up
the volume first (§9.2 Backup).

To build it yourself, on a machine with Podman or Docker and internet access:
```bash
make image                 # mcui:<version> and mcui:latest (ENGINE=docker to choose)
make image-save            # dist/mcui-image-<version>.tar.gz, about 135 MB
scp dist/mcui-image-*.tar.gz <user>@<server>:/tmp/
```

`make image` builds with `--network=host`. Inside an LXD instance on an OVN network
(MTU 1442), a container bridge's default MTU of 1500 stalls HTTPS downloads.

On the server:
```bash
sudo podman load -i /tmp/mcui-image-*.tar.gz          # or: sudo docker load -i …
```

### 9.2 Podman Quadlet (recommended; fine on a MicroCloud member)

A Quadlet is a systemd unit that runs the container. Podman 4.4 or newer supports it,
and Ubuntu 24.04 has 4.9. The unit file `deploy/container/mcui.container`:

- uses the **host's network**, so Podman adds no NAT or firewall rules to the host;
  that suits a MicroCloud member
- mounts `/etc/mcui` read-only and the `mcui-data` volume
- runs with a read-only root filesystem, no capabilities and no-new-privileges

```bash
sudo apt install podman
sudo install -d -o root -g 8843 -m 0750 /etc/mcui
sudo install -d -o 8843 -g 8843 -m 0700 /etc/mcui/certs
sudo install -o root -g 8843 -m 0640 deploy/config.example.toml /etc/mcui/config.toml
sudo install -m 0644 deploy/container/mcui.container /etc/containers/systemd/
sudo systemctl daemon-reload && sudo systemctl start mcui
sudo podman exec -it mcui mcui user add admin --role admin
```

The two files are in the repository. They're also in the bundle, as `config.example.toml` and
`container/mcui.container`. The Quadlet starts at boot: its `[Install]` section takes the
place of `systemctl enable`.

- **LXD credentials:** there's no `mcui` user on a container host, so make the files as
  root and hand them to uid 8843
  ([getting started](GETTING-STARTED.md#3-let-microcloud-ui-into-lxd) has the commands),
  then trust them in LXD as in §4. Fill in `[lxd]`, run `sudo podman exec mcui mcui check`
  and `sudo systemctl restart mcui`. The container sees `/etc/mcui` at the same path, so
  the config is the same as the bundle's.
- **Ceph maintenance (beta)** works in the container too (the image has `ceph-common`, so skip installing it). As with the LXD credentials, give its key to uid 8843 rather than `mcui`: [its guide](CEPH-MAINTENANCE.md#give-it-a-key) has the commands.
- **`mcui check` when the container won't start** (a config error, or a database from a
  newer version, stops it with exit code 2):
  run the check in a throwaway container instead:
  ```bash
  sudo podman run --rm --network host -v /etc/mcui:/etc/mcui:ro -v mcui-data:/var/lib/mcui mcui:latest check
  ```
- **HTTPS:** to give the self-signed certificate the names browsers use, uncomment
  `Environment=MCUI_TLS_SAN=…` in the unit file. That only takes effect before the first
  start, or after deleting `/var/lib/mcui/tls`. To take a copy to trust:
  `sudo podman cp mcui:/var/lib/mcui/tls/ui.crt .`.
  Your own certificate goes in `/etc/mcui/certs` as in §5.
- **Day to day:**
  - `systemctl status mcui` and `journalctl -u mcui`
  - `sudo podman healthcheck run mcui`
  - `sudo podman exec mcui mcui user list`
  
  A config error, or a database from a newer version, stops it with exit code 2 and
  doesn't restart it, as with the bundle.
- **Upgrade:** pull the new release by its version, so the old one keeps a name to go back
  to, and point `mcui:latest` at it:
  ```bash
  sudo podman pull ghcr.io/moon127/microcloud-ui:<new version>
  sudo podman tag ghcr.io/moon127/microcloud-ui:<new version> mcui:latest
  sudo systemctl restart mcui
  ```
  (With a loaded image tarball, `podman load` then tag it the same way.)
- **Roll back:** `sudo podman tag ghcr.io/moon127/microcloud-ui:<old version> mcui:latest`
  (pull it first if it's gone), then restart. Going back past a release that changed the
  database needs a backup made before upgrading to it.
- **Backup:** `/etc/mcui`, plus the volume: stop the service, then
  `sudo podman volume export mcui-data -o mcui-data.tar`.
- **Uninstall:**
  ```bash
  sudo systemctl stop mcui && sudo rm /etc/containers/systemd/mcui.container
  sudo systemctl daemon-reload
  sudo podman volume rm mcui-data && sudo podman rmi mcui:latest
  ```

### 9.3 Docker and Compose (not on a MicroCloud member)

**Don't install Docker on a cluster member.** Docker sets the host's firewall `FORWARD`
policy to `DROP`, which breaks LXD bridges and OVN. On a member, use the bundle or the
Podman Quadlet. On a separate host, `deploy/container/compose.yaml` runs the same container:

- read-only root filesystem, all capabilities dropped, no-new-privileges
- port 8843 published, `./etc-mcui` mounted as `/etc/mcui`, and a `mcui-data` volume

```bash
cd deploy/container
mkdir -p etc-mcui/certs && cp ../config.example.toml etc-mcui/config.toml
sudo chown -R 8843:8843 etc-mcui
MCUI_TLS_SAN="DNS:mcui.example.org" docker compose up -d     # builds the image if needed
docker compose exec mcui mcui user add admin --role admin
```

If the Docker host is itself an LXD instance on an OVN network, the bridge's 1500 MTU
stalls HTTPS to LXD. Set the MTU to 1442, using the commented block at the end of
`compose.yaml`. The plain `docker run` equivalent is the same set of options: `--read-only`,
`--cap-drop ALL`, `--security-opt no-new-privileges`, `-p 8843:8843`, and the two volumes.

Docker's restart policies can't leave out an exit code, so a config error, or a database
from a newer version, keeps the container restarting rather than stopping it: the reason
is in `docker compose logs mcui`.

**Ceph maintenance (beta)** works with Compose too: its key goes in `etc-mcui/ceph`, owned by 8843 (run the `chown -R 8843:8843 etc-mcui` again after adding it), as [its guide](CEPH-MAINTENANCE.md#give-it-a-key) shows.

### 9.4 Container troubleshooting

| Symptom | Cause |
|---|---|
| `config error: cannot read config` or permission denied on `/etc/mcui` | The files aren't readable by uid 8843. Use the owners in §9.2 |
| Key refused (`chmod 600`) | Keys must be mode 0600 and owned by 8843. Docker or Kubernetes secrets mounted 0444/0644 won't do: mount the file instead |
| Builds or LXD connections hang inside an LXD instance | The bridge MTU is larger than the host's (§9.1, §9.3) |
| Switching between the bundle and the container | Both use uid 8843 and the same `/etc/mcui` and `/var/lib/mcui`, and both are `mcui.service`: the bundle's unit in `/etc/systemd/system` hides the Quadlet's. To the container: `sudo ./install.sh --uninstall` (keeps config and data), install the Quadlet, `daemon-reload`, start. Back: remove `/etc/containers/systemd/mcui.container`, `daemon-reload`, run `install.sh`. `install.sh` resets the config's group and the owner of `certs/` on every run |
| `podman run` shows no health status | The image was built in OCI format. `make image` uses `--format docker` with Podman |

## 10. Behind a reverse proxy (NGINX Proxy Manager, Cosmos, Caddy, nginx)

Let a proxy you already run handle HTTPS. It gets and renews short-lived certificates such
as Let's Encrypt's, so you never copy certificates into mcui. mcui then serves plain HTTP
to the proxy only.

| | Built-in HTTPS (§5) | Behind a proxy |
|---|---|---|
| Certificates | self-signed, or files you renew and copy in | the proxy's, renewed automatically |
| Extra service | none (suits a MicroCloud member) | the proxy, usually on another host |
| Extras | | one place for all your sites; optional SSO, IP rules or rate limits at the edge |

Each recipe below was tested on Ubuntu 24.04 with mcui as the bundle, using the proxy's
default settings. Recipes that need no changes say so.

- **Tested:** sign-in, the Secure cookie, the console websocket's Origin check, a
  150-second idle websocket and a 50 MB upload.
- **Versions:** NGINX Proxy Manager 2.17.0 and Caddy 2.6.2 in their default setups; Cosmos
  as the then-current `azukaar/cosmos-server:latest`.
- **Not tested:** real Let's Encrypt certificates, because the test machine had no public
  DNS name. Each proxy served a self-signed certificate instead.

### 10.1 What every proxy setup needs

1. **mcui config:** comment out `tls_cert` and `tls_key`, and keep `secure_cookies = true`.
   The browser talks HTTPS to the proxy, so the cookie works. Set `host` to:
   - `127.0.0.1` if the proxy runs on the same machine, outside a container
   - otherwise the address the proxy connects to, such as the management IP, firewalled so
     only the proxy can reach port 8843 (§6)

   ```toml
   [server]
   host = "192.0.2.10"                       # or 127.0.0.1
   port = 8843
   # tls_cert = …                            # commented out: the proxy does HTTPS
   # tls_key  = …
   secure_cookies = true
   public_url = "https://mcui.example.org"   # what browsers type (see 4)
   forwarded_allow_ips = "192.0.2.20"        # the proxy's address (see 5)
   ```
2. **Websockets** must be allowed. The console, terminal and live updates use them on
   `/api/…`.
3. **Timeouts:** mcui pings every websocket every 20 seconds, so an idle console survives a
   proxy's read timeout (NGINX Proxy Manager's 90 seconds, for example). A *total* request
   deadline still ends a console session when it expires (Cosmos, §10.3).
4. **`Host` and `public_url`:** mcui refuses a websocket whose browser Origin doesn't match
   the `Host` header it receives. This protects against cross-site websocket hijacking.
   - A proxy that keeps `Host` needs nothing: NGINX Proxy Manager, Caddy, and Cosmos by
     default.
   - A proxy that rewrites `Host`, or drops a non-standard port from it, needs `public_url`
     set to exactly what the browser shows: scheme, name and any port, such as
     `https://mcui.example.org:8443`. Other sites are still refused.
5. **`forwarded_allow_ips`:** without it, every request is logged with the proxy's address.
   List the proxy's IP or network (for example `"192.0.2.20"` or `"172.17.0.0/16"`). Only
   those addresses are trusted to set `X-Forwarded-For`, so others can't fake a client IP.
6. **Uploads:** image tarballs and file uploads can be large. Allow big request bodies.
   NGINX Proxy Manager allows 2000 MB and Caddy sets no limit. A 50 MB upload went through
   Cosmos's defaults in testing.
7. **Proxy to mcui:** plain HTTP is fine on the same machine or a trusted network. Across an
   untrusted one, leave mcui's HTTPS on and have the proxy connect with `https://`. The
   proxy then talks to the self-signed certificate, so tell it not to verify (NPM doesn't
   by default; in Cosmos, *Accept insecure HTTPS target*).
8. **Docker:** NGINX Proxy Manager and Cosmos run on Docker, so put them **on another host
   or VM, never on a MicroCloud member** (§9.3). Caddy and nginx are fine anywhere.
9. **Internal-only names:** for names like `mcui.lan.example.org`, Let's Encrypt needs the
   **DNS challenge**. NPM, Cosmos and Caddy (with a DNS plugin) all support it.

**Containers:** with the image (§9) behind a proxy, the container's health check falls back
to plain HTTP by itself (tested).
- **Podman Quadlet:** it uses the host network, so set `host` in `/etc/mcui/config.toml` as
  above.
- **Compose / `docker run`:** keep `host = "0.0.0.0"` inside the container, and publish the
  port only where the proxy connects, for example `127.0.0.1:8843:8843` or
  `<management IP>:8843:8843`.

### 10.2 NGINX Proxy Manager

*Hosts → Proxy Hosts → Add Proxy Host:*

- **Details:**
  - **Domain Names:** `mcui.example.org`
  - **Scheme:** `http` (or `https`, see 10.1 point 7)
  - **Forward Hostname / IP:** mcui's address; **Forward Port:** `8843`
  - **Websockets Support:** **on** (required)
  - *Block Common Exploits* and *Cache Assets*: optional; tested off
- **SSL:**
  - **SSL Certificate:** *Request a new Certificate* (Let's Encrypt), with *Use a DNS
    Challenge* for internal-only names
  - **Force SSL:** on. HTTP/2 and HSTS are optional.
- **Advanced:** nothing needed.

Its defaults were enough in testing: a 90-second read timeout (pings keep consoles open)
and a 2000 MB upload limit. NGINX Proxy Manager 2.17.0 passes the browser's port in `Host`,
so even a non-standard public port worked without `public_url`.

Set `forwarded_allow_ips` to NPM's address. That's its host's IP, or the Docker network
(`172.17.0.0/16`) if mcui runs on the same host.

When starting NGINX Proxy Manager, mount **both** `/data` and `/etc/letsencrypt` as
volumes. It refuses to start if `/etc/letsencrypt` isn't mounted.

### 10.3 Cosmos Cloud

*URLs → Create URL*, or add mcui as a ServApp from `deploy/container/compose.yaml`:

- **Mode:** *Reverse proxy* to `http://<mcui address>:8843`, or the ServApp.
- **Source:** *Use host* with `mcui.example.org`. Cosmos gets the Let's Encrypt
  certificate for it, using a DNS challenge if you set one up.
- **Timeout:** the default is **4 hours (14 400 000 ms), and it's a total deadline,
  websockets included.** A console or terminal session is cut when it expires, however
  busy it is (tested with 60 seconds: closed at 60 s). Raise it (for example to 24 h) if
  you keep consoles open longer.
- **Throttle** (10 000 a minute), **SmartShield** and **Block common bots:** the defaults
  were fine.
- **Spoof hostname:** leave it **off**. With it on, Cosmos sends mcui's own address as
  `Host` and consoles are refused, unless you set `public_url` (tested both ways).
- **Authentication required:** Cosmos's own login in front of mcui works, but you then sign
  in twice. mcui doesn't yet accept the proxy's login as its own; that may come in a
  later release.

Cosmos adds HSTS and `frame-ancestors 'self'` headers; mcui is fine with both. Set
`forwarded_allow_ips` to Cosmos's address. With Cosmos on the host network, that's its
host's IP.

### 10.4 Caddy

Caddy gets and renews Let's Encrypt certificates by itself:
```caddyfile
mcui.example.org {
	reverse_proxy 192.0.2.10:8843
}
```
Websockets, keeping the original `Host`, `X-Forwarded-For` and no upload limit are its
defaults (tested with a local certificate: everything worked with no extra settings).
Set `forwarded_allow_ips` to Caddy's address.

### 10.5 nginx

```nginx
map $http_upgrade $connection_upgrade { default upgrade; '' close; }   # in http {}

server {
    listen 443 ssl;
    server_name mcui.example.org;
    # ssl_certificate … (certbot or similar)

    location / {
        proxy_pass http://192.0.2.10:8843;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;          # keeps the port
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        client_max_body_size 0;                    # large uploads
        proxy_request_buffering off;               # stream uploads (backups, ISOs)
        proxy_buffering off;                       # and downloads, without temp files
        proxy_read_timeout 3600s;                  # slow answers, e.g. big backup imports
    }
}
```
(`$host` drops the port: use `$http_host`, or set `public_url`.)

### 10.6 Troubleshooting behind a proxy

| Symptom | Cause |
|---|---|
| Console or terminal: "cross-origin websocket refused" | The proxy rewrote `Host` (Cosmos *Spoof hostname*, nginx `$host` on a non-standard port). Set `public_url` to the exact browser address, or keep `Host` |
| Console doesn't connect at all | Websockets aren't enabled in the proxy (NPM *Websockets Support*) |
| Console closes after a fixed time, even when busy | A total request deadline: Cosmos route *Timeout* |
| Upload fails with 413 | The proxy's body size limit (`client_max_body_size` in nginx or NPM *Advanced*) |
| Sign-in does nothing | The browser reaches the proxy over plain HTTP. Use HTTPS. Keep `secure_cookies = true` |
| Every log line shows the proxy's IP | Set `forwarded_allow_ips` to the proxy's address |
| 502 or connection refused from the proxy | mcui listens on `127.0.0.1` but the proxy is elsewhere or in a container. Set `host` to an address the proxy can reach |

---

Back to [the docs](README.md) · [Glossary](GLOSSARY.md)
