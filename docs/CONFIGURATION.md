# microcloud-ui configuration

Everything microcloud-ui reads from its config file, and the settings kept on the
**Settings** page instead.

Config is TOML. An installed microcloud-ui (the bundle or the container) reads
`/etc/mcui/config.toml`, and `sudo mcui …` commands use the same file. (In general `mcui`
reads `--config <file>`, else `MCUI_CONFIG`, else `~/.config/mcui/config.toml` for
development, else nothing: built-in defaults, no cluster, data in `./data`.) `mcui serve`
logs which on start. Any key can be overridden with an env var `MCUI_<SECTION>__<KEY>`,
e.g. `MCUI_METRICS__PORT=8444`. Env vars win over the file. Unknown keys are errors. `~`
is expanded in paths.

## Example

Every section, with the values an installed microcloud-ui uses (keys left out take their
defaults).

```toml
[server]
data_dir = "/var/lib/mcui"         # users, grants, sessions, audit (mcui.db) and history (metrics.db)
secure_cookies = true              # session cookie only over HTTPS
session_hours = 12
host = "0.0.0.0"                   # where it listens; 127.0.0.1 behind a proxy on the same machine
port = 8843
tls_cert = "/var/lib/mcui/tls/ui.crt"   # serve HTTPS directly; set both or neither
tls_key  = "/var/lib/mcui/tls/ui.key"   # key: chmod 600
# max_upload_bytes = 68719476736   # largest upload (images, ISOs, backups, instance files);
#                                  # 0: no limit
# public_url = "https://mcui.example.org"   # behind a proxy that rewrites Host or drops its port:
#                                          # also accepted as the websocket Origin (DEPLOY.md §10),
#                                          # the links in notifications (ALERTS.md), the
#                                          # name security keys are tied to (USERS.md), and
#                                          # the redirect for single sign-on (USERS.md) and
#                                          # for sending email through Google (ALERTS.md),
#                                          # and the address a linked microcloud-ui calls
#                                          # (DISASTER-RECOVERY.md)
# forwarded_allow_ips = "192.0.2.20"        # proxies trusted for X-Forwarded-For (IPs/CIDRs, "*")

[lxd]
endpoints   = ["https://<member1-ip>:8443", "https://<member2-ip>:8443"]  # any members; used for failover
server_cert = "/etc/mcui/certs/lxd-cluster.crt"   # pinned shared cluster cert
server_name = "member-1"                    # SAN name; we connect by IP
client_cert = "/etc/mcui/certs/client.crt"
client_key  = "/etc/mcui/certs/client.key"
timeout_seconds = 10

[metrics]
cert = "/etc/mcui/certs/metrics.crt"   # --type=metrics cert; defaults to client cert if omitted
key  = "/etc/mcui/certs/metrics.key"
port = 8443                                 # see "Metrics port" below
interval_seconds = 15                       # min 10 (LXD caches metrics ~8s)
store = "sqlite"
collect = true                              # background collection + history (metrics.db in data_dir)
state_interval_seconds = 60                 # member load/memory, pool usage, host NIC counters
retention_raw_hours = 24
retention_1m_days = 14
retention_1h_days = 365

[ceph]
enabled = true                              # record ceph-mgr prometheus metrics
mgr_endpoints = []                          # empty: http://<each member>:<mgr_port>
mgr_port = 9283
timeout_seconds = 10

[node_exporter]                             # optional host metrics, see docs/HOST-METRICS.md
enabled = true                              # false: never try port 9100
scheme = "https"                            # "http" only on a private lab network
port = 9100
ca = "/etc/mcui/certs/node-exporter.crt"   # empty: system trust store
# server_name = "node-exporter"             # name to check in the cert instead of the IP
username = "mcui"                           # basic auth; set both or neither
password_file = "/etc/mcui/node-exporter.pass"   # chmod 600
member_overrides = {}                       # e.g. { "gw-1" = "https://10.0.0.1:9100" }
timeout_seconds = 5

[alerts]                                    # see below and docs/ALERTS.md
enabled = true
interval_seconds = 30                       # how often the rules run
retention_days = 90                         # how long cleared alerts are kept
# thresholds = { local_pool = [70, 85] }    # [warning, critical]; others keep the defaults
# disabled = ["host_clock"]                 # rules switched off

[host_devices]                              # host paths and USB devices, see below
# hidden_paths = ["/home", "/root", "/etc"] # unset: the built-in list
browse = false                              # the folder browser (helper containers)
browse_project = "mcui-server"              # the LXD project the helpers live in
# browse_pool = "remote"                    # unset: the default profile's root pool
browse_image = "alpine/3.24"                # from the images server (a stable release)
browse_idle_minutes = 10                    # a helper stops after this long unused
browse_refresh_days = 7                     # a helper is made again from the current image
```

