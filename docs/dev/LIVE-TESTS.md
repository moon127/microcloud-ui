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
| N9 | Email with **Microsoft 365** OAuth2 (an app registration, ../ALERTS.md steps) → Send test | "Sent"; a wrong secret shows "sign-in: HTTP 401: invalid_client" in the Log |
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

## Kubernetes (beta, D102, D105)

Switch it on (Settings, as [`../KUBERNETES.md`](../KUBERNETES.md) says), in an unrestricted project with room for the VMs. The session ran K1's create and delete jobs against `mcui-test` (one node, an API load balancer, the API reached through it); the UI itself is yours to try.

| # | Steps | Expect |
|---|---|---|
| K0 | Kubernetes → Load balancer address pools: add an API pool below the OVN range (`first-`); a subnet outside the uplink's subnet (BGP); one inside the OVN range | The pools and their next free addresses; the last refused ("overlaps") |
| K1 | Kubernetes → make a one-node cluster, the API on the next free address in the pools | Each step shown; ready in about five minutes; the nodes table Ready; the API on the address offered |
| K2 | Download kubeconfig; `kubectl get nodes`, `kubectl get storageclass` | The node; `ceph` (default) and `cephfs` |
| K3 | A PVC on `ceph` and one on `cephfs`, used by a pod | Bound; `csi-…` volumes on the Volumes page |
| K4 | Delete the cluster, keeping volumes off | VMs, load balancer and identity gone; the `csi-…` volumes too |
| K5 | A restricted project | The form says why it can't |
| K6 | A cluster on an older release (e.g. the previous minor's newest): its page offers the next; Upgrade, with a volume in use | The steps shown; Ready on the new version; the volume's data and the kubeconfig still work; the snapshot listed on the first node |
| K7 | Three nodes, Upgrade | Each node drained, upgraded and uncordoned in turn; the API answers throughout |
| K8 | Deploy an app into a new stack: a database (postgres, a ceph volume, its password from a stack secret) and an app that uses it (another app's address, the same stack secret) | Both ready; the app's logs show it connected; the claim on the Volumes page as an LXD volume |
| K11 | Import a Compose file with two services (an app and its database, a named volume, a password marked Secret) into a new stack | Both deployed, the database first; the app reaches it by name; the password write-only |
| K12 | A services pool; deploy an app with a port on a MicroCloud address (empty: the next free one), then one asking for an address; `kubectl expose deployment … --type=LoadBalancer` | Each reached from the LAN on its address; `kubectl get svc` shows it; deleting the app or Service removes its load balancer (Networks → Load balancers) |
| K13 | Switch the web address on with a CA domain; deploy an app with a host name and HTTPS from the cluster's CA, one with plain http, one with a certificate of mine; trust the CA on a laptop | Traefik on an address; each answers by its name (http to https where it's on); the browser trusts the CA's; with the cluster's CA, a name outside its domain is refused |
| K14 | A routed OVN network with DHCP ranges leaving room: add an API pool and a Services pool inside it; make a cluster on it with the API on the next free address; an app on a MicroCloud address | The API and the app on the network's own addresses, reached from the LAN; a pool overlapping DHCP refused |
| K15 | Let's Encrypt **staging**, HTTP-01: a public name pointing at your public address, port 80 (and 443) forwarded to the web address; an app with that host name and Let's Encrypt | Its certificate issued (staging: untrusted issuer "(STAGING)"); renewals left to cert-manager |
| K16 | Let's Encrypt **staging**, DNS-01: the bind9 zone and key as [the guide](../kubernetes/networking.md#example-a-zone-for-dns-01-with-bind9) shows; an app with a name in the zone, LAN-only | The TXT record written and removed by cert-manager; the certificate issued with no port open |
| K17 | Switch to **production** for one name | A trusted certificate |
| K18 | The MicroCloud's zone for clusters; a cluster on it with a wildcard: its key's lines added to bind9; an app on the cluster's wildcard | `*.<cluster>.<zone>` issued by DNS-01 with the cluster's own key; the app served with it, no certificate of its own |
| K10 | Edit an app: a new image tag, a variable removed, a config file added; then Update image; Show its YAML and change replicas (cluster admin) | Each a rolling update; the removed variable gone from the pod; the file at its path; YAML applied |
| K19 | A StatefulSet of three replicas on `ceph`; scale it to 2 and back; update its image; delete it with its volumes | One pod per node, `data-<app>-0..2` bound, each its own data; `<app>-0.<app>` resolves from another replica; scaled down, the third claim kept and its data back on scale-up; rolled one by one; claims and LXD volumes gone |
| K21 | Volumes page: grow an app's claim, then edit the app; snapshot it, change its data, restore the snapshot to a new claim and deploy an app on it; delete the snapshot, then the unused claims | Grown online (df in the pod), the edit keeps the size; the snapshot ready and an LXD snapshot of the volume; the restored claim has the old data; LXD volumes and snapshots gone |
| K22 | Your NAS: add an NFS export (read-only) and an SMB share with a read-only account, both for the cluster; deploy Jellyfin from its template into a new stack on the NFS share, and Plex into another stack on the same share; mount the SMB share in a third app (Use in a stack, then Also mount); change the SMB account to a wrong password, then scale its app to none and back | Both mounted, files readable, writes refused on read-only; one share in two stacks (each with its own claim); the wrong password said in the app's events (`FailedMount`); the share can't be deleted while a stack has it |
| K23 | From a template: WordPress on a MicroCloud address, Nextcloud with a host name and HTTPS, Jellyfin and Plex on your NAS share, Immich with uploads on a share, Paperless with office documents | Each checked, then deployed in order; each starts and answers; generated passwords never shown; deploying one twice into a stack refused |
| K24 | A scheduled job (`alpine`, `date >> /out/log` on a `cephfs` claim) every minute; Run now; Pause, then Resume; a job that exits 1 with one retry; delete both | A run a minute, Run now's marked "by hand"; paused: no runs, Run now still works; the failing job's two pods and "BackoffLimitExceeded"; deleted with their pods |
| K25 | An app on `nginx:1.26` and one on `latest`; Check images now | 1.26: a newer version in its major (Use it updates); `latest`: current until the tag moves; a private registry's image checked with its credentials |
| K26 | Helm: install a small chart (e.g. a single-pod one) into a new stack with a value set; change its version; uninstall it; delete a stack with a chart in it | The release listed (deployed, revision 1 then 2), its Job's log; the value in effect; uninstalled and gone from the list; the stack's chart uninstalled before the stack goes |
| K27 | Per-user kubeconfigs: a viewer's and an admin's; `kubectl auth can-i` with each; demote the admin to viewer (wait a minute); revoke one; download in Firefox and Safari | The viewer reads pods in a stack, not Secrets, nothing in kube-system; the admin anything; demoted, the admin's can no longer create; revoked: Unauthorized within about 15 s; the file saved in each browser |
| K29 | (Done by the session on 2026-12-07, one node, through the service; yours in the browser.) A small one-node cluster: deploy an app; Take a snapshot now; delete the app and deploy another; Restore the snapshot | The API down for a minute or two; the first app back, the second gone (its volume left in LXD); a kubeconfig made before still works; the note says what was restored |
| K30 | (With the headroom) three servers and a worker: Restore a snapshot from before the worker was added | Every server stopped, the first restored, the others joined again (etcd three members); the worker Ready again; the API's load balancer answers |
| K31 | Room for pods: an app asking for more memory than a node has free | Its pod listed as can't be placed, with the scheduler's reason; the figures add up with `kubectl describe nodes` |
| K32 | Two apps in a stack named `api` and `api-2`; break `api-2`'s image | `api`'s page shows none of `api-2`'s events |
| K33 | (0.6.0) Settings: switch Kubernetes on, then off; make a cluster and try to switch it off; upgrade an install that had `features = ["k3s"]`, with Experimental features switched off on Settings and left out of a channel, and an open Kubernetes alert acknowledged | On: the menu entry at once, its pages; off: gone, `/api/kubernetes/clusters` 404; refused while the cluster exists, naming its project; the upgraded install has it on, with a warning to take the line out; Kubernetes switched off and left out of that channel too; the alert still open and acknowledged, under Kubernetes, not sent again |
| K34 | (0.6.2) A cluster with an app; load it (e.g. `kubectl exec` a busy loop, or an app with a 64Mi limit that fills its memory); wait a minute | **What pods use** lists it first with the right figures (`kubectl top pods`), flagged over its request or near its limit; the app's **Use over time** draws its pods; a viewer sees the stack's pods named, the cluster's own namespaces only as totals |
| K35 | (D116) Minecraft Bedrock from its template on a MicroCloud address, started from your old server's files on a NAS share (or a new world); join from a phone or Windows by the address, port 19132; play a minute with two players; untick **Keep mounting** and restart | The world (and its name) is yours, not a new one; both players in and moving (each on a UDP port of 19140 to 19149); after the restart, the world as you left it. The session checked everything short of a client (below, 2026-12-21) |
| K36 | (D116) The first Home batch, each from its template: AdGuard Home as your devices' DNS for a day; Mosquitto with a device publishing; Mealie importing a recipe; LubeLogger with a fill-up; Audiobookshelf and Navidrome on your NAS's shares; Grafana with a data source; ntfy on your phone, then as an alert channel; Minecraft Java with your world | Each does its job; the session deployed and reached each (above, 2026-12-21) |
| K37 | (D116) The Work batch, each from its template: Ghost with a post and email set up; Umami counting a page; code-server behind a host name with HTTPS; Keycloak on a host name with HTTPS as microcloud-ui's sign-in; Mattermost with the phone app; BookStack, n8n and Vikunja each used a little | Each does its job; Keycloak signs you in to microcloud-ui. The session deployed and reached all but Keycloak (above, 2026-12-21) |
| K38 | (D116) The third batch, each from its template: Node-RED with a flow, then its password changed as the guide says; the registry behind a host name with HTTPS, a `docker push` and pull, its password changed; Pocket ID on a host name with HTTPS as microcloud-ui's sign-in; Traccar with the phone app reporting; Gatus and Prometheus with your own targets | Each does its job; the changed passwords work and the old ones don't. The session deployed and reached all but Pocket ID (above, 2026-12-21) |
| K39 | (D116) Part 2: Pi-hole or Unbound as a device's DNS (Unbound as Pi-hole's upstream); Zigbee2MQTT with a network coordinator and Mosquitto; ESPHome updating a device over the network; evcc with your charger; Factorio with a player and a save brought in as the guide says; an app using MongoDB, RabbitMQ or NATS | Each does its job. The session deployed each and reached those on an address (above, 2026-12-22) |
| K40 | (D116) Part 3: a static site from a share (and `/.git` refused); Karakeep saving a page; Syncthing paired with a device; Grocy and Calibre-Web signed in and their passwords changed; JupyterLab behind a host name with HTTPS; Healthchecks' account made with `createsuperuser`, then signed in behind HTTPS and pinged | Each does its job. The session deployed and reached each (above, 2026-12-22) |
| K41 | (D116) Part 4, not run by the session: Authentik on a host name with HTTPS, signed in as akadmin with the password given, then as microcloud-ui's sign-in; Matrix on two host names with HTTPS, an account made with `register_new_matrix_user`, Element in a browser and Element X on a phone; TeslaMate on two addresses, signed in to Tesla, a drive logged, Grafana's dashboards | Each does its job; nobody could claim Authentik before you |
| K28 | A small one-node cluster: add a worker, deploy an app with two replicas; remove the worker; (with the headroom) make a one-node cluster highly available | The worker Ready with no control-plane role, a pod on it; removed: drained, gone from `kubectl get nodes` and LXD; HA: three servers, etcd three members, the API's load balancer on all three |
| K20 | A local LXD pool (ZFS, say) on each member; **Set up local storage** on it; a three-replica StatefulSet on `local`; evacuate one member | One replica per member, its LXD volume on that member's pool; during the evacuation that node is stopped (not moved) and the other replicas serve; back after restore. Removing the local class while claims use it is refused |
| K9 | An app's page: Follow its logs, Restart, Scale, Delete keeping its volume; then delete the stack | Each does what it says; deleting the stack names the kept volume and deletes it only when asked |

