# Disaster recovery between two MicroClouds: design proposal

**Status: approved by the owner (2026-12-13, D114), with the readiness check added;** all
seven decisions as recommended. Built in phases R1–R3, tracked in `agents.md` Status. R1
built 2026-12-13; the readiness check changed by what LXD does (2a).

## Why, and what it rests on

The app manages one MicroCloud. A second MicroCloud (another site, another room) can keep
copies of chosen projects and take over if the first is lost. LXD 6.10 (MicroCloud 3.4 LTS)
does the work itself with **cluster links** and **replicators**; the app makes them easy to
set up, shows whether protection is working, and guides failover and failback.

Proven live in two test clouds (LIVE-TESTS, 2026-12-13): a bidirectional link by token; a
project of the same name on each side (`replica.cluster` naming the other's link), the
primary `leader`, the secondary `standby`; a replicator on the primary copies its instances
and the custom volumes attached to one instance only, incrementally, with a snapshot before
each run (6 s first, 5 s after, for a small container); the standby refuses to start
anything; promotion with the primary unreachable needs no force; a restore run pulls the
secondary's changes back for failback.

LXD's REST, all as operations the app already follows:

| What | Call |
|---|---|
| Links | `GET/POST/DELETE /1.0/cluster/links`, a trust token from the first side's create |
| Link permissions | `/1.0/auth/groups` (the link's identity is put in a group) |
| Replicators | `GET/POST/PATCH/DELETE /1.0/replicators?project=`; `last_run_status`, `last_success_at`, `last_success_oldest_snapshot_at`; config `cluster`, `schedule` (cron) |
| Run, restore | `PUT /1.0/replicators/<r>/state?project=` (a run; restore mode for failback) |
| Promote, demote | `PUT /1.0/projects/<p>/state` (`?force=true` to force); a project's `replica_mode` |
| Metrics | `lxd_replicators`, `lxd_replicator_last_run_status`, `lxd_replicator_last_success_timestamp` (from the database leader) |

## The proposal

**One app per MicroCloud** (as today). Each site runs its own microcloud-ui; linking the
two is a token copied from one app to the other. The app never needs the other cloud's
credentials.

### 1. Linked MicroClouds (cluster admins)

A **Disaster recovery** page (a beta, switched on in Settings like Kubernetes and Ceph
maintenance; shown only when LXD has the `cluster_links`, `replicators` and
`project_replica_mode` extensions, so not on MicroCloud 2.x):

- the linked MicroClouds: name, the addresses LXD reaches them on, status, type;
- **Link another MicroCloud**: on this side, a name and **Get a token** (shown once, to
  paste into the other app); on the other side, **I have a token**. The app makes a
  bidirectional link and puts the other cloud's identity in an auth group of its own
  (`mcui-dr-<link>`), granted only `operator` and `can_edit` on the projects being
  protected (LXD's least-privilege advice), never server `admin`;
- delete a link (refused while a replicator or project uses it, as LXD's `used_by` says).

### 2. Protecting a project (cluster admins)

On a project's page, a **Disaster recovery** section:

- **Protect this project** (primary side), a short wizard:
  1. choose the linked MicroCloud;
  2. checks, each said plainly and the first two blocking: the project has its own
     profiles (LXD #19726: a restore fails otherwise), custom volumes are enabled in it
     (else its volumes aren't copied), volumes shared by several instances (not copied:
     they must exist on the other side), networks and storage pools its instances use
     (they must exist there with the same names);
  3. a schedule (default hourly; `@daily`, a cron line, or none);
  4. the app makes the replicator, sets `replica.cluster`, adds the project to the link's
     auth group, and says what to do on the other side.
- **On the other side**, the same section offers **Accept as a standby** for a project of
  that name from a linked cloud: it creates the project (same name, own profiles copied
  from the primary's definitions on request), sets `replica.cluster`, demotes it to
  `standby`. Then the primary promotes its own to `leader` and runs the first copy.
- **Status**, for anyone who can see the project: its role (leader, standby, not
  protected), the replicator's last run and its result, **last good copy** (the RPO, with
  its age), the next run, a graph of the copy's age from the metrics; **Copy now** and the
  schedule for cluster admins.

### 2a. What the standby needs, and the readiness check

A replicator copies **instances** (config, root disk, snapshots) and the custom volumes
attached to one instance only. Nothing they depend on is copied; an instance's config
names it, so it must exist on the standby under the same name:

| What | Copied? | On the standby |
|---|---|---|
| Instances, their snapshots, volumes attached to one instance | yes | arrive stopped |
| Volumes shared by several instances | no | must exist there, kept in step another way |
| Storage pools | no | same names |
| Networks (OVN, bridge) | no | same names; fixed addresses must fit their subnets (simplest: the same subnet, as the clouds are separate) |
| Profiles | no | the same ones in the project (#19726: a failback fails without them) |
| ACLs, forwards, load balancers, peers, zones | no | their own, on the standby's uplink addresses |
| Images | no | not needed by the copies; only to launch new instances |
| The project's settings and limits | no | its own project ("Accept as a standby") |

**The readiness check** is a standing check, not only the wizard's: each protected
project shows what's missing or different on the standby, and the alert turns to warning
when a project stops being ready (someone adds a NIC on a new network). It's worked out
**on the standby, from the copies themselves**: they carry their config, so the standby's
app checks their networks, pools and profiles exist there, their fixed addresses fit,
and shared volumes are present, with no credentials crossing between the apps. Before the
first copy (nothing to read yet), the wizard's checks on the primary stand in. Forwards
and load balancers can't be matched across sites by the app; the guide and the failover
dialog say so.

Profiles can be copied to the standby with a button (R2): safe to copy. Networks,
forwards and load balancers aren't: they depend on each site's uplink and addresses, so
the app shows the difference and leaves creating them to the admin.

**Found live (2026-12-13, `scripts/live/dr_replicators.py`, LXD 6.10.3):** LXD **refuses
to copy** an instance whose network, storage pool or profile is missing on the standby, or
whose fixed address doesn't fit the standby's network of that name. It copies the rest;
the run is `Failed`, and the leader gets an LXD warning "Replicator run failed" on the
replicator, "Replication of 3 out of 4 instances failed", saying neither which nor why (the
durable operation says only "One or more child operations failed"). So a standby never
holds a copy it couldn't start, and **the standby-side check mostly can't fire**: it
catches only what goes after a copy (a profile, a shared volume). What's missing shows as
failing copies on the leader, with LXD's count. R1 as built: the leader shows LXD's
warning and a plain list of what to check; the standby shows its copies and any gap. **Decided
by the owner (2026-12-13: "3 now, 1 in R2"):** now, an LXD issue asking it to say which
instances failed and why (drafted, filed on the owner's "file it"); in R2, the two apps
exchange their lists of instances over the link, so the leader's page names what isn't
on the standby (no credentials for the other cloud: decision 1 stands).

### 3. Failover and failback (cluster admins)

- **Fail over** on the standby side: says whether the primary answers (if it does and is
  still `leader`, it explains split-brain and offers a planned switchover instead); then
  promotes, and offers to start the instances (all, or chosen, in order). It says plainly
  what LXD doesn't do: traffic, addresses and DNS still point at the old site.
- **Fail back** (guided, step by step, each one checked before the next): stop the
  instances on the original primary, demote it, stop them on the current leader, run the
  replicator in restore mode on the original primary, demote the current leader, promote
  the original, start the instances.
- **Planned switchover**: demote first, one more copy, then promote (no data lost).

### 4. Alerts

A rule `replication` (thresholds editable, as the others): a protected project's last
good copy older than twice its schedule (warning) or four times (critical); a failed run
(warning); a standby whose leader can't be reached (info). Linked to the project's page.
Reported once per cluster (the metrics come from LXD's database leader).

### 5. Docs, tests

- A guide page `docs/DISASTER-RECOVERY.md`: what it protects and doesn't, linking two
  MicroClouds, protecting a project, failover and failback, limits and LXD's bugs;
  glossary rows (RPO, leader, standby, cluster link); demo data and screenshots.
- Fixture tests from recorded answers; a live check in the DR rig,
  `scripts/live/dr_replicators.py` (the spike, as a repeatable test: link, protect, copy,
  fail over, fail back, through two scratch apps).

## Phases

| Phase | What | Rough size |
|---|---|---|
| R1 | The switch, LXD extension detection, the page read-only: links, protected projects, roles, last good copy, its history graph; the readiness check (on the standby); the alert rule | one session |
| R2 | Link (token both ways, least-privilege group), protect, accept as standby (copying profiles), copy now, schedule | one to two sessions |
| R3 | Failover, planned switchover, guided failback | one session |
| Later | Ceph RBD mirroring (LXD's `ceph.replicator`), Kubernetes clusters (parked: the nested test clouds' networking first) | — |

Each phase: two code reviewers, the live check in the DR rig, the guide and screenshots,
docs reviewers and the owner's +1, as usual.

## Limits to say in the guide

- LXD 6.10 and later (MicroCloud 3.4 LTS); not on MicroCloud 2.x.
- Only instances and their own volumes are copied: the standby needs the same storage
  pools, networks and profiles by name, volumes shared by several instances, and its own
  forwards, load balancers and DNS (the table in 2a, said for a reader).
- Changing replica modes doesn't move traffic.
- The copy is as fresh as the last good run: data since then is lost in a failover.
- LXD's own bugs: a restore needs the project's own profiles (#19726).

## Decisions (approved by the owner, 2026-12-13: "yes please … +1 to implement")

1. **One app per MicroCloud, linked by a token** (recommended), rather than one app
   managing both clouds.
2. **Cluster admins only** for linking, protecting and failing over; anyone who sees a
   project sees its protection status (recommended).
3. **A least-privilege auth group per link** (recommended), not server `admin`.
4. **A beta switch on Settings**, off by default, like Kubernetes (recommended).
5. **The default schedule:** hourly (recommended), or daily.
6. **After a failover, start the instances** by default, with a choice (recommended), or
   leave them stopped.
7. **Phase order** R1, R2, R3, starting with R1.