### `[alerts]`: what is checked and when

Rules and their defaults are in [`ALERTS.md`](ALERTS.md). Thresholds, as `[warning,
critical]` in percent: `ceph_raw` (75, 85), `ceph_pool` (80, 90), `local_pool` (80, 90),
`host_fs` (85, 95), `host_memory` (90, 95), `instance_rootfs` (90, 95), `project_limits`
(90, 98), `ovn_uplink` (80, 95), `network_addresses` (80, 95), `kubernetes_nodes` (85,
95), `kubernetes_claims` (85, 95); `cert_days` is days left (30, 7); `replication` is in
times a project's copy schedule, not percent (2, 4: `replication = [2, 4]`). Rule names
for `disabled`: `ceph_health`, `ceph_raw`, `ceph_pool`, `local_pool`, `host_fs`,
`host_memory`, `host_clock`, `member_status`, `lxd_security`, `instance_oom`,
`instance_rootfs`, `project_limits`, `ovn_uplink`, `network_addresses`, `cert_expiry`,
`collection`, `notify_failing`, `wrong_codes`, `experimental`, `kubernetes`,
`kubernetes_nodes`, `kubernetes_claims`, `ceph_maintenance`, `replication` (`break_glass`
can't be switched off). A cluster admin can change both on **Settings → Alerts**; values
saved there win.

### `[experimental]`: features still being tried

```toml
[experimental]
features = []   # names of experimental features to switch on; none by default
```

An experimental feature may change or be removed, its data with it. Switched off (the
default), its pages and API don't exist. Unknown names stop the app at start; a feature
since removed is skipped with a warning. Kubernetes and Ceph maintenance (`k3s` and
`cephcare`), once experimental, are now switched on or off on **Settings → Features (beta)**
([upgrading](DEPLOY.md#upgrading-from-older-releases)). There are no experimental
features at the moment.

### Set only on Settings → General: this installation's name

**Settings → General → Name of this instance** (the name of this microcloud-ui
installation, not an LXD instance) (cluster admins): one line, up to 60 characters, e.g.
`London DC`. It starts every alert sent out, and shows in the header, on the sign-in page
(so anyone who can reach the sign-in page sees it), in the browser tab and in new
authenticator-app entries. Empty goes back to `microcloud-ui`. It's kept in the app's
database, not the config file; see [`ALERTS.md`](ALERTS.md).

### `[host_devices]`: what project admins can find and attach

A cluster admin can set both of these in the app too, on **Settings → Host devices**. A
value saved there wins over the file, and **Use the config file** goes back to it, so
either way works.

- **`hidden_paths`**: folders that project admins with the host-devices right can't
  see in the folder browser or the mounted-filesystem list, and can't attach a path inside.
  Cluster admins aren't limited. Unset, the built-in list hides `/home`, `/root`, `/etc`,
  `/snap`, `/var/snap` (LXD, MicroCeph and MicroOVN keys), `/run` and `/var/run` (the LXD
  socket: mounting it hands over the cluster), `/var/lib`, `/var/log`, `/proc`, `/sys`,
  `/dev`, `/boot`, `/tmp`, `/var/tmp`, and the programs and libraries (`/bin`, `/sbin`,
  `/lib*`, `/usr`), `/var/spool` (cron), `/var/cache`, `/var/backups` and `/var/mail`,
  where a writable mount could run code as root. USB disks (`/dev/disk/by-id/usb-…`) are
  always offered. It covers disks, unix devices and a proxy's unix sockets, and a folder
  containing a hidden one (`/`, `/var`) counts as hidden.
  The check is on the path as written, and so is LXD's own
  `restricted.devices.disk.paths` (a prefix match; LXD doesn't resolve symlinks, checked in
  its source). A link inside a folder an instance can write to can point anywhere on the
  member, so allow only folders instances can't write to, or have them attached
  read-only. The folder browser resolves links before its check.
- **`browse`**: off by default. On, the app keeps a small Alpine container per member in
  `browse_project` (created when switched on, marked `user.mcui.role=host-browser`), with
  the member's `/` mounted read-only, and lists folders through it. Helpers start when
  someone browses and stop after `browse_idle_minutes`. Switching it off, in the app or
  here (at the next start), deletes the helpers, their image and the project. The app
  never touches a project of that name without its marker. See
  [`WORKFLOWS.md`](WORKFLOWS.md#find-a-path-on-the-member).
- **`browse_image`** and **`browse_refresh_days`**: helpers have no network and aren't
  updated in place. A stopped helper made more than `browse_refresh_days` ago (7), or from
  another image than `browse_image`, is made again when next used, and images no helper
  uses are deleted. LXD makes it from its copy of the image, which it refreshes from the
  image server every few hours (`images.auto_update_interval`, 6 by default; the app
  switches on `images.auto_update_cached` for its project). `browse_image` is a stable
  Alpine release, which images.lxd.canonical.com rebuilds daily with Alpine's fixes; a new
  release of the app moves the default on when Alpine releases a new one. **Settings →
  Host devices** warns when it's set to anything else, since the weekly check in the
  project's CI watches the default only.

History lives in `<data_dir>/metrics.db`. Expect roughly 0.5–0.7 GB a year
for a three-member cluster with ~10 instances and Ceph at the defaults.
`GET /api/metrics/status` shows each collection job's last
run, error and sample count, and the store size.

## Validation (CF-1)

The config is checked at startup (`mcui serve`) and by `mcui check`:

- `endpoints` must be `https://` URLs; at least one.
- `server_cert` and `client_cert` must exist.
- Private keys (`client_key`, `[metrics] key`) must exist and must **not** be
  accessible by group or other (like OpenSSH). Fix with `chmod 600 <key>`.
- `[metrics] cert` and `key` are set together or not at all; likewise
  `[server] tls_cert` and `tls_key` (the key must be 0600 too).

Without an `[lxd]` section the server still starts (login, users, audit work)
and LXD pages report "LXD is not configured".

## Checking the setup

```bash
mcui -c config.toml check
```

reports, per configured endpoint, whether it answered, the LXD version and
whether our certificate is trusted; then the cluster members; then a metrics
scrape of every member (port used, sample count, or the error such as an
untrusted metrics cert); then which UI features the server's `api_extensions`
allow. Exit code 0 means everything needed works.

## Metrics port (tool side)

Cluster members are discovered from `GET /1.0/cluster/members`. Each member's
metrics URL is built from that member's address plus the metrics port:

| Setting | Meaning |
|---|---|
| `port = 8443` (default) | Scrape `/1.0/metrics` on the normal API port. Works with no LXD changes. |
| `port = 8444` | Scrape the dedicated listener created with `core.metrics_address` (see `docs/LXD-CREDENTIALS.md` §5). Must be enabled on **every** member. |
| `[metrics.member_overrides]` | Optional per-member URL, for members that differ, e.g. `node-2 = "https://10.0.0.12:9444"` |
| `fallback_to_api_port = true` | If the metrics port refuses connections, retry on 8443 and flag it in the Overview's member list and on the member's page (default `false`) |

The same `server_cert` and `server_name` are used for verification on both
ports. `mcui check` reports, for each member, which port answered, whether the
certificate matched, and whether the metrics cert was accepted.

### Switching from 8443 to 8444
1. Enable `core.metrics_address` on every member (LXD-CREDENTIALS §5).
2. Run `curl … --resolve "member-1:8444:<ip>" https://member-1:8444/1.0/metrics` for each
   member.
3. Set `port = 8444` (or `MCUI_METRICS__PORT=8444`) and restart microcloud-ui.
4. Run `mcui check`; all members should show `metrics: ok (8444)`.

---

Back to [the docs](README.md) · [Glossary](GLOSSARY.md)
