# UX review (2026-12-19) and its plan

Two UX/HCI reviewer agents (D115) walked every page and dialog of the demo cluster and
the frontend code: a **newcomer** to MicroCloud, LXD, OVN and k3s, and a **seasoned
operator** who runs LXD daily. Their findings were checked against the code; this is the
plan the owner agreed (2026-12-19). It's all developed on `main` (edge builds as usual),
then released together as **0.9.0**.

Each item ships with its tests, the two-agent code review, user docs and screenshots, as
any change. Tick items off here as they land.

## Owner's decisions (2026-12-19)

1. **Restrict first** when protecting a project stays opt-in; its warning gets shorter.
2. **A deeper orange** where text sits on it (buttons, links), for contrast; still Ubuntu
   orange.
3. **A left sidebar** for the menu, grouped.
4. **Rename the "Ceph maintenance" tab** (e.g. "Health & space"), now that member
   maintenance uses the word.
5. **Phones:** the on-call pages only (Alerts, the Overview, an instance's page); **tablets:**
   as much of the app as possible.
6. **Release:** develop all four stages, then cut 0.9.0.

## U1: safety

- [x] U1.1 **Maintenance for a member with Ceph OSDs:** evacuating offers Ceph's `noout`
  (run by the app where it has Ceph access, else a command to copy); restoring offers to
  unset it; a banner while it's set; an alert when it's left set. Rename the Ceph tab (4).
  *Done:* `osd set-group noout <host>` (that member's disks only); the actions' key gets
  `noout` and no other flag (lab); Ceph's own `OSD_FLAGS` warning is the alert while it's
  set (now titled); the tab is **Health & space**, its address unchanged.
- [x] U1.2 **Take over:** always styled as dangerous; the dialog states what's lost (the
  last good copy's age); disabled while the other side is live until force is ticked; the
  project's name typed to confirm. *Done:* the age comes from the standby's own snapshots
  (`GET …/copy-age`), so it works with the other side gone.
- [x] U1.3 **Force stop** confirmed; bulk dialogs list the instances; bulk actions run a few
  at a time, not all at once. *Done:* bulk Delete already listed them (now by project);
  bulk Stop and Restart ask too; four at a time.
- [x] U1.4 **Typed confirmation** (a `Confirm` option) for: delete a project, delete a
  Kubernetes cluster, unlink, stop protecting, forced evacuation, take over.
- [x] U1.5 **Grant** disabled when LXD would refuse it, with a link to restrict the project;
  removing a grant confirmed; deleting a Kubernetes address pool styled as dangerous and
  confirmed. Protect's restrict warning shortened (1).

## U2: finding things

- [x] U2.6 **A left sidebar** (3): Overview; Compute (instances, profiles, images); Storage
  (pools, Ceph); Networks; Kubernetes; Disaster recovery; Alerts; Admin (projects, users,
  audit, operations); Settings last. *Done, adjusted in review:* Overview and Alerts on top;
  Compute; Storage ("Storage pools", Ceph); Networking; **Beta** (Kubernetes, Disaster
  recovery); Manage (Projects, Users, Operations, Audit, Settings); a skip-to-page link.
- [x] U2.7 **Settings in tabs**; the Alerts page gets "Where alerts go" (the channels).
- [x] U2.8 **A health strip on the Overview:** members, Ceph, OVN, alerts, disaster recovery
  (oldest copy), Kubernetes; the members' Warnings link to the warnings.
- [x] U2.9 **Space used per storage pool** (and per member for local pools), matching what
  pool alerts say; the Overview's Disk column says it's the host's disk.
- [x] U2.10 **Kubernetes:** the landing page leads with "Create a cluster" and a readiness
  checklist; address pools and DNS in their own setup view; the cluster page in tabs.
  *Done:* the landing page's own tabs (Clusters | Addresses and DNS, `?tab=setup`: not a
  route, which a project named "setup" would shadow); the cluster page's tabs by `?tab=`,
  which the upgrade-stopped and image-update alerts link to.
- [x] U2.11 **Disaster recovery:** protect from the disaster recovery page; a step indicator
  across the two sites; the familiar words beside the buttons ("Take over here
  (failover)"); each project's actions in one row, dangerous ones last.

## U3: everyday speed

- [x] U3.12 **Sortable tables** (one shared component, `aria-sort`), search and filters in
  the URL. Done on Instances, the Overview, Users, Custom volumes and Ceph's OSDs; Custom
  volumes also got its own menu entry (project admins had no way to it).
- [x] U3.13 **The instance page:** a summary line (addresses, image, limits, profiles), a
  one-click Terminal, a clear message while a VM's agent isn't up.
- [x] U3.14 **Create instance:** an Advanced section; placement as one choice (member,
  cluster group, or LXD chooses); profiles in a visible order; a warning on Privileged.
- [x] U3.15 **Users:** create and grant in one dialog; role names that don't clash; "Who has
  access" on each project's page.
- [x] U3.16 **Notification channels:** projects and rules picked from lists; which kinds
  reach a phone; an ntfy subscribe link and QR code; the guide's quick start, and the
  projects filter's warning (no cluster-wide alerts).
- [x] U3.17 **Toasts:** successes go after a few seconds, each links to what it changed; the
  header counts what's running.
- [x] U3.18 *(optional)* Ctrl+K jump box; CPU and memory columns on Instances.

## U4: polish and accessibility

- [x] U4.19 **Contrast:** the deeper orange (2) where text sits on it (light `#c7441a`,
  4.9:1 with white; dark to match); muted text checked in both themes.
- [x] U4.20 **Dialogs and tabs:** native modal dialogs (focus kept inside, Escape anywhere,
  focus returned), tabs as `tablist`, status not by colour alone.
- [x] U4.21 **Narrow screens (5):** Alerts, the Overview and an instance's page usable on a
  phone; the sidebar collapses and tables scroll inside themselves; tablets get as much as
  possible.
- [x] U4.22 **Less text per visit:** one-line summaries with "Why?" disclosures; glossary
  tooltips (done as column legends, which work on touch); one plain explanation of "restricted"; developer-ish columns (goroutines,
  metrics port) to the member page.
- [x] U4.23 **Consistency:** one button hierarchy and one status badge; "Close" instead of
  Cancel and Done where changes apply at once; project scoping worded the same everywhere.
- [ ] U4.24 **Demo and first run:** the demo's projects get `used_by`; a first-run hint on
  sign-in; an empty Overview points to creating an instance.

## Left out

Ticking "Restrict it first" by default (decision 1); removing the Overview's live
instance table (useful as it is); silencing or snoozing alerts (a feature, for later).
