# agents.md — microcloud-ui

Guidance for humans and AI agents working in this repo, plus the running log of
design decisions. **Update this file in the same commit as any change that
makes or alters a design decision.**

## Ground rules

- **Commit identity:** every commit is authored *and* committed as
  `gareth@woolridge.org.uk` (set via repo-local `git config user.email`; never
  rely on global config).
- **No session URLs in commit messages (D66):** end with the `Co-Authored-By` line
  only, never a `Claude-Session:` trailer or claude.ai session link.
- **Tests with every feature:** no functionality lands without tests in the
  same commit. Run the full suite before committing.
- **Coverage floor: 90%** line+branch, enforced separately for backend
  (`pytest --cov --cov-branch --cov-fail-under=90`) and frontend
  (Vitest `coverage.thresholds` = 90). CI/pre-commit fails below this.
- **No live cluster in unit tests.** LXD/Ceph/OVN are mocked at the HTTP
  layer (`respx`) using recorded fixtures under `tests/fixtures/`. Optional
  integration tests against a real MicroCloud are opt-in via `MCUI_IT_CONFIG`
  (path to a config.toml, D32) and skipped otherwise.
- **Secrets never committed:** client certs/keys, fixtures scrubbed of real
  IPs/fingerprints. `.gitignore` covers `*.key`, `*.crt`, `*.pem`, `.env`, `data/`.
- Python setup is documented in README (venv + pip). Keep it accurate.

## Design decisions (ADR log)

