# Live tests for the owner

Everything below was built and fixture-tested but **not** run live by the Claude
session, either because it can't be confined to the `mcui-test` sandbox (D41) or
because it needs a real browser or a VM. Start the app as in the README
(`MCUI_CONFIG=~/.config/mcui/config.toml make serve`, then http://127.0.0.1:8000)
and sign in as an admin.

Tick each item and note anything odd; the audit log (`/api/audit`) records every
change with its LXD operation id.

## In a real browser (any instance)

| # | Steps | Expect |
|---|---|---|
| B1 | Instance → **Console** tab → Terminal | A shell prompt; typing works; resizing the window re-wraps (`stty size` changes); `exit` shows "[session ended]"; Reconnect opens a new shell |
| B2 | Same, on an instance on a *different* member from the one in `endpoints[0]` | Works the same (websockets go to the member running the instance) |
| B3 | **Console** tab → Text console on an **Ubuntu** container | A login prompt after pressing Enter. **Passed 2026-11-11** on the owner's Ubuntu containers and VMs. The Alpine and Debian sandbox containers send nothing to their console, even attached directly to LXD; that comes from the images, not from mcui |
| B4 | **Files** tab: browse `/etc`, follow a symlink, download a file, upload two files, create a folder, delete them | All work; uploads appear with mode 0644; deleting a non-empty folder shows LXD's refusal |
| B5 | **Images** → Upload image file… with a unified image tarball (`lxc image export <alias>` gives one) and an alias | Image appears with the alias once the import finishes |
| B6 | Overview / instance graphs in light and dark mode | Axes, legends and chart colours readable |

## Needs a VM (the sandbox allows none)

| # | Steps | Expect |
|---|---|---|
| V1 | Create a small VM (e.g. `images:alpine/3.22`, VM) in a project of your choice | Created and started |
| V2 | Console tab → **Graphical console** | The VM's screen; keyboard and mouse work; **Send Ctrl+Alt+Del** reboots/acts; **Full screen** works; Reconnect after closing works |
| V3 | Console tab → Text console on the VM | Serial console output/login. **Passed 2026-11-11** (Ubuntu VMs) |
| V4 | Files tab on the running VM | Works (via lxd-agent); on a stopped VM the tab explains it needs a running VM |
| V5 | Move the VM with **Live migration** ticked | Moves without stopping (needs `migration.stateful=true`) |

## Cluster-wide actions (can't be confined to the sandbox)

| # | Steps | Expect |
|---|---|---|
| C1 | Member page → **Evacuate** a member at a quiet time, mode *stop* or *migrate* | Toast follows the operation to the end; member shows *Evacuated*; instances moved/stopped as chosen |
| C2 | Same member → **Restore** | Member *Online*; instances back |
| C2b | Member page → **Evacuate** with another member already evacuated, then **Cancel**; on mixed CPUs with a running stateful VM on it, open **Evacuate** (Default mode), then switch to *migrate* | The dialog warns that another member is out, naming where instances would run and the voters left. It names the VMs that would live-migrate and the CPU models; the second warning disappears with *migrate*. During a real evacuation or restore, the progress line shows LXD's step and the instances on the member |
| C2a | LXD 6.9+: with one member evacuated, **Evacuate** a second one, then **Cancel** the force prompt | On three members LXD 6.10 does **not** refuse (see below). Don't run this on a cluster in use |

Done on LXD 6.10 (2026-11-13, member 2, Default mode): C1 moved four instances in about two
minutes, each down for a few seconds, and the member's OVN gateway moved off it. C2 failed
the first time: a VM with `migration.stateful=true`, live-migrated out without trouble,
failed to live-migrate back ("Failed restoring checkpoint"). LXD stopped it and left the
member evacuated. With that VM stopped, a second Restore moved everything back; a stopped
instance comes back stopped.

The cause was the members' CPUs. Members 1 and 2 have a Xeon D-1518 (Broadwell); member 3
has a Xeon D-2123IT (Skylake, with AVX-512). QEMU on member 2 refused the VM's state
("Failed to set XSAVE: Invalid argument" in its `qemu.log`), because a VM that has run on
the newer CPU can't resume on the older one. Live migration works only onto the newer one.

On a cluster with mixed CPUs, set `cluster.evacuate=migrate` on stateful VMs. They then
restart rather than live-migrate when a member is evacuated and restored.

C2b, the dialog part, passed on 2026-11-13: evacuating member 3 named its stateful VMs
and the CPU models, and the warning went away with *migrate (cold)*. The progress line
hasn't been seen during a real evacuation yet.

C2a on LXD 6.10 (2026-11-13, members 1 then 2):
- **LXD didn't refuse the second evacuation.** Evacuating member 1 demoted it from database
  voter, which left two voters. LXD's check (`checkEvacuationQuorum`) takes a majority of
  two as one, so it let member 2 go too. Every instance moved to member 3, which for a while
  was the only database voter. Raft needs two of two, so this looks like an LXD bug.
- **Restoring member 2 then failed twice** on the CPU difference above: its VMs had
  live-migrated to member 3's newer CPU. Each failure left member 2 evacuated, with no
  database role again.
- **What worked:** stop the VMs, restore member 2, then restore member 1. LXD runs only
  one evacuate or restore at a time ("An operation with this conflict reference is already
  running").
- **Autostart:** a stopped container with autostart set (`mirrors`) was started where
  the evacuation moved it.
| C3 | Warnings → Acknowledge / Reopen / Delete a harmless warning (e.g. the cgroup network priority one) | Status changes; deleted warnings come back if the condition persists |
| C4 | Projects → **Create** a throwaway project, edit its description/limits, **Rename** it, **Delete** it | Each step works; renaming/deleting a non-empty project shows LXD's refusal |
| C5 | Operations page while an image downloads | Running operation listed with Cancel; cancelling stops it |

## Networks (Phase 4; changes the real cluster, so yours to run)

| # | Steps | Expect |
|---|---|---|
| N1 | Networks → **Create network** → OVN, uplink `UPLINK`, name e.g. `test-ovn` | Created; its page shows the OVN gateway chassis and the router address in Allocated addresses; delete it afterwards |
| N2 | Create → Physical with a spare VLAN interface per member (if you have one) | Created on all members; per-member settings show each `parent` |
| N3 | Networks page and a network page in a real browser (light and dark) | Tables, per-member YAML boxes and the member selector are readable and work |
| N4 | On an OVN network: attach an ACL using `@internal`/`@external`, and add a forward from a spare `ipv4.ovn.ranges`/routes address to an instance | ACL applies; forward reaches the instance; remove both afterwards |

## Storage (Phase 4)

| # | Steps | Expect |
|---|---|---|
| S1 | Storage → a pool page and Custom volumes in a real browser | Capacity table/meter, history chart, per-member boxes (local pools only) readable |
| S2 | Create a volume in a project, attach it to a running container, check it's mounted, detach, delete | Each step works; delete refused while attached |
| S3 | On a VM: attach a **block** volume | Appears as a disk in the VM |

## Ceph (Phase 4)

| # | Steps | Expect |
|---|---|---|
| E1 | Ceph page in a real browser | Health line and checks, OSD/pool tables with meters, eight history charts, busiest disks with links |
| E2 | Stop the active mgr (`sudo microceph.ceph mgr fail`) and reload after ~30 s | Page keeps working from the new active mgr |

## OVN (Phase 4)

| # | Steps | Expect |
|---|---|---|
| O1 | Networks → OVN overview in a real browser | Uplink card with the router-address meter; OVN network table; links to networks, members and ACLs |
| O2 | After rebooting a member on MicroOVN 26.03: `sudo microovn.ovs-vsctl get open . other_config:flow-restore-wait` | Not `"true"`; if it is, clear it as in `docs/DEPLOY.md` (Supported releases). OVN overview shows an active gateway chassis per network, no error |

## Hosts (Phase 4g)

| # | Steps | Expect |
|---|---|---|
| H1 | Install node_exporter on some hosts as in `docs/HOST-METRICS.md`; run `mcui check` | `ok` for those hosts, `--` for the others; a wrong password shows `WARN ... HTTP 401` |
| H2 | Overview → Hosts in a real browser | Per host: CPU % (or load per CPU without node_exporter), memory (≈ without), swap, root disk and busiest disk, instances, allocated vCPU/memory with overcommit, network; meters turn amber at 60% and red at 85% |
| H3 | A member page | “Host (node_exporter)” graphs (CPU by mode, memory with cache/swap/ARC, filesystems, disk I/O and busy, pressure); without it, a note and LXD's memory graph |
| H4 | Load a host (`stress-ng --cpu 4 --timeout 60` in a sandbox container) | Host CPU rises within ~30 s and the CPU graph shows it as user time |

## Project users (Phase 6, D81)

Set `restricted=true` on a test project first (and restore it after); grant three project
users there: admin, operator, viewer.

| # | Steps | Expect |
|---|---|---|
| P1 | `mcui user grant <user> default admin` | Refused: `default` isn't restricted |
| P2 | As the project admin: create a container; then one with `security.privileged=true`, or a disk from `/` | The first is created; LXD refuses the others |
| P3 | As the operator: start, stop, then delete or create | Start and stop work; delete and create are refused (403) |
| P4 | As each user: open another project's instance, or try to start it | "Not found" (404) |
| P5 | As each user: the Instances, Operations and Overview pages, and the project picker | Only the granted project; no Storage, Ceph, Warnings or Users in the menu; Console and Files only for operator and admin |
| P6 | Open the event stream as the operator and start their instance | Only that project's events |

Done on the test cloud 2026-11-13 (P1–P6, 44 API checks and the UI as each user).

## Backups, moves, ISOs, peers (Phases 7 and 10a): in a real browser

The session checked all of these through the API on the test cloud (2026-11-13); what's
left is the browser itself: file pickers, upload progress and downloads.

| # | Steps | Expect |
|---|---|---|
| B1 | An instance's **Backups** tab: make a backup, then **Download** it | The toast finishes; the file is named `<instance>-<backup>.tar.gz` (or `.zst`, `.xz`) |
| B2 | **Instances → Import backup** with that file, a new name, an unrestricted project without limits | The toast counts the upload up, then the instance appears |
| B3 | The same into a restricted project | The dialog warns first; LXD refuses it (`volatile.*` keys) |
| B4 | **Move** the imported instance (stopped) to the restricted project | It moves; its page opens in the new project |
| B5 | A volume's **Backups** section, then **Volumes → Import backup** | Same as B1–B2, for a volume |
| B6 | **Volumes → Upload ISO** with a real installer ISO (a GB or more) | Progress in the toast; the volume lists as `iso` with its size |
| B7 | **Create instance**: VM, **Boot from an ISO** that one, **No image**, then start it and open the graphical console | The installer boots |
| B8 | A project's **Restrictions**: allow container low-level options | The page warns that it reaches the host; set it back |
| B9 | An OVN network's **Peers** → Add peer, peering back | Both sides show Created; instances on the two networks reach each other |
| B10 | A volume's **Copy…** to the other pool, then **Move…** to another project | The copy lists in its pool; the moved volume's page opens in the new project |
| B11 | On a cluster with local pools: **Move** a stopped instance (container and VM) from Ceph to another member's local pool, and back | One request in the UI; it lands on that member's pool and starts. VMs weren't testable in the session (no nested KVM) |

## Host paths and USB devices (D86): yours to run

The session checked a container in `mcui-test-2` through the app (2026-11-27): a host path
added and removed while running, a USB device node, LXD's refusals in a restricted
project, and the host-devices right. The folder browser was checked through the app on
member 1 (25 checks: on/off, listings, `/boot` mounted on the way, `/root` refused, hidden
folders and allowed paths for a project admin, the project removed when switched off).
Evacuation, VMs and the browser on the other members are left.

| # | Steps | Expect |
|---|---|---|
| U1 | On a container with a host path that every member has (e.g. an NFS mount), tick **Every member has this path** (or **Move it instead**), then **Evacuate** its member, then **Restore** | It's stopped, moved, started elsewhere with the path mounted, and comes back on restore. Without `cluster.evacuate=migrate`, it's stopped and stays on the member |
| U2 | A VM: add a USB device that's safe to take off its member (a spare stick), then a host folder | The device disappears from the member (`lsusb`) and shows in the VM; the folder appears at its path through the agent; **Remove** gives the device back. **Live migration** of the VM is refused while the folder is attached |
| U3 | As a project admin: without the right, the tab has no Add buttons; give them the right (**Users → Projects → Allow host devices**) | After reload they can add a path under the project's allowed paths, and LXD refuses one outside them |
| U4 | **Settings → Folder browser → Switch on**, then Add host path → **Browse** on an instance on each member, in a real browser; then **Switch off** | Folders list (first one after a few seconds); the NFS share's contents show once opened; switching off removes `mcui-server` (`lxc project list`) |

## Alerts (Phase 8a, D91): yours to run

The session checked every rule against the cluster and, in Chrome, the bell, toasts,
banner, acknowledging, history and a project user's view, with thresholds lowered
(2026-11-27). Then, in a throwaway VM in `mcui-test` (a nested 2-member LXD cluster and a
MicroCeph on RAM-backed loop OSDs), with default thresholds: a member's filesystem at
96%, a member stopped (offline after ~2 min; its disk alert kept, not cleared), evacuated
and restored, memory at 94%, clocks unsynchronised, the HTTPS certificate at 5 and 20
days, Ceph raw use, `OSD_NEARFULL`, `POOL_NEARFULL`, `OSD_BACKFILLFULL`, `OSD_FULL`
(critical), `POOL_FULL`, `MON_DISK_LOW`, `SLOW_OPS` and slow heartbeats, each firing and
clearing. `OSD_DOWN` didn't occur: with every OSD on one host Ceph doesn't mark one down.
Left: the same from real events on your hosts.

| # | Steps | Expect |
|---|---|---|
| A1 | Leave the app open while something real happens: an OSD nearfull, a member evacuated, a host disk past 85% | A toast on whatever page you're on, then the alert on **Alerts**; when it clears, it moves to History |
| A2 | Stop node_exporter or the active Ceph mgr on a member for a few minutes | A "Collecting … fails" warning; the Ceph and host alerts already open stay rather than clearing |
| A3 | A member offline (reboot one at a quiet time) | A critical alert and the banner within about a minute; cleared once it's back |

## Sending alerts out (Phase 8b, D94): yours to run

The session sent to a random topic on the public ntfy.sh (2026-11-28, demo content only):
a single critical alert arrived at priority 5 with its link, two changes as one message;
the single message repeated its title in the body, fixed and seen again. Everything else
is checked against recorded request formats. These need your accounts:

| # | Steps | Expect |
|---|---|---|
| N1 | Settings → Notifications → Add channel → Slack (an incoming webhook to a test channel) → Send test | "Sent"; the message in Slack with a yellow bar, linking to the app if `public_url` is set |
| N2 | The same for Discord and for a Teams **Workflows** webhook | A Discord embed; an Adaptive Card in Teams (Teams says "Sent" once the workflow accepts it: check it posted) |
| N3 | Telegram: a bot from @BotFather, Start it, then Find chat → Use → Save → Send test | The chat listed by name; the message in Telegram |
| N4 | ntfy on your phone, subscribed to the channel's random topic; lower a threshold so a real alert fires, then put it back | A push notification when it fires and a low-priority one when it clears; one message for several alerts in the same check |
| N5 | A project admin (a test user) adds a channel on their project's page | Accepted for a public https URL; refused for an address on your network; the channel gets only that project's alerts |
| N6 | Break a channel (revoke the Slack webhook) and wait ~35 minutes with an alert firing | Log shows the retries; "Notifications to … are failing" on Alerts; Send test after fixing it clears it |
| N7 | Email: a channel to your mail server or provider (STARTTLS on 587 with a sign-in; Gmail with an app password if you have one) → Send test | "Sent"; the email arrives with a plain and an HTML part, From "microcloud-ui", links to the app; a wrong password shows the server's "535 …" in the Log |
| N8 | Email: a cluster channel to a relay on your network with Security None (port 25), if you have one | Sent without a sign-in; a project admin isn't offered None, and needs a username and password |
| N9 | Email with **Microsoft 365** OAuth2 (an app registration, ALERTS.md steps) → Send test | "Sent"; a wrong secret shows "sign-in: HTTP 401: invalid_client" in the Log |
| N10 | Email with **Google** OAuth2: an OAuth client with the redirect URI the form shows → Save → Sign in → Send test | Google's consent page, back to the channel list without "(not signed in)"; the email arrives; another user can't finish the same sign-in |

**Two-factor sign-in (D99).** Checked with the RFC 6238 test vectors and the app's own
tests; these need a real phone or key:

| # | Steps | Expect |
|---|---|---|
| T1 | Your account → Add an authenticator app, scan with Google or Microsoft Authenticator (and Yubico Authenticator with a YubiKey, if you have one) → code → Turn on | Recovery codes shown; signing out and in asks for the code, and the app's code works |
| T2 | Sign in with a recovery code | Works once; the same code is refused the second time |
| T3 | Settings → Sign-in → cluster admins; sign in as another admin without two-factor | Asked to set it up before anything else |
| T4 | Users → Reset two-factor on a test user (with your password and code) | They're signed out and sign in with their password alone |
| T6 | At a name over https with a trusted certificate (or `http://localhost:8000`, not 127.0.0.1): Your account → Add a security key or passkey with a YubiKey (and a phone passkey or Windows Hello / Touch ID if you have one) → sign out and in with Use your security key | The key is listed with its last use; signing in takes a touch |
| T7 | Remove the key (password); with two-factor required and it your only factor | Refused until another key or an app is added |
| T5 | Sign in as the break-glass account | An alert "The break-glass account … signed in", sent to your channels; gone after an hour |

**Single sign-on (D98).** Dex signs in through the app in CI on every build; these need
real providers:

| # | Steps | Expect |
|---|---|---|
| O1 | Google Workspace (or Cloud Identity Free): an Internal OAuth client, its primary domain in the app → Sign in with it | Signed in with no access; a cluster admin grants a role on Users; your personal Gmail is stopped by Google itself ("org_internal") |
| O1b | The same with the audience External (you as a test user) and the domain in the app | Your personal Gmail gets past Google and is refused by the app ("isn't allowed here") |
| O2 | A personal Google account listed by address (External audience, you as a test user) | Signs in |
| O3 | Entra: a free tenant, an app registration, the tenant by domain → sign in | Signed in; an account from another tenant is stopped by Microsoft (AADSTS50020) unless invited as a guest |
| O4 | Keycloak or Authelia in a throwaway VM, generic provider, allowed domain | Signs in; an address outside the domain is refused |
| O5 | Switch password sign-in off (with a provider set up), naming one local account | Others are refused a password; the break-glass account and the named one sign in |

Kubernetes clusters with k3s (experimental, D102): its live tests are in [`docs/experimental/k3s.md`](experimental/k3s.md#live-tests). <!-- experimental: k3s -->

## Already verified live by the session (for reference)

Sandbox `mcui-test` (D41): instance create (local and remote images), start/stop/
restart/freeze/unfreeze, config update, snapshot create/rename/restore/delete,
copy, rename, move to another member, publish, delete and force delete; exec
terminal across members with resize; file list/upload/download/mkdir/delete
(3 MB byte-identical round trip); profile create/update/rename/delete; image
alias add/remove, edit, import from `images:`, delete; project description
update; `/api/events` relay; network create/edit/per-member edit/delete of a
`mcui-test-br` bridge on the real cluster (D41 extension); ACL create/edit/attach/
rename/delete and bridge forwards on it; volumes on Ceph RBD in `mcui-test`; pools and volumes
on zfs/btrfs/lvm/dir in the throwaway LXD; metrics history, graphs' data and Top-N.