## Ceph maintenance (beta, D110, D111): yours to run

Guide: [`../CEPH-MAINTENANCE.md`](../CEPH-MAINTENANCE.md). The session ran the read-only
side against your cluster (below, under "Already verified"); anything that changes Ceph,
and the real browser on your own install, is yours. **Your OSDs run near full: check
`sudo microceph.ceph osd df` before CM5–CM6** (actions move data; Ceph care's guard was
87.5%, ceiling 88%), and leave them for when there's headroom if in doubt.

| # | Steps | Expect |
|---|---|---|
| CM1 | Upgrade your install that has `features = ["cephcare"]` to 0.7.0 (back up first) | Starts; a warning to take the line out; Settings shows **Ceph maintenance** ticked; the Ceph page has **Status** and **Maintenance (beta)** tabs, no Ceph care menu item; any Ceph care history kept under **Actions** |
| CM2 | Same upgrade, with **Experimental features** switched off on Settings → Alerts and left out of a channel, and an open Ceph care alert acknowledged | *Ceph maintenance* switched off and left out of that channel too; the alert still open and acknowledged, under Ceph maintenance, not sent again |
| CM3 | Maintenance tab in a real browser, dark and light; an old alert link `/ceph-care#cc-space` | Warnings, Right now, Space and balance, suggestions and the four ticks; plausible numbers for your disks; the link lands on the tab at Space and balance |
| CM4 | Sign in as a cluster viewer and as a project user | Viewer: the tab, suggestions, no **Actions**; project user: no Ceph menu item, and `/api/ceph/maintenance/status` refused (403) |
| CM5 | (Headroom first) Make the second key as the guide says; run one suggestion (the balancer tolerance is the gentlest), then **Undo** | *On*, the Run button; the checks before it runs; done, in the audit log; Undo puts it back; `sudo microceph.ceph config get mgr mgr/balancer/upmap_max_deviation` before and after |
| CM6 | With the second key: a balancer pause (or any action not undone), then try to untick Ceph maintenance on Settings; undo it, untick again; tick it back | Refused, saying why (greyed out with the reason); after the undo, off: the tab gone, `/api/ceph/maintenance/status` 404, no `ceph` processes in a minute; on again at once, history kept |
| CM7 | Container: the key at `/etc/mcui/ceph` owned by 8843 (Quadlet), and `etc-mcui/ceph` with Compose | The four ticks in both |
| CM8 | After CM1, put the previous release back (bundle or image), then 0.7.0 again | The old one refuses the database (0.6.5 restarts with a traceback, as DEPLOY says); 0.7.0 starts again with everything as it was |