| # | Decision | Rationale | Status |
|---|----------|-----------|--------|
| D1 | **Backend in Python** (>=3.10; dev VM is 3.10, MicroCloud hosts on 24.04 have 3.12) | Owner's preference. | Accepted 2026-11-05 |
| D2 | **FastAPI + Uvicorn**, fully async | Native async + WebSocket support (needed for terminal/console/event proxying), OpenAPI for free, easy testing via `httpx.AsyncClient`. | Proposed |
| D3 | **Own thin async LXD client on `httpx`**, not `pylxd` | pylxd is synchronous (requests), lags newer API extensions (OVN load balancers, replicators, placement groups…). A thin client over the REST API covers everything, is trivially mockable with `respx`, and we only model what we use. | Proposed |
| D4 | **Backend-for-frontend (BFF):** the server holds the LXD client cert/key and talks mTLS to LXD; browsers never see or need the cert | Browsers can't present a client cert without OS keychain installs; also lets us enforce our own auth/RBAC and audit. | Proposed |
| D5 | **Two LXD identities:** a full TLS client cert for API management, and a separate `--type=metrics` cert for scraping | Least privilege: metrics certs can only read `/1.0/metrics`. Either may be the same file if the owner prefers; config allows both. | Proposed |
| D6 | **Server TLS verification is pinned** to the cluster's shared `cluster.crt` (standalone: `server.crt`; or a CA if PKI is used) with configurable `server_name`; never `verify=False` | In a cluster every member presents the same cluster cert. It's self-signed and IP SANs often don't match, so pin it and override SNI/hostname. | Accepted 2026-11-05 |
| D22 | **Metrics scraped on API port 8443 by default**; dedicated `core.metrics_address` port supported via `[metrics] port` + per-member overrides; documented on both sides | Owner's choice for now; the dedicated port is the hardening path later. | Accepted 2026-11-05 |
| D23 | **Ceph mgr prometheus: module plus both extra settings kept on** on the test cloud (`exclude_perf_counters=false`, needed because MicroCeph deploys no ceph-exporter, and `rbd_stats_pools=lxd_remote`). The UI still treats them as **optional**: it detects their series and explains how to enable them if absent, since other clusters may not have them. Scrape every mgr host and use whichever answers with data | Checkpoint 2026-11-05: series confirmed (6 OSDs, 34 RBD images), active-mgr response 267 KiB in ~35 ms; owner chose to keep them on. Phase 4 builds the OSD latency and per-RBD-image views (MO-7a) against the recorded fixture. See docs/CEPH-METRICS.md. | Accepted 2026-11-05 |
| D24 | **Licence: MIT** (`LICENSE`). Dependencies must be MIT-compatible; copyleft libraries only as unmodified, separately loaded modules with their licence notices kept (e.g. spice-html5 for the VGA console, whose LGPL licence is to be confirmed when it's added). Never copy lxd-ui (GPL-3.0) code. spice-html5 0.2.1 (LGPL-3.0-or-later) is used unmodified as a separately loaded chunk; notices in `frontend/THIRD_PARTY_NOTICES.md` | Owner's choice. | Accepted 2026-11-05 |
| D25 | **VGA console and file browser are MVP** (IN-9, IN-11). The backend proxies the LXD console websockets (data + control) so the browser never talks to LXD directly | Owner promoted them; the proxy keeps the cert server-side (D4). | Accepted 2026-11-05 |
| D26 | **Live-test workflow:** the Claude session's dev VM **cannot** reach the test cloud (direct connects get "network unreachable"; the egress proxy refuses CONNECT with 403). So development and CI use recorded, scrubbed fixtures. The repo ships a recorder (`mcui record-fixtures`) and opt-in integration tests that the owner runs on the Mac and commits the scrubbed output | Keeps ≥90% coverage without live access; the owner does live validation. | Accepted 2026-11-05 |
| D27 | **Tooling specifics:** setuptools (>=77) with an editable install, argparse CLI (no extra dependency), pytest-asyncio auto mode, coverage branch + `fail_under=90` in pyproject; Vitest 4 (4.1.12, upgraded from 3 on 2026-11-05 for GHSA-82fw-gwwq-j7x9 / GHSA-qxg6-89mg-rqv8) + v8 coverage thresholds 90 on all four metrics; React 19 + Vite 6 + TS 5.8; the Vite dev server proxies `/api` (incl. websockets) to `MCUI_BACKEND` (default :8000). CI matrix: Python 3.10 and 3.12, Node 22 | Minimal, standard, fast. | Accepted 2026-11-05 |
| D28 | **Key-file permission rule:** refuse private keys with *any* group/other permission bits (OpenSSH-style), stricter than CF-1's "world-readable" wording | A group-readable key is just as leaked on a shared host. | Proposed |
| D29 | **TLS pinning implementation:** `ssl.create_default_context(cafile=server_cert)` (no system CAs) + client cert; hostname checked against `server_name` via httpx's `sni_hostname` request extension. No extra verify flags: OpenSSL accepts LXD's self-signed `CA:FALSE` cert as an anchor. Covered by real-handshake tests (`tests/test_tls.py`) | Verified on Python 3.14/OpenSSL 3.6; CI runs it on 3.10 and 3.12. | Accepted 2026-11-05 |
| D30 | **Sessions:** random 256-bit token in an HttpOnly, SameSite=Strict cookie (`Secure` unless `server.secure_cookies=false`); only its SHA-256 is stored. CSRF: per-session token returned by login/`/api/auth/me`, required as `X-CSRF-Token` on every non-GET request. Password change logs the user out everywhere. The last admin can't be deleted or demoted. Users, sessions and audit share one SQLite DB in `server.data_dir` | Simple, stateless for the browser, no extra deps beyond argon2-cffi (MIT). | Proposed |
| D31 | **Live metrics are scraped on demand** (at most every 10 s, the last two scrapes kept in memory) until the Phase 2 background scraper exists. CPU % = rate of `lxd_cpu_seconds_total` excluding `idle`/`iowait`/`steal`, divided by `lxd_cpu_effective_total` (VMs report 0 there on LXD 5.21, so their vCPUs are counted from the distinct `cpu` labels); network excludes `lo`; root FS is the `/` mount; a counter decrease is a reset | Gives Phase 1 live numbers without a scheduler; same rate maths will move into the store (D9). | Proposed |
| D32 | **Integration tests use one env var, `MCUI_IT_CONFIG`** (path to a normal config.toml), instead of the `MCUI_IT_URL/CERT/KEY` trio | The config already carries endpoints, both certs, server cert and `server_name`; one file avoids duplicating them. | Proposed |
| D33 | **`mcui serve` uses a uvicorn app factory** (`mcui.main:create_app`, settings from `$MCUI_CONFIG`; `--config` sets it) | Works with `--reload` (child processes re-read the env). | Accepted 2026-11-05 |
| D34 | **History stores only what the graphs use** (`backend/mcui/metrics/select.py`): per-instance memory/procs/disk/net/filesystem series, derived `mcui_instance_cpu_busy_seconds_total`, `mcui_instance_cpus`, `mcui_instance_memory_used_bytes` (replacing per-CPU/per-mode CPU counters), LXD daemon health, member load/memory and per-member pool usage, host NIC counters, and a Ceph allowlist (health, mon/mgr status, cluster capacity, OSD up/in/usage/latency/ops, pool I/O and capacity, PG states, all `ceph_rbd_*`). Skipped: Go runtime, `state` label, tmpfs/overlay/run mounts, lo/veth/docker NICs, disk partitions and loop devices (VMs report whole disk *and* partitions, so summing double-counts), Ceph BlueStore/BlueFS/RocksDB/MDS/Paxos internals. OVN networks report zero counters in `/networks/{}/state`, so per-OVN-network traffic will come from instance NICs | Live test: ~1,200 series on the test cloud (699 LXD + 499 Ceph samples per round) instead of ~4,300. | Accepted 2026-11-05 |
| D35 | **Ceph metrics are recorded from Phase 2**, so the Phase 4 Ceph views have history from day one. mgr endpoints default to every member on :9283; the last active mgr is tried first, failover is automatic | Owner agreed 2026-11-05. | Accepted 2026-11-05 |
| D36 | **Store format:** separate `metrics.db` (WAL). New samples go to a `head` table; each finished hour is packed per series into a zlib chunk (delta timestamps + XOR-delta float64) and a 1-minute rollup chunk; each finished day gets a 1-hour chunk. Rollups keep avg/max/increase (resets handled), so rate = increase/step at any resolution. Queries stitch packed chunks with on-the-fly rollups of unpacked data; resolution is chosen from retention. A 4× scrape-interval gap breaks rate continuity. All DB work runs on one dedicated thread. Estimated ~680 MB/year for the test cloud (1,200 series, pessimistic noise); NF-4's 1,000-instance target would need ~20× that, which is MO-14's job | Simple, dependency-free, fits our scale; the `MetricStore` facade keeps a later switch cheap. | Proposed |
| D37 | **Collector loops:** metrics (LXD every member + Ceph) every `interval_seconds`; member state + host NICs every `state_interval_seconds` (60); compaction every 5 min. Errors are recorded per job (`/api/metrics/status`) without stopping the loops. With the collector running, the live view reuses its scrapes instead of scraping on demand | One scrape feeds both live and history. | Accepted 2026-11-05 |
| D38 | **Frontend libraries:** React Router 7.18.4 and uPlot 1.6.32 (both MIT), pinned exactly. Pages use real URLs (`/instances/:project/:name`, `/members/:name`, `/storage`, `/networks`), served by the SPA fallback; the time range lives in `?range=` so views are linkable. Charts are a thin uPlot wrapper; panels describe their queries declaratively and derive ratios (CPU %) and differences (filesystem used) client-side | Small, fast, no chart framework lock-in. | Accepted 2026-11-05 |
| D39 | **Per-network traffic = sum of instance NIC counters**, mapping guest interfaces to LXD networks by MAC (`volatile.<dev>.hwaddr` = guest `hwaddr`), because VM guests rename interfaces and OVN networks report zero counters. Instance index cached 60 s (`/1.0/instances?recursion=2&all-projects=true`) | Verified on the test cloud: VMs (`enp5s0`) and containers (`eth0`) map; docker/ZeroTier interfaces inside guests correctly don't. | Accepted 2026-11-05 |
| D40 | **Instance disk totals leave out `dm-*` devices** (plus partitions and loop devices, D34), via derived `mcui_instance_disk_{read,written}_bytes_total` used by Top-N and the live table. Per-device series still include `dm-*` so the instance page shows them. **Caveat:** an LXD pool with the `lvm` driver puts instance disks on `dm-*`; if one is added, totals must count those (check pool drivers) | Owner's `lsblk` on gw-ips-microcloud-1: `sdb3 → dm-0 (LUKS) → dm-1 (LVM root /)` and `→ dm-2 (LVM) → dm-4 (LUKS) → Ceph OSD`. Containers' I/O to the host root appears on both dm-0 and dm-1 (identical counters), so summing double-counted; their own disks are `rbdN`. | Accepted 2026-11-05 |
| D41 | **Live mutation tests are confined to an LXD project `mcui-test`** (tight limits, small Alpine containers) created on the test cloud for this purpose. Nothing outside it is changed by tests. Cluster-wide actions that can't be confined (member evacuate/restore, warning acknowledge/delete, cluster config) are fixture-tested only and live-tested by the owner. **Phase 4 extension (owner approved 2026-11-11):** network/pool management is live-tested in full inside a throwaway LXD running in a VM in `mcui-test` (the project's VM limit raised for it, removed afterwards); on the real cluster, tests may also create and delete objects named `mcui-test-*` that are ACLs, forwards or a bridge network. **Phase 5 extension (owner, 2026-11-13):** OVN load balancers (description `mcui-test LB`) and pools named `mcui-test-*` on the owner's OVN networks (e.g. `legacy-infra`), with `mcui-test` containers attached to that network as backends; deleted after each run. No OVN uplink or Ceph pool changes on the real cluster (OVN/Ceph management goes to the owner's checklist). **Phase 7 extension (owner, 2026-11-13):** a second sandbox project `mcui-test-2` (restricted, `mcui-test`'s limits and default profile) for moves between projects; same rules as `mcui-test` | Owner approved 2026-11-05. | Accepted 2026-11-05 |
| D42 | **Changes return the LXD operation at once; the browser follows it.** Mutating endpoints return `{operation, metadata}` without waiting; the UI's action tracker polls `GET /api/operations/{id}?wait=30` until it ends and shows a toast. A page can ask for progress (the create wizard does, after the owner found its toast-only feedback too easy to miss): it then polls with `wait=2` and shows LXD's `*_progress` metadata inline (download/unpack percentages) and locks its submit button. The audit entry is written when the change is started (with the operation id), or with the error if LXD refused it | Long operations (evacuation, image downloads) don't hold HTTP requests open; one code path for every action. | Accepted 2026-11-05 |
| D43 | **Browser websockets** (`/api/events`, later consoles): the socket is accepted, then closed with 4401 (not logged in) or 4403 (wrong Origin or role) so the browser can tell why; Origin's host must equal the request Host (no cross-site websocket hijacking); the Vite dev proxy keeps the browser's Host (`changeOrigin: false`). The events relay drops exact repeats because a clustered LXD sends every event twice (seen live) | Cookie auth alone isn't enough for websockets; SameSite=Strict plus the Origin check cover it. | Accepted 2026-11-05 |
| D44 | **Project selection is a per-browser UI setting** (localStorage), "All projects" by default; lists use `all-projects=true` and filter client-side | No server state; matches how lists already work. | Accepted 2026-11-05 |
| D45 | **Instance config is saved as a whole** (LXD `PUT` with every writable field: description, config incl. volatile keys, devices, profiles, ephemeral, stateful, architecture). The form fields and the YAML editors edit one shared draft, so they never disagree; snapshot schedules use `PATCH` of just those keys. YAML values are coerced to strings (LXD config is string-only) and devices must have a `type` | `PUT` is the only way to remove keys or devices; sending what LXD returned plus edits avoids resetting fields. | Accepted 2026-11-05 |
| D46 | **"Delete" of a running instance stops it first** (force stop, then delete), like `lxc delete --force`, after a confirmation that says so. Path parameters (project, instance, snapshot, log file) are validated against LXD's name rules so encoded `..` or `/` never reach LXD URLs. The instance list cache is 10 s and is cleared after every change made through the UI | Matches CLI expectations; defence in depth for URL building; lists stay current. | Accepted 2026-11-05 |
| D47 | **Remote image catalogues are read by the backend** from the simplestreams index of two named remotes only (`images` → images.lxd.canonical.com, `ubuntu` → cloud-images.ubuntu.com/releases), summarised to products that offer a container (`lxd.tar.xz` + squashfs/rootfs) or VM (`lxd.tar.xz` + disk image) build, filtered to the cluster's architectures, cached 6 h. The browser picks a remote by name; the backend sets the server URL, so the UI can't point LXD at arbitrary image servers | LXD has no "list remote images" API; `images:` is 0.3 MB and `ubuntu:` 18.8 MB, ~1 s each. **Amended 2026-11-12 (Phase 5b):** on LXD 6.10+ (`image_registries`) the picker uses the server's own registries instead: LXD lists their images (`/1.0/image-registries/{name}/images`, every serial and type, so the backend keeps the newest serial per product, cached 6 h as before) and instances name `source.image_registry`; any registry name is accepted there, custom ones included. The two named remotes stay for LXD 5.21 | Accepted 2026-11-05 |
| D48 | **Consoles via backend-held streams:** `POST …/exec` or `…/console` starts the LXD operation; the backend keeps the websocket secrets and the member URL (operations' websockets live on the member running them) and returns an opaque stream id. The browser attaches with `ws /api/streams/{id}` (admin, same user only, Origin-checked): binary frames are data, text frames are LXD control messages. The backend attaches LXD's **control** channel itself and holds it, ref-counted, while any browser connection is open, because LXD waits for every channel: seen live, a missing control channel left exec pending and a later force-stop failed with "unexpected EOF". SPICE opens several data connections to the same stream (subprotocol `binary`); they share one control channel. xterm.js and spice-html5 are lazy-loaded chunks | Secrets never reach the browser (D4); one browser socket per session. | Accepted 2026-11-05 |
| D49 | **Operation waits outlive LXD's own wait** (HTTP timeout = wait + 15 s), and an expired wait (LXD answers "context deadline exceeded") returns the still-running operation instead of an error | Seen live: 10 s client timeout vs 30 s wait made long creates (45 s image download) look like "LXD unreachable". | Accepted 2026-11-05 |
| D50 | **File browser over LXD's `/files` API:** listings are names only, so each entry's type/mode/owner/size/mtime comes from a HEAD (works on 5.21 although `file_head` isn't advertised), 16 in parallel, first 500 entries; downloads and uploads stream through the backend (no buffering); paths must be absolute and are normalised; deletes are not recursive (LXD refuses non-empty folders) and `/` can't be deleted; changes audited as `file.*` | Verified live: 3 MB upload/download round trip byte-identical with mode applied. | Accepted 2026-11-05 |
| D51 | **Profiles, images, projects:** profiles and projects are edited as a whole (description + config, plus devices for profiles) with the shared YAML/validation used for instances; the `default` profile and project can't be renamed or deleted (UI and API). Image upload takes a **unified tarball** as the raw body (streamed); split meta+rootfs uploads are not supported yet; an alias given with an upload is added once LXD reports the fingerprint (waits up to 10 min). Remote imports use the named remotes only (D47). Project create/rename/delete are fixture-tested only (outside the sandbox, D41) | Covers PR-1, IM-1/2, PJ-1 at MVP depth. | Accepted 2026-11-05 |
| D52 | **Networks (NW-1/2):** the list stays in `catalog` (with `target` for a member's own interfaces); detail, per-member state, per-member settings, leases and allocations are read straight from LXD. In a cluster, bridge/physical/macvlan networks are created in LXD's two steps (a pending definition per member carrying `parent` / `bridge.external_interfaces` / `bgp.*.nexthop`, then the cluster-wide one), audited as one change; if a step fails the half-made network is deleted so the name is free again. OVN networks are one step; on a standalone server the per-member keys go in the config. Edits replace the cluster-wide description+config, or with `target` one member's own keys; LXD applies a member-level PUT's description cluster-wide (seen live: it blanked it), so the backend resends the current description. Network names are limited to 15 characters (Linux interface names) | Mirrors `lxc network create --target`; one form for all four types. | Accepted 2026-11-11 |
| D53 | **ACLs and forwards (NW-4 CRUD, NW-5):** ACLs get their own pages (list; detail with an ingress/egress rule table, rename, delete, used-by); rules are validated by the backend (action, state, protocol enums) and LXD; empty rule fields LXD leaves out are filled in on load. Attaching is done where LXD keeps it: the network page has an ACL section (checkboxes + default ingress/egress action) that edits the network's `security.acls*` keys in the same draft as the YAML, saved with Save; NIC-level `security.acls` stays in the instance's device YAML. Forwards live on the network page (bridge and OVN), keyed by listen address (backend checks it's an IP); bridge forwards in a cluster belong to a member (LXD sets `location` even without `target`), so edits/deletes send it back as `target`. Seen live: bridge ACLs refuse `@internal`/`@external` (OVN-only) and LXD refuses to rename or delete an ACL in use; the UI says so | One place per thing LXD stores; no hidden cross-object writes. | Accepted 2026-11-11 |
| D54 | **Storage pools (ST-1/2):** the two-step cluster create of D52 moved to `mcui.lxd.clustered` and is shared: local drivers (dir, zfs, btrfs, lvm) get a pending definition per member with that member's `source`/`size`/`zfs.pool_name`/`lvm.vg_name`/`lvm.thinpool_name`, then the cluster-wide one; Ceph/CephFS are one step and refuse per-member keys. Pool page: per-member capacity table (from each member's `/resources`, with a meter), capacity history (MO-6 series), cluster-wide YAML, per-member settings (local drivers only; a member-level PUT keeps the description as in D52), used-by, delete. Seen live: CephFS reports no `used` space, so used/percent show “–” | Same model as networks; one helper for both. | Accepted 2026-11-11 |
| D55 | **Custom volumes (ST-3) and safer config saves:** volumes are listed per project across pools (snapshots, which LXD lists as `vol/snap`, are left out); a volume on a local pool in a cluster lives on one member, and every call about it sends that `location` back as `target`. Volume page: usage, size (resize), snapshot schedule/expiry/pattern as fields and the rest as YAML, snapshots (create with optional expiry, rename, restore, delete), used-by with detach, attach dialog. Attach = instance PATCH adding a disk device (LXD merges devices); detach = GET + PUT without it, guarded by the ETag, refused (409) if the device isn't this volume or comes from a profile. **Config PUTs keep LXD's `volatile.*` keys** (`mcui.lxd.volatile`) for volumes and cluster-wide pool/network saves: seen live, a size-only PUT dropped a volume's volatile keys and its snapshots then failed. **A failed operation's wait** answers with an error in LXD; `operations.wait` now returns the finished operation (status Failure + err) instead of a 502 (extends D49). Seen live: ZFS restores only the latest snapshot unless `zfs.remove_snapshots`; restoring or renaming a volume used by a running instance is refused | One place per thing; protects state LXD can't rebuild. | Accepted 2026-11-11 |
| D56 | **Ceph dashboard (MO-7, MO-7a):** the “now” view comes from the collector's last ceph-mgr scrape (kept in memory, no extra mgr load): health status and checks, mons in quorum, active mgr, OSDs (host, class, up/in, PGs, used/size, apply/commit latency), PG states summed over pools, raw capacity, pools (stored, max avail, percent used, objects, PGs). History is the stored series: raw capacity, pool usage/throughput/IOPS (moved here from Storage), OSD apply/commit latency, per-op OSD read/write latency (rate of `_sum`/`_count`). Busiest RBD images over the range (bytes/s, ops/s, mean latency in ms from nanosecond counters) are mapped back to LXD objects by name: `<container|virtual-machine|custom|image>_[<project>_]<name>[.block]`, the project recognised from LXD's project list, `zombie_` = deleted | Uses what the collector already gathers; RBD names are LXD's own convention. | Accepted 2026-11-11 |
| D57 | **OVN overview (MO-9) from the LXD API only:** `/api/ovn` lists OVN networks of `default` and of projects with `features.networks` (others borrow default's, which LXD reports again under their name), each with uplink, subnets/NAT, external router address (`volatile.network.ipv*.address`), active gateway chassis (from network state), forward/load-balancer/peer counts (`null` when LXD can't list them), ACLs and allocation counts by type; uplinks (managed physical) with gateway, routes, DNS, BGP peers and how many of `ipv4.ovn.ranges` router addresses are used. The page flags networks not Created, without a gateway chassis, and uplink ranges ≥ 80% used. No OVN northbound/southbound access (that's MO-11, Later) | Everything comes from LXD; no extra credentials or agents. | Accepted 2026-11-11 |
| D58 | **Host metrics (MO-4, MO-12), brought forward from Phase 5:** an Overview **Hosts** table built from what LXD gives (member state: load, coarse memory, swap; instances: running/total, their CPU and memory use from live metrics; **allocated** vCPUs and memory of running instances from `limits.cpu` (count or pinned set) and `limits.memory` (size or % of host), VMs without limits counted at LXD's 1 vCPU/1 GiB, containers without limits counted as “unlimited”; host NIC rate from history), overlaid with **node_exporter** when a host has it (`/api/hosts`). The collector scrapes `<scheme>://<member host>:9100/metrics` with the LXD scrape (optional TLS with a pinned CA, `server_name`, basic auth from a 0600 password file) and stores only: CPU seconds **summed over CPUs per mode**, memory (total/available/free/cached/buffers/swap, ZFS ARC), filesystems except pseudo/snap mounts, whole host disks (not partitions, dm-*, md, rbd/nbd/zd, loop), pressure (cpu/memory/io waiting, memory/io stalled), oom-kill and swap-in/out counters, clock sync. A host with nothing listening is “not installed”, not an error; auth/TLS failures are errors in the job status and `mcui check` (warnings there, never a failure). CPU % = 100 − idle − iowait − steal (as for instances). Member page shows node graphs when present and LXD's memory estimate otherwise. Install/lock-down: `docs/HOST-METRICS.md` (TLS + basic auth via `--web.config.file`, bind to the management IP; no ufw or stock nftables.conf on MicroCloud hosts) | LXD has no host CPU %, disk or true memory figures; node_exporter is the standard way to get them and stays optional. | Accepted 2026-11-11 |
| D59 | **Screenshots from an invented demo cluster:** `make screenshots` builds the SPA, serves it with `vite preview` and drives the installed Google Chrome (or `$CHROME_PATH`) through `playwright-core` 1.64.1 (Apache-2.0, dev only; no browser download). Every `/api/*` request is answered from `frontend/screenshots/demo.ts`: three hosts `node-1..3` on 192.0.2.0/24 and 2001:db8::/32, made-up instances/projects/pools/Ceph/OVN, and smooth deterministic metric history (fixed clock, UTC). The demo is typed against `src/api.ts`, and a test checks every metric the shown pages query has data, that unknown paths are refused and that only documentation/private addresses appear. Never screenshot a real cluster for the repo. **Amended 2026-11-13:** the demo runs MicroCloud 3.4 LTS (LXD 6.10.1 with the LXD 6 features, Ceph Tentacle, 26.04 images, a placement group, image registries, and an OVN load balancer with a health-checked pool), and two screenshots show 3.4-only pages (`placement-groups.png`, `load-balancers.png`). The README says 2.x looks the same without those parts | Shareable, reproducible images with nothing about the owner's network; regenerate whenever the UI changes. | Accepted 2026-11-11 |
| D99 | **The break-glass account and two-factor sign-in for local accounts (Phase 11a, after 0.4.0).** The first cluster admin (made on the host) is the one break-glass account: always local, can't be deleted, demoted or moved to OIDC in the app, signs in by password even with password sign-in off, and its use raises an alert to the cluster's channels. Recovery on the host (`mcui user passwd`, `reset-2fa`). Local accounts can still be added with OIDC on. Two-factor: TOTP authenticator apps (stdlib; QR via a small frontend library), recovery codes (salted SHA-256, 60-bit, single use), WebAuthn security keys and passkeys later (PyCA `cryptography`, perhaps with py_webauthn: agreed by the owner 2026-11-28, with `make install` documented for the dev venv). Required for cluster admins or everyone by setting; users manage their own; cluster admins reset others' (audited, with their own password and code asked again). OIDC users' two-factor is the provider's. Plan in docs/dev/PLAN.md Phase 11. | Owner (2026-11-28): a mandatory local break-glass account, local accounts still addable alongside OIDC, two-factor for local users (authenticator apps, YubiKey, recovery codes), resets by cluster admins. **Step 1 built 2026-11-28:** schema 3 (`users.break_glass`, `sessions.needs_2fa`, `two_factor`, `recovery_codes`, `login_tickets`); the oldest admin becomes break-glass on upgrade, the first admin made is it on a new install; `mcui user break-glass`/`reset-2fa`; login answers a ticket (5 min, 5 tries, the sign-in limiter) when two-factor is on, `/api/auth/login/second` finishes; TOTP RFC 6238 SHA-1 ±1 step, each step once; recovery codes 60-bit, salted SHA-256; `auth.require_2fa` off/admins/all on Settings → Sign-in, a partial session (only `/api/auth/me`, `logout`, `2fa`, `2fa/setup`, `2fa/confirm`; streams see none) until set up, applied to open sessions when the setting or a role changes (not the changing admin's); confirming two-factor ends that user's password-only sessions; own password change and two-factor on Your account; admin reset and setting another's password ask for the admin's password and code; alert rule `break_glass` for an hour after its sign-in; QR via `qrcode-generator` 2.0.4 drawn as SVG. **Step 2 (WebAuthn):** `webauthn_keys` and `webauthn_challenges` (schema 4; challenges single-use, 5 min, per purpose: `register`, `confirm`, `login:<ticket hash>`); RP ID `public_url`'s host else the request's; UV preferred, resident key discouraged, attestation none, sign counts checked; a key is a second factor wherever a code is (sign-in, confirmations, step-up); adding a key with two-factor on needs the password; removing one needs the password and keeps the last while required; at most 10. **Step 2 review (2026-11-28):** both found that removing the last key turned two-factor off with only the password, and adding a key with two-factor on needed only the password (both now need the password and a current factor; the last-key removal is audited `user.2fa_off`); keys at an IP address or a self-signed certificate can't work (409 at an IP RP ID, the page says why, SecurityError explained); keys now carry the `rp_id` they were made under and only those are offered and accepted; `public_url` drops a default port (origins); py_webauthn's messages are logged, not returned; expired challenges are pruned; sign counts never go backwards; a newer database is refused by an older app; the app alone can be removed (`/2fa/totp/remove`); a key-only user adding an app proves it with the key; Account wording follows what's set up; KeyProofButton one at a time; tests check each refusal's reason (challenge, origin, RP ID, signature, sign count). **Step 1 review (2026-11-28):** both found that a session alone could replace the authenticator (now needs a current code); turning the requirement on left open sessions whole (now downgraded); non-ASCII digits crashed the check (500); code guessing with a known password from many addresses (now 10 wrong codes per user per 15 min from anywhere, `CodeLimiter`, and a `wrong_codes` alert; failures audited with the address); a two-factor sign-in kept one limiter slot (now both given back); password changes left tickets usable (now cancelled); other admins could reset or set the break-glass account's two-factor and password (now itself or the host only); argon2 on the event loop for the new password routes; the break-glass alert stayed quiet on a second use within the hour and could be disabled or filtered (now one per sign-in, critical, always on); the otpauth label broke with a port or colon and used `+` for spaces; the step-up dialog missed the code field after turning two-factor on; Copy failed silently without https; a reload orphaned a scanned QR (the pending key is reused); docs. All fixed with tests. | Accepted |
| D100 | **The instance's name.** A cluster admin names this copy of the app on **Settings → General** (`instance.name` in the settings table; one line, ≤ 60 printable characters with no invisible or direction-changing ones (Unicode Cf; D100 review), whitespace folded, empty is the default `microcloud-ui`). It starts every message sent out: `[name]` before the summary in Slack/Mattermost, Discord, Teams, ntfy titles and email subjects; `[name]` leading Telegram's first line too, so a phone's preview shows where from and how bad (the owner's choice after review; it had been a line of its own); a bold `name · microcloud-ui` atop the email's HTML part (the plain part names it in its signature); the email From name; `instance` in webhook JSON (beside `source`). Unnamed, `[microcloud-ui]`, so even one copy is recognisable in a channel shared with other bots. Also in `/api/health` (public: shown on the sign-in page, the header and the tab title; the name is the admin's to choose as visible) and in new authenticator-app labels (colons replaced). Settings only, not the config file (owner's choice). Each kind escapes it as it escapes alert text | Owner, 2026-11-28: a shared Telegram channel didn't say the messages were from microcloud-ui; one copy per MicroCloud needs telling apart. Agreed the proposal ("go") | Accepted 2026-11-28 |
| D101 | **Experimental features: on main, switched off, adopted or removed whole.** A feature we may not keep is built on `main` and pushed to edge as usual, behind a config switch (`[experimental] features = [...]`, off by default, unknown names refused). It lives apart so removal is deleting it: `backend/mcui/experimental/<name>/` (a `router`, mounted only when on, and `setup(services)`), `backend/tests/experimental/<name>/`, `frontend/src/experimental/<name>/` (pages lazily loaded, its menu link badged **experimental**), `docs/experimental/<name>.md`. The app reaches it only through two lists (`mcui/experimental/__init__.py`, `src/experimental/index.ts`), each line marked `experimental: <name>`; nothing else imports it (an AST test for the backend, eslint `no-restricted-imports` for the frontend). Its tables are `exp_<name>_*`, versioned apart (`experimental_versions`), never the app's schema version, no columns on the app's tables. `scripts/experimental.py remove <name>` deletes its folders, guide and marked lines and lists it in `WITHDRAWN`, whose tables are dropped on start; CI job `without-experimental` removes every feature and runs `make install lint test build`. Dependencies may be added globally (owner). Adopting one moves it into the app with a normal schema step. Each feature gets its own D-row marked Experimental, then Adopted or Withdrawn. Guide: `docs/dev/EXPERIMENTAL.md`. **Review (2026-11-28):** names are letters and digits only (with `_`, removing `foo` dropped `foo_bar`'s tables), tables matched by case-sensitive GLOB and quoted; each table step and its version in one transaction; the policy test builds the app with every feature on (a route with no policy would otherwise reach anonymous users unseen); a config naming a feature since removed or adopted (`WITHDRAWN`, new `ADOPTED`) starts with a warning instead of refusing, so an upgrade never stops a server; the lists can't overlap; the import test sees relative imports and module names in strings; feature pages sit in an error boundary (a chunk gone after an upgrade shows a message, not a blank app); the removal script also scans build files, and the guide says markers are one line each, with the JSX form | Owner, 2026-11-28: try features behind a flag, develop on main and push to edge as usual, adopt one if it proves itself, otherwise strip it easily; global dependencies are fine | Accepted 2026-11-28 |
| D102 | **Kubernetes clusters with k3s (experimental feature `k3s` until 0.6.0; adopted as Kubernetes (beta), D105).** k3s, not MicroK8s (deprecated) or Canonical Kubernetes (Juju). One cluster per LXD project (the LXD CSI driver's limit), nodes **VMs only** at first (k3s in an LXD container needs privileged, nesting and raw.lxc, i.e. no confinement, and restricted projects refuse that), one node (dev, warned) or three (HA, embedded etcd, always `--cluster-init`, spread by a placement group). Volumes through **Canonical's LXD CSI driver** (LXD 6.6+, DevLXD token scoped to the project; RBD RWO, CephFS RWX), not ceph-csi: no Ceph keys handed out, volumes are LXD custom volumes; the test cluster has LXD 6.10.1 with `devlxd_volume_management` and pools `remote`/`remote-fs`. The app is the cluster's load-balancer controller (Service type LoadBalancer becomes an OVN network load balancer on an uplink address; ServiceLB off), the API on an uplink load balancer, rolling upgrades driven by the app from k3s's release channels with an etcd snapshot first. A forms-first apps UI (deploy, env and secret values, volumes, expose, image updates, logs, YAML as an escape hatch); project roles map to what each may do. Phases K1–K5: `docs/KUBERNETES.md`. **Decided (owner, 2026-11-28):** VMs only; one cluster per project, made by a project admin, never automatically; the API on an uplink address; kubeconfig for project and cluster admins; testing may raise `mcui-test`'s limits, use `legacy-infra` uplink addresses and create the CSI DevLXD identity and group; K1 and K2 first. **After the spike (owner):** unrestricted projects only until LXD fixes its volatile-key check (the app refuses restricted ones, saying why; `restricted.virtual-machines.lowlevel=allow` is set only where it grants nothing new); a node DNS servers option, empty by default; the LXD bug drafted for the owner, filing undecided. **Load balancer address pools (owner, 2026-11-29):** a cluster admin gives each uplink pools for Kubernetes APIs and Services (shared or one cluster's), inside or outside the uplink's subnet (BGP); a cluster takes the next free address there, not LXD's random pick in `ipv4.routes` **Apps (owner, 2026-11-29):** the app talks to each cluster's Kubernetes API directly (its API address, or a routed node address; making and upgrading stay on kubectl over LXD exec); Pod Security "baseline" on every namespace it manages (a privileged pod's root on a node reaches the CSI token, which in a low-level-allowed project could reach a host); YAML editing for cluster admins only; no tables, the cluster is the record (labels, the form in an annotation); **stacks** (a namespace as a Compose project: a Service per app by name, another app's address, stack secrets, a database's ceph volume on a one-replica Deployment, replaced not rolled, in K3a, StatefulSets later (K5)); K3a apps and stacks, K3b edit/images/YAML, K3c Compose import (our own translator of the common subset), templates and Helm in K5; a CI job running k3s **Network pools (owner, 2026-11-29, K4):** beside uplink pools, a range inside an OVN network's own subnet (LXD's internal load balancers): reachable from outside on a routed network (no NAT), inside only on a NAT'd one; the app offers it first on a routed network **Compose (K3c, 2026-11-29):** our own translator; health checks not imported (owner, on liveness probes); secret-looking variables start as secret values; a bounded read (alias bombs) **Stacks (2026-11-29):** a stack with apps is deleted with them only when asked (`with_apps`; the owner) **Services' addresses (K4a, owner, 2026-11-29):** the controller runs in microcloud-ui, not in the cluster; existing load balancers keep working without it, only changes wait; a Service per app's public ports (`<app>-public`); Traefik's web address waits for K4b **Web and certificates (K4b, owner, 2026-11-29):** k3s's Traefik on a MicroCloud address; cert-manager with the cluster's own name-constrained CA (a wildcard as Traefik's default, its certificate downloadable) or an uploaded certificate; Let's Encrypt in K4b-2, HTTP-01 and DNS-01 through RFC2136 (the owner's bind9, a delegated subzone, a TSIG key limited to `_acme-challenge` TXT) **Let's Encrypt (K4b-2, 2026-11-29):** one ACME ClusterIssuer per cluster, DNS-01 (RFC2136, TSIG) for a zone the owner runs and HTTP-01 for the rest; staging first; the TSIG key write-only and narrow (challenge TXT records in one zone) **Shared DNS zone (K4b-3, owner, 2026-11-30):** one zone for the MicroCloud, a subdomain and a key per cluster that the app generates and BIND scopes (`subdomain`); the app shows the lines, never edits bind9; a wildcard per cluster as Traefik's default; a broker holding the only key left for multi-tenant use **Stuck certificates (K4b-4, owner, 2026-11-30):** say why in plain words with hints, retry without cert-manager's back-off, test a DNS-01 key from inside the cluster (a short-lived pod) **StatefulSets and local storage (K5a, owner, 2026-11-30):** an app can be a StatefulSet (a claim per replica from a template, a headless Service for stable names, spread over nodes, claims kept on scale-down and deleted with the app only when asked; its kind and volume size or class fixed after creation); a `local` StorageClass on a local LXD pool (ZFS, LVM, btrfs, dir) through the same LXD CSI driver, set per cluster by cluster admins, for databases that replicate themselves (Ceph under a replicated database stores everything nine times); its costs said in the form (a replica tied to its member, down during evacuation, lost with its disk); StatefulSets on `local` must spread (`DoNotSchedule`), on Ceph prefer to **Network shares (K5c, owner, 2026-11-30):** NFS and SMB shares (the owner's QNAP and UniFi UNAS) as claims, mounted by the nodes through the Kubernetes-CSI NFS and SMB drivers (installed on first use from their release tags), not the members' host paths (D86: `hostPath` breaks Pod Security baseline and ties pods to nodes); a static `Retain` volume per share, several apps per share, read-only by default, SMB credentials write-only in a Secret; cluster admins add, change and remove them; next, twelve app templates (PostgreSQL, MariaDB, Valkey, WordPress, Nextcloud, Uptime Kuma, Forgejo, Vaultwarden, Plex, Jellyfin, Immich, Paperless-ngx), media ones on shares **Templates (K5c, owner, 2026-11-30):** twelve ready-made stacks as YAML files in the package, rendered into ordinary deploy requests and checked as the form's (preview first, nothing deployed until every check passes), passwords you use asked and kept as secret values, internal ones generated as stack secrets; upstream official images pinned to a major (owner: upstream over Canonical's `ubuntu/*`, which lag and cover only the databases), the guide naming the `ubuntu/*` alternatives; apps can mount other claims of their stack (shares) besides their own volume **Volumes page (K5b, owner, 2026-11-30):** claims, growing, snapshots and restoring to a new claim, through the CSI driver's VolumeSnapshots (an app-made class `lxd`); changes only in the app's stacks; a snapshot keeps its source's size, class and access (the driver reports no restore size); a claim with snapshots isn't deleted, an app's own claims' snapshots go with it. **Network shares defined once per cluster (K5c part 3, owner, 2026-12-06: "document it and implement it"):** a share is a record in the app (`exp_k3s_shares`: server, path, read-only, NFS version, uid/gid, the SMB account, password write-only), not a Kubernetes object; a stack using it gets its own claim and PV of the same name (a PV binds one claim), labelled `mcui/cluster-share`, made when a template that chose it deploys or by **Use in a stack** (the stack made if new; one it has already kept); the account changes once and reaches every copy (stacks not reached are named); a share is deleted only once no stack has it, and goes with its cluster. Cluster admins define, change and delete them; anyone managing the project uses one and removes a stack's copy (a cluster admin approved the server). Server, path and the rest are fixed once added (as before). A share added straight into one stack still works. Template share questions list the cluster's shares, then the stack's own claims; the stack is chosen from a list (or **New stack…**) instead of a box with suggestions **Jobs and image updates (K5d, owner, 2026-12-06: "d-f go ahead"):** a job and a scheduled job are two more kinds of app (`job`, `cronjob`): the same form, no replicas, ports or health check, a Job or CronJob made by the app (made suspended, then applied, as a Deployment's 0 replicas), pods `restartPolicy: Never` (each attempt's log kept), retries and a time limit, a schedule with an IANA time zone and what to do with an overlapping run (skip by default), three runs kept each way; a Job can't change, so its edit, new image and **Run again** make it again (its last run deleted first); **Run now** makes a Job from a CronJob's template, owned by it and marked manual (as kubectl); **Pause** through the form; deleting propagates to runs; a CronJob's runs aren't apps; jobs count as claim users. **Image updates:** the app asks registries itself (Distribution API, token handshake, the app's pull credentials; https only, loopback and link-local refused, redirects checked and credentials dropped), never pulling: the tag's digest (HEAD) against the pods' `imageID`s ("a new build"), and the tag list for a newer version of the same form, in its major and the newest major apart (said, not offered: a new major needs care); every six hours in the background and on **Check images now** (manage, once a minute), results kept in memory; a fixed tag's new build is used by pinning the digest (`image:tag@sha256:…`), as a restart wouldn't pull it; one info alert per cluster for new builds and newer versions in their major **Helm (K5e, owner, 2026-12-06: "d-f go ahead"):** through k3s's own Helm controller (HelmCharts in `kube-system` labelled `mcui/helm: user`, a release named after it, unique in the cluster), no `helm` in the app; releases listed from Helm's own Secrets (`owner=helm`, live statuses, the newest revision; values and manifests never read out), so CLI-installed and the cluster's own show, read-only; install, upgrade (version and values; stack, chart and repository fixed) and uninstall by **cluster admins only**, as YAML (the install Job is cluster-admin; values readable with the kubeconfig); into a stack of the app's (made if new, Pod Security baseline); a repository by https URL (no password in it) or `oci://`; versions from its index.yaml (through the registry client's address checks, 16 MiB); a stack's charts uninstalled before it's deleted (Helm keeps the release there); no rollback **Per-user kubeconfigs (K5f, owner, 2026-12-06: "d-f go ahead"):** decision 4 widened: everyone who sees the project gets a kubeconfig of their own, a token (TokenRequest, 1 to 90 days, never kept by the app) for a ServiceAccount of theirs in `mcui-users` (named from a hash of the username), bound as their role here says: `cluster-admin` for cluster admins only (a project user's manage right needs a restricted project: D81), Kubernetes' `view` (no Secrets) in each of the app's stacks (its label, Pod Security baseline, not terminating, never the system namespaces whatever their labels) for the rest; revoked by deleting the account (its tokens fail within seconds, by UID), by the person or a cluster admin, with no record too; checked every minute on the feature's own loop (not the alerts', which can be off) against people's roles and who they are (id and when made: a new user of a deleted one's name doesn't inherit): gone, no longer seeing the project or expired: deleted; role changed or a new stack: bound again; a record written before the account, the longest expiry kept, a lock per project; the shared admin kubeconfig stays for managers, for emergencies; making one audited **Nodes (K5g, owner, 2026-12-06: "you could do g as long as we test with a small size cluster"):** a worker (a k3s agent: the cluster's size, the member with the fewest of its nodes, recorded in `agent_names` before it's made) added, or removed (drained, `kubectl delete node`, its VM deleted); one server to three (two at once, joining the first's etcd: clusters are always `--cluster-init`), never back; servers aren't removed here; at most ten nodes; a state `growing` while it runs (apps carry on; a failure leaves the cluster ready and says why); only servers behind the API's load balancer (new servers added as its backends); upgrades take servers first, then workers (as agents, asked of a server); servers on members without one; new clusters give workers k3s's agent token, older ones the server token (said) **Nodes' resource use (K5j, owner, 2026-12-07: "add to kubernetes cluster page some info on resource utilisation of the VMs"):** from the app's own instance metrics (no new collection, no Kubernetes metrics-server): CPU % of its CPUs, memory used (`MemTotal - MemAvailable`) of its total, root filesystem used of its size (new stored series `mcui_instance_rootfs_{size,avail}_bytes`: "/" or D62's fallback, as a pod's subPath bind mount of the root disk can replace "/" in the VM agent's list), the latest figure of running VMs (none older than 90 s) in the nodes table, graphs per node over a range (queried only once opened); queries name the project (project users' rule) and keep to the cluster's VMs. A grouped query (`by`) now keeps one point per series per bucket before summing (two samples of a gauge 14 s apart were summed: doubled values on every grouped graph). **Room for pods, app events, etcd restore (K5k, K5l; owner, 2026-12-07: "implement the cluster restore etcd feature, and add kubernetes own view of capacity... and sorting the issue with app events visibility"):** room for pods read from the API (nodes' allocatable; non-finished pods' requests by Kubernetes' rule: containers and sidecars, or the largest init container with the sidecars before it, plus overhead; limits beside; unplaceable pods by PodScheduled=False/Unschedulable, named only in the app's stacks (viewers' reach, K5f), counted elsewhere, at most 20; pod-level resources honoured; pods listed in pages), for anyone who sees the project; an app's events by ownership (its workload, the ReplicaSets or Jobs that name it in their owner references with its UID, their pods `<owner>-<5>`, a StatefulSet's pods and claims, its Services, Ingresses and own claim, by kind and name), not by name prefix; etcd snapshots listed from the first server's disk (not the API, which a cluster to restore may not answer), taken there (`mcui-manual`), restored k3s's way (k3s stopped on every server; `--cluster-reset --cluster-reset-restore-path` on the first, done when k3s says "has been reset" as its exit status varies; then, review: kubeconfig accounts reconciled with the app's records at once (a revoked one comes back with its UID, so its tokens would work again), the others' node passwords forgotten, the other servers' `db/etcd` moved aside and joined again one at a time, each waited for by `systemctl is-active` (a restored Ready is stale), workers' k3s restarted (a kubelet the snapshot doesn't know registers again; one that doesn't come back is said, not a failure), nodes of the cluster's own naming that it no longer has deleted), state `restoring` (not live: the load-balancer controller hands off; the restore's own API calls only through a per-project gate), only the first server's snapshots (its config has `cluster-init`; the others join it), manage right as upgrades, audited. **GPUs parked, container nodes dropped (owner, 2026-12-07):** no member has a GPU (support may come later, untested); VM isolation for Kubernetes, so no container nodes | Owner, 2026-11-28: k3s on MicroCloud, single-node and HA, VMs fine, Ceph for volumes (admin commands acceptable), tied to a project, upgrades, a Portainer-like UI, exposure via OVN and load balancers, no Juju | Accepted 2026-11-28; **Adopted** 2026-12-07 (D105) |
| D104 | **Where a stable microcloud-ui runs, and HA (planned, not started).** A UI on the cloud it manages can go down with it. Recommended first: **off the cloud**, a small separate machine with the bundle. Later, an experimental **on-cloud HA** in steps: (1) one replica on the cloud's own k3s with its SQLite on Ceph and fast failover (tolerations ~30-60 s), in a dedicated cluster-admin-only project (its LXD certificate makes the kubeconfig LXD admin), the app refusing to delete its own cluster and upgrading it with care; (2) active/standby with a Lease for the background loops and a single database (replicated SQLite or Postgres); (3) active/active with a shared database. docs/dev/PLAN.md "Future" | Owner, 2026-11-30: keep the dev copy for now; a stable instance later, not necessarily on the cloud (partial outages), unless it can run HA on an on-cloud cluster | Planned 2026-11-30 |
| D103 | **An info alert level.** Alerts are critical, warning or **info**: worth knowing with nothing wrong (a new release to upgrade to). Info is blue in the bell, toasts and Alerts page; its toasts go after 20 s like warnings; no banner; no reminders. Channels send it only if set to "everything, info too" (`min_severity` `info`; the default stays warnings and critical), so nobody's phone gets it unasked. Each channel kind has its look (ℹ️, blue, Teams Accent, ntfy priority 2). A core rule `experimental` collects alerts from experimental features switched on whose service offers `alerts(ctx)` (D101): one rule name and switch whatever features come and go. First user: k3s, "k3s X available for P's cluster" (D102). **Reviewed (two agents):** a feature whose `alerts()` fails holds only its own open alerts (`experimental:<name>:` unknown), not every feature's; features' alerts never wait on the network; the rule's description names no feature (D101 removal). A rule mustn't raise an info alert to warning: only turning critical is sent as news (`escalated`), so channels at warning would never hear it; use a separate alert (k3s does: an info alert per available upgrade, and a warning for an upgrade stopped part-way) | Owner, 2026-11-29: "add an info level to core alerts, it will be useful for other things" | Accepted 2026-11-29 |
| D105 | **Kubernetes adopted into the app for 0.6.0, as a beta (owner, 2026-12-07).** The experimental `k3s` feature (D102) leaves `experimental/` by D101's adoption steps over 0.6.0.devN edge builds: (dev1) code to `backend/mcui/kubernetes/` and `frontend/src/pages/kubernetes/`, the API to `/api/kubernetes/`, `k3s` in `ADOPTED`, no behaviour change; (dev2) an admin switch **on the Settings page only** (stored with the settings, off by default; an install that had `features = ["k3s"]` gets it on once at upgrade), effective without a restart: off means no menu entry, its API 404, its background loops (Services' load balancers, kubeconfig checks, image checks) stopped; **turning it off is refused while any cluster exists**; labelled **Kubernetes (beta)** in the menu and on its pages, with a line under the toggle saying what beta means; (dev3) its tables into the app's schema (one-way: back up first), its alerts their own rule "Kubernetes" (channels that took "Experimental features" get it), the guide to `docs/KUBERNETES.md`, its live tests into LIVE-TESTS. Naming: **Kubernetes** for users, the API and the code; k3s for the engine; audit actions stay `k3s.*` (history). Then a regression round (core live checks in mcui-test with the switch off and on; the owner's LIVE-TESTS once capacity allows) before 0.6.0 | Owner, 2026-12-07: "fold the experimental k8s function into a main 0.6.0 release… a setting admin has to enable… tagging it (beta)… a round of 0.6.0.devx edge builds"; settings page only; refuse while clusters; beta line under the toggle and in the nav | Accepted 2026-12-07 |
| D106 | **What an LXD error answers (0.6.1):** the app's handler maps LXD's errors by what they mean: LXD said **not found** (its `error_code` 404, whichever object, a file inside an instance included) → **404**; LXD unreachable (`LXDUnavailable`) → **503**; an unsafe path → **400**; anything else, or an error with no status (a failed operation carries 500) → **502**. The console log and the file routes map the same way. Kubernetes' own routes keep their 502 for a missing node VM, a server-side failure from the user's side. The detail text is unchanged ("LXD: …"); the frontend acts on 401 only | Owner, 2026-12-07: "implement that fix" (found in the 0.6.0 regression round) | Accepted 2026-12-07 |
| D107 | **What pods use (Kubernetes K5m, 0.6.2):** history from each node's kubelet resource metrics (`/metrics/resource` through the API's node proxy, every 30 s, while Kubernetes is on and the cluster is live, only when metric collection is on) into the app's own metric store as gauges `mcui_pod_cpu_cores` (the rate worked out by the app from the kubelet's timestamps, so pods coming and going make no false spikes) and `mcui_pod_memory_bytes` (working set), labelled `project`, `namespace`, `app`, `pod`; pods named only in the app's stacks (viewers' reach, K5f), summed per namespace elsewhere (`app`/`pod` empty). "Now" from metrics-server (k3s runs it) with each pod's requests and limits (Kubernetes' sum, as room for pods); flags: memory ≥90% of its limit, CPU over its request; a limit counts only when every container has one; namespace totals are figures only. Pods named only in K5f's stacks (one shared definition, `stacks.viewer_stacks`: the label, Pod Security baseline, not terminating, never the system namespaces or cert-manager); an app only for the app's own workloads' pods (a Helm chart's are named, unlinked); a job's runs summed per app (a new name each run would be a new series kept a year). A hot pods table on the cluster page (CPU or memory first) and CPU/memory columns plus per-pod graphs on an app's page; anyone who sees the project | Owner, 2026-12-07: "drill down to apps/pods level utilisation… useful to identify hot running pods" | Accepted 2026-12-07 |
| D108 | **The docs rework (owner, 2026-12-07):** docs for users and docs for developers kept apart: user docs in `docs/` (indexed by `docs/README.md`), developer docs in `docs/dev/` (PLAN, REQUIREMENTS, REVIEW, LIVE-TESTS, RELEASING, EXPERIMENTAL, LXD-API-SURFACE, and the new DEVELOPMENT, from the README's setup sections, and KUBERNETES-DESIGN, the Kubernetes guide's design notes, spike, phases and decisions). User-doc paths that the code names stay (`docs/KUBERNETES.md` is the Kubernetes guide's front page; its task pages are `docs/kubernetes/*.md`). A new `docs/GETTING-STARTED.md`. The README sells and points onward (features, a Kubernetes section, get started, links), with no status or phase lists. User docs are task-first, second person, with no phase or decision IDs or release tags in headings (CLAUDE.md). Docs changes get two persona reviewers (an IT engineer new to MicroCloud, a newcomer to all of it) and the owner's +1 on their findings before they're applied. Their first round added a glossary (`docs/GLOSSARY.md`), a real "Before you start" for Kubernetes (MicroCloud 3.4 / LXD 6.6 or newer, a project of its own, the uplink's `ipv4.routes`, what must reach the internet), installed paths throughout, "Upgrading from older releases" in DEPLOY.md, and `docs/dev/TEMPLATES.md`. A second round (2026-12-07, owner's +1) fixed steps that failed as written (read-only kubectl, `/tmp` and the lxc snap, container certificates, check and rollback) and added worked examples (Plex with a NAS share, Nextcloud with a padlock), backups of apps' data, reaching apps from outside, sizing, notes for kubectl and Helm users, and troubleshooting a cluster that won't make. Then, as code (owner: "lets do them"): the app refuses to make a cluster on an LXD without `devlxd_volume_management` and `auth_bearer_devlxd` (LXD 6.6, MicroCloud 3.4), and the form says so (`unsupported` in its options); releases and edge publish a `SHA256SUMS` of the bundles; the bundle's README (docs/DEPLOY.md) has its relative links made absolute to GitHub at the release's tag (`scripts/bundle_readme.py`: code left alone, references, titles and images handled, an unrewritable link stops the build). Kubernetes is an entry in the feature table (D19), so `mcui check` lists it as unavailable on LXD 5.21. `SHA256SUMS` catches a damaged download, not a tampered release (same release page); signing or build provenance would be the owner's call. A docs website is left for later. The style is the standard from now on (owner: "keep documentation style like this going forward") | Owner, 2026-12-07: "rework the README and the linked docs… much much less we agreed and implemented in phases K1, K2… flow much more like proper end user docs"; agreed the proposal, docs site later; two persona reviewers | Accepted 2026-12-07 |
| D109 | **A Kubernetes cluster's own health (0.6.4; owner, 2026-12-07):** so clusters stay "one click" when k3s itself ships a bug. (1) **Known k3s fixes, applied by the app** (`kubernetes/health.py`): a list of fixes, each recognised by a chart's state rather than a k3s version, applied as a HelmChartConfig in `kube-system` (k3s's own way to override a packaged chart), marked `microcloud-ui/fix`, listed on the cluster's page with the upstream issue, and taken away once the chart no longer needs it (a config someone else made gets only the field, marked `<id>:field`, and loses only that; one where someone set the field is left alone). The first: k3s v1.37.3's `gateway-api-crd` sets `takeOwnership` and `forceConflicts`, which turns server-side apply off while asking for one of its options; Helm 4 refuses every upgrade and the controller retries at once (k3s#15097; the owner's dev cluster had failed 7,439 times, dev-1 at 50-70% CPU): `forceConflicts: false`, with the chart's own `failurePolicy` repeated (the config's CRD default, `reinstall`, would uninstall a failed release, CRDs and all; checked in v1.37.3's CRDs: both fields exist, `serverSide` is a string). Written with `fieldValidation=Strict` and read back; never on charts installed here (the user's). (2) **Charts failing:** every HelmChart's release status from Helm's Secrets (labels only), every `health.EVERY` (60 s) on a loop of its own for live clusters; failed or pending for `FAILING_FOR` (10 min) raises a warning under the rule `kubernetes`, with how many times Helm tried since; on the cluster's page at once. (3) **Nodes running hot:** a rule of its own, `kubernetes_nodes` (thresholds 85/95 %, set on Settings), from the app's instance metrics (K5j): a node VM's CPU averaged over the last hour, its memory over 15 minutes, each needing half its window covered; it may mean the cluster needs scaling or a bigger size | Owner, 2026-12-07: "understand and fix it and see how we can better support the notion that these clusters are 'one click'"; agreed 1 and 2, and 3 "an alert... a k8s node running too hot, may mean a cluster needs scaling or the sizing chosen is too small" | Accepted 2026-12-07 |
| D114 | **Disaster recovery between two MicroClouds, on LXD's cluster links and replicators (owner, 2026-12-13).** As `docs/dev/DR-DESIGN.md`: one app per MicroCloud, linked by a token copied between the apps (neither holds the other's credentials); linking, protecting and failing over for cluster admins only, a protected project's status for anyone who can see it; the other cloud's identity in a least-privilege auth group per link (`mcui-dr-<link>`: `can_view` and `operator` on each protected project only, as the R2 spike found enough; never server `admin`); a beta switched on in Settings, off by default, shown only when LXD has `cluster_links`, `replicators` and `project_replica_mode` (not MicroCloud 2.x); hourly copies by default; after a failover the instances start by default (a choice); **a readiness check** (added by the owner): what the standby lacks for each protected project (pools, networks, profiles, shared volumes by name; fixed addresses outside its subnets), worked out on the standby from the copies' own config, so nothing crosses between the apps; the alert turns to warning when a project stops being ready; profiles can be copied over (a button), networks, forwards and load balancers can't (they depend on each site's uplink): shown, left to the admin. Phases: R1 read-only (switch, links, protected projects, last good copy and its history, readiness, the `replication` alert), R2 link/protect/accept/copy now/schedule, R3 failover, planned switchover, guided failback. Limits said in the guide: LXD 6.10+; only instances and their own volumes are copied; traffic, addresses and DNS don't move; data since the last good copy is lost; LXD #19726. **R1 as built (2026-12-13):** `mcui/replication/` (read when asked, shared 15 s on a monotonic clock, a failed read said again for 15 s; the age of each project's last good copy written to the metric store at most once a minute as `mcui_replication_age_seconds{project}`); age and lateness from the scheduled replicators only; cron lines read as LXD's robfig reader does (a written day range is a restriction), monthly or rarer lines not judged; failing only on LXD's failure words (`Completed`, `Failed` seen live); LXD's *Replicator run failed* warning shown with the run; the threshold in multiples of the schedule (2, 4; hysteresis a quarter); a project unread holds its open alerts (`ctx.unknown`); one project's replicators unreadable never stops the rest; each check says whether it blocks, so the page and the alert agree; the page's *late* follows the thresholds as set; alerts link to the project's page, which every role that gets one can open. **Found live:** LXD refuses to copy an instance whose network, pool or profile is missing on the standby, or whose fixed address doesn't fit there, copies the rest and warns "Replication of N out of M instances failed" on the leader without saying which: so the readiness check moved to the leader's failing copies with a checklist, the standby's check catches only what goes after a copy (DR-DESIGN 2a; owner, 2026-12-13: an LXD issue now, the apps exchanging their instance lists over the link in R2). **Review (2026-12-13), changes:** all of the above marked review; the live script never prints the link's token and tears each side down on its own. Left: no alert for a replicator that never completes (needs when it was made); planned switchover and failover commands beyond the spike's are left to R3. **R2 as built (2026-12-13):** linking from the app (a link code: LXD's trust token, the app's https `public_url`, a pairing id and a one-time secret; joined on the other side, which says hello), a signed app-to-app channel (`replication_peers` table; `/api/replication/peer/{hello,whoami,inventory}`, policy `peer`, listed in the policy test), Protect (replicator `to-<link>`, the link's group given `can_view`/`operator` on the project), Accept as a standby (the project made with the leader's features and profiles, forced to have its own profiles and volumes), Finish (promote, first copy), Copy now, the schedule, Stop protecting, Unlink; the leader's page names each instance not on the standby with what the standby lacks. Live in the DR rig (`dr_link_tests.py`, LIVE-TESTS). **Review (2026-12-13), changes:** the code is spent at hello (a derived key; hello refused once active; pending pairings expire in 15 days); signatures name their direction; TLS by the host's CAs first, then the pinned fingerprint, re-pinned only on a signed `whoami` over the new certificate; peer inventories fetched in the background with a deadline and their shape checked, never inside a read; Accept never takes the peer's word on `features.profiles`/`features.storage.volumes`, refuses a peer's standby and odd profile names, copies profile config, and undoes itself; Protect undoes itself; permission edits serialised per link; Unprotect changes only `replica.cluster`; Unlink only for links made from the app (and for pairings whose LXD link is gone); the accept problems in the toast; the guide's proxy, clock and certificate needs, Unlink, the trust it takes. **Found live:** a project made with `features.images=false` can't have its config changed afterwards (LXD bug, filed on the owner's "file it": canonical/lxd#19729); the app's create had deleted a leftover link of the same name on failure (fixed: it refuses first and undoes only what it made). **Left for the owner:** the other cloud's `operator` on an unrestricted project reaches its hosts (said in the guide and USERS.md; restricting protected projects is a choice to make); no rate limit on the peer routes. **R3 as built (2026-12-13):** failover from the page, each side doing its own part (`replication/failover.py`): Take over (promote, start; refused while the other side answers live, or answers but can't say, unless confirmed; LXD forced only when the other side is live), Stand down (stopped, a last copy, demoted), Stop for hand-back and Copy back (the replicator in restore mode) for failback; each side's page shows the failback checklist from both sides' roles; a critical alert when a project is live on both. Live in the DR rig (`dr_failover_tests.py`): a planned switchover, a failback, a loss of A and its return. **Review (2026-12-13), changes:** the side that took over stands down only with "copied back" confirmed (else its changes since the failover were lost); a last copy is refused before anything stops when the other side isn't a standby; copy back checks live that the other side is the leader with its instances stopped (an older app's unknown status isn't "stopped"); one step at a time per project; a failed step is audited with how far it got (stopped, promoted); a take-over whose start fails says it's live anyway; a cached "leader" is updated by the step that saw otherwise (no false "live on both"); stop for hand-back only on the side that took over, with force; clean stops bounded; the dialogs' defaults and wording per situation (both live: no last copy, stopped at once). Left: steps run within one request (a long last copy behind a proxy with a short timeout reports failure while it carries on; documented); copy back audited at its start, as Copy now. | Owner, 2026-12-13: "yes please create a design - present me the plan"; on what isn't copied: "yes please - and with that +1 to implement"; the spike (LIVE-TESTS 2026-12-13) showed LXD does the copying | Accepted 2026-12-13 |
| D115 | **A UX review and its plan, towards 0.9.0 (owner, 2026-12-19).** Two UX/HCI reviewer agents (a newcomer, a seasoned operator) walked every demo page and the frontend; findings checked against the code; plan U1 (safety) – U4 (polish, accessibility) in `docs/dev/UX-REVIEW.md`. Owner's decisions: restrict-first stays opt-in (shorter warning); a deeper orange where text sits on it; a grouped **left sidebar**; the Ceph "Maintenance" tab renamed now that member maintenance (with `noout`) uses the word; phones get the on-call pages (Alerts, Overview, an instance), tablets as much as possible; everything developed on `main`, then **0.9.0**. **U1 (safety), 2026-12-19:** (1) a member's maintenance sets Ceph's `noout` on that member's disks only (`osd set-group noout <host>`), read with the read-only key (`osd tree`, `osd dump`'s `crush_node_flags`), set with the actions' key, which gains `allow command "osd set-group" with flags=noout` (and unset-group) and no other flag (lab MicroCeph 20.2.1: `noin`, `noout,noin` and a cluster-wide `osd set noout` refused); older actions' keys get a 409 saying how to update them; Ceph's own `OSD_FLAGS` health alert is the reminder while it's set; members matched to CRUSH hosts by name. The Ceph tab is **Health & space** (path `/ceph/maintenance` kept). (2) Take over is always styled dangerous, needs the project's name typed, and the force box while the other side is live; it states the copy's age from the standby's **own** snapshots (`GET /api/replication/projects/{p}/copy-age`: the oldest of each instance's newest snapshot), so it works with the other side gone. (3) Force stop and bulk Stop/Restart ask first, naming the instances; bulk actions run **four at a time**. (4) `Confirm`'s `typeToConfirm` for: deleting a project or a Kubernetes cluster, unlinking, stopping protection, a forced evacuation, taking over. (5) Grant is disabled when LXD would refuse it; removing a grant and deleting an address pool ask first. **U2 (finding things), 2026-12-19:** (6) the menu is a grouped left sidebar (Overview, Alerts; Compute; Storage; Networking; Beta; Manage, Settings last) with a skip link; (7) Settings in tabs chosen by the #hash (old anchors land; a tab's own anchor doesn't scroll), Alerts says where alerts go; (8) the Overview's health strip (members, Ceph, OVN every 5 min, alerts, disaster recovery as its badges judge it, Kubernetes); (9) `/api/storage-pools` gives global roles each member's pool space from the collector's last reading, fresh ones only (as the pool alert); (10) Kubernetes: Create first with a readiness checklist, Addresses and DNS as a tab (`?tab=setup`, not a route a project name could shadow), a cluster's page in tabs by `?tab=` (alerts and the app pages link to theirs); (11) disaster recovery: one action row (dangerous last), the guide's words, the protect steps across the two sites (`aria-current`), and Protect from the Disaster recovery page (paired links only; not `default` or projects sharing its profiles or volumes). **U3 (everyday speed), 2026-12-20:** (12) one `useSort` for tables (a header button, `aria-sort`, blanks last, numbers as numbers), on Instances, the Overview's busiest instances, Users, Custom volumes and Ceph's OSDs; the sort (`?sort=`, `?dir=desc`) and the filters (`?q=`, `?status=`, `?pool=`…) live in the address, replacing the entry rather than adding history, and a column change sets both values in one update (react-router builds each update from the address as rendered). **Custom volumes** gets its own menu entry under Storage, for everyone: project admins upload ISOs and import backups there, and Storage pools is for global roles only. Review: the router runs without transitions (`useTransitions={false}`: a search box kept in the address is a controlled input, which React can't drive from a transition; only two lazy pages now show Loading briefly); `?sort=` is checked with `Object.hasOwn` (`?sort=__proto__` crashed the page); a filter value no option has is ignored; `aria-sort` only on the sorted column, with a faint ↕ on the others; project admins' volume dialogs offer a local pool's members from its `locations` (they can't read the members list); the Storage pools links are global roles' only; Storage pools stays lit on its pool pages. (13) The instance page: a summary line under the name (global addresses from LXD's state, IPv4 first, leaving out lo, link-local and container plumbing such as Docker's bridges and veths; the image's description; limits.cpu, limits.memory and the root disk's size from the expanded config; profiles, linked); **Terminal** first in the actions toolbar, opening the Console tab; a running VM with `processes: -1` (LXD's sign the agent isn't answering) gets a notice instead of addresses and the terminal, and its Console tab opens on the text console. Review: the page polls every 5 s while a VM's agent is down or a running instance with a NIC has no address yet (a VM started from its page used to show the notice until a reload); the console mode is in the address (`?mode=`), so Terminal opens the terminal from any mode; addresses LXD knows without the agent (DHCP, OVN) are still shown; a viewer's notice doesn't send them to consoles they can't open; a CPU set reads "CPUs 0-3"; nested LXD's and OVN's bridges aren't listed as addresses. (14) Create instance: placement is one **Place on** list (any member, a member, or a cluster group with its member count, from the members' `groups`, which `/api/cluster/members` now carries); profiles chosen are listed in LXD's order with ↑/↓ (a later one overrides); **Advanced** (closed) holds extra disks, cloud-init and security, its heading listing what's set; Privileged warns that root is root on the member; changing project starts profiles, placement group and ISO again. Review: **LXD lets the app's admin certificate past `restricted.cluster.target`** (`CheckClusterTargetRestriction` checks `can_override_cluster_target_restriction`), so a project user could pin an instance to any member of a restricted project with a direct API call (pre-existing): create, move and copy now refuse a project user's member target unless the project sets `restricted.cluster.target=allow` (groups stay LXD's to check: `restricted.cluster.groups` has no override); a project user, who can't read the members, is offered the project's `restricted.cluster.groups`; nesting gets the restricted-project note too; Advanced opens on submit only for an extra disk's problem; focus stays on a profile's ↑/↓ as it moves; members not online are marked. (15) Users: **Create user** takes a project user's first project and role in it, sent as `grants` with `POST /api/users`; every grant is checked (restricted, host devices on admin only) before the user exists, and the user and grants are written in one SQLite transaction (`Store.add_user_with_grants`); project roles always read **project** viewer/operator/admin and the header shows "cluster admin" (a bare "admin" read both ways); each project's page ends with **Who has access** (cluster admins: the project users granted it and everyone with a cluster role). Review: a user without grants needs no LXD (creating one on an install without `[lxd]` gave 503); the user and grants are one transaction (a failing grant left a half-made user, and a retry got "already exists"); the dialog stays open until the server answers; it says when the projects can't be listed; "Who has access" checks own keys (`Object.hasOwn`: a project called `constructor` listed everyone); the create pages say "project admin role". (16) Notification channels: a cluster channel's projects and any channel's left-out rules are ticked from lists (the rules from a new `GET /api/alerts/rules`, names and descriptions only, for anyone signed in, as project admins add channels; thresholds and disabled rules stay admin-only); each kind says what reaches a phone; an ntfy channel shows its topic's address as a link and a QR code. Review: the QR code only for a topic the server accepts and an address under 2000 characters (a long one made the QR library throw and blanked the page); a username or password in the server's address is left out; a saved rule the server no longer has is labelled and dropped on save (the server refuses unknown rules); a project channel's rule legend says it gets only that project's alerts (which rules can reach a project isn't declared anywhere, so the list isn't filtered); iPhones need a self-hosted ntfy's `upstream-base-url`. Docs review: a cluster channel limited to projects gets no cluster-wide alerts (project null: a member down, Ceph, pools), now said in the legend and the guide, which tells on-call to keep an unfiltered channel (the behaviour is unchanged); the ntfy note leads with typing the topic in the app (the QR code holds the topic's web address, which opens a browser page rather than subscribing the app; untested on a phone); ntfy's password reads optional. (17) Toasts: a success clears itself after 6 s (`DONE_MS`), held while the pointer is over the toasts or focus is in them; failures and successes with a warning stay until dismissed; `run(..., { link })` adds **Open** to the finished toast (creating or copying an instance, from a snapshot, importing a backup with a name, copying a volume where its member is known, creating a network or pool); the provider now sits inside the router; the top bar counts the changes still going (`2 changes running`, from the context's `running`; a bulk action counts as one). Review: one `held` flag could stick (a × removed under the pointer, or a focused button, fires no leave or blur), so the hold is the pointer (reset when the list empties) or focus read from the DOM when the timer fires; a toast with **Open** stays 20 s (`LINK_MS`), so a keyboard user can reach it; no timer is started once the provider is gone (sign-out); a local pool with one member links to it; no link before the pools have loaded. Not done: a setting to keep successes until closed (WCAG 2.2.1's "turn off"); the linked things are all on their lists anyway. (18) **Go to…** (Ctrl+K, ⌘K on a Mac, or the button at the top left of the top bar): a combobox over the menu's pages (as the menu shows them to this user), instances, projects, and members for cluster roles; names starting with the text first, then containing it (or its kind), 12 at most; arrows and Enter, Escape or a click outside closes and focus goes back; instances and members load when it opens. **Instances** gains CPU and memory columns (sortable) from `/api/metrics/live`, scoped like the list, for running instances only; a new reading re-sorts. Review: the shortcut is ⌘K on a Mac and Ctrl+K elsewhere (a Mac's Ctrl+K deletes to the end of a line in text fields), matched by key or by K's place (other layouts), and skipped when another handler already took the key (the VGA console sends Ctrl+K to the VM; xterm stops it itself), while composing, or while a dialog is open (the box would open beneath a Confirm, holding the focus; pressed again while open it would become its own place to go back to); Escape anywhere in the box closes it and Tab stays in it; the highlighted match scrolls into view; the match count and errors are a status; an empty query lists every menu page. Found taking the screenshot: Chromium's `scrollIntoView` now returns a promise, so an effect written as `() => el.scrollIntoView()` handed React a "cleanup" that crashed the page when the box closed ("destroy is not a function"); effect bodies go in braces, and the test's stub returns a promise. **U4 (polish and accessibility), 2026-12-20:** (19) Contrast to WCAG AA in both themes: `--accent` (text and links) is the deeper `#c7441a` in the light theme (Ubuntu orange is 3.6:1 on white; this is 4.9:1), dark keeps `#f26b3a` (5.9:1); `--accent-fill` (`#c7441a`, both themes) sits behind white text on primary buttons; `--brand` (Ubuntu orange) is decoration only, the focus ring and the menu's marker (3:1 is enough); light `--muted` is `#5f5f66`; the error banner and selected rows are 8% tints, and links on them take the text colour; the bell's count and critical badges get a dark text colour in the dark theme (`--on-error`). `contrast.test.ts` reads the tokens from `index.css` and checks every pair in both themes, and that the two dark blocks agree. Review: text fields get a 3:1 edge (`--field-border`; `--line` stays for dividers); one `:focus-visible` ring (`--brand`) for everything focusable (links, selects and the menu used the browser's); orange text on any tint (the banner, selected rows, notices, the menu's entries) takes the text colour, link-buttons and badges included (a beta badge on the active menu entry was 4.3:1); the jump box's current option gets a brand marker; borders and underlines use Ubuntu orange (`--brand`) again; checkboxes and radios are orange (`accent-color`); the test also checks the rules (no white text on a non-fill background, the focus ring, the fields' edges, links underlined, the tint override's reach) and the dark blocks both ways. (20) Dialogs and tabs: `useModal` (modal.ts) for Confirm and the jump box keeps Tab and Shift+Tab inside the topmost dialog (bringing an escaped focus back in), closes it on Escape wherever the focus is, and gives focus back to where it was (read while rendering, before an autoFocus moves it); not the native `<dialog>`, whose `showModal` jsdom lacks, but its behaviour. `Tabs` (Tabs.tsx, ids in tabPanel.ts) is the ARIA tabs pattern: a tablist, `aria-selected`, one tab stop, the arrows, Home and End moving and opening (automatic activation), `aria-controls` to the page's tabpanel; on the instance page, Alerts, Settings, a Kubernetes cluster, the Kubernetes page (cluster admins) and Ceph (whose tabs are pages of their own, so no panel). The two segmented controls (the console's mode, the image source) stay buttons with `aria-pressed`. The Overview's health tiles say their state with a sign (✓ ! ✗ ?) and, for screen readers, a word, not by the border's colour alone. Review: tabs use manual activation (the arrows move the focus, Enter or Space opens): arrowing past the instance's Console started a shell and pulled the focus into it, and each tab opened was a history entry; modifier+arrow is left to the browser; Ceph's two tabs are pages of their own, so they're links in a nav with `aria-current` (an arrow key changed page and lost the focus); a dialog whose opener is gone gives the focus to `#main`; StrictMode's rehearsal no longer pulls the focus out of the Go to box (the cleanup skips while the dialog is still in the page); Escape is left to an input method composing or a field that used it; Tab skips a closed `<details>` and a radio group's unchecked radios; the tile's sign is full size; a radio group with none checked is reached by its first radio (the trap had skipped the whole of Add USB's list); a dialog opened from another goes back to where the first came from; the focus isn't restored over something that took it as the dialog closed, and with no origin (a click that didn't focus its button, as in Safari) it goes to the page; controls in a disabled fieldset are skipped; the panels have no tab stop of their own. Not done: an inert background (the dialogs render inline; a portal or the native `<dialog>` would allow it). (21) Narrow screens (900px and under): the menu folds behind a **Menu** button (`aria-expanded`), open only for the page it was opened on, so any navigation folds it; the page's padding and the top bar shrink, and the top bar's select labels and the shortcut hint are visually hidden (still read out); an alert's title and detail wrap (`td.wrap`), and at 600px and under the Alerts table stacks each alert as a block, its time and Acknowledge under the text (`table.stack`); tables already scroll inside `.scroll`. A phone screenshot (390px) of Alerts (`viewport` in shoot.ts). Review: the menu folds on any navigation (it was keyed on the path, so Back reopened it, and a link to the page it was on left it open), and a link from it puts the focus on the page; the stacked rows label their times ("Since", "Cleared"; `aria-hidden`, shown only when stacked) and keep explicit table roles (WebKit may drop them with `display: block`); LXD warnings stack too; on a phone new alerts and action toasts sit at the bottom, full width (they covered the top bar), and the page leaves room under its end; selects and textareas take the page's 16px (iOS zoomed into smaller ones), the YAML editor too on a phone; touch screens get 44px controls in the top bar and menu; the theme's options say "System theme" etc. (their label is hidden on narrow screens); a long name in the Overview's top-five cards wraps; one `td.wrap` rule; `narrow.test.ts` checks the media blocks. Not done: the demo's 10.x addresses (CLAUDE.md wants documentation ranges; every screenshot would change). (22) Less text per visit: `More` (More.tsx) shows a page's explanation as one line with the rest behind **More**, **How it works** or **What these mean**: Settings (hidden folders, the folder browser, single sign-on), Kubernetes (address pools, inside OVN networks, DNS) and the busiest pods; **What the columns mean** under the Overview's Hosts table and Ceph's disks (Instances use, Allocated, Host disk; PGs, VAR, Apply and Commit). `RestrictedHelp` is the one plain explanation of a restricted project (what it is, and that operator and admin grants need one, Kubernetes needs an unrestricted one for now, disaster recovery offers to restrict), shown on Users, a new project, a project's Restrictions, Settings' Kubernetes, a cluster refused for a restricted project, and Protect. The Overview's members table drops Metrics and Goroutines (a failing scrape still shows in its status); the member's page shows LXD's uptime, goroutines and where its metrics are read. A project's restrictions show snapshots, backups and choosing a member; the rest are under **Advanced**, open when one is set. Review: the hidden-folders line keeps its limit in sight (a symlink from a folder instances can write to still reaches in); a new project's Restricted box says it's needed for operator and admin grants; several **More** on one page say what each is about (read out); a metrics fallback still shows on the Overview, and the member's page says the metrics port refused; the goroutines hint points at the LXD daemon chart; RestrictedHelp is a definition and a list (by default, each protection can be allowed again), with GLOSSARY.md's row to match; the Advanced fold opens when one more key is set later, counts only values away from LXD's default, and starts again for each project; the Hosts legend says a VM without limits counts as LXD's 1 CPU and 1 GiB; Ceph's legend explains VAR only with its column, and Reweight. Not done: glossary tooltips (the column legends and RestrictedHelp do their job, and work on touch). |
| D113 | **A live suite kept in the repo (owner, 2026-12-13).** Live checks the session runs itself go in `scripts/live/` (ruff-checked with the other scripts, never run by CI), not the scratchpad: they survive, are reviewed like code, and anyone can re-run them. Every script cleans up after itself pass or fail; one that writes to the test cloud checks OSD use first and stops above 87.5%; none holds real addresses, hostnames, keys or identities (read from the dev config or given as arguments); the test-cloud limits (D41) and say-so rules still apply. **Review (2026-12-13):** Lima's templates mount the Mac's home folder (the dev keys with it), so the check's VM is made with `--mount-none` (the `ceph` VM's read-only Ceph-key mount, D110, is the one exception) and its first step proves nothing of the Mac's is there; the image runs under the bundle's own Quadlet unit (read-only, no capabilities), pulled by version for a release and by commit for edge (`:edge-<sha>`), both checked against the commit in the revision label; the VM is deleted only if the script made it, and a failed delete is said; every failing step prints its log. Results go in LIVE-TESTS "Already verified", dated. First: `arm64_check.py`, a release's (or edge's) aarch64 bundle and image in a throwaway Lima VM with its own LXD, after each release. **The owner then agreed (2026-12-13, "yes to all 3"):** a nested-KVM probe in `mcui-test`; a three-node nested MicroCloud there for the cluster-wide tests (3 VMs, about 15 GiB memory, about 100 GiB raw Ceph, only while a run needs it); then a two-cloud DR rig (two one-node clouds; restore of backups and Kubernetes snapshots across them, and a prototype of LXD's cluster links and replicators). **Probe done (2026-12-13, `nested_kvm_probe.py`):** nested KVM on all three members (`/dev/kvm`, `kvm_intel nested=Y`), so a nested cloud can run VMs and Kubernetes too. | Owner, 2026-12-13: "while a human should be testing things I really do want you to be able to spin up in your tests projects as many functionality tests as possible"; arm64: "if you can and have access to something that allows testing you should"; the suite in the repo: "yes I agree on all counts" | Accepted 2026-12-13 |
| D112 | **Kubernetes: an app's volumes and how full they are, and a shell in its pods (owner, 2026-12-12).** (1) Volumes: from each node's kubelet `/stats/summary` (through the API's node proxy, as pod usage, D107): the LXD CSI driver (chart v0.0.8) implements `NodeGetVolumeStats` (`GET_VOLUME_STATS`): filesystem claims report total/used/available bytes and inodes; raw block claims only their size; a claim no running pod mounts has no figure ("not mounted"; LXD's own if the spike shows one). Built as: a Storage section on the app's page (each claim its pods mount: mount path, class, a used/size bar, growing, its LXD volume linked, snapshots, Grow for managers; shares said as shares); a Used column on the cluster's Storage page (flagged from 85%); history in the metric store (claim use every few minutes) with a graph and an estimate of when it fills (last week's trend); an alert per claim at 85% warning, 95% critical, thresholds editable as the others; the cloud's Volumes page naming a `csi-…` volume's cluster, stack, claim and app. Viewers see what the Storage page already showed them: every claim outside Kubernetes' own namespaces, named (review: wider than pod usage's K5f rule, which sums pods outside the app's stacks, but nothing new is exposed). **Review (2026-12-13):** node reads in parallel with a 5 s limit, one read per cluster at a time (viewers share it), a failed node list means "not measured"; a node not answering, or a read over 10 min old, holds its claims' alerts as unknown rather than clearing or repeating them; a history write failing never stops the loop; a deleted cluster's claims go at once (alerts, volumes, cache, estimates); a StatefulSet's templates match only `<template>-<app>-<n>`; raw block claims (`volumeDevices`) said as such; the estimate cached per read; the pages' *filling up*/*nearly full* follow the alert's levels on Settings; "Use over time" says when history isn't kept; the CephFS note only for a `cephfs` claim. (2) A shell in an app's pods: the instance terminal's `TerminalView` reused unchanged; the backend starts the session and relays the Kubernetes API exec websocket (`v5.channel.k8s.io`) with the cluster's own certificate, translating stdin/stdout/stderr, resize (channel 4) and the exit status; `bash`, else `sh`; **project operators and up** (as instance exec), only pods of that app in that stack, never Kubernetes' own namespaces; audited. **A debug container from the outset** (owner): for images with no shell, an ephemeral container (`kubectl debug`'s) sharing the target container's processes, from an image the user picks (default a pinned busybox), no securityContext from the form; it stays in the pod until the pod restarts, which the page says. Steps: a live spike, then the volumes part, then the shell. **Spike done (2026-12-12, one-node k3s v1.37.2 in `mcui-test`, OSDs ≤61%, all cleaned up):** `/stats/summary` (JSON: `Kube.get`, not `text`, which asks for text/plain and gets 406) gives each mounted claim's `pvcRef`, `usedBytes` and `inodesUsed`, right for `ceph` (1 GiB, 100 MiB written = 100 MiB used) and `cephfs` (30 MiB = 28 MiB); but **a `cephfs` claim's `capacityBytes` is the whole CephFS (134 GiB), not its size**, though LXD enforces the size as a quota (a 1.2 GiB write stopped at 1 GiB while `df` inside said 1% used): so the size always comes from the claim (`status.capacity`), the use from the kubelet. LXD gives no usable figure: `ceph` volumes' state fails (`ceph.rbd.du` false), `cephfs`'s reports used = total = its quota; so a claim no running pod mounts shows "not mounted". `local` untested (no local pool in `mcui-test`; same driver). Exec over `v5.channel.k8s.io` with the admin certificate works through k3s's API address: channel 0 stdin, 1/2 output, 4 resize (`{"Width","Height"}` reached the tty: `stty size` 40 120), 3 the status (`Success`, or `NonZeroExitCode` with the code). An ephemeral container added by PATCHing `pods/<pod>/ephemeralcontainers` (strategic merge) with `targetContainerName` ran in seconds and saw the target's processes (its PID 1). Note: the app's cluster delete keeps claims' volumes by default (`keep_volumes=True`), so a test run deletes them itself. **Step 2 as built (2026-12-13):** `POST …/apps/{stack}/{app}/pods/{pod}/shell` (`ProjectOperateDep`) starts a `pod-shell` stream (`Stream.target`); `/api/streams/{id}` relays the exec websocket, or for a debug container the *attach* websocket (its own command is the shell, as `kubectl debug -it`), via `kubernetes/podshell.py`. In practice **cluster admins only**: there's no global operator role, and project users can't operate in the unrestricted projects clusters need; the page offers Shell only to global roles. **Review (2026-12-13), changes:** shells only in microcloud-ui's own stacks (`_stack_names`: never `cert-manager` or a namespace made with kubectl, whose pods may hold wider tokens); a pod-shell stream is used once (`StreamRegistry.take`, after the owner checks), so each shell is one audited start; attaching refuses once Kubernetes is switched off; a debug container is audited as soon as it's added (`ok=False` with the error if it then fails); the wait is 60 s (under a proxy's usual 90 s), at most 3 running per pod; when the browser leaves a debug shell, Ctrl-C Ctrl-D are sent to it (`LEAVE`): **seen live, closing the attach leaves a TTY shell running even with `stdinOnce`**; container names may start with a digit; the terminal shows the server's close reason (4xxx); the page's wording on `/proc/<pid>/root` (live: *Permission denied* when the debug image's user differs from the app's). **Live (2026-12-13, one-node k3s in `mcui-test`, OSDs ≤61%, all cleaned up):** a shell in nginx:alpine through the app's own routes (`sh`, `stty size` 43 132 from the browser's resize, exit code 3 shown); `pause` (no shell) said "no shell in this container"; a busybox debug container up in 5.5 s seeing `/pause` as PID 1; a missing image a 409 after 16 s, audited as failed; a dropped debug session `terminated` within 5 s, and its stream refused a second attach. **Logs as kubeconfigs (owner, 2026-12-13: "make the kubeconfig rules and the pod log viewer match … lock the project viewer logs down same as their kubeconfig"):** a pod's logs (and Follow) are for cluster admins in any namespace but Kubernetes' own; everyone else only in microcloud-ui's stacks (`viewer_stacks`, K5f), a 404 elsewhere (before, viewers could read `cert-manager`'s and kubectl-made namespaces' logs). An app's page itself (its pods and events) outside the stacks is still shown to viewers, read-only. Docs reviewed by the two personas; all findings applied with the owner's +1; Shell offered only on microcloud-ui's apps (`d.managed`). **Second review (2026-12-13), changes:** a debug container is audited whatever ends its wait (a `KubeError` too: the pod gone, the API down); the cap counts debug containers still starting, not only running; the timeout says a late start waits idle in the pod; a pod-shell stream another attach took first is refused (`take` checked); the logs rule defaults to the narrow one (`everywhere=False`); Close and Open another wait while a shell starts (leaving during a debug pull left its container unattached). Left: a viewer on an app outside microcloud-ui's stacks sees a Logs section that explains it's for cluster admins (for the roles review); whether an exec shell (not a debug one) ends when the browser drops, to check on the next live run. | Owner, 2026-12-12: "quite difficult to see from an app what volumes it may be using … hard to see how much of that volume is used to know when to grow it"; "an easy way to get shell in k8s pods for debug"; operators and up; the debug container from the outset; the alert at 85/95 | Accepted 2026-12-12; released in 0.7.1 |
| D111 | **Ceph care adopted into the app for 0.7.0, as Ceph maintenance (beta) (owner, 2026-12-12).** The experimental `cephcare` (D110) leaves `experimental/` by D101's adoption steps, as Kubernetes did (D105), over 0.7.0.devN edge builds: (dev1, with dev2's switch, since adopting it ends the config switch) code to `backend/mcui/ceph_maintenance/` and `frontend/src/pages/ceph/`, the API to `/api/ceph/maintenance/`, `cephcare` in `ADOPTED`; the Ceph page gets two tabs, **Status** (the page as it was, `/ceph`, its `#monitors`-style links unchanged) and **Maintenance (beta)** (`/ceph/maintenance`, only when on), no top-bar item of its own; `/ceph-care` redirects there (alerts stored with that link); an admin switch **on the Settings page** (stored with the settings, off by default; `features = ["cephcare"]` carries over once), effective without a restart: off means no tab, its API 404, no background reads or alerts; **turning it off is refused while Ceph maintenance has the balancer paused or an action stopped partway, not undone** (off, there's no Undo; review: only while Undo is possible, i.e. the actions' key is there, and a stopped action counts as dealt with once its alert is acknowledged or a later action ran, the alert's own rule, shared in `actions.stopped`; an action queued behind the switch re-checks it under the lock; a retried undo that ran nothing keeps the half-done one; the carry-over also switches it on when there's something to undo; the owner approved these, 2026-12-12); **actions keep the second key as their only opt-in** (a toggle can't grant Ceph rights); visible to all cluster roles, read-only for viewers, actions admin-only. (dev3) its table into the app's schema (`ceph_actions`, by `ceph_maintenance/tables.py` as Kubernetes' `tables.py`: brought up to date with its released steps, renamed in one transaction, versioned in `component_versions`; schema 7, so an older app refuses the database), its alerts their own rule "Ceph maintenance" (channels that took "Experimental features" get it), the guide to `docs/CEPH-MAINTENANCE.md`. Naming: **Ceph maintenance** for users, the switch, the rule and the docs; `ceph_maintenance` in code; audit actions stay `cephcare.*` (history). Then a regression round (Ceph page and Settings, switch off and on) and the owner's own testing before 0.7.0 | Owner, 2026-12-12: "release this as 0.7.0 and move it from experimental to beta that can be toggled in settings, just as we did with kubernetes"; "a sub tab of Ceph… call it maintenance"; names, viewers, refusing off, the key as the actions' opt-in: all as proposed | Accepted 2026-12-12; released in 0.7.0 |
| D110 | **Ceph care (experimental feature `cephcare`; owner, 2026-12-08): Experimental.** Ceph's own view of the storage in the UI, the care done by hand on 2026-11-29 (osd.2's imbalance): warnings explained (C1), capacity and balance (C2), suggestions with their commands (C3), actions behind confirmation (C4), alerts through the experimental rule (C5). **Transport (the spike, 2026-12-08):** the `ceph` command line from Ubuntu's `ceph-common`, run on the server that serves the UI with a cephx key of its own, never the mgr dashboard (installed but off on MicroCeph; using it would change the cluster) and never a helper container (owner: keep ceph local to the served UI, so no key ever leaves that server and even cluster admins can't get it). The key is `<config dir>/ceph/mcui.keyring` (`/etc/mcui/ceph/`), refused unless `chmod 600`, its client name read from the file; never sent to the browser. The monitors' addresses come from the mgr's `ceph_mon_metadata` (rank order, odd-looking addresses dropped, so nothing reaches ceph as an option); `-c /dev/null` so a member's own config is never read. Spike findings, in a throwaway MicroCeph VM (Tentacle 20.2.1) with Ubuntu 24.04's client (Squid 19.2.3): every read C1–C3 needs works with `mon 'allow r' mgr 'allow r'` and every change is refused; for C4, cephx caps limit a key to named commands and even arguments (`allow command "config set" with who=mgr name=mgr/balancer/upmap_max_deviation`): pool delete, `osd out`, other settings and `auth ls` refused. Development on the Mac, which has no `ceph`: `MCUI_CEPH_COMMAND` (an environment variable, never a setting: an editable command line would run anything) pointing at a Lima VM (Ubuntu 26.04, ceph-common 20.2.0) that mounts only `~/.config/mcui/ceph`, read-only. **C0 (this row's first commit):** the switch, the key check, the runner, a Connection section on its own page (`/ceph-care`, cluster roles), the guide. The container image carries ceph-common from 0.6.5 (owner, 2026-12-09; checked at build time with `ceph --version` and by test_deploy; the key in the mounted `/etc/mcui/ceph` belongs to uid 8843). It more than doubles the image (measured in cephlab with the same runtime line: 188 → 416 MB, saved tarball 57 → 134 MB), widens what the weekly image scan covers (Ceph's libraries), and brings Ubuntu 26.04's Ceph 20 client. Checked in cephlab: `ceph` in that image as uid 8843, read-only root, all capabilities dropped, host network, the narrow read key owned by 8843 with mode 600, read `osd df tree` from the lab's mgr. The Containerfile isn't scanned by `scripts/experimental.py`: withdrawing the feature means taking ceph-common out by hand (a comment there says so). Checked in a throwaway Lima VM on the Mac (`cephlab`, one-node MicroCeph, Ubuntu 26.04): `ceph` runs under every one of `deploy/mcui.service`'s sandboxing settings as user mcui (it needs no writable /var/log/ceph or /run/ceph), and the read-only key is refused `config-key get/dump` (it does read `config dump`). Reviewed by two agents; the review changed: an unreadable key folder (a 500 on Python 3.12, "no key" on 3.15) now names the permission problem; links and keyrings over 64 KiB refused; at most two ceph processes at once, and the status shared between readers for 10 s (each request used to start three); a cancelled request kills its ceph; ceph gets only PATH, HOME, LANG and the like, never CEPH_ARGS or the app's MCUI_* secrets; a bad MCUI_CEPH_COMMAND is named, not a 500, and its value is never sent to the browser; hostnames from the (plain-http) mgr dropped from the monitor list; the docs' key command runs under `umask 077`. **C1 (warnings explained, 2026-12-08):** `/api/experimental/cephcare/health` runs `ceph health detail` and `ceph status` (shared 10 s like the status) and adds our words to each check (`health.py`'s `CHECKS`: title, what it means, why it matters, what to do with `sudo microceph.ceph` commands; an unknown code gets Ceph's words and a link to Ceph's health-checks page), sorted errors first, then by `URGENT` (data out of reach or at risk first), muted last; detail capped at 50 lines; and "right now": OSDs up/in, monitors in quorum, recovery ratios and rate, progress events, PG states with each word explained (`PG_WORDS`). Fixtures: the owner's cluster read with the read-only key from the Mac (healthy; scrubbed), and the `cephlab` sandbox made unhealthy on purpose (noout, nearfull ratio lowered, a pool of size 1, an OSD paused and marked down, a posted crash, a sticky mute, full ratios lowered for HEALTH_ERR), all put back afterwards. The page's demo answer (`health.demo.json`) is the backend's own for the lab's down disk, checked by a test. Reads only; commands are shown, never run. Reviewed by two agents (no security findings); the review changed: any JSON shape from ceph is taken (an odd one, or NaN/Infinity, used to raise: an uncached 500, so every poll ran ceph again); the checks are kept when only `status` fails; advice corrected: POOL_NO_REDUNDANCY checks room and member count before `size 3` (it triples the pool's space and can't be met on fewer members), PG_DAMAGED looks (`rados list-inconsistent-obj`) before `pg repair` and never repairs *unfound*, SLOW_OPS is 30 s not 32, `unset noout` and the full ratio's way back are given, the autoscaler's data movement is warned of, commands for MGR/MDS restarts; `stale` worded as the last known state; more PG words; links to Ceph's own sections checked against docs.ceph.com (CephFS codes to its page, three checks without a section to the page's top); cards named by their titles for screen readers, the PG table and its marks labelled; progress keyed by id; the demo has three monitors like the rest of it; the real-cluster fixture trimmed to the fields read. Docs-review proposals for the guide wait for the owner. **C2 (space and balance, 2026-12-08):** `/api/experimental/cephcare/capacity` (shared 60 s) runs `osd df tree`, `df detail`, `osd dump`, `osd crush rule dump` (needed) and `balancer status`, `osd pool autoscale-status`, `config get mgr mgr/balancer/upmap_max_deviation`, `pg ls` (optional: without them it says less), all readable with the read-only key (`balancer eval` isn't JSON). `capacity.py` works from the pool holding most data: its failure domain from its rule, and whether each domain holds one copy (`one_each`: domains == copies, MicroCloud's usual 3 members × 3 copies). Each disk's fair share is by crush weight (its size), within its member when `one_each`; the main pool's PGs per disk come from `pg ls`'s acting sets. Findings, in plain words: the fullest disk against the three ratios; data until the first nearfull (an estimate from the current spread: each disk's share of new data = its share of used) beside Ceph's `max_avail`; space a bigger member can't use when every member holds a copy; disks within 10 points of nearfull holding over 2% of their size more than their share (with PGs and reweight); PGs big next to the smallest disk (≥1%); where a failed disk's data would go and whether it passes backfillfull (its member's other disks when `one_each`, otherwise all others); the balancer (off: a warning; on but a disk over its PG share with unequal members: the likely reason, hedged: its targets come from all disks' sizes, which members of different sizes can't all meet); the autoscaler's pending changes. Checked on the owner's cluster read-only from the Mac (0.7 s for the eight runs): osd.2 is at 83–84% with 43 of lxd_remote's 128 PGs where its size gives it 39.6 (each ~2.4 GiB), node-3's extra ~112 GiB is unusable, no single disk failure fits on its member's other disk, the balancer is on with deviation 1 and reports nothing to do. Fixtures: the owner's cluster (scrubbed, trimmed to the fields read) and the one-machine lab (a copy per disk); the demo is an invented cluster with the same story, checked by a test. Reviewed by two agents (no security findings); the review changed: the failure domain, root and device class come from the main pool's rule (`take default~ssd`, the last choose step's type), so racks or a one-class rule group the right disks and other disks claim no share; erasure-coded pools (type 3) speak of shards and count room at their real raw rate (`raw_used_rate`); a failed disk's data is checked against each taking disk, not their average (an already-full one hid behind it); `pg ls-by-pool <main pool>` instead of every PG; a needed command failing cancels the rest (a TaskGroup), so they don't hold the two ceph slots; a failed answer is kept 10 s, not 60; a disk with no size yet, an OSD listed twice, numbers too big for a float and odd PG names no longer break the answer; no "0 B before the first warning" once a disk is past it; findings keyed by position (two autoscale cards), marks given `role="img"`, a member named on every row for screen readers, finding texts shown as plain text (Ceph's names are in them); wording per the review (left at about backfillfull, "normally after 10 minutes", Ceph's words quoted, targets "times any reweight", what to do about a failure that wouldn't fit). Levels of the fullest-disk card (owner, 2026-12-08): ok well under nearfull, info within 5 points of it, warning from nearfull (at the ratio counts), critical from backfillfull (also on the more-than-its-share card; every disk past it named): early enough to act before full makes its pools read-only (C5's alerts should use the same); Ceph's HEALTH_ERR checks are badged critical too, the section heading keeps Ceph's own "errors" (owner, 2026-12-08). **C3 (suggestions with their commands, 2026-12-08):** `suggest.py`, in the capacity answer (`suggestions`): commands for a member, with why, the effect (predicted ratios), what to check first, the undo, a note; never run (the key reads only). Kinds: `move-pgs` (when every member holds a copy and a disk near nearfull holds over 2% more than its share: up to 10 of the main pool's active+clean PGs, biggest first, moved by `osd pg-upmap-items` to the disk on the same member furthest under its share, closest to the gap; PGs with a whole `pg_upmap` skipped, each PG in one suggestion only, existing `pg_upmap_items` kept: a pair moving a copy onto the source is moved on instead, the undo restores the old list or clears it); `balancer-pause` before them when the balancer is on but says it can do nothing (`no_optimization_needed` / "Unable to find further optimization"); none while it's still working; `balancer-on`; `deviation` (tolerance > 1 with a disk over its share); `failure-room` (data to free, or disk sizes per member, so a member's other disks could take its biggest disk's data under backfillfull); `use-spare` (what to add to the smaller members). Lab (cephlab, three CRUSH hosts of 2 disks, unequal, a 3-copy pool): the suggested moves and undo ran for real; the predicted ratios were within a point; **the balancer (on, upmap) removed a hand-made move within a minute** (`ceph osd rm-pg-upmap-items` in the mgr log) while keeping another, and with it off both stayed, hence the pause; a CRUSH weight change instead swung a disk from 72% to 38% (too coarse, not suggested); keeping existing moves and the moved-onto-the-source case checked with `ceph pg map`. Replicated pools only; nothing for erasure-coded pools or one-disk members. Reviewed by two agents (nothing exploitable from outside); the review changed: one step at a time (balancer off: turn it on, nothing by hand; tolerance > 1: tighten it first; by hand only once it can do no more, or it's off and said so), no balancer advice or moves when its status couldn't be read, none while a pool's PG count is changing (`pg_num` ≠ `pg_num_target`, or the autoscaler busy) or a disk is down or out; PG ids must be `<pool>.<hex>` and every line must pass a plain-command allow-list (they're pasted into a root shell); a PG with an unreadable upmap pair is skipped; moves on one member count each other and never take the receiving disk past nearfull; numbers too big for a float are 0; undos restore the previous tolerance and balancer mode; Copy adds no trailing newline (nothing runs on paste) and names what it copies; wording (turn off, for every pool, no copy fewer while it moves, reload before running, the disk to add). The final commands ran in the lab again: predicted and real ratios matched to 0.1 point, the moves stayed with the balancer off for three minutes, and the undo put every disk back. **Read-only key narrowed (2026-12-08, found in C4's spike):** in the lab a key with only `mon 'allow r' mgr 'allow r'` ran `balancer optimize` and `balancer execute` and changed the upmaps (mgr 'allow r' passes the balancer module's plan commands), so C0's "refuses every change" was wrong for the manager. The key now names its manager commands (`ceph.MGR_READS`: osd df, pg stat, pg ls-by-pool, balancer status, osd pool autoscale-status; the status answer's `caps` feeds the page's set-up command; a test checks every manager read is listed); checked in the lab: every read works, optimize/execute/eval/on, pg repair, reweight-by-utilization, upmaps, settings, flags, crash archive and mutes refused. The owner's existing key needs `auth caps` (guide, DEPLOY upgrade note). **C4 (actions, 2026-12-08, lab only):** a second key, `<config dir>/ceph/mcui-act.keyring` (client.mcui-act; its presence is the opt-in), with `ceph.ACT_CAPS`: the read rights plus mon `osd pg-upmap-items`, `osd rm-pg-upmap-items`, `config set`/`config rm` limited to `who=mgr name=mgr/balancer/upmap_max_deviation`, and mgr `balancer on/off/mode` (named, never `mgr 'allow r'`); in the lab everything else is refused (noout, osd out, balancer optimize, other settings, auth ls). `actions.py`: cluster admins only (`AdminDep`), one at a time; the page sends a suggestion's id (a hash of its kind and lines), the server finds it again in a fresh capacity answer (with the history applied), checks every line against an allow-list (`LINES`) and that the cluster is calm (`pg stat` all active+clean, every disk up and in, none at or past backfillfull) and that the last action was over 30 s ago (`COOL`: in the lab a check right after a move still read the old, calm state), runs the lines with the actions' key (`Ceph.do`, Ceph's words back), stops at the first failure, keeps it in `exp_cephcare_actions` with its undo, and audits `cephcare.action`/`cephcare.undo`. Undo runs without the calm check (backing out mid-copy). After Ceph care paused the balancer, `balancer-on` isn't offered (`with_history`): in the lab, running it next undid a move within two minutes; and with the balancer off, the moves are offered beside turning it on (one or the other), since a balancer turned off to move by hand looks the same. Lab run (cephlab, keys made from the code's rights): pause, two moves, refused straight after (cool-down) and mid-copy ("1 peering"), predicted ratios matched to 0.1 point, stale id and second undo refused, every undo restored the disks and the balancer. The owner's cluster is untouched: no actions key there. Reviewed by two agents (nothing exploitable); the review changed: undo only the newest action not undone (an older one's undo overwrote later moves on the same PG, and undoing the pause before the moves turned the balancer on under them), and for moves only the lines whose move ran; moves refused while the balancer is on (server and `runnable`); an undo, tried or done, counts for the cool-down (`undo_at`, table step 2); the row is written before running and each line's result kept as it comes, any exception is that line's failure, audit in `finally`; `with_history` hides balancer-on only while the actions' key is there (removing the key brought it back); scrubbing and snapshot trimming count as calm; a cache read begun before an action isn't kept (generations); undo ids bounded; `re.ASCII` on the allow-list; the page: Undo only on the newest, by-kind words for the result and the undo (undoing a pause starts the balancer moving data), what Ceph said per action, "undo stopped", the key's problem shown, a failed load shown, the copy deleted after installing the key, results kept above the section so a failed refresh can't hide them. Lab rerun with the final code: moves not runnable with the balancer on, pause then two moves, refused straight after each (cool-down), undoing the pause before the moves refused, undo newest-first put every disk and the balancer back. **C5 (alerts, 2026-12-12; the owner's choice 2026-12-09):** `cephcare/alerts.py`, offered as `Care.alerts(ctx)` to the experimental alert rule (keys `experimental:cephcare:<what>`, sent out like every alert): a disk at or past backfillfull, critical (Ceph says only HEALTH_WARN); the estimate of data fitting before the first nearfull under 5% of the main pool's data, warning; the balancer off a week or more after a Ceph care pause that isn't undone, warning (not if it was turned on by hand since); Ceph unreadable for 10 min or more, warning, with the backfillfull and room alerts marked unknown meanwhile so they don't clear; an action stopped partway (some lines ran, not undone), warning. Not raised: a failed disk's data not fitting (the owner: it's on the page). From the shared capacity answer (no ceph runs of their own) and the history. On the owner's recorded cluster: only "about 1.9 GiB more data before osd.2 reaches nearfull". Reviewed by two agents (nothing exploitable); the review changed: an open alert clears only a little past its line (backfillfull 1 point below, room at 6%), so a disk at 90% doesn't flap notifications; what can't be judged goes to `ctx.unknown` instead of clearing: the reading alerts and the balancer one while Ceph is unreadable or slow, `unreadable` itself in its first 10 minutes (a restart used to resolve it), the balancer one when `balancer status` wasn't read (`balancer.known`), the room one once a disk is past nearfull (Ceph's own warning takes over); a round waits at most 5 s for Ceph (shielded: the answer still lands for the next); an exception counts as not reading Ceph; full gets its own words; a stopped undo is alerted, and a stopped action clears once something ran after it (or is acknowledged); Ceph's words in alerts capped at 200 characters (they go to chat and mail); alert links scroll to their section (`useHashScroll`); EXPERIMENTAL.md allows a marker inside a table row's last cell. Its fate: adopted if C1–C4 prove useful on the owner's cluster; marked shared lines: the two lists, screenshots/demo.ts and shoot.ts, README, docs/README, CONFIGURATION, DEVELOPMENT, GLOSSARY, DEPLOY | Owner, 2026-11-29 (the idea, "even if it needs its own cephx credentials") and 2026-12-08: "go ahead with the spike, actions in C4, sandbox VM ok"; "keep ceph local to the served UI … even cluster admins in the UI likely should not be able to get access to those keys" | Experimental 2026-12-08 |
| D98 | **Signing in with OIDC (Phase 11, after 0.4.0).** One generic OIDC login (discovery, code flow + PKCE, state, nonce; ID token from the token endpoint over verified TLS, so no signature library), several providers, local accounts kept with a break-glass admin. Identity by `iss`+`sub` (Entra tenant + object ID), never email. Every provider needs a sign-in rule: Google limited to a Workspace organisation (consent screen Internal, and the app checks `hd` against allowed domains; Gmail refused) or listed addresses; Entra pinned to its tenant (no `common`). New people arrive with no access; group mapping later (Entra groups claim). Tested: Google Workspace, Entra, Keycloak, Authelia, Dex (Dex in CI); others standards-based, untested. Plan in docs/dev/PLAN.md Phase 11. | Owner (2026-11-28): Google and Entra for sign-in, self-hosted providers for tests, generic for the rest; Google limited to a Workspace, not any Gmail; testing without paid accounts. **Built 2026-11-28:** `mcui.auth.oidc` (discovery cached an hour, https only; Entra asked by tenant domain accepts the tenant-ID issuer it answers with, never a shared one; code flow + PKCE S256, `state`, `nonce`, scope `openid email profile`, Google `hd` hint; the ID token's signature checked against JWKS (RS/PS 256-512, ES256/384, EdDSA) as well as TLS, then `iss` exact, `aud`/`azp`, `exp`/`iat` ±120 s, `nonce`); providers in `oidc_providers` (secret write-only, re-entered when issuer/tenant/client change), `identities` (provider, subject → user), `oidc_pending` (state hashed, 10 min, single use, bound to a `mcui_oidc` SameSite=Lax cookie on `/api/auth/oidc`); `GET /api/auth/oidc/{id}/start` → provider → `GET /api/auth/oidc/callback` sets the session and redirects home (`?sign_in=expired|refused|failed`, detail in the audit); new people: project role, no grants, username from email (suffixed if taken), no password (`!oidc`), never break-glass, not under the app's two-factor requirement; password sign-in off (`auth.password_signin`) except break-glass and `auth.password_users`, only with a provider set up. Dex v2.46.1 (digest-pinned; Dependabot doesn't track `docker run` images: bump by hand) in CI job `oidc-dex` drives the whole flow through its login form. **Review (2026-11-28):** identities now keyed by issuer too (a provider re-pointed at another issuer finds no old account); each provider its own callback path `/api/auth/oidc/callback/<slug>` (made in the form, shown before saving) and RFC 9207 `iss` checked when sent, against the mix-up attack; usernames only from verified addresses (else `<provider>-<hash>`), characters `[A-Za-z0-9._@+-]`; issuers kept as typed (Auth0's trailing "/"), Google's bare `accounts.google.com` iss accepted; password-off answers like a wrong password, and a provider user's login costs the dummy hash; provider users can't get a password (CLI too) or keys; malformed provider values (JWK types, `keys`, NaN/inf/string `exp`, non-ASCII nonce, missing Entra `oid`) refuse rather than 500; each provider call has a 20 s deadline, failed discovery is cached 60 s; provider trouble (unreachable, an error answer such as an expired secret) says "didn't work", not "not allowed"; sign-ins under way capped (20 per address, 2000 in all, `?sign_in=busy`); a provider's people are signed out when it's switched off, changed or removed; provider admins get a clear refusal for step-up; Settings warns on redirect URIs Google won't take; password sign-in off confirms (naming who's left, warning if that's you) and saves the names typed; the sign-in reason leaves the address once shown; docs (primary domain `hd`, Entra guests and secret expiry, Keycloak's unverified addresses, Off rather than remove). | Accepted |
| D97 | **Keeping the folder browser helpers current.** Helpers (D87) have no network and aren't patched in place, so they're remade: a stopped helper made more than `browse_refresh_days` (7, config) ago, or from another image than `browse_image` (recorded as `user.mcui.image`; old ones without it count as stale), is deleted and made again from the image server's current build when next used (a running one is left until it stops), and project images no helper's `volatile.base_image` uses are deleted. `POST /api/settings/host-devices/browser/rebuild` (cluster admin, audited `host-browser.rebuild`) deletes all helpers and images now. Settings lists each helper's build (`image.description`, `image.serial`), age and whether it'll be remade. Default `browse_image` moved from `alpine/edge` (a development branch) to the stable `alpine/3.24` (images.lxd.canonical.com builds daily; Alpine support to 2028-06-01). `security.yml` job `helper-image` (weekly): `scripts/helper_image.py fetch` takes the default's newest amd64 `rootfs.squashfs` from the simplestreams index (sha256 checked), Trivy rootfs scan (HIGH/CRITICAL, fixable), Alpine's releases.json; one `helper-image` issue for CVEs, a newer stable release, or end of support within 90 days. Live (2026-11-28, `mcui-server`, deleted after): made, remade after a simulated 8 days, remade from `alpine/3.23` with the 3.24 image pruned, rebuild_all, removed. **Review (2026-11-28):** LXD makes an instance from its cached copy of an alias (`PreferCached` when `images.auto_update_interval` > 0, lxd/daemon_images.go), so the project sets `images.auto_update_cached=true` and Rebuild deletes the images (a fresh download); a remake whose create fails (image server away) falls back to the old image's fingerprint, marked stale, nothing pruned; only Stopped helpers are remade, Frozen ones unfrozen, `_delete` stops anything not Stopped; helpers in use (counted per member) aren't deleted by Rebuild but remade once stopped; Rebuild goes on past a refusing member, audited with failures (502); prune only in the marked project with `features.images=true`, and a failing prune doesn't fail a listing; `stop_idle` also stops (or, if stale, deletes) running helpers the app isn't timing (after a restart); Settings warns when `browse_image` isn't the default numbered release, says "after it stops" for running ones, and confirms Rebuild. CI job: the report fails unless Trivy found Alpine's packages (`list-all-pkgs`, busybox), Markdown cells escaped, serial checked, stalled builds flagged, no persisted token, unsquashfs not as root, apt update. | Owner asked (2026-11-28) how the helpers stay patched and monitored. Remaking a stateless container is simpler and surer than updating it (no network, no package manager run). | Accepted |
| D96 | **Email with OAuth2 (Phase 8b, step 3): Microsoft 365, Google, any token endpoint.** The `smtp` kind's `auth`: `password` (D95), `microsoft` (client credentials from `login.microsoftonline.com/{tenant}`, scope `https://outlook.office365.com/.default`; tenant ID or domain), `google` (authorization code with PKCE S256, `access_type=offline`, `prompt=consent`, scope `https://mail.google.com/`; the refresh token kept as a write-only secret the API can't set), `oauth2` (client credentials against any https `token_url`, optional scope). XOAUTH2 to the server (a 334 challenge answered empty); access tokens cached in memory per settings+secret until 60 s before expiry, dropped when the server refuses one. OAuth2 needs STARTTLS/TLS and counts as signed in for project channels; the token endpoint is a target (public check, pinned for project channels, secret re-entry when it changes). Kinds can declare `when` (a field shown only for some values of another); a saved secret the chosen sign-in doesn't use is dropped; the refresh token is dropped when auth, client ID, mailbox or client secret changes. Google sign-in: `POST …/channels/{id}/sign-in` (the channel's own rights) gives Google's URL; the redirect URI is `public_url` (else the request's base URL) + `/oauth/callback`, an SPA page, because the SameSite=strict session cookie doesn't come with Google's redirect; the page posts `state`+`code` to `/api/notify/oauth/finish` (session-only policy) as the user who started it (another user gets 403; the state stays usable for the right one), within 10 min, once; the right to change the channel is checked again. **Review (2026-11-28):** smtplib's `auth()` takes 503 as success, so a server not offering XOAUTH2 got unsigned mail (undoing D95's project rule): XOAUTH2 must be offered and only 235 counts. A Google sign-in could go to a mail server the channel's creator picked: `google` and `microsoft` only to `smtp.gmail.com`/`smtp.office365.com`, and a project's channel is signed in to only from its project's page. A finish wrote back a stale channel: the sign-in records what it was for (auth, client ID, mailbox, server, client secret), refuses (409) if that changed before or during the swap, writes only the token, 404 if deleted. Finish re-checks the project route rules (restricted). Pending sign-ins capped at 5 per user; `expires_in` bounded to a day; expired tokens pruned; the server-change message no longer asks for the refresh token; dialogs merge kind defaults (pre-D96 channels kept their password field); the callback shows only OAuth error codes; the form warns when the redirect URI won't do for Google (http, an IP). All with tests. | Owner's plan (2026-11-28): M365 without a browser, Google through the app, a generic endpoint. Binding the sign-in to the starting user stops a sign-in link from putting someone else's mailbox behind a channel. Not tested against Microsoft or Google: owner accepted relying on fixture tests for now (LIVE-TESTS N9–N10). | Accepted |
| D95 | **Alerts by email (Phase 8b, step 2): the `smtp` channel kind.** `mcui.notify.mail`, stdlib smtplib (no new dependency) in a pool of its own (`WORKERS` 5, not the app's shared executor). Settings host, port, security `starttls` (587, default) / `tls` (465) / `none` (25, cluster channels only, never with a password), username + password (both or neither; **required for project channels**), sender (one plain address, sent as "microcloud-ui <addr>"), to (1–10). The certificate is always checked against the name (system CAs); asked-for STARTTLS that isn't offered fails. Plain-text and fully escaped HTML parts, links only to `public_url`, `Auto-Submitted: auto-generated`; EHLO and Message-ID domain from `public_url` (IP as `[addr]`, IDNA), else the machine's FQDN (cached) for cluster channels and `microcloud-ui.invalid` for project channels. Project channels: public-only check as D94 on `smtp://host:port`, then connect to the pin (looked up by the lower-cased host) while TLS uses the name. Out of time: a `dup()` of the socket, taken before any TLS, is shut from the event loop, so the thread stops at any stage (connect, either handshake, a dripping server); replies capped at 64 KiB per session. Partly refused recipients count as sent; a failed QUIT after the server took it too (no duplicates). Reply text one line, password and its base64 AUTH forms hidden. Kinds can list `choices` (a select in the form; the port follows security unless typed; projects aren't offered `none`). Send test: once per 10 s per channel (429). A channel's name in the failing-channel alert gets a word joiner after each dot (no autolinks). Host/port change needs the password again (D94 rule). **Review (2026-11-28):** both reviewers found the thread could outlive its timeout during connect or a TLS handshake and use the shared pool (sign-ins, DNS); unbounded `250-` replies; mixed-case hosts never matching their pin; a failed QUIT re-sending; non-ASCII digits as a port; bare-IP and IDN EHLO names; the machine's FQDN going to a project's server; unsigned project mail (direct-to-MX, trusted relays) and unthrottled Send test; `none` offered to projects; dotted names autolinked; base64 password in replies. All fixed with tests. | Owner asked for SMTP without auth and with user/password (2026-11-28); stdlib keeps the offline bundle as it is; project rules keep a project from using the cluster as an open mailer. | Accepted |
| D94 | **Sending alerts out (Phase 8b, step 1): chat, Telegram, ntfy, webhooks; cluster and project channels.** `mcui.notify`: channels in `mcui.db` (`notify_channels`, `notify_deliveries` as queue and log, `notify_sent` for reminders), kinds Slack (also Mattermost), Discord (mentions off), Teams **Workflows** (Adaptive Card; the retiring O365 connectors not supported), Telegram (HTML-escaped; **Find chat** reads `getUpdates`), ntfy (JSON publish to the server root; random `mcui-…` topic suggested; token or user/password), generic JSON webhook (optional HMAC-SHA256 `X-MCUI-Signature`). `AlertEngine.changes` gives each round's fired/escalated/resolved; the notifier queues one message per channel per round, at the channel's minimum severity, with its excluded rules and (cluster channels) project filter; clearing only to channels told it fired; reminders of unacknowledged critical alerts every `reminder_hours` (4, 0 off). Sent in the alert loop, 5 at a time, retried 30 s/1/2/5/10/15 min then dropped; a channel whose last finished message failed raises `notify_failing` (a successful Send test clears it). **Secrets** write-only (owner's choice: app DB, not encrypted; the API returns only which are set; edits keep them unless replaced or removed). **Project channels** (owner: now, not later) on `/api/projects/{p}/notify` for that project's admins (project-manage policy), only that project's alerts, https only and **public addresses only** (resolved at save and before every send: the server mustn't be a way into the hosts' networks); cluster channels may use LAN servers and plain http for ntfy/webhooks. No redirects followed. Links need `[server] public_url`. Project rename/delete moves/drops its channels. Owner allowed live tests on ntfy.sh (random topic, demo content). **Two-agent review changed:** sending runs in its own task, each message within 20 s, replies read to 4 KiB (a project admin's slow or huge reply had stalled every alert round); project channels connect to the address checked (`PinnedTransport`: SNI and Host keep the name; no proxy from the environment), against DNS rebinding; `is_public` looks through NAT64, IPv4-compatible/-translated and 6to4 forms and refuses multicast, site-local and the 6to4 relay; the refusal no longer says what a name resolved to; changing a channel's server needs its secrets typed again (a saved token could have been sent elsewhere); secrets printable ASCII, scrubbed from every stored or returned error; the httpx logger held at WARNING (it logs URLs, i.e. webhook secrets and bot tokens); alert text escaped per service (Slack/Mattermost entities and @-words, Discord markdown, Teams TextRuns) and channel names limited, and the failing-channel alert carries only the kind of failure, not the server's reply (a project admin could have pinged the cluster's chat with a phishing link); a project channel's excluded rules now apply; 3xx counts as failed; Telegram cut per alert before escaping (whole tags and entities), Discord kept under 6000 across embeds, ntfy under 4 KB; switched-off channels' messages are "dropped", not failures; filters follow project renames and deletes (a channel left with none is switched off); `notify_sent` pruned against open alerts; secret inputs `autocomplete=new-password` (the browser could have filled in the user's own sign-in for ntfy); the dialog stays open until saved, saying what's missing. Live again: a project channel's pinned send and a cluster channel's to ntfy.sh | Owner, 2026-11-28: chat webhooks (Slack, Discord, Teams), Telegram via BotFather, push (ntfy to start), SMTP (none, user/password, OAuth2 for 365 and Google). Answers: secrets in the app DB write-only; critical reminders every 4 h; project channels now; ntfy.sh live tests OK. SMTP and OAuth2 are steps 2 and 3. Live: ntfy.sh (a single alert at priority 5 with its link; a batch; the body repeated the title, fixed) | Accepted 2026-11-28 |
| D93 | **Ceph balance and capacity: VAR, use by host, a pool-fill alert.** The OSD table adds `ceph osd df`'s VAR (% used over the average; bold from 1.2; hover, and screen-reader text, with the OSD's PGs against an even spread by size across its host), a Reweight column only when an OSD that's in has a reweight other than 1 (`ceph_osd_weight`), and "By host" use under it; out OSDs, OSDs without a host or use are left out of the average and hosts. When the pool holding most data has as many copies (`replica:N`) as there are hosts and a host is over 10% bigger than the smallest, a note says each host holds a full copy so the fullest sets the limit (assumes MicroCeph's host failure domain from three hosts; the mgr exports no CRUSH rules or weights, so CRUSH weight isn't shown or guessed). New alert rule `ceph_pool` (16 rules; 80/90%, 60 s, link `/ceph#pools`) on `ceph_pool_percent_used` (Ceph's %USED: raw used with copies over that plus MAX AVAIL, which stops at the first OSD to fill; quotas not counted). The app stays read-only on Ceph: reweighting from the UI was discussed and not built (it needs Ceph credentials the app doesn't hold; the upmap balancer is the better tool). CEPH-METRICS.md documents the balancer, `upmap_max_deviation` and why a host can be the limit. **Two-agent review changed:** out/hostless/use-less OSDs out of averages and hosts; the note follows the main pool, not any pool's copies; no even-spread figure when a host-mate lacks a PG count; screen-reader text for the hover and emphasis (`.sr-only`); docs: the balancer's tolerance is per pool, moves stay within a host only when hosts = copies, reweights left at 1 under upmap, quotas not counted; the demo cluster's raw total now matches its OSDs (and shows the note); a test on a recorded mgr's real `percent_used` | Owner, 2026-11-28: show weight info for OSDs without cluttering; asked about reweighting from the UI; agreed to the read-only plan and balancer docs. Live (read-only): raw 67% while `lxd_remote` was 85.7% used (43.8 GiB MAX AVAIL); osd.2 at 84% with 65 PGs against a share of 60, VAR 1.26; `ceph balancer status` (owner): upmap, active, "no optimization needed" | Accepted 2026-11-28 |
| D92 | **Ceph monitors and their disk space; alert links to page sections.** The Ceph page lists each monitor (`ceph_mon_metadata`: host, rank, address; quorum) with free space on the filesystem holding `/var/snap/microceph/common/data/mon/ceph-<name>` (MicroCeph's path), from node_exporter on its host: the longest mount point above it, avail over size in whole percent, as Ceph's `HealthMonitor` counts it (`int avail_percent`, `<= mon_data_avail_warn` 30 / `_crit` 5; the mgr exports neither the limits nor the detail, so Ceph's defaults are assumed). The host is matched to a member by node_exporter's `uname -n`, then the member name, ignoring case, then without the domain; a name two members share matches none. A host that isn't a member or has no node_exporter shows "not monitored". `MON_DISK_LOW`/`_CRIT` alerts name the monitors in that state (else the one with least free; else Ceph's text). Each Ceph check links to its section (`/ceph#monitors`, `#osds`, `#pools`); the page scrolls there once per navigation; `touch` updates an open alert's link. **Two-agent review changed:** whole-percent `<=` as Ceph (30.5% free was "fine" but Ceph-low); a monitor at 4% no longer also listed under LOW; the monitor's own directory (a dedicated disk mounted there counts) and tmpfs counted (Ceph statfs's whatever it is); matching order (renamed members, FQDNs, case, ambiguity); the scroll repeats on every click of a section link; no `role="alert"` on refreshing figures; doc wording for clusters whose limits differ. Left: the detail can flip to Ceph's text for a round when a monitor host's scrape fails (cosmetic) | Owner, 2026-11-27: a MON_DISK_LOW alert linked to the Ceph page, which showed nothing about monitors or their disks; with more members than monitors that matters. Checked in Ceph's source (v20.2.0 `HealthMonitor.cc`, `util.cc`) and MicroCeph's (`bootstrap_helpers.go`). Live: the real MON_DISK_LOW named (one monitor at 19% free) | Accepted 2026-11-28 |
| D91 | **Alerts (Phase 8a).** Rules (`mcui.alerts.rules`, 15 of them) run every `[alerts] interval_seconds` (30) on data the app already has: Ceph's own health checks from the mgr's `ceph_health_detail` (any check, Ceph's severity; HEALTH_ERR is critical), Ceph raw use, local pools from LXD member state (cached by the collector), host filesystems/memory/clock from node_exporter, member status, LXD releases missing a security fix, instance OOM kills and root disks from the metric store, project `limits.*` from `/1.0/projects/{p}/state` (LXD capitalises `Limit`/`Usage`, seen live), OVN uplink range use, IPv4 addresses in use per bridge/OVN network from `/1.0/network-allocations`, certificate expiry from the files, and failing collection jobs. Threshold rules fire after their "for" period (60 s; 120 s memory, clock), clear 2 points below (hysteresis); a rule that can't look (`NoData`, LXD errors) leaves its alerts as they are. `AlertEngine` records fired/updated/resolved in an `alerts` table in `mcui.db`; acknowledging (cluster admin any, project admin their project's, audited) hides an alert from the bell and banner until it clears and fires again; resolved ones kept `retention_days` (90). UI: a bell in the top bar, toasts for new alerts on any page (warnings 20 s, critical until dismissed; already-active ones aren't news, remembered per browser session), a banner while anything critical is unacknowledged, an Alerts page (Active, History, LXD warnings) replacing Warnings, Settings → Alerts for thresholds and switching rules off (saved values win over `[alerts]`). Project users see only their projects' alerts. Nothing is sent outside the app yet. **Two-agent review (D90) changed:** `network_addresses` read `address`, but LXD sends `addresses` and no project (it never fired; the live run had hidden that): now addresses inside the network's own subnet, project from `used_by`, gateway and uplink-range LB/forward addresses left out, re-checked live; `ovn_uplink` reads network configs itself (a failing listing no longer clears its alerts); per-member unknowns (`Context.unknown`): one failing node_exporter, an offline member's stale pool figures (`state_last` timestamped, removed members dropped) or an unreachable member's `/1.0` keep only that member's alerts; `lxd_security` caches versions 30 min and doesn't pass `target` standalone; an unexpected exception loses only its rule (logged once); a blind round restarts pending timers; turning critical undoes an acknowledgement and toasts again; the margin no longer makes a warning critical early; thresholds checked for range (an emptied field was 0: alerts on everything); the project filter runs in SQL before the limit; alerts follow project rename and delete; `enabled = false` resolves open alerts; host_fs as `df`; projects and members listed once a round; toasts withdrawn when cleared or acknowledged, the live region always mounted, a `--warning` colour token with AA contrast | Owner, 2026-11-27: an OSD went nearfull during testing and only the Ceph page showed it; alerts on every page, recorded, a rework of Warnings; research what else to report (Ceph, local storage, OVN, DHCP). Owner's answers: acknowledge hides until it clears and returns; the proposed defaults; all of Ceph's checks. Live: every rule evaluated against the cluster; real alerts found (Ceph MON_DISK_LOW, an instance's root disk at 93% then 95%); in Chrome with lowered thresholds: toast on another page, critical banner, bell, acknowledge, a project user seeing only their project's, clearing into history | Accepted 2026-11-27 |
| D90 | **Two-agent code review for every change, and the review cleanup items.** Every commit of code is reviewed by two independent read-only review agents run in parallel (`docs/dev/REVIEW.md`: A the server side, B what reaches users and hosts), and the session checks each finding against the code (and live or in LXD's source) before fixing or dismissing it; the commit message says so. Retrospective on D86–D89. Cleanup from the first review: project users get `used_by` filtered to their projects (profiles, networks) and storage pools without config; `[server] max_upload_bytes` (default 16 GiB) caps uploads (413; an upload must declare its size, 411); exporter pages and folder-browser output are read with size caps (32 MiB, 8 MiB whole lines, 5,000 entries shown); `mcui check` warns about node_exporter credentials over http; downloads send an RFC 6266 `filename*`; the fixture recorder maps member names to `node-N` (contents and file names) and blanks secret-carrying keys (`cloud-init.*`, `user.user-data`, `environment.*`, `*password*`, `*secret*`, `*token*`, `fds`), and the committed fixtures, tests and docs lost the real member names and the owner's domain (git history keeps them; `agents.md` keeps them for live work); GitHub Actions pinned by commit SHA (Dependabot updates them); base images deliberately not pinned by digest (a release rebuilds on the current Ubuntu, D76). The UI hides write actions where a project shares default's objects (D89), with a note | Owner, 2026-11-27: "the project to reflect the 2 agents doing code reviews for all commits going forward, including retrospectively". **The retrospective review (c255487..tree) found, all checked and fixed:** migration operations' secrets are their metadata itself (`control`/`fs`/`criu`; LXD's `migrationSourceWs.Metadata`), so websocket-class operations keep only `command`/`interactive`/`return`/`width`/`height`; trust and cluster-join token events (`metadata.secret`) passed the events fast path; parallel sign-ins slipped past the throttle (attempts now count before hashing) and one attacker could lock out an account (limits per username+address 5, address 30 by IPv6 /64, username 50; locked counters evicted last); host devices arrived through profiles added on create/update; publishing landed in default's images (needs `features.images`; public images only by cluster admins, also on image update); hidden folders now cover unix devices and proxy unix sockets, writable `shift` is refused for project admins, the built-in list adds `/bin`, `/sbin`, `/lib*`, `/usr`, `/var/spool`, `/var/cache`, `/var/backups`, `/var/mail`; open terminals re-check session and right every 30 s; renaming onto stale grants clears them first; default's volumes via instance devices need `features.storage.volumes`; `used_by` filtered on ACLs and volumes, a member's network state refused to project users; helper races (lock, last use after listings), hot-added mounts `required=false`; project admins' browsing checks the link-resolved path (`realpath` in the helper); uploads must declare their size; disk `device_id`s scrubbed (committed fixtures too) and `record-fixtures --scrub-word`; `ci.yml` read-only token; `mcui check` warns on `forwarded_allow_ips="*"`. Corrected: LXD's `restricted.devices.disk.paths` is a lexical prefix match (its source), not link-resolving as the docs said | Accepted 2026-11-27 |
| D89 | **Security fixes, second batch (review items 6–11).** (6) **Shared default objects:** a project user's write under `/api/profiles`, `/api/images`, `/api/volumes`, `/api/networks` or `/api/network-acls` needs the project's own `features.*` (checked in `_authorize` from the cached project config): without it LXD applies the write to `default`'s objects and checks restrictions there (LXD's `AllowProfileUpdate` runs on the effective project; network writes were refused by LXD, seen live). (7) **Sign-in:** argon2 runs in a worker thread, two at a time (`Services.hashing`); `auth.limit.LoginLimiter` answers 429 after 5 failures per username or 30 per address in 5 minutes; unknown usernames aren't audited as typed. (8) **Grants** move with a renamed project and go with a deleted one, after LXD finished. (9) **Open connections:** a stream belongs to the login session that started it (hash of the token; SQLite reuses ids) and re-checks the operate right (and restricted project) on attach; `/api/events` re-reads its session every 30 s (`LiveEvents`) and ends with it. (10) **Security headers** on every response: CSP (`script-src 'self'`, inline styles, `blob:` media for SPICE, websockets to the same host only, `frame-ancestors 'none'`), nosniff, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, HSTS over https. (11) **install.sh** makes the TLS folder, key and certificate as the `mcui` user (`runuser`), so a symlink planted in `/var/lib/mcui` can't make root overwrite another file | Review findings (D88), owner's go-ahead 2026-11-27. Checked: the CSP in real Chrome against the cluster (14 pages and a live terminal, no violations); the installer in an Ubuntu 24.04 VM, normal install and the `ui.crt -> /etc/shadow` attack (`/etc/shadow` unchanged; the old installer would have overwritten it). Left for a cleanup pass: `used_by` and storage-pool config shown to project users, upload size caps, scraper body caps and http-with-credentials, Content-Disposition for non-ASCII names, fixture recorder redaction, pinning actions and base images | Accepted 2026-11-27 |
| D88 | **Security fixes from the 2026-11-27 review (0.3.4).** Two independent review agents, findings checked by hand and live. (1) **The LXD client refuses unsafe paths** (`check_path`): dot or empty segments, `?`, `#`, `%`, backslashes, control characters, as a 400. httpx removes `..` segments, so a project admin's image-alias delete of `x/../../../certificates/<fp>` reached `DELETE /1.0/certificates/<fp>` as the app's admin certificate, and `GET /api/volumes?pool=../projects#` listed every project. Alias segments, `pool`/`target` query and body values are also name-checked. (2) **Operation websocket secrets are redacted** (`operations.redact`: `metadata.fds`, `secret(s)`, children too) from `/api/operations`, `/api/operations/{id}`, every change's reply and every `/api/events` frame, for all roles: LXD includes an exec's `fds` in the operation and its list (seen live) and its operation websocket takes the secret alone, so viewers could take terminals and consoles over. The terminal relay reads them server-side before redaction. (3) **Hidden folders cover parents**: attaching `/` or a folder that contains a hidden one is refused (`hostfs.exposes_hidden`); browsing still passes through. (4) **The host-devices right covers devices that arrive from elsewhere**: copy, a move into another project and a snapshot restore check the source's devices; instance-backup import is cluster admins only. "Host device" now includes `proxy`, `infiniband`, NICs on a host interface and `ceph:`/`cephfs:` disk sources | Review findings, owner's go-ahead 2026-11-27. The rest of the review (shared `default` objects via `features.*`, login throttling, grants after project delete/rename, stream re-authorisation, security headers, install.sh symlinks, smaller items) is planned next | Accepted 2026-11-27 |
| D87 | **Finding a host path: mounts, an opt-in folder browser, hidden folders.** Add host path lists the member's mounted filesystems from its node_exporter (no new access). The **folder browser** is off by default; a cluster admin switches it on (Settings page or `[host_devices] browse`). LXD can't list a member's files, so the app keeps an Alpine helper container per member (created on first use) in its own project (`browse_project`, default `mcui-server`, marked `user.mcui.role=host-browser`; the app never touches an unmarked project of that name), with the member's `/` bind-mounted read-only and unshifted at `/host`, and lists through `exec find … -exec stat` in it. Unprivileged and unshifted, it sees only what an ordinary user on the member can list. Read-only bind mounts can't be recursive (the kernel refuses; seen live), so filesystems below `/` that node_exporter reports are hot-added read-only on the way to a path. Helpers stop after `browse_idle_minutes`; switching off (app or config, at the next start) deletes helpers, images and the project. Every listing is audited (`host.browse`). **Hidden folders** (built-in list: personal files, `/etc`, snap state with LXD/MicroCeph/MicroOVN keys, `/run` with the LXD socket, `/var/lib`, logs, kernel and device folders, temp dirs; USB disks under `/dev/disk/by-id/usb-` always allowed) are left out of listings and mounts and refused, both for browsing and for attaching on every device-writing route, for project admins; cluster admins see all. A restricted project's `restricted.devices.disk.paths` also limits a project admin's browsing. Settings a cluster admin saves in the app (store `settings` table) win over `[host_devices]` in the config file | Owner, 2026-11-27: a file chooser so users needn't know the member; privacy (no `/home` by default), cluster admin sees all, project admins all but a curated block list editable in config and in the UI; the full browser opt-in, and switching it off cleans up its containers and project; consent to create `mcui-server` on the test cloud. The path check is on the literal path (a symlink can point elsewhere), so `restricted.devices.disk.paths`, which LXD enforces, stays the hard boundary. Checked live through the app on member 1 (25 checks) | Accepted 2026-11-27 |
| D86 | **Host paths and USB devices, and a delegable host-devices right:** an instance's **Host devices** tab lists its host-path disks and USB devices (its own and its profiles') and adds or removes them while it runs (PATCH to add, ETag-guarded PUT to remove). USB devices are picked from the instance's member's `/1.0/resources` (vendor/product, serial when it has one, bus/device only for twins without serials); USB disks are offered as host paths (`/dev/disk/by-id/…`). Host devices (disks with a host `source`, and usb, pci, gpu, unix-*) are **cluster admins only by default**; a cluster admin can give a project's **admin** grant the **host-devices right** (`grants.host_devices`, store schema 2; UI Users → Projects, CLI `--host-devices`). Without it the app refuses *adding or changing* a host device on every route that writes devices (instance create/update, profile create/update, the tab); keeping or removing existing ones is allowed. "Every member has this path" sets `cluster.evacuate=migrate`, because LXD's auto evacuation stops any instance with a non-pool disk or USB device (`disk.CanMigrate` false without a pool, `deviceCommon.CanMigrate` false for USB), while `migrate` moves it without checking devices. The tab and the Move dialog say so; a VM with a host path can't live-migrate (LXD refuses `migration.stateful` with shared filesystems). The Restrictions form gains `restricted.devices.disk.paths`, with a warning when disks are allowed without it | Owner, 2026-11-27: attach a member's paths and USB devices (incl. USB storage) to an instance, warning about migration and evacuation, and useful without breaking migration when every member has the same NFS/SAN mount; cluster admin only by default, delegable to project admins. LXD's restrictions stay the second check (they refuse host devices even to the app's admin connection, seen live). Checked live in `mcui-test-2` (restricted): a running container got a read-only `/usr/share/doc` bind and the member's USB device node, both removed while running; a path outside `restricted.devices.disk.paths` and any host disk without `disk=allow` were refused by LXD; a project admin was refused without the right and allowed with it. Not live-tested: VMs (the sandbox allows none; a VM would also take a real USB device off the host) and evacuation (owner, LIVE-TESTS H1–H2) | Accepted 2026-11-27 |
| D85 | **Moving instances between Ceph and local storage:** the Move dialog's member and pool together are sent as **two LXD moves**, because LXD 6.10 moves the instance to the member and silently ignores the pool when both are in one request (seen live, every direction). From remote storage (Ceph) the member move goes first (only a relink), then the copy to that member's local pool; from local storage the copy to the pool goes first, then the relink. The first step must finish before the second (`operations.finished`). A running instance is refused before either step (LXD would restart it on the new member and then refuse the pool move, leaving it half done); a pool move alone for a running container is refused by the dialog (LXD: stateful stop isn't supported for containers) | Owner, 2026-11-13: Ceph <-> local moves should be supported. Proven on a throwaway two-member LXD 6.10.1 cluster with MicroCeph (loop OSDs) and local ZFS pools, in two VMs in `mcui-test`. VMs on local pools not tested (no nested KVM). | Accepted 2026-11-13 |
| D84 | **Phase 10a: network peers, the ACL log viewer and volume copy/move,** the parts of the remaining parity list the test cloud can check. Peers on an OVN network's page (optionally both sides at once), the log of an ACL's `logged` rules on its page, and copy/move of custom volumes across pools, members and projects (manage in both projects for a project change). **D41 extended:** temporary OVN networks named `mcui-test-*` on the uplink for peer and ACL-log tests, deleted after each run. Plan: `docs/dev/PLAN.md` Phase 10a | Owner, 2026-11-13: "lets go with what you suggest", with permission for the test networks. SR-IOV waits for hardware; zones for a DNS server to check against. | Accepted 2026-11-13 |
| D83 | **Phase 7 is backups, project moves and ISO upload,** pulled forward from the parity list: instance and volume backups (create, rename, delete, download, import; IN-13, ST-4), moving instances between projects (IN-6), ISO upload and attach (IM-3), and editing the `restricted.*` keys (part of PJ-2). Rights: backups operate (a download holds the files), imports and ISOs manage in the target project, a project move manage in both, restriction keys cluster admin. The metric store becomes Phase 8 and the rest of the parity list Phase 10. Plan: `docs/dev/PLAN.md` Phase 7 | Owner, 2026-11-13: these first. Checked live first: a restricted project refuses snapshots and backups unless `restricted.snapshots` / `restricted.backups` are `allow`, so Phase 6's operator snapshots need 7e. Volume backup export/import and ISO upload work on 6.10.1. | Accepted 2026-11-13 |
| D82 | **Audit page, and the security model spelled out:** the audit log gets a page (everyone; the server filters it as D81 says). `docs/USERS.md` opens with "Read this before deploying", with pointers from the README and `docs/DEPLOY.md`. It says plainly that the app reaches LXD with one admin certificate for every user, so it re-implements part of LXD's security model itself. The app is the boundary between users; LXD's `restricted` guards the host but not other projects; the host, config, data directory and certificate are as sensitive as LXD admin access; LXD's logs credit every change to the app, so who did it is only in the Audit page; and users live in the app, not LXD. Per-user LXD identities (OIDC, AU-4/AC-2) would remove most of this, later | Owner, 2026-11-13: deployers should be aware of it. | Accepted 2026-11-13 |
| D81 | **Users and project access (Phase 6), proposed:** the app enforces project grants (viewer / operator / admin per project, on top of the global cluster admin and viewer roles) with its one admin connection to LXD, rather than per-user LXD identities. It relies on a verified fact: LXD enforces a project's `restricted=true` against the admin certificate, at creation and at edit (privileged, host-path disks, unix-char, raw.lxc, nesting, privileged profiles all refused). Operator and admin grants only on restricted projects. One `authorize` check, a declared policy per route, a test over every route, server-side filtering of lists, metrics, operations, audit and events, and 404 for other projects. Later phases renumbered: metric store 7, parity 8, packaging 9. Plan: `docs/dev/PLAN.md` Phase 6 | Owner, 2026-11-13: users tied to projects before the metric store or OIDC. App-enforced works the same on LXD 5.21 and 6.x and needs nothing on the cluster; the restricted-project test showed LXD still guards the routes to the host. Owner approved the plan and its five defaults; it leads to 0.2.0. | Accepted 2026-11-13 |
| D80 | **Repository protection:** the owner stays the only collaborator (forks and pull requests welcome). Two rulesets: `main` can't be force-pushed or deleted, with no bypass, so a planned history rewrite switches it off first; release tags `v*` can't be deleted or moved, with the admin role as bypass, and `edge` is excluded since it moves with every build. Workflows from every outside contributor need approval (it was first-time contributors only). Private vulnerability reporting is on, with `SECURITY.md`. Pull requests and passing checks aren't required on `main`: the workflow is commit and push, gated by the pre-commit hook and CI. Immutable releases stay off because edge is updated in place | Owner, 2026-11-13: a public project where only the owner pushes. Settings applied through the API; documented in `docs/dev/RELEASING.md` | Accepted 2026-11-13 |
| D79 | **OSD % used against the cluster's own thresholds:** the Ceph page's OSD table shows % used per OSD. The meter turns amber at the nearfull ratio and red at the full ratio, and the figure is marked "nearfull" or "full" past them. The ratios come from the mgr's `ceph_osd_nearfull_ratio` and `ceph_osd_full_ratio` (Ceph Tentacle exports them). Squid doesn't, so Ceph's defaults (85%, 95%) apply, and a line above the table says which. Backfillfull isn't exported by either, so it isn't shown | Owner: see OSDs approaching NEARFULL before Ceph warns. The real ratios matter because admins change them. | Accepted 2026-11-13 |
| D78 | **Bulk actions under one toast:** the Instances page's Start/Stop/Restart/Delete on a selection still make one call per instance, run together, but report as one toast ("Stop 5 instances: 3 of 5 done", then ✓ or the names that failed and why) through `runAll` in the actions provider; lists refresh as each one lands. LXD 6's bulk call (`PUT /1.0/instances`, `instance_bulk_state_change`) isn't used: it takes only `{"state": …}` and acts on every instance in the project, with no way to name instances | Owner chose this over a project-wide action (2026-11-13). Works the same on LXD 5.21 and 6.x. | Accepted 2026-11-13 |
| D77 | **Ubuntu 22.04 dropped:** bundles for 26.04 (py3.14) and 24.04 (py3.12) only, four per release; CI tests 3.12 and 3.14; `requires-python >=3.12`, ruff and mypy target 3.12. The `tomli` backport and bundle.sh's per-Python extras go (a test now fails if a Python-version-limited dependency comes back, since `pip download` would miss it). Ruff's ASYNC109 is ignored: our `timeout` parameters are httpx request timeouts and LXD's operation-wait length, not asyncio deadlines. Supersedes D1's ">=3.10" and D72's six bundles. 22.04 hosts can still run the container image | Owner: 22.04's standard support ends April 2027 and the test cloud runs 26.04; nothing in the vulnerability scans was 22.04-specific. | Accepted 2026-11-13 |
| D76 | **Watching for vulnerabilities:** Dependabot alerts and security updates are on (repository settings); `.github/dependabot.yml` asks for weekly grouped updates of npm, pip and Actions, minor and patch only (majors are planned upgrades; security updates still bring them). The image drops `pip` from its venv after installing (the scan flagged python3-venv's old copy). `make audit` (`pip-audit` on the backend's runtime dependencies, `npm audit --omit=dev --audit-level=high` on the frontend) runs in CI and so before every release. The weekly `security.yml` repeats the audits, adds build tools, and scans the published `:latest` image with Trivy (fixable HIGH/CRITICAL only); findings go to the Security tab and one `rebuild-needed` issue, which the next clean scan closes. A rebuild is a manual patch release, not automatic | Owner: keep up with CVEs in the dependencies and flag rebuilds. Python deps are minimum-pinned and the image is rebuilt from `ubuntu:26.04`, so a release picks up fixes; automatic releases would fire on every Ubuntu update. | Accepted 2026-11-13 |
| D75 | **Evacuation safety and progress** (after C2a on the test cloud). The evacuate dialog warns, without blocking, in two cases. First, when another member is already evacuated or offline: it names where every instance would run and how many online database voters would be left, because LXD 6.10 doesn't always refuse a second evacuation. Second, when running stateful VMs would live-migrate (default or `auto` mode, `live-migrate`) and the members' CPU models differ: a VM moved to a newer CPU can't come back. The restore dialog names the VMs to stop first. While an evacuation or restore runs, the member page shows LXD's progress text (any `*progress` metadata key) and the instances on the member, polled every 3 s through `/api/instances?fresh=true`; the buttons are hidden meanwhile. The instance list gains `stateful`, `evacuate` and `evacuated_from` | Today's test put every instance on one member and failed two restores; LXD gave no warning either time. Warnings rather than blocks: the admin may know better. | Accepted 2026-11-13 |
| D74 | **"MicroCloud 3.4 in a box" for development:** until the test cloud is upgraded, Phase 5 is developed against a throwaway VM in `mcui-test` (Ubuntu 26.04, 4 vCPU, 8 GiB, 40 GiB on `remote`, NIC on `legacy-infra`; project limits raised to 1 VM/4 CPU/8 GiB/50 GiB and restored after) running the 3.4 component snaps (LXD 6.10.1 `6/stable` as a one-member cluster, MicroCeph Tentacle `tentacle/stable` with three loop OSDs, MicroOVN `26.03/stable`, MicroCloud `3/stable`), wired by hand as MicroCloud does (snap connections, Ceph RBD + CephFS pools, a bridge as OVN uplink). Certificates are made in the VM and trusted only there; the owner's keys never leave the Mac. The Mac reaches the VM's API on `legacy-infra`, so `mcui serve`/`check`/`record-fixtures` run against it. `api_extensions`-gated API differences the UI adapts to (not hides) live in `ADAPTS` (first: `cephfs_path` = `storage_remote_drop_source`) | The owner asked for development to start before the cluster upgrade; real LXD 6.10/Tentacle beats docs (it found the CephFS break, the Tentacle perf-counter gap with its exact fix, and the operation shapes). | Accepted 2026-11-12 |
| D73 | **Phase 5 is MicroCloud 3.4 LTS support; later phases renumbered:** the metric store (was 5) is now 6, remaining parity (was 6) is 7, packaging (was 7, done) is 8. Older rows keep the old numbers (D58 "Phase 5" = now 6; D63–D65 "Phase 7a–c" = now 8a–c). Plan in `docs/dev/PLAN.md`. MicroCloud 2.x stays supported (5.21 fixtures recorded first); 5b scope: placement groups, image registries, OVN load balancers, child operations, multi-volume snapshots; disaster recovery later; identities/OIDC wait for a discussion on the auth model (the app talks to LXD as one admin client) | Owner: supporting the current MicroCloud LTS (LXD 6.10, Ceph Tentacle, MicroOVN 26.03) matters more than the metric store; the test cloud moves from 2.1 to 3.4 first. | Accepted 2026-11-12 |
| D72 | **Ubuntu 26.04 LTS:** releases and edge add py3.14 bundles (26.04 ships Python 3.14), six in all; CI tests 3.10, 3.12 and 3.14. The image moves to `ubuntu:26.04` (both build and runtime stages): one image, tags unchanged, 219 MB (was 185 MB on 24.04). Verified in an Ubuntu 26.04.1 VM in `mcui-test` (on `legacy-infra`): the py3.14 bundle via `install.sh` as a service, and the image built with Podman 5.7 and run as the Quadlet (read-only, no capabilities, uid 8843, healthcheck). Also tested 2026-11-12: a 24.04.5 VM with the 0.1.2 py3.12 bundle from the GitHub Release, `do-release-upgrade` to 26.04.1 (22 min; it first wants a reboot after pending updates), then the service crash-loops (`No module named 'mcui'`, its venv's packages are under python3.12) until the py3.14 bundle is installed; users, data and the self-signed cert are kept; pre-upgrade rollback directories no longer run (DEPLOY.md §7). Found on the way: DEPLOY.md said switching bundle ↔ container was "stop one, start the other", but both are `mcui.service` and the bundle's unit in `/etc/systemd/system` hides the Quadlet's; corrected (`install.sh --uninstall` first) | Owner: support 26.04. A container doesn't need to match the host's Ubuntu, so one image on the newest LTS (supported to 2031) beats variants; bundles must match the host's Python, so one per LTS. | Accepted 2026-11-12 |
| D71 | **`mcui` falls back to `~/.config/mcui/config.toml`:** the config is `-c`, else `MCUI_CONFIG`, else that file if it exists, else none (built-in defaults: no cluster, data in `./data`). `mcui serve` prints which on stderr first. Tests point the default at an empty temp dir (autouse fixture) so a developer's real config never leaks in | The owner followed the README's `make serve` without `MCUI_CONFIG` and got an unconfigured server with an empty user list; the README also wrongly claimed this fallback existed. Production is unaffected: the systemd unit passes `-c /etc/mcui/config.toml` and the image sets `MCUI_CONFIG`. | Accepted 2026-11-12 |
| D70 | **Hosts table fits a laptop screen:** it needed 1662px (overflowing below ~1730px wide). Now: secondary details on their own muted line (`.sub`: CPU iowait/steal, disk busy, "+ N unlimited"); a shared unit written once (`formatPair`: `18.0 / 64.0 GiB`, `3.0 / 1.8 MiB/s`; both units when they differ); "Net rx / tx" as in the Instances table; gauges in table cells 3rem wide (`td meter`, browser default ~80px); cell padding 0.5rem (was 0.6rem) in every table. Measured with headless Chrome on the demo cluster: 1216px, fits a 1280px window; host names much longer than `node-1` need ~1360px. `.scroll` still scrolls anything narrower | The owner wanted the whole table visible on a larger screen; details that only appear sometimes shouldn't set the width of every row. | Accepted 2026-11-12 |
| D69 | **Numeric table columns are right-aligned, header included:** `td.num` (right, tabular figures) needs a matching `th.num`. Before this, 36 headers stayed left while their values sat right, so on wide screens titles drifted far from their numbers (owner noticed in Safari; every browser does it). `src/test/numericColumns.ts` runs after every frontend test (in `setupTests.ts`) and fails it if a rendered table has a `td.num` column whose header lacks `num` | Numbers compare best right-aligned; the header must follow its column. A check on every rendered table catches new columns without a per-page test. | Accepted 2026-11-12 |
| D68 | **Edge channel (tip of `main`):** `release.yml` also runs on `workflow_run` of CI, for runs that passed on a **push** to this repository's `main` only (not PRs, not forks). It builds that commit (`head_sha`) the same way as a release, stamped `X.Y.Z.devN` (N = commits since the last `v*` tag, `scripts/build_version.py dev`; the source keeps `.dev0`), and publishes `ghcr.io/moon127/microcloud-ui:edge` + `:edge-<sha7>` and a rolling GitHub pre-release `edge` (tag force-moved via the API, `--latest=false`, old bundles replaced). CI isn't re-run for edge; a newer push cancels a running edge build (`concurrency`). One workflow with modes `release` / `edge` / `dry-run` decided in a `setup` job; downstream jobs use `!cancelled()` conditions because `ci` is skipped for edge. Release notes start from the previous `v*` tag (`--notes-start-tag`) so the edge pre-release never becomes their base. Old `edge-<sha>` images aren't pruned automatically (deleting by digest risks breaking multi-arch indexes) | Owner: anyone following development gets a bundle or image of the tip of `main`; built on every push (not nightly), named edge so `latest` stays release-only. devN is unique on a linear `main` and is a valid PEP 440 and filename-safe version. | Accepted 2026-11-12 |
| D67 | **Releases:** pushing a tag `vX.Y.Z` runs `release.yml`: CI (`ci.yml` via `workflow_call`), then `scripts/build_version.py release` (tag must be exactly `v` + `mcui.__version__`, final X.Y.Z only), then the image for linux/amd64 + linux/arm64 pushed to **GHCR only** (`ghcr.io/moon127/microcloud-ui`: `X.Y.Z`, `X.Y`, `latest`). Each platform builds on a **native runner** (`ubuntu-24.04`, `ubuntu-24.04-arm`, free as the repository is public) and is pushed by digest; a merge job joins them with `imagetools create`. Emulated arm64 (QEMU) was tried first in a throwaway VM: apt and Python byte-compiling alone took 15+ minutes. The SPA stage stays on `$BUILDPLATFORM` for local cross-builds, then a GitHub Release with the four offline bundles (py3.12/py3.10 × x86_64/aarch64). A hand-run (`workflow_dispatch`) is a dry run: builds everything, pushes nothing. Found on the way: `pip download --python-version` judges markers by the running Python, so 3.10 bundles lacked `tomli`; `bundle.sh` now names it (test keeps it in step with pyproject) | GHCR needs no extra account or secret (`GITHUB_TOKEN`); the owner chose it over Docker Hub. Tag-equals-version keeps image tags, bundle names and `mcui --version` in agreement. | Accepted 2026-11-12 |
| D66 | **No Claude session URLs in git history:** commit messages end with the `Co-Authored-By` line only. The early commits made from the desktop app carried a `Claude-Session:` trailer; history was rewritten (2026-11-12, messages only: trees, authors and dates unchanged) to remove it. A second rewrite the same day removed an accidentally committed `Claude outputs/` folder (unrelated documents) and the Finder `.DS_Store` files (which named it) from every commit; both are now in `.gitignore`. `scripts/commit-msg` (installed by `make hooks`, shellchecked) rejects any message with the trailer or a claude.ai session link | Session links are private to the owner's account and mean nothing to other readers; a hook stops them coming back. | Accepted 2026-11-12 |
| D65 | **Behind a reverse proxy (Phase 7c):** for short-lived certificates (Let's Encrypt) the proxy owns HTTPS and mcui serves plain HTTP to it (`tls_cert`/`tls_key` unset, `secure_cookies` stays true). Two settings: **`[server] public_url`** (normalised `scheme://host[:port]`; also accepted as the websocket Origin, for proxies that rewrite `Host` or drop a non-standard port; other origins still refused) and **`[server] forwarded_allow_ips`** (passed to uvicorn; IPs/CIDRs trusted for `X-Forwarded-For`, so logs show the client). Recipes in DEPLOY.md §10 for NGINX Proxy Manager, Cosmos Cloud, Caddy, nginx. **Verified live 2026-11-12** in a throwaway Ubuntu 24.04 VM (`mcui-test`, limits restored, VM and image deleted) with mcui as the bundle and each proxy at its defaults: sign-in with a Secure cookie, websocket Origin, a 150 s idle websocket (uvicorn's 20 s pings beat NPM's 90 s read timeout), a 50 MB upload, forwarded client IP. Findings: NPM 2.17.0 forwards `$host` plus the client's port (older releases used `$host`; `public_url` covers both) and needs `/etc/letsencrypt` mounted; Cosmos keeps `Host` by default, but *Spoof hostname* rewrites it (refused → fixed by `public_url`, tested), and its route **Timeout is a total deadline that cuts websockets** (default 4 h; a busy socket closed at a 60 s setting); Caddy keeps `Host`. NPM/Cosmos run on Docker: never on a member. Not tested: real Let's Encrypt (no public DNS in the VM). Proxy-side login trusted by mcui (single sign-on) left for AU-4 | The owner asked for proxy setups because copying short-lived certificates in is a chore. Uncovered two settings the code needed. | Accepted 2026-11-12 |
| D64 | **Container image (Phase 7b):** `deploy/container/Containerfile`, three stages (node:22-bookworm-slim builds the SPA; ubuntu:24.04 builds a venv with the wheel and SPA; ubuntu:24.04 runtime + python3, openssl, ca-certificates). Owner chose plain `ubuntu:24.04` and **no rockcraft/chisel for now**. Runs as uid/gid **8843** with no capabilities and a read-only root filesystem; the image ships `deploy/config.example.toml` as `/etc/mcui/config.toml` (`MCUI_CONFIG`), so one config serves bundle and container; the self-signed pair lives in `/var/lib/mcui/tls` for both (the only writable place in the container; your own certs go in `/etc/mcui/certs`). The entrypoint makes the pair (SANs: localhost, hostname, `MCUI_TLS_SAN`), runs `mcui serve`, offers `health` (https then http on loopback), else runs the CLI. **Podman Quadlet** (`mcui.container`, rootful, `Network=host`: no NAT or firewall rules on a member; ReadOnly, DropCapability=ALL, NoNewPrivileges, HealthCmd, exit 2 not restarted) is the recommended container setup and fine on members; **Compose** (`compose.yaml`) for other hosts. **Never Docker on a member** (FORWARD policy DROP breaks LXD/OVN). Found in the live run: inside an OVN instance (MTU 1442) a bridge at 1500 stalls TLS (pip timeouts; confirmed 1500 stalled, 1442 worked), so `make image` and compose build with host networking and compose has a commented MTU block; Podman's OCI format drops HEALTHCHECK, so `make image` uses `--format docker` with podman; container umask 022 left `mcui.db` 0644, so both SQLite stores now create their files 0600 (and tighten existing ones, WAL/SHM included) via `mcui.files.private_db`. Key files must still be 0600 and owned by 8843, so 0444 Docker/K8s secrets don't fit; mount files instead. `install.sh` now also creates `mcui` as uid/gid 8843 when free and resets the config's group and `certs/` owner on every run, so bundle and container can swap over the same `/etc/mcui` (seen live: a bundle user at uid 997 couldn't read a container-made config). **Verified live 2026-11-12** in a throwaway Ubuntu 24.04 VM in `mcui-test` (limits raised for the run, restored; VM and pulled image deleted): podman build 71 s, image 185 MB (60 MB saved); Quadlet start, health, `podman exec … user add`, HTTPS sign-in, uid 8843 with CapEff 0, read-only root, host network, restart keeps users, config error → exit 2 with no restarts; image-save → `docker load`; Compose build (BuildKit) and run healthy, read-only, caps dropped; plain `podman run` healthy; bundle ↔ Quadlet swap. Not published to a registry yet | Owner asked for docker/podman/Quadlet support; D16/NF-6 already planned an OCI image. One image serves all three; the Quadlet is a small unit file. | Accepted 2026-11-12 |
| D63 | **Production on Ubuntu (Phase 7a, from D16/NF-6):** `make bundle` builds `dist/mcui-<ver>-py<PYVER>-<ARCH>.tar.gz`: the mcui wheel with the built SPA inside (`mcui/static`, copied in only for the build; a checkout's `frontend/dist` still wins), every dependency as a binary wheel for the target (`pip download --platform manylinux…`, default Python 3.12/x86_64 = Ubuntu 24.04), and `deploy/` files. **Offline install:** needs only `python3`, `python3-venv`, `openssl` from Ubuntu (the site blocks the snap store; PyPI may be blocked too). `install.sh` (idempotent, root): system user `mcui`; venv per install in `/opt/mcui/<ver>-<timestamp>` with an atomically switched `current` symlink (venvs can't be moved; last 3 kept for rollback); `/etc/mcui` root:mcui 0750 with `config.toml` written once (0640) and `certs/` owned by mcui 0700 (keys must be 0600 and owned by the service user, per CF-1); data in `/var/lib/mcui`; self-signed P-256 HTTPS cert for the host's names and IPs if none; `--uninstall` keeps config and data, `--purge` removes them. **HTTPS in-process** via uvicorn (`[server] host/port/tls_cert/tls_key`, default port 8843, clear of LXD 8443/8444, MicroCloud 9443, MicroCeph 7443, MicroOVN 6443, Ceph mgr 9283, node_exporter 9100); a reverse proxy is optional and must keep `Host` (websocket Origin check). Always one worker (the collector and live metrics are in-process). **Hardened unit:** no capabilities, `ProtectSystem=strict` with only `/var/lib/mcui` writable, `@system-service` syscalls (EPERM otherwise), exit 2 (config error) not restarted. `/usr/local/bin/mcui` runs the CLI as `mcui` via `runuser` so files it creates stay the service's. `tests/test_deploy.py` checks the example config's keys (commented sections too) and that the paths agree; shellcheck in `make lint` | Owner asked for a documented production run on Ubuntu with systemd. One tarball suits sites without internet access; built-in TLS avoids a second service on a cluster member. **Verified live 2026-11-12** in a throwaway Ubuntu 24.04.5 VM in project `mcui-test` (owner-approved; `limits.virtual-machines` raised to 1 for the run and restored to 0; VM and its pulled image deleted): the documented steps (apt python3-venv, unpack, install.sh); `sudo mcui user add` (and refusal without sudo); HTTPS sign-in with the generated cert (Secure HttpOnly cookie; plain http refused); runs as mcui, ~67 MB RSS idle; file modes as documented; `systemd-analyze security` 1.5 OK; upgrade (new dir, previous kept), rollback per the guide, a 0644 key → exit 2, no restarts, reason in the journal; uninstall keeps config/data/users, reinstall picks them up; purge removes all. The LXD connection from an installed host wasn't part of the run (no keys copied into the VM). Fixed from it: bundles made on macOS now carry no xattrs and root-owned entries (GNU tar warned on every file). | Accepted 2026-11-12 |
| D62 | **Root filesystem when LXD doesn't report "/":** the VM agent lists one mountpoint per device, so a bind mount of the root disk (Podman's `/var/lib/containers/storage/overlay`) can replace `/` (seen live on a Podman VM). Then Root FS uses the instance's largest real filesystem (not tmpfs/overlay etc., not under /run, /dev, /sys, /proc, /snap, /boot) and the UI marks it with `*` naming the mountpoint (`rootfs_mountpoint`). Stored filesystem series keep mounts under /var/lib/containers and /var/lib/docker when the device is a block device (`/dev/...`), so the instance's Filesystems graph shows it too; overlay/shm mounts there are still dropped by fstype. LXD's own UI shows no disk for the same VM for a different reason: instance state `disk` is empty for a VM on Ceph | A running VM with a 75 GiB disk showed no disk. A guess that is marked beats a blank. | Accepted 2026-11-12 |
| D61 | **Unlimited instances are listed, not just counted:** `/api/hosts` returns each host's running instances that lack `limits.cpu` and/or `limits.memory` in their expanded config (`unlimited_instances`: project, name, which limit is missing; VMs never appear, LXD gives them defaults). On the Overview, a host's "N unlimited" opens a list under the Hosts table filtered to that host ("Show all hosts" widens it); each row links to the instance and to its Configuration tab (`?tab=config`), where the limit fields are. Only running instances, matching Allocated | Unlimited containers can take a whole host and make Allocated understate it; the count alone didn't say which ones. Limits may equally go on a profile, which the note says. | Accepted 2026-11-12 |
| D60 | **Theme switch (Light / Dark / System):** colours are CSS variables on `:root` (incl. `--series-0..7` for chart lines and `--ok`); dark values apply under `prefers-color-scheme: dark` unless `<html data-theme="light">`, or under `data-theme="dark"`. A top-bar select sets `data-theme` (none = System) and remembers it in `localStorage` (`mcui.theme`; storage blocked = this page only); it's applied in `main.tsx` before the first render. Charts read their colours from CSS when drawn and redraw when the shown theme changes (OS switch or user choice). Dark series colours are brighter variants of the light ones. Checked every screenshot page dark. **README screenshots are dark** (the owner's choice: it suits the Ubuntu orange), plus one light Overview; `make screenshots` produces exactly that set | Follows the OS by default; an explicit override for those who want one. | Accepted 2026-11-11 |
| D21 | **Management cert is an unrestricted client cert or a fine-grained TLS identity with `server admin`**; restricted (project-confined) certs are unsupported for management. Metrics use a separate `--type=metrics` cert. Keys generated with `openssl ecparam` (LibreSSL-safe) | The app manages cluster-wide objects (pools, networks, members). See `docs/LXD-CREDENTIALS.md`. | Accepted 2026-11-05 |
| D7 | **Scrape every cluster member individually** for `/1.0/metrics` (members discovered from `GET /1.0/cluster/members`) | LXD only returns metrics for instances on the member queried. Respect LXD's 8s metrics cache: default interval 15s, minimum 10s. | Proposed |
| D8 | **Metrics storage: SQLite only for MVP** (WAL, rollups raw 15s → 24h, 1m → 14d, 1h → 1y) behind a pluggable `MetricStore` interface. Prometheus, VictoriaMetrics and other stores are **evaluated post-MVP** (MO-14) | Zero-ops for a small edge cluster; the interface keeps the later switch cheap. | Accepted 2026-11-05 |
| D9 | **Counters stored raw, rates computed at query time** (handle counter resets) | Same semantics as PromQL `rate()`; keeps ingest simple. | Proposed |
| D10 | **Frontend: React + TypeScript + Vite**, served as static files by FastAPI | Parity features (terminal, VGA console, complex forms) need a real SPA; xterm.js and spice-html5 are JS. Charts: uPlot (tiny, fast for time series). | Proposed |
| D11 | **Ceph metrics via ceph-mgr `prometheus` module** (port 9283, unauthenticated, active mgr only) plus LXD `storage-pools/<pool>/resources` | Standard MicroCeph path; scrape all mgr hosts and keep whichever answers. | Proposed |
| D12 | **OVN visibility via LXD API first**, optional node agent later | MicroOVN ships no Prometheus exporter. LXD exposes OVN networks, forwards, LBs, peers, ACLs, ACL logs, allocations. Deeper NB/SB/OVS stats need `microovn.ovn-nbctl` / `ovs-appctl` on nodes → Phase 5 optional agent or ovn-exporter. | Proposed |
| D13 | **UI auth: local users only for MVP** (argon2 hashed, roles admin/viewer); HttpOnly session cookie + CSRF token. Other login options (OIDC etc.) evaluated post-MVP | Owner: local is fine for now. | Accepted 2026-11-05 |
| D14 | **Config via `config.toml` + env overrides** (pydantic-settings) | 12-factor friendly, easy to template. | Proposed |
| D15 | **Tooling:** ruff (lint+format), mypy (strict on `app/`), pytest + pytest-asyncio + respx + pytest-cov; frontend ESLint, Vitest, Testing Library, Playwright (e2e, not counted in coverage) | Standard, fast. | Proposed |
| D16 | **Deployment: Python package + systemd unit, and an OCI container image** | Owner confirmed both. | Accepted 2026-11-05 |
| D17 | **Manual dev run documented for macOS** (venv, `uvicorn --reload`, Vite dev server proxying `/api` + websockets) purely for development, separate from production deploy docs | Owner prototypes on a Mac. | Accepted 2026-11-05 |
| D18 | **Stock `/ui` is treated as a behavioural reference only**: it is a static SPA calling the public LXD REST API, so full parity is achievable through our BFF. No lxd-ui (GPL-3.0) code is copied | Licence hygiene; we re-implement against the API. | Accepted 2026-11-05 |
| D19 | **Feature detection from `api_extensions`** (`GET /1.0`); unsupported features hidden, not errored. **Baseline LXD 5.21 LTS** | Test cloud runs LXD 5.21.8; the API reference in docs/ is from latest (6.x). | Accepted 2026-11-05 |
| D20 | **Requirements live in `docs/dev/REQUIREMENTS.md`** with IDs + tiers (MVP/P2/Later); commits reference IDs (e.g. `IN-2`) | Traceability. | Accepted 2026-11-05 |

Statuses: *Proposed* → *Accepted* once the owner confirms; *Superseded by Dn* when changed.

## Status

### Where things stand (2026-12-07): development parked by the owner

Read this first when picking the project up again; the dated entries below are the
history.

- **Now (2026-12-19): the UX review's plan (D115, `docs/dev/UX-REVIEW.md`)**, U1–U4 on
  `main`, then 0.9.0. 0.8.0 (disaster recovery, beta) is the latest release.

- **Releases:** 0.6.4 is the latest (2026-12-08: a cluster's own health, D109: known k3s
  fixes applied by the app, charts failing reported, nodes running hot alerted; live-checked
  in mcui-test, where the fix was already in place on v1.37.2 so the loop never started;
  and a DEPLOY.md note on an LXD snap refresh stuck partway). 0.6.3 brought the docs rework,
  Kubernetes refused below LXD 6.6 and SHA256SUMS (D108). `main` is on 0.6.5.dev0.
- **Docs (owner, 2026-12-07, D108), done and released in 0.6.3.** The README, a docs
  index, getting started, the Kubernetes guide split by task, developer docs moved to
  `docs/dev/`. Drafted, then reviewed by two persona agents (IT engineer, newcomer); their
  findings go to the owner for a +1 before they're applied and pushed to edge.
  0.6.0 called the MicroCloud features stable and brought the first beta of Kubernetes
  (D105). `main` is on the next `.dev0`; edge builds follow every push.
- **What's built:** Phases 0–11 (MicroCloud management, metrics, alerts and sending them
  out, users and project access, backups and moves, sign-in with two-factor and OIDC) and
  Phase 12, **Kubernetes (beta)**: `backend/mcui/kubernetes/`,
  `frontend/src/pages/kubernetes/`, guide `docs/KUBERNETES.md`, D102 and D105. It's an
  admin switch on Settings, off by default, refused off while a cluster exists. The
  experimental-features framework (D101) has no features at the moment.
- **Ceph maintenance (beta), towards 0.7.0 (owner, 2026-12-12, D111):** Ceph care (D110:
  C0–C5, actions tested in the `cephlab` Lima VM only) adopted into the app.
  **dev1+dev2 done:** code in `backend/mcui/ceph_maintenance/` and `frontend/src/pages/ceph/`,
  API `/api/ceph/maintenance/`, the Ceph page's Status | Maintenance tabs, `/ceph-care`
  redirects, the Settings switch (`ceph_maintenance.enabled`, carried over once from
  `features = ["cephcare"]`, refused off while its balancer pause or a stopped action is
  open), its alerts under their own rule `ceph_maintenance` (moved once, as Kubernetes'),
  `cephcare` in `ADOPTED`; the docs corrected in place. **dev3 (table) done:** `ceph_actions`, schema 7. **Guide moved** to `docs/CEPH-MAINTENANCE.md` (screenshots `ceph-maintenance-*.png`), after the two docs reviewers and the owner's +1 (one page, actions after troubleshooting, an Advanced section). **LIVE-TESTS CM1–CM8** written; **regression round done (2026-12-12)**: upgrade from a real 0.6.5 database, the API on and off (no `ceph` runs while off), core pages, Chrome, rollback (LIVE-TESTS "Already verified"); actions through the app's routes in `cephlab` (run, cool-down, pause, off refused, undo order, off allowed). **Released as 0.7.0 (2026-12-12, the owner's call before their own CM1–CM8 run)**; those tests are still the owner's. The owner makes the read-only key; Lima (`limactl`, VM `ceph`) runs `ceph` on
  the Mac.
- **Kubernetes volumes' use and pod shells (owner, 2026-12-12, D112), released in 0.7.1
  (2026-12-13):** spike done;
  **step 1 (volumes) built:** `kubernetes/claimusage.py`, the claims loop (`claims_loop`,
  every 5 min: `mcui_claim_used_bytes`/`_size_bytes`, `claims_now` for the alert), the
  rule `kubernetes_claims` (85/95), the app's Storage section (`AppVolumes.tsx`), the
  Volumes page's Used column, `csi-` volumes naming their claim; guide
  `docs/kubernetes/storage.md#see-how-much-space-an-app-has-left`. **Step 2 (shell and
  debug container) built, reviewed and checked live:** `kubernetes/podshell.py`, the
  `shell` route, the `pod-shell` stream, `PodShell.tsx`; guide
  `docs/kubernetes/apps.md#open-a-shell-in-a-pod`. Viewers' logs now follow their kubeconfig's
  stacks (owner, 2026-12-13). Still wider than that: an app's page (pods, events) outside
  the stacks, for viewers.
- **The live suite (D113, 2026-12-13):** `scripts/live/`: `arm64_check.py` (passes on
  edge 0.7.2.dev2; run after each release), `nested_kvm_probe.py` (nested KVM on all three
  members), `nested_cloud.py` (the three-node nested MicroCloud: up in about 7 minutes,
  the app manages it through a network forward), `nested_cluster_tests.py` (C1, C2, A3,
  E2 and C4 pass through the app in it; C3 had no new warning to act on). **Found by
  them:** LXD 6.10.3 renames a project in a cluster, then fails the operation ("Failed
  notifying cluster member … Not Found"); the app then left the project's grants, alerts
  and channels on the old name (D88's risk: a later project of that name inherits them).
  **Fixed:** the rename re-reads LXD, and when the project is under its new name and not
  its old, moves them anyway and answers with a warning, shown in the toast
  (audited `project.rename.lxd-error`); if the re-read fails, nothing moves and LXD's
  error stands. Known gap (review): another admin creating a project of the old name in the
  milliseconds before the re-read leaves the grants on it, as before the fix. **DR rig built (2026-12-13):** `nested_cloud.py --cloud dr` (two
  one-VM MicroClouds) and `dr_tests.py`: backup on A, A lost, restore on B through the
  app, data identical, 7 s; found and fixed: the app no longer serves an empty export of a
  backup still being written (409). **LXD's replicators, spiked
  (2026-12-13, owner chose it over Kubernetes DR):** link, replicate, fail over and fail
  back all work between the two clouds (LIVE-TESTS); a restore needs the project's own
  profiles (LXD #19726). **A DR feature on them is approved** (D114, `docs/dev/DR-DESIGN.md`,
  2026-12-13, with a readiness check): **R1 built (2026-12-13):** a beta
  switch on Settings (refused without LXD's extensions), the Disaster recovery page for
  cluster roles, a section on each project's page, the age history graph, the alert
  `replication`, the guide `docs/DISASTER-RECOVERY.md`; live in the DR rig
  (`dr_replicators.py`, LIVE-TESTS). LXD won't copy an instance the standby can't hold,
  so the standby-side readiness check mostly can't fire. **Owner, 2026-12-13 ("3 now, 1
  in R2"):** an LXD issue asking which instances failed and why (filed on the owner's
  "file it": canonical/lxd#19728); in R2 the apps exchange their instance lists over the link (DR-DESIGN 2a). The guide's docs review (two personas)
  applied with the owner's +1 (2026-12-13), its claims checked in the DR rig first
  (LIVE-TESTS). **R2 built (2026-12-13):** linking and protecting from the app, the two apps' signed channel, the leader naming instances not copied and why; live in the DR rig (`dr_link_tests.py`); reviewed. **R3 built (2026-12-13):** failover, planned switchover and failback from the page; live in the DR rig (`dr_failover_tests.py`); reviewed. The R3 guide's docs review applied with the owner's +1 (2026-12-13). **Released in 0.8.0 (2026-12-14, owner: "release 0.8.0")**, as a beta, tested only in the nested DR rig: the owner has no second MicroCloud yet (a small second cluster, perhaps at another house over a VPN, is their plan if the project goes on). **Restricted projects (owner, 2026-12-14):** Protect warns unless the project is confined (unrestricted, or restricted but allowing anything the Restrictions form marks as reaching the host, plus unix hotplug, full interception and raw id maps; the form now also marks proxy, NIC and InfiniBand `allow`), Accept always; replication between restricted projects needs `restricted.snapshots=allow`. **Option 3 (owner: "go ahead"):** Protect can restrict the project (opt-in: `restricted=true`, snapshots allowed; refused while anything reaching the host is left allowed; undone on a later failure; audited with the values before). Restricting the standby was built and dropped: live, a restricted standby takes the first copy of an instance and refuses every later one unless it allows low-level options, which reach the host anyway (LXD bug, filed on the owner's "file it": canonical/lxd#19733), so the standby stays unrestricted and Accept says why. Protect now holds the per-project step lock too. Live in the DR rig (`dr_link_tests.py`: A restricted on protect, B unrestricted).
  (failover, failback).
  Kubernetes recovery across clouds parked: the nested clouds' OVN uplink passes no traffic
  beyond the VMs' own addresses (a bridge uplink would fix it); then the owner's other LIVE-TESTS items the test projects can take (the proposal of
  2026-12-13: project users, browser, Kubernetes, sign-in, alerts, backups, VMs).
- **arm64 checked (2026-12-13):** the 0.7.1 aarch64 bundle and image in a throwaway Lima
  VM with its own LXD (LIVE-TESTS "Already verified"); it found the instance terminal never
  ending after `exit` (LXD's empty end-of-stream frame), fixed in 0.7.2.dev, reviewed by two
  agents. Open from that review: the VGA console says "Could not connect" when a channel
  ends after it was up (could say "Console closed").
- **LXD issues filed (2026-12-13, by the session on the owner's "file it"; no fix PRs, no
  CLA):** [#19722](https://github.com/canonical/lxd/issues/19722) the volatile-key check
  (`restrict` for `restricted`; DevLXD's `volatile.<dev>.devlxd.owner` refused in restricted
  projects: why only cluster admins run Kubernetes, D102);
  [#19723](https://github.com/canonical/lxd/issues/19723) project rename in a cluster
  reports a failure though done (worked round, D113);
  [#19724](https://github.com/canonical/lxd/issues/19724) a backup's empty export while
  it's written (refused by the app, D113);
  [#19725](https://github.com/canonical/lxd/issues/19725) an empty image index cached after
  a fetch while offline; [#19726](https://github.com/canonical/lxd/issues/19726) a
  replicator restore fails when the project uses the default project's profiles. Watch
  them; replies go to the owner as drafts.
- **Waiting on the owner (don't start unprompted):**
  - **Tests without the owner's Mac or an existing cluster (owner, 2026-12-13, "for another
    day"):** how the live suite (D113) could run somewhere else, e.g. on CI runners or
    cloud VMs building their own small MicroCloud.
  - **Kubernetes roles review (owner, 2026-12-13):** what each role can see and do in a
    cluster, as a task of its own: balance usability (there will be many more project users
    than cluster admins) against security. Today project users only read, and shells,
    deploys and changes are cluster admins' (clusters need unrestricted projects); viewers'
    logs follow their kubeconfig's stacks, but an app's page (pods, events) outside them is
    still shown (D112).
  - LIVE-TESTS: Kubernetes K0–K33 (three-server restore and HA need Ceph headroom; K33 is
    the upgrade from a 0.5.x database copy), the alert-sending and sign-in rounds, VGA and
    browser checks; the owner said they'd sort capacity and local storage first.
  - The rest of Phase 8 (metric-store evaluation, export, quota history); D104 (where a
    stable UI runs, on-cloud HA);
    GPUs for Kubernetes (parked: no member has one; "supported but untested" welcome
    later). Container nodes were dropped (VM isolation).
- **Known, small and open** (each also in its dated entry below):
  - Kubernetes: a new stack made for a refused Helm install is left empty; clusters made
    before K5g give workers the server token; a stopped server VM blocks a restore (start
    it first); network shares' objects aren't re-applied after a restore (said); a VM
    moved between members can show doubled for one bucket on long-range graphs; DNS
    rebinding between the registry address check and the connection (images, Helm); no
    route test as a project manager (k3s projects are unrestricted).
  - Config-file `[alerts] disabled = ["experimental"]` isn't rewritten for the new
    Kubernetes rule (a start-up warning says to add `kubernetes`).
- **How work is done here** (CLAUDE.md has the rules): two review agents on every code
  change (docs/dev/REVIEW.md), `make lint test`, docs + demo screenshot + README line for
  anything users see, a D-row and a Status entry in the same commit; live runs only in
  `mcui-test` with the Ceph guard; push to `main` freely, releases when the owner asks.

### History

- **K5m built and released in 0.6.2 (2026-12-07, owner: "drill down to apps/pods level
  utilisation… identify hot running pods", D107):** what pods use, now (metrics-server,
  against requests and limits, flags for near a memory limit and over a CPU request)
  and over time (the kubelet's metrics every 30 s into the metric store, per pod in the
  app's stacks, per namespace elsewhere); a hot pods table on the cluster page,
  CPU/memory columns and per-pod graphs on an app's page. Reviewed by two agents; the
  review changed: metrics-server's CPU in nanocores read as 0 (the quantity parser
  learnt n and u; the live run showed it too: the table at 0 while `kubectl top` said
  250m); every job run's pod made a new series kept a year (runs summed per app); pod
  names followed a looser rule than K5f's (one definition now, cert-manager and
  non-baseline namespaces excluded); a Helm chart's pods linked to app pages that don't
  exist (only the app's own workloads have an app); limits that only some containers
  have; the app filter after the row cap; finished pods losing their app; stale rates
  kept; one slow cluster holding the round up. Live (mcui-test, one node, cleaned up):
  a 250m busy loop stored at 0.25 cores, the system namespaces as totals.
- **0.6.1 (2026-12-07, D106):** LXD's "not found" answers 404 (the handler, the console
  log), unreachable 503, the rest 502. Reviewed by two agents: the console log still
  answered 502 (fixed), a test accepted either status (pinned), and a handler-level test
  now covers every branch. Docs refreshed for the handover: CLAUDE.md (decisions to
  D106, the parked state, Kubernetes live-run rules, gotchas, owner preferences),
  Status's "Where things stand", PLAN.md's Phase 12, the session memory.
- **0.6.0 released (2026-12-07):** MicroCloud features stable; Kubernetes adopted as the first beta (D105). Before that, **0.5.5 released (2026-12-07); 0.6.0 under way (D105):** Kubernetes leaves
  experimental as a beta behind an admin switch on the Settings page, over 0.6.0.devN
  edge builds (dev1 move, dev2 the switch, dev3 schema, alerts and docs), then a
  regression round. **dev1 done (2026-12-07):** code in `backend/mcui/kubernetes/` and
  `frontend/src/pages/kubernetes/`, API `/api/kubernetes/`, `k3s` adopted (its config
  name still the switch, without the "take it out" warning), menu and pages badged
  beta, `/api/health` says `kubernetes`; its service also registered as the
  experimental one until dev3 (alerts, start/stop). Reviewed: the CI k3s script and the
  image's build check still named the old paths (a test now checks both).
  **dev2 (2026-12-07):** the switch on the Settings page (`kubernetes.enabled`, cluster
  admins), off by default; on and off without a restart (on: its hooks and loops
  started; off: paused, refused while a cluster exists, naming the projects); its API
  always mounted, answering 404 when off; the experimental config line carried over
  once (on if it named k3s, or clusters exist), then ignored and warned about at every
  start; audited (`settings.kubernetes`). Reviewed by two agents; the review changed: a
  cluster being created when switched off was still made (create checks the switch
  again just before it's saved; off also waits for running jobs); clusters left with
  the config line gone started with it off (on if clusters exist); off and on at once
  could leave the loops untracked (a lock; start twice is once; pause drops only what it
  stopped, and the per-project kubeconfig checks too); the alerts rule could break if
  switched mid-round (iterates a copy); the switch shows refusals, is busy while it
  saves, and its notes describe the checkbox.
  **dev3 (2026-12-07):** its tables `kube_*` with their own steps in
  `component_versions` (an experimental install's brought up to date, renamed and
  marked in one transaction), the app's schema 6 so an older app refuses the database;
  its alerts under their own rule `kubernetes` (where `experimental` was switched off or
  left out of a channel, so is it, once; `[alerts] disabled` in the config file isn't
  rewritten), its hooks into the experimental features gone (started and stopped by
  Services and the switch); the guide is `docs/KUBERNETES.md`, its live tests in
  LIVE-TESTS; D102 marked adopted. Reviewed by two agents; the review changed: open
  Kubernetes alerts would have cleared and fired again (unacknowledged, sent twice): they
  move to the new rule as they are; `[alerts] disabled` naming `experimental` in the
  config file is now warned about at start (the file isn't rewritten); a Kubernetes
  error at shutdown skipped the rest of it, and one error ended the kubeconfig checks'
  loop for good (revocations): both guarded; the guide still sent people to the old
  rule; DEPLOY says 0.6.0 can't be rolled back without the backup; the rule names for
  `disabled` listed in full.
  **Regression round (2026-12-07, live, the app in-process with a fresh database,
  changes only in mcui-test, cleaned up, limits restored; osd.2 82.9% to 83.6%):**
  every parameter-free and project GET route, Kubernetes off (44) and on (56): none
  5xx; its API 404 when off. A container created, stopped, snapshotted, started and
  deleted; a volume and an ACL made and deleted. Kubernetes switched on, a one-node
  cluster ready in 190 s, switching off refused (409), an app deployed and ready, room
  for pods and snapshots read, the cluster deleted in 10 s, switched off, its API 404
  and its loops stopped. Found, not a 0.6.0 change: a missing instance or volume
  answered 502 "LXD: … not found" rather than 404 (as in 0.5.x); fixed in 0.6.1 (D106). Not yet live: the
  upgrade of a real experimental-era database (K33; the owner's dev server did it on
  restart: Kubernetes on, the config-line warning shown).
- **Phase 0 (scaffold): done 2026-11-05.** FastAPI app factory, `/api/health`, SPA
  static serving with traversal protection, `mcui` CLI (`serve`), React+TS+Vite
  frontend showing backend health, Makefile, pre-commit hook, GitHub Actions CI.
  Coverage: backend 100%, frontend 100%.
- **Phase 1 (connectivity & live metrics): built 2026-11-05.** TOML+env config with
  key-permission checks (CF-1); async LXD client with pinned mTLS, `server_name`
  override and endpoint failover (CF-2, NF-3); `api_extensions` feature flags (CF-3);
  `mcui check`; Prometheus text parser; per-member metrics scraping with port
  overrides/fallback (CF-4) and live per-instance rates (MO-1); local users
  (argon2), sessions, CSRF, admin/viewer roles, audit log (AU-1/2/3); `mcui user …`;
  `mcui record-fixtures` with scrubbing (D26); React login + members + live
  instances dashboard. Coverage: backend 100%, frontend 100% lines / 98.6% branches.
  **Exit criterion met 2026-11-05** from the owner's Mac: `mcui check` OK on all 3
  members (metrics cert, port 8443), integration tests pass, live rates sane.
  Fixtures recorded to `backend/tests/fixtures/recorded/` (scrubbed; contain the
  owner's free-text instance descriptions, so committing is the owner's call).
  MO-7a checkpoint done 2026-11-05: Ceph extra stats confirmed and kept on (D23).
- **Phase 2a (collector, store, query API): built 2026-11-05.** Background
  collector (D37), SQLite chunked store with rollups and retention (D36), series
  selection (D34), Ceph recording (D35), `/api/metrics/{names,series,query,top,status}`.
  Validated live: 1,200 samples/round, LXD scrape 0.2 s, Ceph 0.07 s, member state
  + host NICs 5 s (sequential calls). The `dm-0`/`dm-1` question was resolved
  as stacked LUKS + LVM on the hosts (D40).
- **Phase 2b (UI): built 2026-11-05.** Router + layout; Overview (members,
  top-N with range, live table, links); Instances list; Instance page (CPU %,
  memory, disk throughput/IOPS, network bytes/packets/errors, filesystem used,
  processes, OOM kills); Member page (hardware from `/1.0/resources`, load,
  memory, instances' CPU/memory, host NICs, LXD API and daemon); Storage (LXD pool
  usage per member, Ceph pool usage/throughput/IOPS, raw capacity); Networks
  (per-network traffic from instance NICs, host interfaces). Recorder now also
  captures `/1.0/resources` with serials/UUIDs blanked. Coverage: backend 99.8%,
  frontend 100% lines / 99.5% branches / 94.8% functions.
  Vitest upgraded 3 → 4.1.12 (2026-11-05), clearing the critical dev-tool
  advisories. Remaining: moderate `minimatch` ReDoS (GHSA-g3hv-75wg-m249) via
  typescript-eslint, lint-time only; fixed only in minimatch 11.0.1 (2026-10-27),
  which typescript-eslint doesn't accept yet. Revisit after 2026-11-10. Runtime
  deps: no advisories.
- **Phase 3a (foundations): built 2026-11-05.** Operation helper, audited
  changes (D42), `/api/events` websocket (D43), Operations and Warnings pages,
  member evacuate/restore (fixture-tested only, D41), project switcher (D44),
  confirm dialogs, action toasts, YAML editor. Live: sandbox project created, its
  events seen once each through `/api/events`; cross-origin websocket refused.
- **Phase 3b (instances): built 2026-11-05.** List filters (status/type/member/
  profile/project) and bulk start/stop/restart/delete; instance page tabs:
  overview graphs, configuration (form + YAML, D45), snapshots (take, restore,
  rename, delete, new instance from, publish, schedule), logs; actions: lifecycle,
  force stop, rename, copy, move (member/pool/live), publish, delete (D46).
  Live in `mcui-test`: created an Alpine container and ran start/freeze/unfreeze/
  restart, config update, snapshot create/rename/restore/delete, logs, copy from
  snapshot, rename, move to another member, publish, delete and force delete, all
  audited with operation ids. The sandbox keeps the Alpine image and a published
  `mcui-test-image` for 3f.
- **Phase 3c (create instance): built 2026-11-05.** `/instances/new` wizard:
  image picker (local, `images:`, `ubuntu:`; D47), project, member or `@group`,
  profiles, CPU/memory, root pool/size, NICs (managed networks, static IPv4),
  extra volume disks, cloud-init, security/boot, start; request preview. Live in
  `mcui-test`: created from a local image (with placement, root size, limits,
  cloud-init) and from `images:alpine/edge`.
- **Phase 3d (consoles): built 2026-11-05.** Terminal (exec, xterm.js 6.0.0),
  text console, VM graphical console (spice-html5 0.2.1, Ctrl+Alt+Del, full
  screen), console log view/clear; backend streams (D48). Live (Python websocket
  client standing in for the browser): exec on a container on another member,
  window resize, clean exit; force delete after exec + console now works (it
  failed before D48); long creates no longer misreported (D49).
  Text console confirmed by the owner 2026-11-11 on Ubuntu containers and VMs;
  the Alpine/Debian sandbox containers send nothing to their console even
  attached directly to LXD (an image trait, not an mcui bug). **Open:** **VGA not
  live-tested** (sandbox allows no VMs); xterm/SPICE in a real browser untested.
- **Phase 3e (file browser): built 2026-11-05.** Files tab: path box, breadcrumbs,
  typed listing with size/mode/owner/mtime, folders and symlinks navigable
  (follow), downloads, upload (multiple files), new folder, delete (D50).
- **Phase 3f (profiles, images, projects): built 2026-11-05.** Profiles list/
  detail (form + YAML, used-by links, copy, rename, delete), Images (aliases add/
  remove, edit description/auto-update/public, delete, import from `images:`/
  `ubuntu:`, upload a unified tarball), Projects list/detail (features on create,
  config YAML, rename, delete) (D51). Live in the sandbox: profile CRUD, image
  alias/edit/import/delete, project update.
- **Phase 3 is built.** What still needs the owner live (browser, VM, cluster-wide
  actions): `docs/dev/LIVE-TESTS.md`.
- **Phase 4a (networks): built 2026-11-11.** Network list (managed, with type summary and used-by; each member's own interfaces), detail (status, members, cluster-wide config YAML, per-member settings, state per member, allocations, DHCP leases, used-by links), create form for bridge/OVN/physical/macvlan with per-member parents, delete (D52). Live on the real cluster (D41 extension): created bridge `mcui-test-br` (10.254.254.1/24, no NAT, no IPv6) on all three members, state per member, edits incl. a per-member save (found and fixed: it blanked the description), a sandbox container attached, delete refused while in use, then everything deleted. OVN/physical create left to the owner (LIVE-TESTS N1–N3).
- **Phase 4b (ACLs, forwards): built 2026-11-11.** ACL list/detail (rule editor, rename, delete), ACL assignment and default actions on bridge/OVN network pages, forwards add/edit/delete with ports (D53). Live on the real cluster: ACL `mcui-test-acl` create/edit/attach to bridge `mcui-test-br`/rename and delete refused while in use; forwards from 192.0.2.10/.11 (with and without a member) create/edit/delete; all removed afterwards. Found live: bridge ACLs reject `@internal`/`@external` (help text updated).
- **Phase 4c (storage pools): built 2026-11-11.** Pool list on the Storage page, pool page (capacity per member, history, settings, per-member settings, used-by, delete), create form for zfs/lvm/btrfs/dir (per-member source/size, shared pool/VG names) and ceph/cephfs (D54). Live read-only on the real cluster (Ceph RBD and CephFS pools). **Pending:** local-pool create/edit/delete and fixtures on the throwaway LXD (`mcui-lxd` VM in `mcui-test`, LXD 5.21.3 being built from source because the snap store is unreachable from the owner's network).
- **Phase 4c live on the throwaway LXD (2026-11-11):** zfs/btrfs/lvm pools created through mcui with the per-member step (target `tl1`), a bad source refused and cleaned up, cluster-wide and per-member edits (a member save needs all its keys), delete refused while in use; fixtures recorded (`recorded-local`).
- **Phase 4d (volumes): built 2026-11-11.** Volume list/create (pool, member for local pools, content type, size), volume page (usage, resize, snapshot schedule, snapshots, attach/detach, rename, delete) (D55). Live: in `mcui-test` on Ceph RBD (create, resize + schedule, snapshots with expiry, rename, restore, attach to a container, delete refused while attached, detach, rename, delete) and on the throwaway LXD's zfs/lvm pools (with `target`). Found live and fixed: config PUTs dropped `volatile.*` keys; failed operations came back as 502s; snapshots were listed as volumes.
- **Phase 4a, more live (2026-11-11):** in the throwaway LXD, physical and macvlan networks with per-member parents (on dummy interfaces), parent change, missing parent refused; bridge leases and allocations for four containers.
- **Phase 4e (Ceph dashboard): built 2026-11-11.** `/ceph` page: health and checks, mons/mgr, OSD table, PG states, raw capacity, pools, history charts, busiest RBD images linked to instances/volumes (D56). Live against the real ceph-mgr: HEALTH_WARN (`MON_DISK_LOW`, `BLUESTORE_FREE_FRAGMENTATION`), 6 OSDs, 193 PGs active+clean; `lxd_remote` 86% used (47.6 GB available), osd.2 84% (near Ceph's 85% nearfull); RBD top mapped across projects.
- **Phase 4f (OVN view): built 2026-11-11.** `/ovn` page (linked from Networks): uplinks with router-address use, OVN networks with chassis, router address, forwards/LBs/peers, ACLs, allocations, and a problems list (D57). Live: 3 OVN networks on `UPLINK` (3 of 205 router addresses), chassis spread over the three members.
- **Phase 4 is built** (4a–4f). Owner live checks: `docs/dev/LIVE-TESTS.md` (N, S, E, O sections).
- **Phase 4g (hosts): built 2026-11-11** at the owner's request, bringing node_exporter (MO-12) forward from Phase 5: Overview Hosts table, node_exporter scrape/history, member-page host graphs, `mcui check` section, `docs/HOST-METRICS.md` (D58). Live (plain http, the Ubuntu package as installed): all three hosts scraped, 42 series kept per host of ~3,300 (sda/sdb only; dm-*, rbd* and their partitions left out; `/`, `/boot`, `/boot/efi`); the zfs module reports 1,920 bytes of ARC with no pool, so ARC under 1 MiB is hidden; recorded fixtures in `recorded-node`. Owner checks: LIVE-TESTS H1–H4.
- **README screenshots (2026-11-11):** `make screenshots` from the demo cluster (D59); `formatNumber` now prints whole numbers without decimals (Ceph object counts showed “2.00”).
- **Theme switch (2026-11-11):** Light / Dark / System in the top bar; charts follow it; all pages checked dark (D60).
- **Unlimited instances (2026-11-12):** the Hosts table's "N unlimited" opens a list of those instances with links to set limits (D61).
- **Root FS for Podman VMs (2026-11-12):** falls back to the largest real filesystem when "/" isn't reported, marked `*` (D62).
- **Production deploy (2026-11-12):** `make bundle` + `deploy/install.sh` + hardened systemd unit + built-in HTTPS; `docs/DEPLOY.md` (D63); install lifecycle verified in an Ubuntu 24.04 VM.
- **Container image (2026-11-12):** `make image`, Podman Quadlet (recommended, also on members) and Compose (not on members); DEPLOY.md §9 (D64).
- **Reverse proxies (2026-11-12):** DEPLOY.md §10 (NGINX Proxy Manager, Cosmos, Caddy, nginx); `public_url`, `forwarded_allow_ips` (D65).
- **Release workflow 2026-11-12 (D67):** tag `vX.Y.Z` → GHCR image (amd64+arm64, native runners) +
  GitHub Release with bundles; docs/dev/RELEASING.md. **Dry run passed 2026-11-12** (run
  43240796585): CI, both images natively (arm64 on an aarch64 runner, 97 s, `push=false`),
  four bundles. amd64 image also run-tested in a throwaway VM (health, uid 8843,
  healthcheck).
- **0.1.2 released 2026-11-12** (run 43262784553): the move to Ubuntu 26.04 (D72), called
  out in a headline from the annotated tag's message. `:latest` is on 26.04 (both
  architectures). `main` is now 0.1.3.dev0.
- **Ubuntu 26.04 2026-11-12 (D72):** py3.14 bundles, image on `ubuntu:26.04`; both
  verified in a 26.04 VM. The arm64 26.04 image is first built by the next edge run.
- **Release and edge notes list the commits since the previous/latest release**
  (`build_version.py changes`, version bumps left out; D67/D68).
- **0.1.1 released 2026-11-12** (run 43254431150): D69–D71 (table alignment, Hosts table
  fits 1280px, config fallback). `main` is now 0.1.2.dev0.
- **`mcui` finds `~/.config/mcui/config.toml` by itself 2026-11-12 (D71);** README dev
  instructions corrected.
- **Hosts table compacted to fit 1280px windows 2026-11-12 (D70).**
- **Table headers aligned with numeric columns 2026-11-12 (D69);** screenshots for the
  affected pages regenerated.
- **Edge channel 2026-11-12 (D68):** every push to `main` that passes CI publishes
  `:edge`, `:edge-<sha>` and the pre-release `edge` (bundles), version `X.Y.Z.devN`.
  First edge build passed on GitHub (run 43245626348, `05eefb0`, 0.1.1.dev2); the
  following push checks the update path (tag moved, bundles replaced).
- **0.1.0 released 2026-11-12** (run 43242283224): GitHub Release with the four bundles;
  `ghcr.io/moon127/microcloud-ui` `0.1.0`, `0.1`, `latest` (amd64 + arm64), public and
  pullable anonymously. `main` is now 0.1.1.dev0. Not yet done: *running* the arm64 image
  on an ARM host. 22.04 (py3.10) bundles now include `tomli`.
- **Git history scrubbed 2026-11-12 (D66):** no `Claude-Session:` trailers; commit-msg hook
  guards against them.
- **0.1.4 released 2026-11-12** (run 43292179897): the Phase 5 LXD 6.10 features (placement groups,
  image registries, OVN load balancers, multi-volume snapshots, child operations, forced evacuation)
  and the boot.mode fix. A first tag had to be deleted (the release commit failed a flaky test and
  the script tagged anyway; the version check stopped the run, nothing was published). `main` is
  now 0.1.5.dev0.
- **Phase 8a, alerts, 2026-11-27 (D91):** 15 rules, the engine and its table, the API, the
  bell/toasts/banner, the Alerts page (replacing Warnings) and Settings → Alerts. Live:
  every rule evaluated against the cluster without errors; real alerts (Ceph
  MON_DISK_LOW; `default/ubuntu-mirror-urc`'s root disk 93% → 95%, critical); a Chrome run
  with lowered thresholds (12 checks: toast on another page, banner, bell, acknowledge,
  project user scope, clearing into history); it found that LXD capitalises project
  state's `Limit`/`Usage` (fixed). The two-agent review found the network rule reading a
  field LXD doesn't send, and 20 smaller issues; all fixed with tests (D91), the network
  rules re-checked live (counting the cluster's real allocations). A VM test (nested
  2-member LXD cluster in RAM, MicroCeph on RAM loop OSDs; LIVE-TESTS) exercised the host,
  member, certificate and Ceph rules with default thresholds and found two bugs, fixed:
  an offline member's failed node_exporter scrape ("absent") cleared its host alerts
  instead of keeping them; and on a standalone LXD the collector asked for networks with
  `target=` ("Cluster member not found"), so member state never collected and
  `local_pool` kept stale alerts (it now finds nothing to report there). Two-agent review
  of those fixes: "absent" is unknown only while LXD says the member isn't online (else
  an uninstalled node_exporter kept alerts for ever); dropping `target` follows
  `server_clustered`, not a 404 (a just-removed member would have recorded another
  server's networks); the member page's hardware (`/1.0/resources`) had the same standalone
  `target` bug, fixed. Not done: the folder browser on a standalone LXD (speculative). Not live: host rules firing (node_exporter values were
  under their thresholds), certificates near expiry, members offline. Docs: ALERTS.md,
  CONFIGURATION.md `[alerts]`; shots `alerts`, `settings`.
- **Ceph monitors, 2026-11-28 (D92):** a Monitors section on the Ceph page (host, quorum,
  free space where the monitor keeps its data, from node_exporter), `MON_DISK_LOW`/`_CRIT`
  alerts naming the monitor, and Ceph alerts linking to their section. Live (read-only
  scrape through the new code): the real cluster's MON_DISK_LOW is one monitor at 19% free
  on `/` (the others 36–38%), all three matched to their members. The page itself was
  checked only with tests and the demo; the owner's server needs a restart to show it.
  Docs: CEPH-METRICS.md, ALERTS.md; shot `ceph`.
- **Ceph balance, 2026-11-28 (D93):** VAR, Reweight (when changed) and use by host on the
  OSD table, the full-copy note, the `ceph_pool` alert, balancer docs. Live figures read
  through the code (`lxd_remote` 85.7%: the new alert will warn on the owner's cluster);
  the page checked with tests and the demo. Suggested to the owner, theirs to run:
  `ceph config set mgr mgr/balancer/upmap_max_deviation 1` (osd.2 84% → about 78%).
- **Phase 8b, sending alerts out, step 1, 2026-11-28 (D94):** channels for Slack/Mattermost,
  Discord, Teams Workflows, Telegram (Find chat), ntfy and JSON webhooks; cluster channels
  on Settings, project channels on the project's page; batching, reminders, retries, a
  log, Send test and a failing-channel alert. Live: ntfy.sh only; the other services wait
  for the owner (LIVE-TESTS N1–N6).
- **Phase 8b step 2, email, 2026-11-28 (D95):** the `smtp` kind (STARTTLS, TLS or a plain
  relay; optional sign-in, required for project channels). Tested against a fake SMTP
  server in the tests (STARTTLS, TLS, sign-in, refusals, pinning, stalled handshakes,
  endless replies); **not sent to a real mail server**: LIVE-TESTS N7–N8 for the owner.
- **Edge 0.4.0.dev9 tested in VMs, 2026-11-28** (commit 4c77b2e, after a CI fix: Python
  3.12's smtplib sets the TLS name only in `__init__`): Ubuntu 24.04 py3.12 bundle and
  26.04 py3.14 bundle (install, health, sign-in, UI, headers, Settings API, an email
  channel's Send test delivered to a local SMTP sink with its HTML part, Send test
  throttled, sign-in throttling, clean stops, the TLS-symlink checks, uninstall), and the
  Podman 4.9 Quadlet image upgraded 0.3.5 -> edge (user kept, an email channel saved in
  the upgraded database, read-only root, clean stops). VMs and images deleted, limits
  restored.
- **Phase 8b step 3, email with OAuth2, 2026-11-28 (D96):** Microsoft 365 (client
  credentials), Google (sign in through the app), any token endpoint. Tested with
  fixtures and the fake SMTP server only; Microsoft and Google not tried (LIVE-TESTS
  N9–N10). The owner will roll up testing before the stable release.
- **Edge 0.4.0.dev10 tested in VMs, 2026-11-28** (commit a0a823a, D96): the same runs as
  dev9 plus the Google redirect URI, a Microsoft 365 email channel saved, one pointed at
  another mail server refused, and `/oauth/callback` served; 77 checks passed, none failed.
- **Edge 0.4.0.dev11 tested in VMs, 2026-11-28** (commit 8da0b86, D97): the same 77
  checks as dev10 on Ubuntu 24.04 (py3.12) and 26.04 (py3.14) bundles and the Podman
  upgrade 0.3.5 -> edge; all passed. VMs and images deleted, limits restored.
- **0.4.0 released 2026-11-28** (run 46133051437): alerts in the UI and sent out (D91,
  D94–D96), host paths and USB devices (D86–D90), the folder browser kept current (D97),
  Ceph monitors and balance (D92, D93). Released on the owner's call with limited live
  testing (ntfy.sh, email to a sink); the owner tests Telegram and the other services
  in use (LIVE-TESTS N1–N10, U1–U3), fixes in patch releases. `main` is 0.4.1.dev0.
  **Owner live, 2026-11-28:** N3 Telegram passed (a BotFather bot; a break-glass sign-in's
  critical alert arrived); an authenticator app set up on the break-glass account (T1, in
  part). Owner's feedback: Your account now lists **Your sign-in methods** (app, keys,
  recovery codes) with each one's actions, so several at once is plain (reviewed by two
  agents: Cancel no longer closes recovery codes unseen, one step at a time, distinct
  Remove names, stale labels in the docs). **The instance's name (D100)** built the
  same day on the owner's go: Settings → General, in every message sent out, the header,
  sign-in page, tab title and new authenticator entries. Owner live the same day: a named
  instance's break-glass alert arrived in Telegram with the name, as intended. Then, on
  the owner's call after review, Telegram's first line carries the name with the severity
  (one line, for phone previews), and a batch of only clearances shows ✅, not ⚠️; titles
  shrink with the room left and an overlong link is dropped, so escaping can't push a
  Telegram message past its limit (an old gap the review found; last resort: the headline).
- **Experimental features set up 2026-11-28 (D101):** the switch, the two lists, mounting,
  separately versioned tables, dropping withdrawn tables, `scripts/experimental.py`, the
  lint and import checks, CI job `without-experimental`, `docs/dev/EXPERIMENTAL.md`. First
  feature: **k3s** (D102, `docs/KUBERNETES.md`), agreed with the owner's answers;
  K1 (clusters) under way. **Live spike 2026-11-28** in `mcui-test` (one node, then removed
  with its image, volumes, DevLXD identity and group; limits restored): k3s, the LXD CSI
  driver through k3s's Helm controller, Ceph RBD and CephFS claims all work. Needed
  `migration.stateful=false` on nodes, and `restricted.virtual-machines.lowlevel=allow`
  to get past an LXD bug in the volatile-key check (safe only in unrestricted projects).
  The test network's DNS goes silent for 20–30 s at a time (Docker Hub pulls fail).
  Owner named test uplink addresses for load balancers; unrestricted projects only, for
  now; node DNS option agreed; the LXD bug is drafted, filing left to the owner.
  **K1 built 2026-11-28:** `mcui/experimental/k3s/` (nodes, ops, service, api) and
  `frontend/src/experimental/k3s/` (clusters list, cluster page and create form). Live: the
  app's own create and delete jobs against `mcui-test` (one node, an API load balancer on
  an owner-named address, node DNS): ready in 4 min 19 s, the API reached through the load
  balancer from the Mac with the kubeconfig, everything removed (image deleted by hand;
  limits restored). The removal script tried on a copy: stripped, lint and tests pass.
  Only cluster admins can make one for now (D81 meets the unrestricted-only rule).
  **K1 review (two agents) changed:** an IPv6 scope ID ("fe80::1%…") carried shell into
  the DNS script, run as root in each node: addresses now refuse scope IDs and are
  shell-quoted; a restricted project with `restricted.*.lowlevel=allow` is read-only for
  project users (core D81 check: a cluster's key mustn't become a host escape if the
  project is later restricted), and restricted is checked again just before the key is
  set; delete removes only the volumes of the cluster's own PersistentVolumes (asked of
  the cluster first; kept and audited if it can't say) and only the VMs it made, by name
  (a `user.*` tag can be set by any project editor); a project must have its own storage
  volumes; VMs made together are all waited for before a failure is recorded; exec
  output is streamed with a cap; the create options need manage (they tell of
  cluster-wide pools); a racing second create is a 409; the CSI token file is removed
  on failure too; the node DNS reaches pods (k3s `resolv-conf` with those servers only);
  the binary for the VM's architecture (amd64, arm64); k3s's systemd unit written by the
  app instead of running `install.sh` from a tag; the kubeconfig brackets an IPv6
  address; the cluster page polls every 4 s only while something happens (30 s else)
  and never shows the previous project's cluster; a custom size starts from Small; 422s
  say which field (core `api()`); delete keeps volumes by default in the API too; a
  vacuous framework test fixed; docs worded to match (supply chain, the project key).
  **Load balancer address pools (2026-11-29, owner):** a cluster admin gives each uplink
  pools (a subnet or range, for Kubernetes APIs or Services, shared or one project's);
  each must be inside `ipv4.routes` (LXD's rule for load balancers), clear of
  `ipv4.ovn.ranges`, the gateway and other pools, and outside the uplink's subnet only
  with BGP peers (LXD advertises load balancer addresses). A cluster's API takes the first
  address LXD doesn't count as in use (allocations as networks, OVN routers' uplink and
  SNAT addresses, NICs' external routes), own pools first, one pick at a time, retried on
  LXD's "overlaps" refusal. Not LXD's `0.0.0.0` pick (random in a broad `ipv4.routes`),
  not the OVN range (its allocator ignores load balancers). Tables: `exp_k3s_pools` and
  `exp_k3s_clusters.lb_address` (step 2), so delete removes only a load balancer the
  cluster made. **Reviewed (two agents):** the routes check; whole networks in use, not
  single addresses; the pick lock; the load balancer recorded before LXD answers and
  cleared on refusal; the create form working when a pick fails, and only cluster admins
  shown the next address; the form's default following the network, typing (not focus)
  choosing a typed address; pools of a gone or unreadable uplink listed; delete of an
  unknown pool a 404, not audited. Live: an API on a BGP pool (172.20.203.0/28).
  **K2 built (2026-11-29):** upgrades. The release channels are read by the service
  (hourly; five minutes after a failure); a ready cluster is offered its minor's newest
  and the next minor's newest, never skipping one. An upgrade (project and cluster
  admins, audited `k3s.upgrade`; for now cluster admins, D81): an etcd snapshot on the
  first node (k3s names it `mcui-before-<version>-<node>-<time>`; the note gives it), then
  each node in turn: drain (three nodes), the checked binary and a restart, Ready on the
  new version, uncordon. It stops at the first node that doesn't come back, leaving the
  cluster ready and saying where; until all are on it only that version is offered
  (`upgrade_to`, table step 3), and none older than a node runs. Delete is refused while
  one runs; a restart during one says so. **Reviewed (two agents):** no downgrade after a
  partial upgrade (both found it); a drained node always uncordoned, and done ones on a
  rerun; the checks and the start with no await between (two upgrades, or one and a
  delete, could run at once); anything unexpected leaves the cluster ready, not failed;
  the channels asked one at a time and in the background, backing off on an empty or
  non-200 answer; a failed snapshot says nothing changed; the snapshot's real file name;
  the API and kubeconfig shown during an upgrade; docs on who may upgrade and on drain.
  **Live:** a one-node cluster v1.36.6 to v1.37.2 in 30 s, its volume's data, the CSI
  driver and the kubeconfig fine after. Three nodes (owner, 2026-11-29; limits raised
  and restored): ready in 4 min across the three members, then the rolling upgrade in
  2 min 12 s: each drained, upgraded and uncordoned; an app with a Ceph volume moved
  between nodes and kept its data; none left unschedulable; the API through the load
  balancer answered 63 of 66 polls (6 s of refusals while the first node restarted:
  LXD's OVN load balancers have no health checks). That run found two bugs, fixed:
  parallel creates of the first VMs raced LXD's image pull ("UNIQUE constraint failed:
  images…"), so the first VM is made alone; and deleting a cluster whose VMs' agents
  weren't up failed listing volumes, so it now keeps them (as when it can't list them).
  osd.2 went 82.4% to 84.4% and back to 83.7%. Reviewed (two agents): a create is tried once more on
  LXD's image race (another create elsewhere pulling the same image); volumes listed
  from any node that answers before they're kept. Open (from before, low): a VM create
  that outlives its 30-minute operation limit can finish after the cluster is deleted,
  untracked. Not yet: the
  info alert (alerts have no info level; a core change, to agree), restoring a snapshot
  (by hand). **Since (2026-11-29, owner):** the info alert, on the new info level (D103);
  each node taken out of the API's load balancer while it restarts (the 6 s gap); live
  again on three nodes: 75 of 76 polls answered, the one miss a 5 s read timeout during
  a drain, no refused connections (osd.2 peaked at 85.3%, back to 83.9%). The apps UI
  (K3) next. **K3 planned (owner, 2026-11-29):** K3a apps and stacks, K3b edit/images/YAML,
  K3c Compose import (D102 "Apps").
  **K3a built (2026-11-29):** `kube.py` (a client of our own: kubeconfig read directly,
  TLS pinned to the cluster's CA with its admin certificate, server-side apply, capped
  reads, logs and follow), `apps.py` (the form as objects: namespace with Pod Security
  baseline, Deployment, Service by the app's name, Secret, claim; the form in an
  annotation), `stacks.py` (deploy only into stacks it made; others' apps read-only;
  secret values merge-patched, never read back), `apps_api.py`; frontend: the Apps
  section, Deploy an app, the app's page with logs and follow. A CI job runs k3s on the
  runner for `test_k3s_real.py` (Pod Security refusing a privileged pod included).
  **Reviewed (two agents):** deleting a stack with claims (kept volumes) only when asked,
  after a confirmation naming them (the namespace takes its PVCs and their LXD volumes);
  logs and app pages for an app's own pods only, never the system namespaces; app names
  at most 40 (pods' names whole, `-env`/`-data` names valid); Namespace and Deployment
  created, not applied (two at once can't both win; someone else's namespace never
  taken over); a Terminating stack refused; at most five followed logs per cluster (the
  client's pool); network errors in a follow said in the log; an over-large answer a
  413, not "unreachable", and a long log's tail kept; Kubernetes' 400/404 kept; old API
  clients closed; CPU and memory amounts apart; the deploy form: stack secrets for a new
  stack, Enter sets a secret (never deploys), another app's `name:port` (apps with a
  port only), Scale refuses an empty number; the CI script reads the k3s version from
  source. **Live:** a one-node cluster, PostgreSQL on a ceph volume with its password
  from a stack secret, an app reaching it as `db` ("connected to db"), restart, scale to
  2, db's scale to 2 refused, deletes; everything removed. Follow only fixture-tested
  (the db printed nothing new in its window).
  **K3b built (2026-11-29):** Edit (the same form; server-side apply by one field
  manager, objects created by it too, so what the form drops goes), Update image, Pull
  again (a restart; pull policy by the tag: latest or none always), config files (a
  ConfigMap, subPath mounts), an existing claim, a private registry (a dockerconfigjson
  pull secret, write-only), YAML (shown to readers; applied by cluster admins only).
  Secret values: empty keeps, a new one needs one. A volume grows, never shrinks or
  changes class; taken out, kept. StatefulSets moved to K5 (a one-replica ceph app
  covers a database).
  **Reviewed (two agents):** the create's field ownership (an "Update" entry that kept
  every field an edit dropped) taken over by `adopt` (the managedFields rewritten, as
  kubectl's csaupgrade), K3a apps migrated on their first edit; scale through the form
  (an edit or image kept the count); a pod-template stamp and files hash, so a new
  secret value or file content restarts pods; every check before any write, a deploy's
  Deployment created first with no pods and removed if refused, an edit's removals only
  after its apply; existing claims: free ones only, one app per claim, the claim's own
  class; a new registry host needs credentials, half a pair refused; files at most
  96 KiB (the form's annotation); a file at the volume's path refused; YAML for
  managers only, its resourceVersion kept (a stale apply refused); the app's own claim
  deleted with it whatever the form names; frontend: a re-ticked volume restores the
  app's, a secret switched back stays set, notes once, docs (files not secret, Pod
  Security and YAML). Edit semantics are checked against a real k3s in CI.
  **K3c built (2026-11-29):** Compose import. `compose.py` (PyYAML, declared, marked)
  turns a file's services into deploy forms with notes and refusals, ordered by
  `depends_on`; `POST .../compose` reads only (manage); the import page checks each
  (variables made secret, volume size, config files' contents) and deploys them in order
  into a stack. Health checks aren't imported (owner: liveness restarts a busy app).
  **Reviewed (two agents):** an alias bomb (431 bytes, minutes of CPU on the event loop:
  aliases are shared, our str() expanded them) refused by a bounded walk, and the read
  in a thread; deep nesting a 400; every field's shape coerced or the service refused
  with a reason (never a 500); names numbered on collision, `stack-secrets` renamed;
  secret-looking variables pre-ticked Secret, unset ones required; project directories
  a volume, `../` and `.env` files config files; image interpolated before its check;
  memory via bytes (0: no limit; a 4 Mi floor), CPU finite and positive; the page: an
  unticked service's fields disabled, a problem list, one run at a time, the stack locked
  once something's deployed, the count of what's left.
  **After the owner's first runs (2026-11-29):** Nextcloud's three apps failed once with
  "the server rejected our request due to an error in our request": right after a
  create, the controller changes the Deployment and the guarded take-over of its fields
  (adopt) is refused; adopt now reads again and retries (5), and a deploy that's done
  never fails on it (logged; the first edit takes them over). A stack with apps can be
  deleted with them, when asked (`with_apps`; the owner found one at a time a chore).
  Reviewed (two agents): adopt tries again only when the object changed in between
  (409/422, with a short back-off), a 422's real reason (its causes) is shown, and an
  edit's take-over is as lenient as a deploy's; one **Delete a stack…** with a chooser,
  what goes fixed when chosen (apps not ours marked), a stack being deleted shown so and
  the stacks polled; the live k3s test keeps a single app's delete.
  **K4a built (2026-11-29):** MicroCloud addresses for Services. `lbs.py`: a controller in
  the app (not the cluster: LXD's credentials stay here; owner, 2026-11-29: traffic never
  needs the app, only changes do), started and stopped with it (a generic `start`/`aclose`
  hook for experimental features in `Services`). Each pass, per ready or upgrading
  cluster (every 15 s, at once after a deploy or edit, and around an upgrade's drain):
  LoadBalancer Services (not `kube-system`, not another `loadBalancerClass`), Ready
  uncordoned nodes, and the network's load balancers tagged `user.mcui.k3s.cluster`; one
  per Service on its asked-for address (annotation `microcloud-ui/address` or
  `loadBalancerIP`, inside a services pool the project may use) or the next free one,
  a backend per node and port to its NodePort, the address into the Service's status;
  updated only when it differs; removed only when the Services were listed and it's
  gone. Apps: a port ticked "On a MicroCloud address" goes on `<app>-public` (type
  LoadBalancer) beside the ClusterIP Service; the form's address; the app's page "Reached
  at"; the cluster page's Addresses. Compose: published ports start ticked.
  Live (mcui-test, one node, services pool 172.20.203.0/28 for the run): an app's port
  on the next free address and a kubectl Service on an asked-for one both answered from
  the LAN over BGP; deleting them removed their load balancers; a cluster delete removed
  the one left. Reviewed (two agents): `-public` names refused and never taken over or
  deleted when not the app's; a pass hands off a cluster being deleted and remove_all
  takes its lock (and a gone network has none); stale load balancers go before new ones
  are made; a move makes the new one first and keeps the old on failure;
  `externalTrafficPolicy: Local` to the nodes with ready pods (EndpointSlices); IPv6-only
  and NodePort-less Services said; 32 per cluster; the loop clears its wake before a pass
  and never dies quietly; the next free address cached 30 s, the page polls every 30 s;
  an asked-for address checked at deploy (and no leading zeros); Compose `expose` keeps
  its protocol; the edit form's address wording, "Namespace", one hint.
  **K4b built (2026-11-29):** web addresses and certificates. `web.py`: a cluster's web
  address is k3s's Traefik (kube-system) given a services-pool address by the controller
  once switched on (`web`, `web_address`, `ca_domain` columns); cert-manager v1.21.3 as a
  k3s HelmChart (no exec); a self-signed issuer, a CA with an X.509 name constraint to the
  domain, a CA issuer, a wildcard for the domain as Traefik's default TLSStore; a redirect
  Middleware. Applied in the controller's pass when the settings change and until in
  place ("installing", "waiting for cert-manager to start"). Apps: a port's host name
  becomes an Ingress `<app>.web` (dots: never an app's name) on websecure with the CA's
  issuer or an uploaded `<app>-tls` (write-only, PEM checked), plus `<app>.redirect` on
  web; plain http without. The CA's certificate is downloadable. Live (mcui-test, one
  node, lab.internal): cert-manager up in ~35 s; the CA's name constraint as asked; https
  by name verified with the CA, http redirected, plain http, an uploaded certificate
  served by SNI, the wildcard for any other name. **Found live:** cert-manager's CA
  issuer signs names outside the constraint (bank.example.com was issued); clients
  refuse them (OpenSSL: "permitted subtree violation" class failure), so the protection
  is on the clients, as documented; the API refuses an app's host outside the domain.
  Reviewed (two agents): the CA also excludes every IP address (a DNS constraint leaves
  them open); a registry dropped with a certificate change cleans up both (an if/elif
  slip); cert-manager's Certificate deleted before an upload is written (else it issues
  over it); a new CA domain refused while apps use the CA; uploaded certificates parsed
  (key matches, in date); a host name one app's in the cluster; edits save with the web
  off; a Service whose load balancer goes has its status address cleared; the web objects
  applied again every 10 min; the CA's download only once it's made; host and domain
  rules aligned (labels of 63, no all-digit last label); one addresses fetch.
  **K4c built (2026-11-29, after 0.5.2):** network pools. A pool may be inside an OVN
  network's own subnet (`network`, `net_project` columns; '' for uplink pools): clear of
  its DHCP ranges (a network whose DHCP hands out the whole subnet can't have one), its
  router address, network and broadcast. `next_address` takes a routed network's own
  pools first (the project's, then shared), then the uplink's; a NAT'd network's are
  skipped and said. `in_pool` accepts them. The Kubernetes page lists OVN networks with
  their pools ("Inside OVN networks", one editor for both kinds). Live: a temporary
  routed `mcui-test-routed` (172.20.250.0/24, DHCP .100-.199) in default; a cluster on it
  took its API on .10 and an app's address on .20, both reached from the LAN; a pool
  overlapping DHCP refused; network deleted after. Reviewed (two agents): ranges required
  even with DHCP off (OVN's allocator uses the whole subnet bar them); stopped
  instances' fixed NIC addresses counted as used; a gone network's pools listed to
  delete; an asked-for address refused when its pool no longer fits; "N pools no longer
  fit" said; a project's pool refused when its clusters can't see the network; the page
  shows a full editor only where a pool can go (the rest on one line, with why), "no NAT"
  not "routed", an example address from the server, headings, an empty state; the real
  range out of the guide.
  **K4b-2 built (2026-11-29/30, after 0.5.2):** Let's Encrypt. The cluster's settings
  (TABLES step 6: acme_email, acme_server staging|production, acme_http, dns_server,
  dns_zone, dns_key_name, dns_key_alg, dns_key_secret a secret column): one ClusterIssuer
  `mcui-letsencrypt` with a DNS-01 RFC2136 solver for names in the zone (TSIG secret as
  `cert-manager/mcui-rfc2136`) and an HTTP-01 solver through Traefik for the rest;
  cert-manager installed for it even without a CA. An app's HTTPS "letsencrypt" (its
  Ingress annotated with the issuer); a host neither in the zone nor HTTP-01-able is
  refused at deploy. The cluster page says the account's state (looked at each pass until
  ready); the app's page its certificate's most telling reason (a challenge's, an
  order's, the certificate's; the account's when that's the cause). Live (mcui-test):
  cert-manager took the issuer with both solvers; Let's Encrypt staging's refusal of a
  test email domain shown as the account's state. Not testable here: real issuance
  (needs the owner's public name and port forward, and their bind9 zone): LIVE-TESTS
  K15-K17, with bind9 steps in the guide.
  Reviewed (two agents): the bind9 policy (a `*` mid-name isn't a BIND pattern) now
  `zonesub TXT` in a zone of its own, named-checkconf and rndc reload, the key file not
  world-readable, nsupdate -k; cert-manager's DNS-01 self-check asks the DNS server
  given (chart extraArgs); HTTP-01's self-check needs hairpin or split DNS (said);
  switching to production reissues Let's Encrypt certificates (their Secrets deleted);
  switching off removes the TSIG Secret and the issuer; the email optional (on = a way
  to prove names); IPv6 DNS servers, ports, upper case, key names with `_`, secrets as
  pasted; the CA's download with DNS-01 on (the key hashed the same both ways); the
  certificate's reason by ownership and newest, never failing the page; only the
  account re-read while refused; progress as status not alert; no "wildcards" promised.
  **Live with the owner (2026-11-30):** K15 HTTP-01 staging (a public name, a forward to
  the web address; hairpin worked), K17 production (a trusted certificate within 1.5
  min of the switch, the staging one replaced at once), K16 DNS-01 through the owner's
  bind9 (a trusted certificate for a name with no A record and no port open; the TXT
  record written and removed).
  **K4b-3 built (2026-11-30, owner's go-ahead):** the MicroCloud's zone for clusters'
  DNS-01 (exp_k3s_dns: server, zone, algorithm; cluster admins): a cluster on it gets
  `<cluster>.<zone>` and a TSIG key the app makes (256 bits), kept on re-save; its bind9
  lines (key, and `grant <key> subdomain <cluster>.<zone> TXT`) for cluster admins,
  audited (`k3s.dns.key`). A Let's Encrypt wildcard for the cluster's DNS-01 zone as
  Traefik's default (the CA's again when off); an app's HTTPS "default" (Traefik's
  default certificate, names one level under it). Live: `*.k1.<zone>` issued with the
  cluster's own key after the owner added its lines; an app on it served with no
  certificate of its own; other names kept theirs.
  Reviewed (two agents): a new key gets a new name (`k3s-<cluster>-<6 hex>`) so an old
  grant left in bind9 never fits it, and its lines say to remove the earlier one; keys
  made are audited with the one they replace; a new algorithm makes a new key; the
  lines' parent zone from the cluster's own; no zone of your own inside the
  MicroCloud's; a made key never carried over to a key of yours; a shared cluster kept
  when the MicroCloud's zone is cleared; Traefik's default stays the CA's until the
  Let's Encrypt wildcard exists ("waiting for the wildcard certificate"); with neither,
  the TLSStore and the old wildcard go; what the default covers can't change while
  apps use it (`on_default`); the page's default line from `default_zone`, the deploy
  form's wildcard option named by its zone (disabled without one), the bind9 lines
  cleared when editing, the shot taller.
  **Owner's first use (2026-11-30):** a key-name typo, then updates sent to the parent
  zone (a router resolver answering DNS from the LAN with a stale "no such zone" for the
  new zone), each found only with kubectl and bind's log. Owner: better UX when stuck.
  **K4b-4 built (2026-11-30):** `certs.py`: every certificate with its most telling
  reason and a hint table (key, policy and zone, reachability, propagation and caching,
  Let's Encrypt's limits and refusals); Retry now (a certificate's challenges with their
  finalizers, orders and requests deleted, then the Certificate, made again by its
  Ingress or the app at once, no back-off), done for Let's Encrypt's stuck certificates
  when the DNS-01 settings change; `dnscheck.py` (dnspython; since replaced by `dnstest.py`): Test the
  key (the zone the server answers for, a signed TXT add and remove), found live that
  bind answers an unaccepted key unsigned; apps on the wildcard show its state; the
  wildcard wait shown without a CA domain; the guide's stuck table and LAN-address
  advice. The owner's test cluster in mcui-test torn down (VM, image, volumes, load
  balancers, identity; limits restored).
  Reviewed (two agents): stuck certificates restart in the pass once the new issuer is
  applied (`dns_sig`), not in set_acme, where an Ingress's certificate made again at
  once would order against the old issuer; Retry only for certificates something makes
  again (an Ingress owner, or the app's wildcard), never one made by hand; hints by
  challenge (HTTP-01's "connection refused" is port 80's; DNS rcodes matched as words);
  Test the key resolves a host name first, says a test record left behind by name, and
  is audited; a 404 on a finalizer patch tolerated; dnspython >=2.6.1; the panel wraps
  its reasons, one status line not an alert per row, retry buttons named, the key's test
  result cleared on editing, the app page's hint after the account's message and a link
  for managers.
  **Test the key moved into the cluster (2026-11-30, owner's go-ahead):** run from the
  owner's Mac (the app's host) it failed with a key cert-manager used successfully: the
  Mac's DNS goes through the router, which answered in bind's place (unsigned). Now
  `dnstest.py`: a pod in kube-system (`ubuntu:24.04`, bind9-dnsutils installed at start,
  no service account token) with the key in a Secret, dig for the zone, nsupdate add and
  remove; both deleted afterwards. dnspython and `dnscheck.py` removed (no longer
  used). Live (mcui-test, throwaway cluster): 37 s, zone found, the owner's bind
  answered `NOTAUTH(BADKEY)` for a key it no longer has; nothing left behind.
  Reviewed (two agents): the route's cluster errors a 4xx (`_do`), not a 500; the key's
  Secret deleted first and the clean-up shielded from a cancelled request, leftovers
  swept (label `mcui/dns-test`) before the next test; dig's own errors kept (an
  unreachable server said as such, not "no zone"); 80 s, under a proxy's 90 s, the pod's
  deadline after it and DeadlineExceeded said; CreateContainerConfigError said at once;
  no privilege escalation, RuntimeDefault seccomp; steps named before the first (no
  dangling sentence); the run label plain, its wait in the progress line. Live again: the
  throwaway cluster on the owner's network timed out reaching their bind (an hour after
  it had answered), now reported as "can't be reached from the cluster".
- **K5a built (2026-11-30, owner: "go go go"): StatefulSets and local storage.** An app
  can be a StatefulSet (the deploy form's **A volume for each replica**): a claim per
  replica from a template (`data-<app>-<n>`), a headless `<app>-peers` Service for the
  replicas' own names and a plain `<app>` Service to ready ones, spread evenly over the
  nodes (required on `local`, preferred on Ceph), claims kept on scale-down and deleted
  with the app only when asked; its kind and volume size or class fixed once made
  (`_find`/`_path_of` give every app action either kind; YAML takes either, never a
  kind change). A `local` StorageClass on a local LXD pool (ZFS, LVM, btrfs, dir; Ceph
  refused) through the same CSI driver, set on the cluster's page by cluster admins
  (`PUT`/`GET cluster/storage`, `local_pool` column); offered in the form only when
  set; deploying on it refused otherwise. Cluster delete now removes local pools'
  `csi-` volumes too (by member, `target=`). Owner's cloud has no local pool: `local`
  is fixture-tested only (LIVE-TESTS K20).
  Reviewed (two agents): a StatefulSet's claims (scaled-down ones too) count as used,
  never offered to another app; `<app>` no longer headless with not-ready addresses
  (Traefik and clients reached starting replicas), names on `<app>-peers`; another
  pool remakes the class (a StorageClass's parameters are immutable), refused while
  claims or StatefulSets' templates use it, and a `local` class made otherwise is never
  touched; the app page's events include replica pods and claims (`app-<n>`,
  `data-app-<n>`), its claim names, scale limit and delete text right for
  StatefulSets; editing one can't untick or resize its volume; evacuation said as it
  is (the node with a local volume is stopped, not moved); local volumes deleted with
  the cluster.
  Live (mcui-test, two throwaway clusters, cleaned up, limits restored): three nodes,
  three replicas on `ceph`, one per node, each claim bound with its own data, `pg-0`
  resolved from `pg-1`; scaled to 2 and back, the third claim kept and its data back;
  an image update rolled one by one (re-applying the claim template is accepted); the
  pool `remote` refused for `local`; deleted with its volumes, LXD volumes gone. Then,
  on the reworked Services: `pg` a ClusterIP, `pg-peers` headless; edit, image, scale,
  restart and the YAML round trip all applied; the page's events include the replicas'
  pods and claims.
- **K5b built (2026-11-30, owner: "go for it"): the Volumes page.** `storage.py`:
  every claim outside Kubernetes' own namespaces (size, growing or its error, class,
  apps using it, scaled to none too, its LXD volume), snapshots (VolumeSnapshots in the
  app's class `lxd`, made on first use), grow, snapshot, restore to a new claim, delete
  a snapshot or an unused claim; changes only in the app's stacks, audited
  (`k3s.storage.*`). An app's edit never asks for less than its claim has; growing an
  app's own claim updates its form. StatefulSet apps linked from the apps list (K5a
  slip).
  Reviewed (two agents): the driver gives no `restoreSize` (live: 0), so a restore
  asked 1 GiB and never provisioned: the source's size, class and access are kept on
  the snapshot when taken, and restore asks for at least that (refused when neither it
  nor the source says); deleting a claim refused while it has snapshots (LXD deletes
  them with the volume), an app deleted without its volume deletes its claims'
  snapshots first; a snapshot isn't deleted while a claim restored from it is unbound
  (the copy is made on first use); grow only on bound claims, a failed grow said and
  retried above its capacity; snapshots only for LXD CSI classes, the `lxd` class
  checked; snapshots marked ours or not and "being deleted"; "used by" includes apps
  scaled to none; quantities with exponents and `m`.
  Live (mcui-test, throwaway one-node clusters, cleaned up, limits restored): grown 1 to
  3 GiB online (df in the pod, the LXD volume 3 GiB), the app's form then 3 and its edit
  kept it; a snapshot ready in 2 s as LXD `snapshot-<uuid>`, restore size 0 from the
  driver (so the first build's restore never provisioned, as the review said); fixed,
  the restored claim held the snapshot's data while the original had moved on; in-use
  and has-snapshots deletes refused; deleting a snapshot removed its LXD snapshot; an
  app deleted without its volume took its claim, snapshots and LXD volume (about 45 s:
  the pod's grace period, then detach).
- **K5c part 1 built (2026-11-30, owner: "do some implementation"): network shares.**
  `shares.py`: an NFS export or SMB share as a claim in a stack (Volumes page, cluster
  admins): the CSI driver's HelmChart from its release tag on first use, a static `Retain`
  PersistentVolume (hashed name) bound to a claim labelled `mcui/share`, SMB credentials
  in a Secret (created, never applied over another), mount options for NFS's version and
  SMB's uid/gid, read-only by default. Several apps per share (checked against the volume,
  not just the label); never grown or snapshotted; deleting (cluster admins, as deleting a
  stack holding one) removes only Kubernetes' objects. The app page says an app's volume
  is a share; the Volumes page says when a share's driver isn't registered yet.
  Reviewed (two agents): stack deletes take their shares' volumes; a half-made share is
  rolled back; deletes idempotent by the claim's own volume; volume names can't collide;
  a forged label isn't a share; credentials patched in place (made again if removed);
  passwords with edge spaces refused (the driver trims them); loopback, link-local and
  multicast servers refused; charts by URL from the release tag (the index links to
  master); re-adding while the old volume goes said so.
  Live (mcui-test, a throwaway Ubuntu file server with NFS and Samba, cleaned up): both
  drivers running 40 s after the first share; an NFS export read-only by two apps
  (writes refused), an SMB share read-write (uid 1000, the write on the server), a
  folder in a share, a password with a comma; deletes left the server's files. Found:
  new credentials apply only when a node mounts the share again (a restart joins the
  existing mount), said in the guide and the dialog.
- **K5d-K5g live (2026-12-06/07, owner: test g "with a small size cluster"):** mcui-test,
  throwaway one-node small clusters on `legacy-infra` (API on its agreed address),
  limits raised then restored, OSDs watched (osd.2 85.2% to 84.9%), everything deleted.
  K5d: a scheduled job's Run now succeeded in 10 s (marked by hand, its log read), paused
  (`suspend: true`); a failing job with one retry failed with BackoffLimitExceeded and two
  pods; Run again and an edit made it again; image checks found nginx 1.26 → 1.31 and
  alpine 3.21 → 3.25 (Docker Hub), an info alert. K5e: podinfo's versions from its
  index, installed into a new stack (deployed in 6 s), upgraded to revision 2 (two pods),
  uninstalled; the cluster's own releases (traefik, traefik-crd, gateway-api-crd,
  lxd-csi-driver) listed, not ours. K5f: a viewer's kubeconfig read pods in the stack
  (200), not Secrets, kube-system or nodes (403); an admin's read nodes and kube-system
  Secrets; revoked, the viewer's got 401 within 10 s. K5g: a worker joined Ready, nginx
  ran on both nodes, removal drained it and deleted its VM, nginx ready throughout.
  Found and fixed live: a new worker joined the server's pod-network address (10.42.0.1,
  cni0's: the node's address was the first interface's; now eth0's, never k3s's), and
  k3s 1.37's HelmChart status has no jobName (its Job found as `helm-install-<name>`,
  only one the chart owns, in kube-system; release names at most 50 so it fits a label).
  Both fixes reviewed by two agents (the 50 and the owner check came from it).
  Not live: one server to three (three VMs: Ceph headroom), a worker upgraded (LIVE-TESTS
  K28), browsers' downloads (K27).
- **K5k and K5l built (2026-12-07, owner: "implement the cluster restore etcd feature,
  and add kubernetes own view of capacity. And ideally sorting the issue with app events
  visibility"):** Room for pods (requests and limits against allocatable, pods that can't
  be placed); an app's events by ownership (the Status item "events from another app in
  the same stack" is fixed); etcd snapshots listed, taken now, and restored (one server
  or three, the others joining again). Reviewed by two agents; the review changed: a
  restore brought back kubeconfig accounts revoked since, with their UIDs, so old tokens
  (cluster-admin too) worked again (now reconciled with the app's records as soon as the
  API answers; the tests also showed the apps' API gate refused the restore's own calls);
  servers 2 and 3 were waited for on a restored, stale Ready and joined together (now
  `systemctl is-active`, one at a time); workers weren't restarted (a kubelet unknown to
  the snapshot stayed out) and a worker made again since was refused its node password;
  a node joined by hand was deleted; unplaceable pods were named outside the app's
  stacks (cert-manager, kubectl's); an app's own Service, Ingress and claim events were
  lost; pod-level resources ignored; pods listed in one body; a snapshot being taken
  could be cut by a restore; the dialog named the wrong first server. Left: a stopped
  server VM blocks a restore (start it first); shares' Kubernetes objects aren't
  re-applied after a restore (said). **Live (2026-12-07, mcui-test, a one-node small
  cluster, cleaned up, limits restored; osd.2 84.0% to 84.7%):** room for pods matched
  `kubectl describe node` (200m CPU, 140Mi requested, 170Mi limits); an app asking 64Gi
  listed at once with the scheduler's reason; `api`'s page showed none of `api-2`'s
  events; a manual snapshot, `api` deleted and `after` deployed, restored in 26 s: `api`
  back and running, `after` and its pod gone, the node Ready, k3s's old data kept as
  `etcd-old-<time>`. Not live: three servers (K30, Ceph headroom), a worker through a
  restore, revoked accounts through a restore (fixture-tested).
- **K5j built (2026-12-07, owner: "add to kubernetes cluster page some info on resource
  utilisation of the VMs"):** the nodes table shows each VM's CPU, memory and root disk
  use (latest figures, meters) and links its VM's page; **Graphs** draws the three per
  node over a range. From the instance metrics the app already keeps, plus a stored root
  filesystem series per instance (D62's fallback). Reviewed by two agents: the root
  filesystem could vanish behind a pod's subPath bind mount (now the stored fallback);
  grouped metric queries summed two samples of one series in a 15 s bucket (doubled
  values on every grouped graph, fixed in the store); a stopped VM showed its last
  figures; the closed graphs queried anyway; errors looked like "no data"; a demo line
  wasn't removable with the feature. Left: a VM moved between members can show doubled
  for one bucket on long ranges (two series, one per member). Fixture-tested; live on the
  next cluster run. GPUs parked, container nodes dropped (owner).
- **K5g built (2026-12-06, owner: "you could do g as long as we test with a small size
  cluster"): nodes.** `K3s.add_nodes` / `_grow` (a worker, or two servers), `remove_node`
  / `_shrink` (a worker), `agent_names`, state `growing` (and "interrupted by a restart"
  said); `nodes.agent_config`, `install_script(agent=)`, `delete_node_script`; the API's
  load balancer and upgrades by servers first. Routes `POST /cluster/nodes`, `DELETE
  /cluster/nodes/{node}` (manage). The cluster page: Add a worker node, Make it highly
  available, Remove on a worker's row. Tests: `test_grow.py`, `grow.test.tsx`.
  Reviewed by two agents; fixed with tests: the new migration step went before K5f's (an
  existing database wouldn't start: steps only go on the end, a test upgrades one);
  upgrades of a cluster with a worker always stopped at it (kubectl asked of the worker,
  which has no kubeconfig: now a server); new servers were never put behind the API's
  load balancer (LXD keeps targets to known backends: they're added first); two servers
  could land on one member with a worker about (servers only on members without one);
  a failed add left names nothing could remove and blocked upgrades (a VM never made
  isn't kept, a server that never joined is deleted, the server count only as they join,
  the third offered again, removal of an unregistered or VM-less worker works, a failed
  drain uncordons); the Services' controller skipped growing clusters and a drained
  worker stayed a backend; a lone server taken out of the API's load balancer during an
  upgrade with a worker; the agent's unit Type=exec; a decision from a row read before an
  await; workers join with an agent token of their own on new clusters; the page kept
  apps and polled while growing, says servers and workers, and HA without an API address.
- **K5f built (2026-12-06, owner: "d-f go ahead"): per-user kubeconfigs.**
  `kubeaccess.py` (a ServiceAccount per person in `mcui-users`, named from a hash; a
  ClusterRoleBinding to `cluster-admin`, or `view` RoleBindings in each of the app's
  stacks; a TokenRequest; the kubeconfig), `exp_k3s_kubeconfigs` (whose, role, until
  when; never the token), `K3s.user_kubeconfig` / `revoke_kubeconfig` / `_check_access`
  (every ten minutes from the alerts round). Routes `GET /cluster/kubeconfigs`,
  `POST /cluster/kubeconfig/mine` (JSON, for the page to save), `DELETE
  /cluster/kubeconfigs/{user}` (one's own, or anyone's for cluster admins). The cluster
  page's **kubectl** section. Tests: `test_kubeaccess.py`, `kubeconfigs.test.tsx`.
  Reviewed by two agents; fixed with tests: a project admin got `cluster-admin` where
  the app itself lets them only read (an unrestricted project: D81), so root on the
  nodes and the CSI token (now cluster admins only); the role check ran only with the
  alerts (now its own loop, every minute); a new user of a deleted one's name inherited
  their token (now who they are is checked: id and when made, as ids are reused); one
  stack being deleted broke every viewer's kubeconfig, and one failing row stopped every
  revocation after it (terminating stacks skipped, a RoleBinding refused skips that
  stack, revocations first and each on its own); `mcui-users` was listed, deployable and
  deletable as a stack (its own label, and system); the cluster's own namespaces bound
  for viewers if labelled (never, and Pod Security baseline required); races between
  issuing, revoking and the check (a lock, re-read rows), a token request cut short left
  an untracked account (the record first; Revoke without one); a shorter kubeconfig cut a
  longer one short; usernames with control characters made a broken file (JSON-quoted);
  a username with `/` couldn't be revoked; the account name 160 bits and never another's;
  the download kept long enough for browsers; the admin kubeconfig link not hidden by a
  failed list; "at once" is "within seconds". Not live-tested: LIVE-TESTS K27.
- **K5e built (2026-12-06, owner: "d-f go ahead"): Helm.** `helm.py`: releases from
  Helm's Secrets (their metadata listed, then the newest revision's body read, unzipped
  with a cap off the event loop), HelmCharts summarised; `Stacks.helm_list` /
  `helm_detail` / `helm_install` / `helm_upgrade` / `helm_uninstall`; a stack's charts
  uninstalled (and waited for) before it's deleted; `K3s.helm_versions` (a repository's
  index.yaml through the registry client's checks). Routes `GET /helm` (readers),
  `GET /helm/{release}`, `GET /helm-versions`, `POST/PUT/DELETE /helm` (cluster admins).
  The Helm page (`HelmPage.tsx`): releases, a chart's Job state and log, install, change,
  uninstall. Tests: `test_helm.py`, `helm.test.tsx`; demo podinfo, `k3s-helm.png`.
  Reviewed by two agents; fixed with tests: a user chart could take one of the app's own
  charts' names (cert-manager, the share drivers) and be taken over later (names
  reserved); installing over a release made with the helm command took it over (now
  refused); a cleared version stayed pinned (fields adopted after the create, before an
  upgrade); an index.yaml of aliases could expand to gigabytes on the event loop (only
  short scalars, parsed in a thread, 8 MiB); a Secret that only looked like Helm's broke
  the list; one list of every release's body could pass the client's 8 MiB cap (metadata
  first); a failed install read "installing" for ever (its Job asked); deleting a stack
  with charts was open to managers (cluster admins now), its wait could pass a proxy's
  90 s (one minute in all) and a chart installed meanwhile was orphaned (deleted after);
  the repository in the audit; a version with spaces; a repository's trailing slash; the
  failure's reason shown; each form's own version list, cleared on another chart; the
  demo's chart one that runs under baseline. Open: a new stack made for a refused
  install is left (empty); DNS rebinding as for images. The k3s Helm controller's
  behaviour (release name, finalizer) from its documentation and the review's memory,
  not checked live: LIVE-TESTS K26.
- **Plex template tested by the owner (2026-12-06)** on a real external NAS's SMB share,
  through the cluster's shares (K5c part 3): "works very well". The first template
  checked end to end; part of LIVE-TESTS K22/K23, the rest still to do.
- **K5d built (2026-12-06, owner: "d-f go ahead"): jobs, scheduled jobs and image
  update checks.** Apps gain kinds `job` and `cronjob` (`apps._batch`: a Job or CronJob,
  pods `Never` restarted, retries, a time limit, a schedule and IANA time zone, overlap
  skip/replace/allow, three runs kept each way); `Stacks.run` (a Job made again; a
  CronJob's run made from its template, owned and marked manual), `Stacks.pause`; Jobs
  re-made on edit and new image; restart and scale refused; a CronJob's runs aren't apps;
  jobs count as claim users; deletes propagate. Routes `POST /apps/{s}/{a}/run` and
  `/pause`. `images.py`: registries asked (Distribution API, token handshake) for a tag's
  digest and its tag list; `K3s.updates` / `check_updates` (every six hours from the
  alerts round, Check now once a minute, manage), `GET /updates`, `POST /updates/check`,
  an app's `update`, an info alert per cluster. Frontend: **It runs** in the deploy form,
  the app page's Runs, Run now / Run again / Pause, the update note (Pull again, Use this
  build pinning the digest, Use <newer>), the apps list's states and badges, Check images
  now. Tests: `test_jobs.py`, `test_images.py`, `jobs.test.tsx`; demo job, `k3s-job.png`.
  Reviewed by two agents; fixed with tests: an app's pull credentials went to whatever
  registry its image named (now only to their own, as kubelet), and to a host a redirect,
  token realm or next-page link named (now never); a registry's odd answer (a bad realm,
  a bad redirect, a non-number `expires_in`) or a slow one broke or hung the whole
  project's check, which then started again on every look (now each image's error, a
  minute per image, five per check, the result always kept); loopback refused by name
  only (now by its addresses too, `127.1`, `*.localhost`); tokens cached by username
  across projects (now by the credentials' hash); its own HTTP client (no cookies or
  pool shared with OIDC); Run again deleted a Job before knowing the new one would be
  accepted, and could delete another's newer run (now a dry run first, a uid
  precondition, the failure said); a check's answer for an app changed meanwhile kept,
  results kept across a cluster made again, tasks not cancelled on close; finished runs'
  pods counted as running an old image; a digest-pinned image offered Pull again; a
  job's "Use <newer>" ran it again unasked (now confirmed) and jobs raised the alert
  (now not); overlapping runs allowed on a one-writer volume (now refused); a form or
  pull Secret edited by hand broke the check. Open: ~~events of another app named
  `<app>-<five consonants>` in the same stack may show on an app's page~~ (fixed in K5k:
  events by ownership); DNS rebinding between the address check and the connection. Not live-tested
  (fixtures only): LIVE-TESTS K24, K25.
- **K5c part 3 built (2026-12-06, owner: "document it and implement it"): network shares
  defined once per cluster.** The owner found the template flow awkward (make a stack,
  add a share to it, then type the stack's name into the template) and asked whether
  several stacks could share one. `exp_k3s_shares` and `K3s.add_cluster_share` /
  `set_cluster_share_credentials` / `delete_cluster_share` / `use_cluster_share`;
  `Stacks.add_share(origin=)` makes the stack's copy (the stack too) and keeps one it
  has, `cluster_share_claims` finds copies by label, `claim_names`; routes `GET/POST
  /shares`, `PUT /shares/{share}/credentials`, `DELETE /shares/{share}` (cluster admins
  but the list), `POST /shares/{share}/stacks/{stack}` (manage); templates' `/preview`
  lists the shares it'll add, `/deploy` adds them first. A stack's copy can be removed
  by whoever manages it (and a stack holding only copies deleted). Frontend: the
  Volumes page's **Network shares** table (Use in a stack, Account, Delete) and the add
  form (for the cluster, or one stack only); `StackPicker` (a list of stacks and
  **New stack…**) on the template form and Use in a stack; template share questions
  grouped (the cluster's shares, the stack's claims). Plex's and Jellyfin's notes say
  to choose a share. Tests: `test_cluster_shares.py`, storage and template page tests.
  Reviewed by two agents; fixed with tests: two adds of one share to a stack at once
  removed each other's half-made volume (a lock per stack and claim; the test
  reproduced it without); a copy whose volume couldn't be read was silently left out of
  the copies (a delete or an account change missed it): now an error, one listing for
  all shares; a stack's copy made before its share was deleted and added again elsewhere
  was kept (now refused, by its source); a template choosing a cluster share where the
  stack has its own claim of that name used the stack's (now refused); an account
  changed while the cluster was down said failure though saved (now "not given to every
  stack"); a copy's delete cut short couldn't be finished by a manager; a template's
  shares added before a failure are said; SMB account names for cluster admins only;
  the stack picker stayed on "New stack…" when the list loaded late; shares' records go
  before the cluster's row; docs on where the password is kept. Open: no route test as
  a project manager (a k3s project is unrestricted, where project users can't manage).
  Not live-tested (fixtures only; a share's mount was proven live in part 1): LIVE-TESTS
  K22 now uses one share in two stacks.
- **K5c part 2 built (2026-12-05, owner: "go ahead", upstream images): app templates and
  other claims mounted.** `templates.py` and twelve YAML files (PostgreSQL, MariaDB,
  Valkey, WordPress, Nextcloud, Uptime Kuma, Forgejo, Vaultwarden, Plex, Jellyfin, Immich,
  Paperless-ngx), packaged with the app (the container build checks they're there);
  each renders into ordinary deploy requests, checked as the form's (`/preview`, every
  claim it uses there and free, nothing deployed) then deployed in order (`/deploy`,
  stack secrets generated when missing, letters and digits, never replaced; a refusal
  part-way says what was deployed, audited `k3s.template`). Password answers only as
  write-only secret values. The Templates page (from the cluster's Apps section). Apps
  gain `mounts` (Also mount: other claims of the stack, read-only by default; one writer
  claims make pods replaced, not rolled) and keep the template that made them.
  Reviewed (two agents): Paperless needs `PAPERLESS_DBENGINE` (it used SQLite), Tika 3
  (Paperless doesn't support 4), an anchored Gotenberg allow-list and polling for a
  consume folder on a share; Nextcloud and Paperless have no health check (their first
  start would be restarted part-way); Immich's ML model revision as its Compose file;
  Forgejo's root URL however it's reached; `APACHE_DISABLE_REWRITE_IP` for Nextcloud
  behind Traefik; the preview checks claims, a StatefulSet's mounts count as claim users;
  the engine refuses unknown keys, slots outside the filled fields, a password in a
  slot, non-boolean ticks, HTTPS without a host or "upload"; Vaultwarden requires HTTPS;
  the form fills the next free address, clears shares on another stack, says a partial
  deploy as a failure. Also fixed (found live): deleting a node VM waits for its stop to
  finish (a busy VM's forced stop outlasted one wait and the delete was refused).
  Live (mcui-test, throwaway one-node medium clusters and an NFS file server, all cleaned
  up, limits restored): all five templates tried (Uptime Kuma, Jellyfin on an NFS share,
  WordPress, Nextcloud, Paperless) deployed through the route's code, a repeat refused;
  eleven apps at once made the node disk-bound and k3s restart itself (recovered in
  about 90 s), now in the guide (big templates one at a time). Not verified live: the
  apps answering (Nextcloud installed, Paperless on PostgreSQL, Jellyfin reading the
  share): the second run's checks were lost to a script bug, and the image pulls took
  the fullest OSD to 88.6% (over the 88% ceiling; back to 85% after cleanup), so
  image-heavy runs stop here: LIVE-TESTS K23 on the owner's hardware.
- **0.5.4 released 2026-12-06** (owner's call): k3s experimental only: StatefulSets and
  local storage (K5a), the Volumes page (K5b), network shares (K5c part 1), app templates
  and Also mount (K5c part 2). The templates ship marked untested in the guide (owner,
  2026-12-06): five deployed live, none checked working end to end; checking them one
  template at a time (images removed and the node's disk trimmed between, to keep Ceph
  headroom) was offered and deferred. Their check is LIVE-TESTS K23.
- **0.5.3 released 2026-11-30** (owner's call): k3s experimental only: network pools
  (K4c), Let's Encrypt by HTTP-01 and DNS-01 (K4b-2), the MicroCloud's DNS zone with a
  key per cluster and wildcards (K4b-3), stuck certificates explained, retried and the
  key tested from inside the cluster (K4b-4); all tested live with the owner's bind9 and
  router. Next for k3s: K5; HA placement planned (D104).
- **0.5.2 released 2026-11-29** (owner's call, before K4c): k3s apps experimental behind
  the flag (K3a–K3c, K4a, K4b: stacks, editing, Compose import, MicroCloud addresses,
  web addresses with the cluster's CA or uploaded certificates). Core: index.html served
  no-cache. Network pools (K4c) and Let's Encrypt (K4b-2) after it; 0.6 when complete.
- **0.5.1 released 2026-11-29** (owner's call): the info alert level (D103), and k3s
  (D102, K1 and K2) experimental behind its flag. Owner: keep building the Kubernetes
  stack this way, point releases meanwhile, 0.6 when it's feature complete.
- **0.5.0 released 2026-11-28** (owner's call; run 46181056929, image and four bundles): Phase 11 (two-factor, security keys and
  passkeys, the break-glass account, OIDC sign-in; D98, D99), the instance's name (D100),
  Telegram's one-line headline and the bell following acknowledgements. A minor version,
  not 0.4.1: new features, schema 2 to 5 (no going back to 0.4.x: back up first), new
  dependencies, and alert text now led by `[name]`. Released with LIVE-TESTS T1 in part
  (an authenticator app on the break-glass account) and N3 (Telegram) done; the rest of
  T1–T7 (keys) and O1–O5 (real providers) the owner left for another day. `main` is
  0.5.1.dev0.
- **Phase 11 (owner's go-ahead 2026-11-28, all of it):** 11a step 1 built 2026-11-28
  (D99): the break-glass account, authenticator-app two-factor, recovery codes, the
  requirement setting, admin resets, the break-glass alert. Fixture and app tests (RFC
  6238 vectors); a real authenticator app is the owner's (LIVE-TESTS T1–T5). 11a step 2
  built 2026-11-28: security keys and passkeys (WebAuthn) through `webauthn` 3.0.1 (new
  backend dependencies: webauthn, cryptography, cbor2, pyOpenSSL, pyasn1(-modules), cffi;
  prebuilt wheels for py3.12/3.14 on x86_64 and aarch64 checked). **On the Mac after
  pulling: `make install`** (or `.venv/bin/pip install -e "backend[dev]"`), check with
  `.venv/bin/pip show webauthn cryptography`. Tested with a software P-256 key against
  real signatures; a real key is the owner's (T6–T7). 11b built 2026-11-28 (D98): OIDC
  sign-in (Google Workspace, Entra, generic), password sign-in off but for break-glass
  and named accounts; tested against a fake provider with real signatures and Dex in CI;
  real providers are the owner's (LIVE-TESTS O1–O5). Dex signed in through the app in CI
  (run 46154001145, first run, passed). Edge 0.4.1.dev5 (two-factor), dev6 (keys) and
  dev7 (OIDC) each passed the 77 VM checks (24.04 py3.12 and 26.04 py3.14 bundles,
  Podman upgrade 0.4.0 -> edge); VMs and images deleted, limits restored.
- **Folder browser helpers kept current, 2026-11-28 (D97):** remade from the current
  Alpine build weekly (or on demand), default image a stable release, and a weekly CI
  check of that image. Checked live in `mcui-server` (removed after): made, remade
  after a simulated 8 days, remade from `alpine/3.23` with the old image pruned, the
  fallback to the old image when the alias can't be fetched, Rebuild, removal, and the
  project's `images.auto_update_cached`. The fetch was run against
  images.lxd.canonical.com; the workflow job runs first on GitHub (by hand after the
  push).
- **Development moves to 0.4.0 (owner, 2026-11-27):** `main` is 0.4.0.dev0; the next work
  warrants a minor version.
- **0.3.5 released 2026-11-27** (run 46037675912): D89, D90 and the review fixes; tested
  as edge 0.3.5.dev4 in x86 VMs first (below). `main` is now 0.3.6.dev0.
- **Edge image and bundle tests before 0.3.5, 2026-11-27:** x86 VMs: Ubuntu 24.04 (py3.12
  bundle, Podman 4.9 Quadlet image, 0.3.4 -> edge upgrade) and 26.04 (py3.14 bundle):
  install, health, sign-in, UI, CSP/HSTS/frame headers, Settings API, throttling, clean
  stops (container Result=success), no tracebacks. Found: a refused TLS-symlink run left
  `ui.key` without `ui.crt`, and the next install skipped the certificate (service down);
  the container entrypoint had the same key-only check. Fixed (both files checked, empty
  counts as missing, an incomplete pair replaced with its key kept as `ui.key.old`, the
  planted link removed as mcui, openssl's errors shown) and reviewed by the two agents.
- **Security fixes, second batch 2026-11-27 (D89):** shared default objects refused for
  project users, sign-in throttling and off-loop hashing, grants follow project rename and
  delete, streams and events re-check access, security headers, install.sh TLS made as
  mcui. GitHub advisory GHSA-f59q-5gr8-959p published for the 0.3.4 fixes (High, no CVE).
  Live: LXD refused a restricted project admin's write to a default network (temporary
  `mcui-test-shared`, deleted); CSP clean in Chrome; installer attack refused in a VM.
- **0.3.4 released 2026-11-27** (run 46013878118): the D88 security fixes. `main` is now
  0.3.5.dev0.
- **Security review and fixes 2026-11-27 (D88):** two review agents side by side, findings
  checked against the code and live. Fixed for 0.3.4: LXD path injection (client guard),
  operation secrets redacted everywhere, hidden-folder parents, the host-devices right on
  copy/move/restore/import and wider host-device types. Live through the app on
  `mcui-test`: a viewer's operation list and get carry no `fds`; the app's exec reply none;
  alias and pool traversal 422. Remaining review items are the next work (proposal in the
  session: shared default objects, login throttling, grants on project delete/rename,
  stream re-authorisation, security headers, install.sh, cleanup items).
- **0.3.3 released 2026-11-27** (run 46001721815): the container stop fix and the
  frontend dependency updates. `main` is now 0.3.4.dev0.
- **Container stop fix 2026-11-27:** as PID 1 in the image, uvicorn's re-raise of SIGTERM
  after a graceful shutdown failed with `PermissionError`, so every stop or restart left the
  Quadlet unit failed (exit 1; in 0.3.2 and before). `mcui serve` now runs its own
  `uvicorn.Server` subclass (`mcui.server`) that skips the re-raise as PID 1 and exits 0;
  `--reload` still uses `uvicorn.run`. Podman's `--init` was tried and rejected (the
  server never saw SIGTERM; killed after 10 s). Checked in an Ubuntu 24.04 VM in
  `mcui-test`: the edge image patched with the fix stops in 0.8 s, Result=success; the
  bundle (not PID 1) unchanged (stops on SIGTERM, success). Baseline before it, same VM:
  0.3.2 bundle and images, edge before and after the Dependabot frontend updates (PR #7,
  landed on `main` with the React Router 8.5.2 notice), all fine apart from this.
- **0.3.2 released 2026-11-27** (run 45992467564): host paths and USB devices (D86) and
  finding them (D87). `main` is now 0.3.3.dev0.
- **Finding a host path 2026-11-27 (D87):** mounted filesystems from node_exporter in Add
  host path; the opt-in folder browser (helper containers in `mcui-server`, read-only `/`,
  filesystems mounted on the way, idle stop, removal on switch-off and at startup when off);
  folders hidden from project admins (built-in list, config `[host_devices]`, or the new
  cluster-admin **Settings** page, saved values win); hidden folders enforced on every
  device write. Live through the app: 25/25 (`mcui-server` created and removed by the app;
  `mcui-test`/`mcui-test-2` restored and empty). Docs: CONFIGURATION.md `[host_devices]`,
  WORKFLOWS.md "Find a path on the member", USERS.md hidden folders; shots `host-browse`,
  `settings`. Owner checks: LIVE-TESTS U4.
- **Host paths and USB devices 2026-11-27 (D86):** the instance page's Host devices tab
  (add a host path or a USB device from the member's live list; remove; evacuation note
  and "Move it instead" = `cluster.evacuate=migrate`), the host-devices right on admin
  grants (store schema 2, Users → Projects, `mcui user grant … --host-devices`), the guard
  on instance/profile writes, allowed disk paths on the Restrictions form, a host-device
  note in the Move dialog. Live in `mcui-test-2`: 20/20 checks through the app (temporary
  `restricted.devices.disk=allow`, `disk.paths=/usr/share/doc`, `devices.usb=allow`;
  config restored, container and pulled Alpine image deleted). Docs: WORKFLOWS.md "Attach
  host paths and USB devices", USERS.md "The host-devices right", shots `host-devices`,
  `host-usb`. Owner checks: LIVE-TESTS H1–H2 (evacuation, a VM with USB).
- **User guide 2026-11-13:** `docs/WORKFLOWS.md` (backups and restore, ISO installs,
  moving instances incl. Ceph <-> local and between projects, volume backups/copy/move,
  OVN peers, restrictions), with new demo shots `import-backup`, `create-vm-iso`,
  `move-to-local`, `volume-copy`, `peers` (`load-balancers` retaken: the page now has
  peers). Owner's rule from now on: every user-visible feature gets user docs and a demo
  screenshot before it counts as done (CLAUDE.md).
- **0.3.1 released 2026-11-13** (run 43505336327): Ceph <-> local storage moves (D85).
  `main` is now 0.3.2.dev0.
- **Ceph <-> local storage moves, 2026-11-13 (D85):** proven on a throwaway cluster (VMs
  `mcui-test-lc`/`-lc2`: LXD 6.10.1 clustered, MicroCeph squid with loop OSDs, ZFS `local`
  and Ceph `remote` pools; `mcui-test` limits raised for the run and restored; VMs and the
  pulled Ubuntu image deleted). Through the app: Ceph -> local on another member, local ->
  local across members, local -> Ceph on another member, each with data and snapshot intact
  (4–16 s for a small Alpine container); running refused before anything moves. Found:
  member + pool in one LXD request ignores the pool, so the app makes two moves. Not
  tested: VMs (no nested KVM), live migration between pools.
- **0.3.0 released 2026-11-13** (run 43499891665): Phase 7 (backups, moves between
  projects, ISO upload, restrictions form) and Phase 10a (OVN peers, volume copy/move).
  `main` is now 0.3.1.dev0.
- **Phase 10a done 2026-11-13 (D84): volume copy and move.** The volume page has Copy… (pool,
  project, member on a local pool, without snapshots) and Move… (pool, project and new name
  at once; opens it there). Manage in both projects. Found live on LXD 6.10: a copy into a
  project with `limits.disk` needs a `size` (the app passes the source's); a move needs
  `pool` even when it stays; an attached volume moves even with its container running, LXD
  repointing the device. Live through the app across `mcui-test`/`mcui-test-2` and
  ceph/cephfs (6 checks) plus the attached cases by API; all cleaned up. Next: release
  0.3.0 when the owner says.
- **Phase 10a: peers done 2026-11-13 (D84).** An OVN network's page lists its peers (Pending
  explained), adds one (optionally peering back from the other network, if the user can
  manage it there), edits the description, deletes. Creating needs manage here and read in
  the target project (naming its network shows it exists). Live in `mcui-test-2` (networks
  turned on and the uplink allowed for the run, then restored): a project admin made two
  OVN networks and two Alpine containers; c3 reached c4 only while peered both ways.
  **ACL log viewer dropped:** LXD's `/1.0/network-acls/{name}/log` asks every member, each
  runs `journalctl -u snap.microovn.chassis --grep lxd_acl…`, and on MicroCloud that unit
  never has entries (the owner confirmed on member 1: "No entries" in any boot), so the
  endpoint only ever errors ("exit status 1"). Revisit if MicroOVN starts logging ACL hits
  there. Next: volume copy/move.
- **Phase 7 done 2026-11-13 (D83):** 7f added the README lines, LIVE-TESTS B1–B8 (the
  browser side: pickers, upload progress, downloads, a real installer ISO), and demo
  screenshots `backups.png`, `volumes.png` (an ISO's byte size now shows as GiB) and
  `restrictions.png`; the demo's `web` project is restricted with snapshots and backups
  allowed. Next: release 0.3.0 when the owner says.
- **Phase 7e done 2026-11-13 (D83):** the project page has a Restrictions form for the
  common `restricted.*` keys (empty = LXD's default, shown; "reaches the host" choices
  marked and warned about). Create project allows snapshots and backups when Restricted is
  ticked (opt-out). The snapshots tab says when the project blocks snapshots. Fixtures
  only: it saves through the existing project update. Next: 7c live, then 7f (docs,
  screenshots) and 0.3.0.
- **Phase 7c done 2026-11-13 (D83):** the Move dialog offers "To project" (projects the user
  can manage; the server checks manage in both, the second through `Ctx.check_project`),
  sends LXD `migration: true, live: false, project, instance_only`, won't send it for a
  running instance (LXD refuses with "must be stopped to move between pools statelessly"),
  offers leaving snapshots behind, and opens the instance's new page. Live between
  `mcui-test` and the new `mcui-test-2` (owner's consent): operator refused; snapshots
  refused into a project blocking them, original kept; moved without them and started there.
  **The way round 7a's refusal works:** a backup imported into an unrestricted project
  without limits moves into the restricted one with its files; a privileged one is refused
  ("Privileged containers are forbidden").
- **Phase 7d done 2026-11-13 (D83):** ISO upload (IM-3): Volumes → Upload ISO (streamed,
  named after the file unless given a name; the dialog shared with backup import), ISO
  volumes attach to VMs only, as a CD booted first unless unticked (`boot_priority` on the
  attach route), and the create wizard offers "Boot from an ISO" plus an empty root disk
  for VMs (`image` is optional for VMs: LXD source `none`). Live in `mcui-test` (restricted,
  VM limit raised to 1 and restored): a project admin uploaded a 300 MiB ISO in 5 s with no
  growth in the server's memory, created an empty VM booting it, an operator started it,
  detach and re-attach worked; all deleted. Not tested: a browser upload, a real installer
  ISO. Next: 7c (needs a second project), 7e restriction keys.
- **Phase 7b done 2026-11-13 (D83):** custom volume backups: a Backups section on the volume
  page (the panel shared with instances, `src/Backups.tsx`) and Volumes → Import backup (pool,
  member for local pools, name). Volume snapshot buttons now follow the operate right, as the
  server already did. Live in `mcui-test` through the app (13 checks): refused until
  `restricted.backups=allow`, operator makes/downloads (zstd, named)/renames/deletes, viewer
  only lists, a project admin imports it into the restricted project (volumes don't hit 7a's
  `volatile.*` refusal). Next: 7d, ISO upload; 7c waits for a second project.
- **Phase 7a done 2026-11-13 (D83):** instance backups: a Backups tab (list; make with
  expiry, compression, without snapshots, optimized; rename; delete; download streamed and
  named by its compression) and Instances → Import backup (streamed upload with progress in
  the toast; `run` passes start a progress callback). Live in `mcui-test` through the app:
  operator makes, renames and downloads, viewer only lists, operator can't import, other
  projects 404, refused until `restricted.backups=allow`. Found live: LXD 6.10.1 refuses
  importing a backup into any project with `limits.*` or `restricted` (its `volatile.*`
  keys count as low-level) unless `restricted.containers.lowlevel=allow`; a crafted
  privileged backup was still refused with that allowed. Unrestricted + lowlevel=allow
  imported it with its files. The dialog warns; USERS.md says so. Next: 7b.
- **Phase 7 agreed 2026-11-13 (D83):** backups, project moves, ISO upload and restriction
  keys (`docs/dev/PLAN.md`). Found first, live: restricted projects refuse snapshots and backups
  by default. Next: 7a, instance backups.
- **0.2.1 released 2026-11-13:** the Audit page and the security model docs (D82). The
  README status was rewritten afterwards (it still said "Phases 1–4"). `main` is now
  0.2.2.dev0; development is parked for the weekend while the owner exercises users and
  projects on the cluster.
- **Audit page and security model docs 2026-11-13 (D82).**
- **0.2.0 released 2026-11-13:**
  - **New:** users limited to LXD projects (Phase 6, D81, `docs/USERS.md`).
  - **Changed for existing users:** cluster viewers lose Console/Files and gain the audit
    log.
  - `main` is now 0.2.1.dev0.
  - **Next small idea:** an Audit page in the UI (the log is API-only today).
- **Phase 6 done 2026-11-13 (D81):** 6e added `docs/USERS.md`, the README and requirements
  (AU-5), the Users screenshot, and a Restricted option when creating a project. Ready for
  release 0.2.0.
- **Phase 6d done 2026-11-13 (D81):** live on the test cloud (`mcui-test` restricted for
  the run, `default` as the other project, read-only). Found that LXD's operations and
  allocations name their project only in URLs (`mcui/lxd/entities.py`). Next: 6e docs,
  then 0.2.0.
- **Phase 6c done 2026-11-13 (D81):** the UI follows the user's rights (`access.ts`), with
  a Users page and navigation and pages by role. Next: 6d live checks on the cluster,
  which the owner asked for.
- **Phase 6b done 2026-11-13 (D81):**
  - **Filtering:** lists, operations, metrics, audit and events are filtered for project
    users; streams are owner-only.
  - **The lockout is lifted:** project users can sign in.
  - **Audit:** global viewers still can't read it, as before; that's for the owner to
    review.
  - **Next, 6c:** the UI.
- **Phase 6a done 2026-11-13 (D81):**
  - **Users:** project users and grants (store migration, API, CLI).
  - **Enforcement:** a declared policy on every route, checked by a test.
  - **Behaviour change:** files and consoles now need operate, not just read.
  - **Next, 6b:** project users stay locked out until the server filters lists,
    metrics, operations, audit and the event stream, and checks stream ownership.
- **React Compiler lint rules on 2026-11-13:** the 12 places rewritten (edit pages and the
  YAML editor take loaded values during render; `useEffectEvent` in `events.ts` and the
  terminal; the consoles reset on Reconnect). This also removes the cause of the
  project-page test race. Owner tested the edit pages and consoles locally; no release
  yet (waits for the next feature).
- **Phase 5 done 2026-11-13:** the last compatibility items checked against the cluster
  recording: metric names and memory, removed settings and the `control-plane` role,
  node_exporter on 26.04, Ceph RBD stats, and every change following its operation. None
  needed a code change.
- **0.1.10 released 2026-11-13:** bulk actions under one toast (D78), OSD % used against
  nearfull/full (D79), the frontend upgrades. `main` is now 0.1.11.dev0.
- **Bulk actions under one toast 2026-11-13 (D78)**; owner-tested on the edge build.
- **OSD % used with nearfull/full thresholds 2026-11-13 (D79).**
- **Frontend upgrades 2026-11-13:**
  - TypeScript 6.0, not 7: `typescript-eslint` supports TypeScript below 6.1 only. The app
    now targets ES2022.
  - Vite 8.3.5, Vitest 5.0.5, ESLint 10 and React Router 8.5.1. Each was the newest
    release at least two weeks old.
  - The React Hooks plugin 7's compiler rules are off: they flag 12 places, a follow-up in
    the plan.
  - A new test keeps `THIRD_PARTY_NOTICES.md` in step with the pinned runtime packages.
  - The only audit finding left is a moderate `minimatch` advisory, in lint tooling only.
- **0.1.9 released 2026-11-13:** Ubuntu 22.04 dropped (D77); four bundles. `main` is now
  0.1.10.dev0.
- **Ubuntu 22.04 dropped 2026-11-13 (D77):** Python 3.12 minimum, four bundles, CI on 3.12
  and 3.14. Also fixed a timing race in the project-page test (the form loads its values in
  an effect after the first render).
- **0.1.8 released 2026-11-13:** vulnerability watching (D76): `make audit` in CI and so
  before releases, the weekly image scan, Dependabot (majors skipped), no `pip` in the image,
  and GitHub Actions on their current majors. `main` is now 0.1.9.dev0.
- **Vulnerability watching 2026-11-13 (D76):** Dependabot alerts and security updates on;
  `dependabot.yml`; `make audit` in CI; weekly `security.yml` with a Trivy image scan and
  a `rebuild-needed` issue. First audit clean for what ships; 7 moderate in frontend build
  tools (typescript-eslint chain), below the bar.
- **0.1.7 released 2026-11-13:** evacuation warnings and progress (D75), the C2a findings
  and the mixed-CPU advice. `main` is now 0.1.8.dev0.
- **Evacuation warnings and progress 2026-11-13 (D75):** after the C2a test (LXD let a second
  member of three be evacuated, and two restores failed on mixed CPUs). Fixture-tested;
  the owner checks it live (`docs/dev/LIVE-TESTS.md` C2b).
- **0.1.6 released 2026-11-13:** documentation only. The README and DEPLOY say MicroCloud
  2.x and 3.4 are both fully supported and list what 2.x doesn't show; the screenshots
  come from a 3.4 demo cluster (D59 amended), with placement groups and load balancers
  added. The bundles carry the updated DEPLOY.md. `main` is now 0.1.7.dev0.
- **0.1.5 released 2026-11-13** (run 43396165721): checked live on the test cloud after its
  upgrade to MicroCloud 3.4 (placement, registries, load balancers, multi-volume snapshots,
  child operations, evacuate/restore), the evacuation "auto" fix, OVN DHCP ranges. A first tag
  went to the wrong commit again: `git commit -a` gave the pre-commit hook a temporary
  GIT_INDEX_FILE that broke the release tests (fixed), and a `grep` pipe hid the failure. The
  version check stopped the run, nothing was published, and the owner deleted the tag. `main`
  is now 0.1.6.dev0.
- **Phase 5b, image registries 2026-11-12 (D47 amended):** picker uses LXD 6.10's registries
  (built-in and custom), instances from `source.image_registry`, registry list/add/delete on the Images
  page; LXD 5.21 unchanged. Verified on the 6.10 VM. With this, the agreed 5b scope is built.
- **Phase 5b, OVN load balancers and multi-volume snapshots 2026-11-12:** see PLAN.md 5b; verified
  through the app against the 6.10 VM (LB allocated from the uplink, ports to pools or backends,
  pool health and live target status; snapshot/restore with exclusive volumes).
- **Phase 5a/5b on the VM 2026-11-12:** operations page uses `entity_url` and nests bulk children;
  forced evacuation offered after LXD 6.9's quorum refusal; VM secure boot off is `boot.mode` on
  6.7+ (`boot_mode` adapt; 6.10 refuses `security.secureboot`); placement groups page + wizard
  choice. All verified through the app against the 6.10 VM.
- **0.1.3 released 2026-11-12** (run 43283773241): CephFS pools on LXD 6.8+, the Ceph page without
  Tentacle perf counters, `mcui check` release/security warnings. `main` is now 0.1.4.dev0. The
  MicroCloud 3.4 VM `mcui-test-mc34` was kept for Phase 5 work (owner, 2026-11-12) and deleted
  on 2026-11-13 with its image, once the test cloud itself ran 3.4; `mcui-test` limits are back
  to 0 VMs, 2 CPU, 1 GiB, 6 GiB disk, 3 instances.
- **Phase 5.1, MicroCloud 3.4 VM 2026-11-12 (D74):** the app works against LXD 6.10 nearly
  unchanged (reads and background-operation writes verified); CephFS pool create fixed
  (`cephfs.path`); Ceph page hides OSD used/size and per-op latency without perf counters;
  `recorded-6.10` fixtures (placement groups, image registries, LB pools, multi-volume
  snapshot, bulk parent/child operation, Tentacle mgr both ways).
- **Phase 5a started 2026-11-12 (owner's go-ahead):** `mcui check` labels each member's LXD release
  (LTS series and support end), warns about releases missing the 2026-10-28 TLS security fix
  (5.21.9 / 6.10.1 / 5.0.11) and about members on different versions; warnings, not failures.
- **Phase 5.0: LXD 5.21 baseline recorded 2026-11-12** (`tests/fixtures/recorded-5.21`, 55 files;
  `record-fixtures` now covers everything the app reads, Ceph mgr and node_exporter included).
- Next: **Phase 5, MicroCloud 3.4 LTS** (agreed 2026-11-12, `docs/dev/PLAN.md`, D73): starts after the
  owner's cluster upgrade. Then Phase 6 (metric store,
  alerts, export, quota history; was Phase 5).
  (incl. local-pool fixtures, see Known gaps).

## Working conventions

- `make lint test` must pass before every commit (`make hooks` installs it as
  the pre-commit hook, which also checks the commit email; it also installs the
  commit-msg hook that rejects session URLs, D66).
- Sessions now run on the owner's Mac (`.venv`, Node 22; no lxc/docker/podman). Live
  LXD work goes through `scripts/lxd_api.py` with the dev certs; Linux-only checks use
  throwaway VMs in `mcui-test` (see CLAUDE.md for the rules). If a session ever runs on
  a Linux VM against this checkout, keep its venv outside the repo
  (`make … VENV=$HOME/mcui-venv`) and delete `frontend/node_modules` afterwards, so no
  Linux binaries are left in the macOS checkout.
- New Python deps go in `backend/pyproject.toml`; new JS deps via `npm install`
  (commit `package-lock.json`). Check licences (D24). Pin exact versions at
  least two weeks old.
- npm 10.9 (bundled with Node 22) can crash with `Cannot read properties of null
  (reading 'edgesOut')` when changing deps; use `npx -y npm@11.6.2 install …`
  to update the lockfile. `npm ci` with npm 10 reads the result fine.

## Test cloud facts (no secrets or IPs here)

- LXD 5.21.8 on gw-ips-microcloud-1, 5.21.9 on -2 and -3 (seen 2026-11-05), clustered (MicroCloud). Cluster cert SAN: `gw-ips-microcloud-1`
  plus loopback, so set `server_name = "gw-ips-microcloud-1"` and connect by IP.
- Management cert: unrestricted client cert (option A). Metrics cert:
  `--type=metrics`. Both verified against `/1.0` and `/1.0/metrics` on :8443.
- MicroCeph (Ceph 19.2.3 squid) mgr `prometheus` module **enabled**; `exclude_perf_counters=false` and `rbd_stats_pools=lxd_remote` turned on 2026-11-05 and **kept on** (D23). Active mgr was gw-ips-microcloud-1; standbys answer 200 with an empty body.
- Metrics scraped on 8443 (no `core.metrics_address`) for now; see D22.
- Members are on the 172.20.200.0/24 lab network (.11/.12/.13 = gw-ips-microcloud-1/2/3).
- Host disks: OS on LUKS (`dm-0`) + LVM (`ubuntu-vg`: root LV `dm-1`, an OSD LV); OSDs are LUKS-encrypted (`luksosd-N`). LXD pools: `remote` (Ceph RBD), `remote-fs` (CephFS) only. **No local instance storage** (no zfs/dir/lvm/btrfs pools), so only Ceph-backed instances are exercised; see Known gaps. Not reachable from the Claude dev VM (D26); reachable from the owner's Mac.
- Dev certs live outside the repo in `~/.config/mcui/certs/` on the owner's Mac; dev config is `~/.config/mcui/config.toml` (data in `~/.local/share/mcui`).
- **Throwaway LXD (Phase 4, D41 extension):** VM `mcui-lxd` in `mcui-test` (2 vCPU, 2 GiB, 25 GiB root on `remote`, NIC on OVN `default`); the project's limits were raised for it (1 VM, 4 instances, 4 CPU, 3 GiB, 40 GiB). **Deleted 2026-11-11** with its Ubuntu VM image; the limits are back to the values below. To redo: same VM, then `build.sh`-style source build (see the Phase 4c/4d notes). IPv6 egress from OVN `default` doesn't work and `api.snapcraft.io` is unreachable (also unresolvable from the owner's Mac), so LXD is built from the 5.21.3 release tarball inside the VM.
- **Sandbox project `mcui-test`** (D41), created 2026-11-05: own images, profiles and volumes (`features.images/profiles/storage.volumes=true`), shared networks; default profile has a 2 GiB root on `remote` and **no NIC**, `limits.cpu=1`, `limits.memory=256MiB`; project limits 3 containers, 0 VMs, 2 CPU, 1 GiB RAM, 6 GiB disk. Remove with: delete its instances and images, then `lxc project delete mcui-test`.
- LXD's filesystem metrics may omit a VM's `/` mount (seen on podman-1, which bind-mounts its root disk for Podman). Root FS then falls back to the largest real filesystem, marked `*` (D62).

## Known gaps (not testable on the test cloud)

The test cloud only has Ceph-backed storage and one network setup. Close each
gap with recorded fixtures from a cluster (or a throwaway LXD VM) that has it.

| Gap | Risk | Status |
|---|---|---|
| **Local storage pools** (zfs, dir, lvm, btrfs) | Closed 2026-11-11 with fixtures from a throwaway LXD 5.21.3 (`tests/fixtures/recorded-local`, `test_recorded_local.py`): member state lists every local pool (capacity history works); a container on **lvm** repeats its I/O on the stacked `dm-*` layers and the disk, so D40 counts it once; btrfs/dir I/O is charged to the disk. Pool/volume management tested live in that LXD. **Remaining:** ZFS attributes no I/O to containers (ZFS writes from kernel threads), so their disk graphs stay at zero; VMs on local pools (no nested KVM) untested | Fixture-tested + live in the throwaway LXD |
| **Standalone (non-clustered) LXD** | Member state is skipped on 404 (no host load/pool usage); everything else uses the single endpoint | Fixture-tested only |
| **Other network types** (bridge-managed, macvlan, sriov) | Instance-NIC mapping by MAC (D39) should work; host-NIC collection filters by type | Untested live |

## Repo layout

```
backend/            Python package `mcui`
  mcui/lxd/         async LXD REST client, operations, websockets
  mcui/metrics/     scraper, parser, store (sqlite / prometheus), query API
  mcui/api/         FastAPI routers (BFF)
  mcui/auth/        users, sessions, audit (SQLite)
  mcui/config.py    settings (TOML + env)
  mcui/check.py     `mcui check`; mcui/record.py `mcui record-fixtures`
  tests/            pytest; fixtures/lxd hand-written, fixtures/recorded from the
                    test cloud; integration/ opt-in live tests (MCUI_IT_CONFIG)
  mcui/files.py     private (0600) SQLite files
frontend/           React + TS + Vite SPA
  screenshots/      invented demo cluster + Playwright shooter (make screenshots, D59)
deploy/             production: install.sh, mcui.service, mcui-cli, config.example.toml (D63)
  container/        Containerfile, entrypoint.sh, Podman Quadlet, compose.yaml (D64)
docs/dev/PLAN.md        phased delivery plan
docs/DEPLOY.md      production guide (bundle + systemd, containers)
docs/dev/LIVE-TESTS.md  checks only the owner can run
docs/HOST-METRICS.md node_exporter install and lock-down
Makefile            dev tasks (make help)
scripts/pre-commit  lint+test+email gate
scripts/commit-msg  rejects Claude session URLs in messages (D66)
scripts/build_version.py  build versions: release tag check, X.Y.Z.devN for edge (D67, D68)
.github/workflows/  ci.yml (every push), release.yml (tags vX.Y.Z; edge after CI on main, D67/D68)
docs/dev/RELEASING.md   how to cut a release
scripts/bundle.sh   offline Ubuntu bundle (make bundle)
scripts/lxd_api.py  dev aid: LXD API calls/exec/push with the dev certs
CLAUDE.md           session brief: read-first list, hard rules, environment, gotchas
docs/dev/REQUIREMENTS.md  requirement IDs and tiers
docs/dev/LXD-API-SURFACE.md  LXD REST path reference
docs/CONFIGURATION.md    config reference (tool side)
docs/LXD-CREDENTIALS.md  certs + LXD-side setup
docs/CEPH-METRICS.md     MicroCeph mgr prometheus setup
```
