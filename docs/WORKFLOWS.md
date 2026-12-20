# Workflows

How to do the common jobs in microcloud-ui: creating an instance, opening a shell in it,
taking a member down for maintenance, backups, installing from an ISO, moving instances
(between members, between Ceph and local storage, between projects), copying and moving
volumes, peering OVN networks, and attaching a member's own folders, disks and USB
devices to an instance.

Each section says who may do it (see [`USERS.md`](USERS.md) for the roles) and what LXD
itself insists on. Everything here was checked on LXD 6.10 (MicroCloud 3.4); the
screenshots come from the invented demo cluster.

## Create an instance

**Who:** a project admin.

1. **Instances → Create instance.** Give it a **Name** (letters, digits and dashes,
   starting with a letter), pick the **Project**, and choose **Container** or **VM**.
   Not sure? A container starts in seconds and shares the member's kernel; a VM has its
   own kernel and suits other OSes, or software that wants a whole machine.
2. Under **Image**, search and choose **Use** on one, such as Ubuntu 24.04 (`noble`).
3. Choose **Create**. The page shows LXD's progress (downloading a new image can take a
   few minutes) and opens the instance when it's ready.

![Creating an instance](screenshots/create-instance.png)

Everything else is optional:

- **Place on:** a member, a **cluster group** (LXD picks a member in it), or **Any
  member**, the default. Cluster groups come from LXD (`lxc cluster group`); the list
  shows how many members each has. A project user sees only the groups their project
  allows (`restricted.cluster.groups`), and can choose a member only where the project
  sets `restricted.cluster.target=allow`. On LXD 6.6 and later, a **Placement group**
  spreads instances apart, or keeps them together.
- **Profiles:** the project's `default` profile is ticked. Tick others to add them. LXD
  applies them in the order listed, and a later profile overrides an earlier one; use
  **↑** and **↓** to change the order.
- **Resources:** CPU and memory limits, and the root disk's pool and size. Left empty,
  the profiles' values apply.
- **Network:** add NICs here, or leave none to use the profiles' NICs.
- **Advanced** (closed until you open it; its heading lists anything set in it):
  - **Extra disks:** a custom volume mounted at a path.
  - **Cloud-init:** user data, vendor data and network config, applied on first boot
    by images that have cloud-init, such as Ubuntu's.
  - **Security and boot:** **Allow nesting** (containers inside it, such as Docker) and
    **Privileged** for containers; **Secure boot** for VMs. A privileged container's
    root user is root on the member, so the page warns when you tick it. A restricted
    project refuses both nesting and privileged unless its restrictions allow them
    (`restricted.containers.nesting` and `restricted.containers.privilege`), and the
    page says so.
- **Start after creating** (on by default) and **Start on host boot**.

**Request preview**, at the bottom, shows what the page will ask for.

## Open a shell in an instance

**Who:** a project operator or above. A viewer sees the instance's page and summary,
but not the **Terminal** button or the **Console** and **Files** tabs.

Open the instance from **Instances** and choose **Terminal**: you get a root shell in it
at once (bash, or sh if it has no bash), with no password. The instance must be running;
choose **Start** first if it isn't.