## Already verified live by the session (for reference)

VinylFlow (2026-12-26, D117, `k3s_templates.py --vinylflow`, a one-node cluster in
`mcui-test`; OSDs at 61%, everything removed after): passes on the second run (the first
run's made-up recording had tracks under 30 s, which VinylFlow drops by default). An SMB
share and an NFS export (root_squash) on the node itself; our image built there (amd64)
from its Containerfile and imported into k3s; VinylFlow from its template on the SMB
share, on a MicroCloud address: its page, a recording uploaded and its two tracks found,
a setting saved; a file written to the albums folder as user 1000 landed on the NAS as the
SMB account; `/data` owned by 1000. A second stack on the NFS export: a write refused
while the folder was root's, written as 1000:1000 once it was 1000's. Not checked:
exporting tracks (needs a Discogs token: the owner's), a host name with HTTPS (covered by
the image's own check in CI: a save with the ingress's `X-Forwarded-Proto`), the
workflow's first real run.

App templates, part 3 (2026-12-22, D116, `k3s_templates.py --batch part3`, a one-node
cluster in `mcui-test`; OSDs at 61%, everything removed after): passes on the second
run. The first found an app bug: an app mounting a ReadWriteOnce claim with no volume of
its own was created RollingUpdate (before the claim's access mode was read) and then
applied as Recreate, which Kubernetes refused ("rollingUpdate may not be specified");
fixed (created Recreate, and Recreate clears rollingUpdate). Then: the static website
(80, 11 s, on that claim), Karakeep with Meilisearch and Chrome (3000, 140 s), Syncthing
(8384), Grocy (80), Calibre-Web (8083), JupyterLab (8888, 270 s) and Healthchecks (8000,
its volume made over to 999) Ready and reached. Using them, and Healthchecks'
`createsuperuser` and sign-in behind HTTPS, are K40.

App templates, part 2 of the rest (2026-12-22, D116, `k3s_templates.py --batch part2`, a
one-node cluster in `mcui-test`; OSDs at 61%, everything removed after): passes. MongoDB
(70 s) and NATS (16 s) Ready inside the stack; RabbitMQ's management page (15672),
Pi-hole (TCP 53), Unbound (TCP 53), Zigbee2MQTT (8080), ESPHome (6052) and evcc (7070)
Ready and reached on their address; Factorio (UDP only) running. Their real use is K39.

App templates, the third batch (2026-12-21, D116, `k3s_templates.py --batch third`, a
one-node cluster in `mcui-test`; OSDs at 61%, everything removed after): passes. Node-RED
(1880) refused a wrong password and took the right one (its bcrypt hash read from its
secret values); the registry (5000) refused no password (401) and took the right one
(200), its htpasswd written from its secret values at start; Stirling-PDF (8080, 153 s:
the first run's liveness probe restarted it part-way, so it has none), FreshRSS (80),
Actual Budget (5006), Traccar (8082), Gatus (8080, config from a file) and Prometheus
(9090, config from a file, volume made over to 65534) Ready and reached; the guide's
`kubectl exec ... /app/vikunja/vikunja user create` runs (Vikunja's image has no shell).
Pocket ID (HTTPS needed) isn't covered: K38.

App templates, the Work batch (2026-12-21, D116, `k3s_templates.py --batch work`, a
one-node cluster in `mcui-test`; OSDs at 61%, everything removed after): passes. Each
deployed with the least it needs, Ready, and reached from the Mac on its MicroCloud
address, then deleted: Ghost with MySQL (2368, 150 s), Umami with PostgreSQL (3000,
127 s; its database URL built from the generated password by Kubernetes' `$(...)`),
code-server (8080, 63 s), Mattermost with PostgreSQL (8065, 110 s; settings in the
database), BookStack with MariaDB (80, 77 s), n8n (5678, 140 s) and Vikunja (3456, 31 s);
the four running as their own user on volumes made over to them. Keycloak (a host name
with HTTPS needed) isn't covered: K37.

App templates, the first Home batch (2026-12-21, D116, `k3s_templates.py --batch`, a
one-node cluster in `mcui-test`; OSDs at 61%, everything removed after): passes. Each
deployed with the least it needs (a stack claim standing in for a NAS share), Ready, and
reached from the Mac on its MicroCloud address, then deleted: Minecraft Java (25565, 97 s),
AdGuard Home (setup on 3000, 23 s), Mosquitto (1883, 14 s), Mealie (9000, 69 s), LubeLogger
(8080, 32 s), Audiobookshelf (80, 42 s), Navidrome (4533, 39 s), Grafana (3000, 160 s, its
volume made over to user 472) and ntfy (80, 21 s). The first run found AdGuard Home
doesn't make its own folders (its settings now at the volume's top). Using each is the
owner's (K36).

App templates (2026-12-21, D116, `scripts/live/k3s_templates.py`, a one-node k3s cluster
in `mcui-test` through a scratch app; OSDs at 61%, everything removed after): passes.
A claim filled with a stand-in for an old server's folder (`worlds/Our world/`,
`server.properties`, `allowlist.json`); Minecraft Bedrock deployed from its template,
seeded from it, with the address left empty: the preview and the deploy named the same
next free address (the first run found the preview holding it made its own deploy skip
it: fixed); the seed step copied the world in, marked the volume, files owned as the
volume (root); the server (Bedrock **1.26.71**, NetherNet) answered its join endpoint on
**TCP** 19132 from the Mac with the copied world's name; its load balancer carried TCP
19132 and UDP 19140 to 19149 on the address; a restart copied nothing; an edit let go of
the claim, the world kept. A real client joining is the owner's (K35).

Standby snapshots (2026-12-19, the DR rig, for the take-over dialog's copy age, D115 U1.2):
each replicator run snapshots the source's instances (`snap0`, `snap1`, … by the default
pattern) and the standby keeps every one with the **source's `created_at`**, a user's own
snapshots (`mine`) included. With `snapshots.expiry` on a source instance, its snapshots
arrive with `expires_at` and the **standby prunes them itself** once expired (the source
too). A snapshot taken by hand **on the standby** is allowed and gets the next `snapN`
name, so it can't be told apart: the guide says not to.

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

Ceph maintenance (2026-12-12, D111), against the real cluster read-only (`ceph` through
the Lima VM, scratch data directory): a 0.6.5 database with Ceph care on and an action in
its history, started with 0.7.0.dev0 (schema 7, the table renamed with the row's id, its
version moved, the switch carried over on with the warning); the tab's API answering
(status, health HEALTH_OK, capacity with its suggestions, actions with the history);
switched off: every route 404, the health flag false, and no `ceph` run in 130 s; core
pages' API unchanged (session, members, instances, Ceph metrics, storage, networks,
alerts, Kubernetes setting); in Chrome: no tabs and "Page not found" off, both tabs on,
`/ceph-care#cc-space` to the tab at its section, the Settings box unticked from the page
taking the tabs away, no console errors; 0.6.5 on the migrated data refused it (exit 1,
traceback), and this version on a newer database stopped with exit 2 and one line.

Ceph maintenance's actions on 0.7.0.dev0 (2026-12-12, D111), in the `cephlab` sandbox
only, through the app's own routes and switch (the monitors from the lab's mgr metrics, its
own read and actions keys): the four ticks and the actions key recognised; *Let the
balancer even out the disks more closely* run (tolerance 5 to 1) and a second run at once
refused by the cool-down; once the balancer had done, *Turn the balancer off* run (off in
Ceph); switching off then refused on Settings, saying why; undoing the older action
refused ("undo the later action first"); both undone newest first (balancer on, tolerance
5); switched off allowed; the audit log with the switch and both undos; no Ceph read
started after off (a read already under way finished in the same second). The lab put back
as it was.

arm64 (2026-12-13, release 0.7.1, a throwaway Lima VM on an Apple-silicon Mac: Ubuntu
24.04 aarch64 with its own standalone LXD 6.10.3. The VM was made from Lima's default
template, which mounts the Mac's whole home folder read-only, so all of it, the dev
cluster's keys included, was readable inside the VM while it ran; the run itself never
read it, and the VM was deleted afterwards. Whether to rotate the dev certificates is the
owner's call. `scripts/live/arm64_check.py` now makes its VM with `--mount-none` and
checks nothing is mounted): the
`mcui-0.7.1-py3.12-aarch64` bundle checked against `SHA256SUMS` and installed with
`install.sh` (asks for `python3-venv`, as DEPLOY says), the service up as 0.7.1, `mcui
check` OK (LXD, metrics certificate); then `ghcr.io/moon127/microcloud-ui:0.7.1` under
Podman 4.9, host network, the config mounted read-only as the Quadlet does: the image's
`arm64` metadata and revision, `aarch64` at run time with native extensions, `ceph` 20.2.0,
`mcui-entrypoint health` and `mcui check` OK. Through the API in both: sign-in, instances,
start, the metrics query, the UI served, and an exec terminal on an arm64 Alpine container
(`uname -m` said `aarch64`). **It found a bug in the instance terminal on every
architecture:** after `exit`, LXD sends an empty text frame and waits for the client to
close; the app passed it on and kept the session open, so the terminal never said
"[session ended]" (B1). Fixed in 0.7.2.dev (the relay ends on that frame), checked again in
the same VM.

arm64 with `scripts/live/arm64_check.py` (2026-12-13): 0.7.1 failed at the terminal step,
as it should (the bug above); edge 0.7.2.dev2 passed every step for the bundle and the
image.
Release 0.10.1 (2026-12-22; 0.10.0's app templates plus the Ceph slow-disk explanation)
passed every step on Ubuntu 24.04 (py3.12): the bundle's install, `mcui check` (LXD 6.10.3),
sign-in, an instance, an aarch64 terminal, metrics and the UI, then the same under the
arm64 image's Quadlet unit (Podman 4.9.3, read-only).
Release 0.9.1 (2026-12-21; 0.9.0 plus the image without pebble) passed every step on
Ubuntu 24.04 (py3.12): the bundle's install, `mcui check` (LXD 6.10.3), sign-in, an
instance, an aarch64 terminal, metrics and the UI, then the same under the arm64 image's
Quadlet unit (Podman 4.9.3, read-only).
Release 0.8.0 (2026-12-14) passed every step on Ubuntu 24.04 (py3.12): the bundle's
install, `mcui check` (LXD 6.10.3), sign-in, an instance, an aarch64 terminal, metrics and
the UI, then the same under the arm64 image's Quadlet unit (Podman 4.9.3, read-only).

Nested KVM (2026-12-13, `scripts/live/nested_kvm_probe.py`): a small Ubuntu VM in
`mcui-test` on each member in turn has `/dev/kvm` and the KVM module's `nested=Y` on all
three (Intel Xeon D), so a test cloud nested in `mcui-test` can run VMs too. The project's
limits raised for the run and put back, the VM and its image deleted, OSDs at 61%.

Nested MicroCloud (2026-12-13, `scripts/live/nested_cloud.py up`): three Ubuntu 24.04 VMs
in `mcui-test`, one on each member, MicroCloud 3.4 (LXD 6.10.3, MicroCeph Tentacle,
MicroOVN 26.03) joined by `microcloud preseed` with a fixed initiator, in 7 minutes;
three members online, MicroCeph on all three. The app (`mcui check`, run from the Mac
through a network forward) sees the cluster, its three members and each member's metrics.
Found while building it: two NICs on one OVN network clash on DNS names (the uplink has a
network of its own); `microcloud preseed` refuses `lookup_subnet` with an
`initiator_address`; LXD answers `/wait?timeout=` with an error while an operation runs.
Each failed build took everything down and put the limits back.

Cluster-wide tests in the nested MicroCloud (2026-12-13, 0.7.2.dev on main, OSDs ≤61%,
`scripts/live/nested_cluster_tests.py`; two full cycles of `nested_cloud.py up`, the tests,
`down`, and a re-run on the same cloud), through a scratch app's API:
**C4 (part)** a project created with a limit, edited, renamed (a project user's grant
followed it) and deleted; **C1, C2 (part)** a container on the second member, the member
evacuated with `migrate` (Evacuated, the container running on another member) and restored
(Online, the container back), about a minute; **A3 (part)** the third member's VM stopped
hard: the critical `member_status` alert ("… is offline"), cleared once it was back;
**E2** `ceph mgr fail`: the active manager moved to another member and the app followed
it (from that member's metrics endpoint), Ceph status OK; **C3** only listed (the nested
cloud had no new warning). **Found: LXD 6.10.3 renames a project in a cluster, then reports
"Failed notifying cluster member … Not Found"** (plain `lxc project rename` too); the app
left the grants, alerts and channels on the old name: fixed (it re-reads LXD and finishes
the job, with a warning). MicroCeph leaves the `prometheus` module off, as CEPH-METRICS
says: the nested cloud turns it on. **Left for the owner:** C1's `stop` mode and the toast;
C3's acknowledge, reopen and delete on a real warning; C4 with a non-empty project; A3's
banner and its timing; C2a, C2b; every part about the page in a browser.

Disaster recovery between two MicroClouds (2026-12-13, 0.7.2.dev on main, OSDs ≤61%,
`scripts/live/nested_cloud.py up --cloud dr` then `scripts/live/dr_tests.py`, a full cycle
up, test, down): two one-VM MicroCloud 3.4 clouds (LXD 6.10.3, local storage, MicroOVN),
up in about 6 minutes. Through cloud A's app, a container with 2 MiB of random data and an
attached custom volume with another 2 MiB, both backed up (5 and 2 MiB) and downloaded;
A's VM stopped hard; through cloud B's app, the volume and then the container imported, the
container started, both files identical by SHA-256: 7 s from A's loss to the data checked
(B's app started meanwhile). **Found:** a backup is listed before it's written and LXD
exports it empty meanwhile: the app now refuses that download (409, "still being written")
instead of saving an empty file; LXD caches an empty image index it fetched while its
network was down (after a restart, or the test network's DNS dropping out) and fails
"Failed getting image … unexpected end of JSON input" until the cached `index.json` and
`images.json` under `/var/snap/lxd/common/lxd/cache/` are removed. **Left:** Kubernetes
recovery across clouds, LXD's cluster links and replicators (D113's other parts), a real
two-site loss, Ceph-backed clouds, VMs, and the pages in a browser.

LXD's cluster links and replicators, a spike (2026-12-13, LXD 6.10.3 in the two DR clouds,
LXD's own CLI in the nested VMs; the spike script stayed in the scratchpad): a
**bidirectional cluster link** made with a trust token (A's member address reached B's
directly), an auth group with server `admin`, a project of the same name on each side
(`replica.cluster` naming the other link), a **replicator** on A, B demoted to `standby`
and A promoted to `leader`. A container and a custom volume attached to it only: the first
run 6 s, an incremental one 5 s; the standby holds the instance (stopped), the volume and
the pre-run snapshots, and refuses to start instances. **Failover:** A stopped hard, B's
project promoted without force (A unreachable), its instances started, data identical to
A's last run, 24 s. **Failback** (planned switchover back): A stopped and demoted, the
replicator run in restore mode on A, B demoted, A promoted: A had the change made on B.
**Found:** a restore fails "Profile "default" not found in project" when the project uses
the default project's profiles (`features.profiles=false`), though replication to the
standby works; with the project's own profiles the whole cycle works. The REST behind it:
`/1.0/cluster/links`, `/1.0/replicators` (`last_run_status`, `last_success_at`: the RPO),
`PUT /1.0/replicators/<r>/state` (run), `PUT /1.0/projects/<p>/state` (promote or demote),
`replica_mode` on projects, all as operations.

The Disaster recovery page, R1 (2026-12-13, `scripts/live/dr_replicators.py`, LXD 6.10.3
in the two DR clouds, two scratch apps; OSDs ≤61%, all removed, the rig taken down after):
passes. A link both ways; `drp` the leader on A with `r1` (`schedule=@hourly`, read by the
app as 3600 s), the standby on B. With B lacking a bridge network, a pool and a profile
that three of A's four containers use, **LXD copied only the fourth**: the run exits 1
("One or more child operations failed"), `last_run_status` is `Failed`, and A gets an LXD
warning *Replicator run failed* on the replicator, "Replication of 3 out of 4 instances
failed" (neither which nor why; nothing on B). A's page: `failing`, with that warning; B's:
the standby, 1 copy, no gaps. With the network (on another subnet), pool and profile made
on B (a profile can be made in a standby project), the container with a fixed address
outside B's subnet still isn't copied; with the same subnet, all four are, A's page `ok`,
B's 4 copies and ready. A new container on A with a profile B lacks: A's alert
`replication` "Copies of project drp are failing", linked to `/projects/drp#disaster-recovery`.
`last_run_status` values seen: `Completed`, `Failed`.

The disaster recovery guide's claims, checked for its docs review (2026-12-13, the DR
rig, LXD 6.10.3, a scratch script; all removed, the rig taken down after):
`features.profiles` and `features.storage.volumes` can be neither enabled nor disabled on
a project with instances ("cannot be enabled on non-empty projects"). The link's token:
`core.remote_token_expiry` unset (no expiry); A lists the link `PENDING` and a pending
"Cluster link certificate" identity until B uses it; a second use says "A cluster link
already exists". **A planned move** (A: a last run, `stop --all`, demote; B: promote
without force, `start --all`) keeps the data. **Moving back with B demoted first fails:**
"Project on the remote cluster must be in leader mode to run replicator in restore mode",
so the guide's order (restore while B is the leader, then demote B) stands. **A lost, B
promoted, A back:** A's container comes back **running, with its old data**, and A's
project still a leader; A's replicator run is refused ("Project on the remote cluster
must be in standby mode to run replicator"), so B's data is safe, but users reaching A
would see stale data: the guide says to stop and demote A first. (Correction, the R2
spike: the link's token from the REST call carries `expires_at` 15 days ahead, so the
guide says it expires.)

R2 spike, the least rights for a link (2026-12-13, the DR rig, LXD 6.10.3; all removed,
the rig taken down after): a bidirectional link made with **empty** groups works. To
promote its project to leader, a side's identity needs **`can_view`** on the other
side's project of that name (else "Failed getting project … from source cluster: Not
Found"); to push a copy, **`operator`** there too (with `can_view` alone, "One or more
child operations failed"). A restore needs nothing more: the side that pulls already
has them. So each side grants the other's group `can_view` and `operator` on the
protected project only, never `server admin`. The REST: `POST /1.0/cluster/links`
`{"name", "type": "bidirectional", "auth_groups"}` answers with the token as an object
(`client_name`, `addresses`, `fingerprint`, `secret`, `expires_at`: 15 days); the other
side joins with `{"name", "type": "bidirectional", "trust_token": base64(that JSON),
"auth_groups"}` (a `token` field is ignored: it makes a new pending link). Deleting a
link on one side leaves the other side's.

R2 through the apps (2026-12-13, `scripts/live/dr_link_tests.py`, the DR rig, two scratch
apps serving https with certificates made for the run; all removed, the rig taken down
after): passes. Linked from the apps (A's link code joined on B): LXD's link active both
ways, both groups with no rights, the pairing active with A's certificate pinned. `drp`
protected on A (replicator `to-site-b`, hourly; B's group on A: `can_view` and
`operator` on `drp` only); B offered it and accepted it (a standby with A's profiles);
A finished (the leader; the first copy fails as expected, `c2` having a fixed address on a
bridge B lacks); A's page: `failing`, "c2: network drnet doesn't exist there". `drnet`
made on B with A's subnet, Copy now: `ok`, nothing missing, both containers on B. The
schedule changed to `@daily`. Both sides stopped protecting and unlinked: no link, group or
replica mode left. **Found:** (1) LXD refuses any config change to a project created with
`features.images=false` ("cannot be disabled on projects with
storage.project.<p>.images_volume configured", though no such key exists): an LXD bug,
drafted for the owner; the test uses LXD's default (`true`). (2) The app's own bug: when
LXD refused a new link because one of that name was left over, the app's rollback deleted
the existing link; it now refuses first when a link or group of that name exists, and
undoes only what it made. **After the code review (same day, the same script, passes):** the
link code spent at hello (a derived key, used live), the self-signed certificates
reached through the pinned fingerprint after the CAs refused them, and unprotecting with
a PATCH that unsets `replica.cluster` (`""`: LXD removes the key); the page's
"not copied" list is now refreshed in the background, within a minute of a copy.

R3, failover and failback from the apps (2026-12-13, `scripts/live/dr_failover_tests.py`,
the DR rig, two scratch apps over https; all removed, the rig taken down after): passes,
before and after the code review, a marker file following the data. **A planned
switchover:** A stood down (stopped, a last copy, demoted), B took over and started: A's
marker on B. **A failback:** written on B; B stopped for hand-back (still the leader), A
(seeing B stopped through the inventory) copied back, B stood down (after the review,
only with "copied back" confirmed), A took over: B's marker on A. **A loss:** written on
A and copied; A's VM stopped hard; B took over without force (A's app, still running on the Mac, timed out
reading its stopped LXD, so B's call to it timed out: "doesn't answer"; LXD's promotion,
unable to reach A, went through unforced): A's marker on
B. A came back with its stale container running and its project still the leader: A's
alert *Project drp is live on both MicroClouds* (critical) fired. A stood down (no last
copy, force-stopped), then the failback brought B's later marker home.

Replication between restricted projects (owner, 2026-12-14: "test restricted project
replication"; the DR rig, a scratch spike, the app's least rights on each side; all
removed, the rig taken down after): **with LXD's default restrictions every copy fails**
("One or more child operations failed"): `restricted.snapshots` is `block` by default, and
a replicator snapshots each instance before copying it. With
`restricted.snapshots=allow` on both sides (everything else at its restricted default) the
copy works, and so do a planned switchover and a failback (restore), the marker file
following. A restricted project still refuses a privileged instance and a host-path disk,
so the other side's `operator` stays inside it. Unrestricted leader to a restricted
standby (its snapshots allowed): the plain instance is copied, the nesting and privileged ones aren't (the copy
fails for them). Restricting an existing project is refused while its instances use what
the restriction forbids, and works once they don't. **Then, building option 3 (2026-12-14, the same
rig): a restricted standby takes the first copy of an instance but refuses every later
(incremental) one** (c1/snap1 never arrives; "One or more child operations failed"),
whatever else is allowed, unless `restricted.containers.lowlevel=allow`, which reaches the
host anyway (LXD bug, drafted for the owner). A **restricted leader** with an unrestricted
standby works: repeated copies out, repeated restores (copy back) into it. So the app
restricts on Protect (the leader) only; Accept leaves the standby unrestricted.