![An instance's page: its addresses, image, limits and profiles, and the Terminal button](screenshots/instance.png)

The line under the instance's name answers the usual questions without a tab:

- **Addresses:** where to reach it, while it's running. Internal bridges, such as
  Docker's inside the instance, are left out.
- **Image:** what it was made from.
- **Limits:** the CPU, memory and root disk it may use. **None set** means it may use
  whatever its member has.
- **Profiles:** each links to the profile.

**Terminal or Text console?** The **Console** tab has three ways in:

- **Terminal** (what the button opens): a root shell, no login needed. Use this
  normally.
- **Text console:** the instance's own console, where its boot messages and a login
  prompt appear. Use it to watch a boot or when the terminal isn't available. You log in
  as a user of the instance, and Ubuntu's cloud images have no password set: set one
  first from the Terminal with `passwd`.
- **Graphical console** (VMs only): the VM's screen, for installers and desktops.

To browse, download or upload the instance's files, use the **Files** tab.

### No Terminal button on a VM?

Containers need nothing extra: their terminal works as soon as they run. A VM's terminal,
its **Files** tab and often its addresses go through the **LXD agent**, a small program
inside the VM that starts with its OS. Until it answers, the page says so, offers the
text and graphical consoles instead, and checks again every few seconds; the Terminal
button appears once the agent is up.

VM images from LXD's image servers (`ubuntu:` and `images:`) already include the agent.
A Linux VM you installed from an ISO needs it installed once. Open the Graphical console,
log in, and run as root:

```sh
modprobe 9pnet_virtio
mount -t 9p config /mnt -o access=0,transport=virtio || mount -t virtiofs config /mnt
cd /mnt && ./install.sh
cd / && umount /mnt
reboot
```

The agent needs Linux with systemd, so Windows and other OSes have no Terminal or Files
tab; use the Graphical console. LXD's guide:
[install the LXD agent](https://canonical.com/lxd/docs/latest/howto/instances_create/#install-the-lxd-agent-into-virtual-machine-instances).

## Take a member down for maintenance

**Who:** a cluster admin.

To reboot a member, update its firmware or swap a part, move its instances off first
(**evacuate** it), and stop Ceph reacting to its disks going away. Otherwise, ten minutes
after the member goes down, Ceph marks its disks *out* and starts copying their data to
the other members: hours of traffic for a reboot, and a risk on a cluster that's nearly
full.

**Before you start:**
- Check the cluster is healthy: every member shows *Online* on the **Overview**, and the
  **Ceph** page (or `sudo microceph.ceph -s` on any member) says `HEALTH_OK`. If it
  doesn't, sort that out first.
- Take only one member out at a time.
- If microcloud-ui itself runs on this member, the page goes away while it's down: note
  the unset command from step 6 first.

1. Open the member's page (**Overview**, then its name) and choose **Evacuate**.
2. Pick the mode. **Not sure? Leave the default:** each instance's own `cluster.evacuate`.
   Instances on Ceph move to other members; those on the member's own (local) disks can't
   move, so they're stopped, and start again when you restore. The dialog warns about
   instances that can't move safely.
3. If the member has Ceph disks, the dialog offers **Also set Ceph's `noout` on its
   disks**, ticked. **Not sure? Leave it ticked:** Ceph then leaves that member's disks
   *in* while it's down, and only that member's (other members' disks are treated as
   usual).

   ![Evacuating a member, with Ceph's noout](screenshots/member-maintenance.png)

   The page sets it for you once your [Ceph maintenance](CEPH-MAINTENANCE.md) has its
   second key with the right to do so. Otherwise it shows the command: run it on any
   member (over ssh) **before** you shut this one down:

   ```
   sudo microceph.ceph osd set-group noout <member>
   ```

   `<member>` is the member's name as Ceph knows it, usually the same as on the Overview
   (`sudo microceph.ceph osd tree` lists them).
4. Wait until the member's status shows *Evacuated* and its instances have moved or
   stopped. Then shut it down or reboot it (for example `sudo reboot` on the member) and
   do the work. While it's down, Ceph shows `HEALTH_WARN` (degraded placement groups, and
   the `noout` flag): that's expected, and your data is still served from the copies on
   the other members.
5. Start the member again, and wait until it answers: its status stays *Evacuated* (not
   *Online*) until you restore it.
6. Back on its page, choose **Restore**: its instances come back. **Also unset Ceph's
   `noout`** is ticked, so Ceph heals normally again (or the page gives the command,
   `sudo microceph.ceph osd unset-group noout <member>`).

**What success looks like:** the member's status is *Online* and its instances are back.
For a few minutes Ceph may still show `HEALTH_WARN` (placement groups recovering) while
the member's disks catch up: that's normal. Wait for `HEALTH_OK`.

While `noout` is set, Ceph's own warning (`OSD_FLAGS`) raises an alert, and with Ceph
maintenance switched on the member's page shows a note too: a disk that really fails
there isn't replaced by copies elsewhere until it's unset. **Don't leave it set** after
the maintenance.

**If it goes wrong:**
- *LXD refuses to evacuate for quorum:* too few of LXD's database members would stay
  online to agree on changes. Restore any member that's out first. The page offers to
  force it only when LXD allows: forcing goes ahead anyway, and until enough members are
  back the cluster can't make changes. Do it only if the others will return; you type the
  member's name to confirm.
- *"The actions' key can't set noout yet":* your second key predates this. Give it the new
  rights ([Update the key's rights](CEPH-MAINTENANCE.md#update-the-keys-rights)), or run
  the command it shows.
- *The page says the member is evacuated but `noout` isn't set* (setting it failed after
  the evacuation): set it from that note, or with the command, before you shut it down.
- *The `OSD_FLAGS` alert stays after restoring:* unset it from the member's page, or with
  the command.
- *No Ceph step in the dialog although the member has Ceph disks:* the page matches the
  member's name to Ceph's host names (`sudo microceph.ceph osd tree`). If they differ,
  use the commands with Ceph's name for it.

## Back up and restore an instance

**Who:** a project operator or above makes, downloads, renames and deletes backups; a
cluster admin imports them (a backup names its own devices, which the app can't check).

![An instance's backups](screenshots/backups.png)

1. Open the instance and its **Backups** tab.
2. Under **Make a backup**, choose:
   - **Name**: a dated one is filled in.
   - **Expires**: optional. LXD deletes the backup then.
   - **Compression**: the server's default unless you pick one. zstd is the fastest.
   - **Leave out snapshots**: only the instance as it is now.
   - **Optimized storage**: faster, but restores only onto the same storage driver.
3. **Download** saves the tarball, named after the instance, the backup and its
   compression (`db-primary-weekly.tar.zst`). Keep a copy off the cluster: LXD keeps
   backups on the member running the instance, under its `storage.backups_volume`, by
   default its root disk.

**Restore** from **Instances → Import backup**: choose the file, the project, optionally a
new name and a pool. The upload streams to LXD, with its progress in the action's
message, so keep the tab open until it finishes.

![Importing a backup](screenshots/import-backup.png)

**What LXD insists on:**
- **Restricted projects refuse backups** until `restricted.backups=allow` is set (project
  page → **Restrictions** → Backups). Snapshots likewise need `restricted.snapshots=allow`.
- **Importing into a project with limits or restrictions is refused.** LXD counts the
  backup's own `volatile.*` keys as low-level options. The dialog warns about this. The
  way round: import into an unrestricted project without `limits.*`, then
  [move the instance](#move-an-instance) across, stopped. LXD checks it against the
  target's restrictions there, so a privileged instance is still refused.

## Install a VM from an ISO

**Who:** a project admin.

1. **Custom volumes** (under Storage in the menu) **→ Upload ISO**: choose the ISO file
   and a pool. The volume is named after the file unless you give a name, and lists with
   content type `iso`.

   ![Volumes, with an ISO](screenshots/volumes.png)

2. **Create instance**, choose **VM**, then under **Image**:
   - **Boot from an ISO**: the ISO volume.
   - **No image**: an empty root disk to install onto. Set **Root disk size** under
     Resources.

   ![Creating a VM from an ISO](screenshots/create-vm-iso.png)

3. Start the VM and open its **Console** tab (graphical) to run the installer.
4. Afterwards, detach the ISO from the volume's page (**Used by → Detach**), or keep it.
5. For a Linux VM, install the LXD agent so the **Terminal** and **Files** tab work
   ([how](#no-terminal-button-on-a-vm)).

**To an existing VM:** open the ISO volume and choose **Attach…**. Only VMs are offered.
**Boot from it first** sets its `boot.priority`. The VM sees it after a restart.

## Move an instance

**Who:** a project admin. To another project, an admin of both projects.

Open the instance and choose **Move**:

![Moving a VM to another member's local pool](screenshots/move-to-local.png)

- **To member**: on Ceph this only relinks the instance, so it's quick. On a local pool
  LXD copies it across.
- **To storage pool**: between Ceph and a local pool (zfs, lvm, btrfs, dir), either way.
  The instance must be stopped; the dialog won't send it otherwise.
- **Member and pool together**, for example "Ceph to node-1's local pool": the app makes
  two moves in the order that copies the data once. From Ceph it moves to the member
  first and then copies to its local pool. From a local pool it copies to the new pool
  first and then moves. (LXD, given both at once, would move it to the member and ignore
  the pool.)
- **To project**: the instance must be stopped. LXD applies the target project's limits
  and restrictions. Its snapshots go with it only if the target allows snapshots;
  otherwise tick **Leave its snapshots behind**, which deletes them with the original.
  Its volumes stay where they are, and its profiles and networks must exist there too.
- **Live migration** (VMs on Ceph, between members) keeps the VM running.

The instance keeps its data and snapshots across members and pools (checked with
containers on a two-member cluster with Ceph and local ZFS pools). VMs on local pools
weren't tested.

## Back up, copy and move volumes

**Who:** a project operator or above for backups; a project admin to copy, move or
import. To or from another project, an admin of both.

Open the volume from **Custom volumes** (under Storage in the menu):
- **Backups**: as for instances. Restore from **Custom volumes → Import backup**. Volume
  imports aren't affected by the restricted-project refusal above.
- **Copy…**: to any pool or project, under a new name. On a local pool you can choose
  the member. **Leave out its snapshots** copies the volume only.
- **Move…**: to another pool or project, renaming it on the way if you like. A volume in
  use moves too, even with its instance running: LXD points the instance's device at its
  new place.

![Copying a volume](screenshots/volume-copy.png)

## Peer OVN networks

**Who:** a project admin of the network's project. The other network's project must be
one you can see.

Peered OVN networks on the same uplink route to each other directly. Open an OVN network
and use **Peers → Add peer**:

![An OVN network's peers](screenshots/peers.png)

- Choose the other project and network, and a name (`to-<network>` if empty).
- A peer is **Pending** until the other network peers back. Tick **Also peer back** (shown
  when you can manage the other project) to do both sides at once.
- **Delete** stops the routing. The other side's peer stays until it's deleted there too.

## Attach host paths and USB devices

**Who:** a cluster admin, or a project admin whose grant carries the **host-devices** right
(a cluster admin gives it under **Users → Projects**; see
[`USERS.md`](USERS.md#the-host-devices-right)). Everyone who can see the instance sees
the list.

These give an instance something on the member it runs on: a folder (say an NFS mount or
a SAN that every member has), a single disk, or a USB device. Open the instance and its
**Host devices** tab. It lists the instance's host devices and those from its profiles, and
says what evacuating its member would do with it.

![An instance's host devices](screenshots/host-devices.png)

**Add host path:**
- **Path on the member**: a folder, a file, or a block device such as
  `/dev/disk/by-id/…`. Type it, pick a mounted filesystem or USB disk from the lists, or
  browse for it ([below](#find-a-path-on-the-member)). LXD says if it doesn't exist.
- **Path inside**: where it's mounted. A container needs one. A VM gets a folder through
  its agent at that path; leave it empty to give a VM a block device as a disk.
- **Read-only** is ticked by default. **Shift** (containers) maps file ownership so the
  container's users own their files.
- **Every member has this path** sets `cluster.evacuate=migrate` (below).

### Find a path on the member

You don't need to know the member's folders:
- **Or a filesystem mounted on the member** lists its mounts (NFS shares, SAN volumes,
  extra disks), from the member's node_exporter. Members without node_exporter show none.
- **Browse the member…** (when a cluster admin has switched the folder browser on, under
  **Settings → Host devices**) opens the member's folders. Click a folder to go in, a file
  to choose it, or **Use** for the folder shown. The first listing on a member takes a few
  seconds: it starts that member's helper.

![Browsing a member's folders](screenshots/host-browse.png)

What the browser shows:
- Only what an ordinary user on the member could list: not `/root`, or private home
  folders. Names, sizes and dates only, never file contents. Every listing is in the audit
  log.
- For a **project admin**, nothing in the **hidden folders**, and, if the project sets
  `restricted.devices.disk.paths`, nothing outside those folders (the browser starts in the
  first). The dialog says which applies.
- Other filesystems mounted on the member (an NFS share, `/boot`) appear once you open
  them: the helper mounts each on the way, read-only.

**Setting it up (cluster admin):** **Settings → Host devices → Folder browser → Switch
on**. The app creates an LXD project (`mcui-server` by default) and, on first use on each
member, a small Alpine container there (64 MiB, no network, the member's `/` mounted
read-only). They stop after 10 idle minutes. **Switch off and remove the helpers** deletes
them, their image and the project.

**Keeping the helpers current:** a helper runs nothing but `find`, `stat` and `realpath`
(busybox) on the member's file names, unprivileged, without network, and only while
someone browses. It isn't updated in place: once it's a week old (`browse_refresh_days`)
it's made again the next time it starts, from LXD's copy of the Alpine image (LXD
refreshes it from the image server every few hours), and the old image is deleted. If the
image server can't be reached then, it's made from the image it had, and tried again next
time. **Settings → Host devices** lists each helper with the build it was made from and
its age. **Rebuild helpers** deletes them all and their image now, so each is made from
the image server's newest build on its next use (which needs the server to be reachable);
one in use at that moment is made again once it stops. A weekly check in the project's CI
scans that build for known vulnerabilities and watches Alpine's releases, so a new release
of microcloud-ui moves the default on when needed. The same settings are in the config
file ([`CONFIGURATION.md`](CONFIGURATION.md)); a value saved in the app wins.

![Settings: hidden folders and the folder browser](screenshots/settings.png)

**Add USB device:** choose one from the member's live list. Devices already attached are
greyed out.
- A **VM** takes the whole device: it disappears from the member while attached. This is
  how to give a VM a USB disk, a dongle or a serial adapter.
- A **container** only gets the device's `/dev/bus/usb` node, for programs that use
  libusb. For a USB disk's files, add the disk as a host path instead: LXD mounts it.
- It's matched by vendor and product ID, plus its serial number when it has one. Two
  identical devices without serials are matched by where they're plugged in, which can
  change after a replug.

![Adding a USB device](screenshots/host-usb.png)

Both kinds are added and removed at once, even while the instance runs (checked on LXD
6.10 with a container). **Remove** takes the device away immediately.

**What it does to moves and evacuation:**
- **By default LXD stops the instance when its member is evacuated**, rather than moving
  it. With `cluster.evacuate` unset (auto), LXD only moves instances whose devices can all
  move, and host paths and USB devices can't.
- **If every member has the same paths** (an NFS mount, a SAN, the same folders), tick
  **Every member has this path** when adding it, or use **Move it instead** on the tab.
  That sets `cluster.evacuate=migrate`: LXD stops the instance, moves it and starts it on
  another member, where the paths must exist too.
- **USB devices never follow.** With `migrate`, the instance moves and starts without the
  device (LXD's USB devices aren't required to start).
- **A VM with a host path can't live-migrate.** LXD refuses `migration.stateful` on it.
- The **Move** dialog names the instance's host devices when you choose another member.

**Hidden folders:** project admins can't attach a path inside the folders a cluster admin
hides, or a folder containing one, such as `/` or `/var` (**Settings → Host devices**; by
default `/home`, `/etc`, `/var/snap`, `/run` and other system folders). The app refuses it
on every route, the YAML editor included.

**What LXD insists on in a restricted project** (as every project with project users is):
- Host paths need `restricted.devices.disk=allow` (project page → **Restrictions** → Disk
  devices). Also set **Allowed host paths**, for example `/srv/nfs`. Without it any host
  path can be mounted, and a writable shifted mount of a program folder gives root on the
  host. LXD checks the path as typed, without following symlinks: allow folders
  instances can't write to. Project admins can add a shifted path only read-only.
- USB devices need `restricted.devices.usb=allow`.
- LXD refuses the device otherwise, even for a cluster admin, and the app shows its
  message (for example "Disk source path "/etc" not allowed").

## Restrict a project

**Who:** a cluster admin.

A project's page has a **Restrictions** form for LXD's `restricted.*` keys, with what
each choice means and a warning on those that reach the host. See
[`USERS.md`](USERS.md#preparing-a-project).

![A project's restrictions](screenshots/restrictions.png)

## Not available on MicroCloud

- **ACL logs:** LXD reads them from MicroOVN's chassis journal, which has no ACL entries
  on MicroCloud, so there's no log viewer.
- **SR-IOV networks:** not built yet (no hardware to test on).

---

Back to [the docs](README.md) · [Glossary](GLOSSARY.md)
