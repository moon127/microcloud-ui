# Storage

Where apps keep their data: Ceph volumes, local disks, and shares on your NAS. Back to the
[Kubernetes guide](../KUBERNETES.md).

- [Storage classes](#storage-classes)
- [Local storage](#local-storage)
- [The Volumes page](#the-volumes-page)
- [See how much space an app has left](#see-how-much-space-an-app-has-left)
- [Snapshots](#snapshots)
- [Backing up your apps' data](#backing-up-your-apps-data)
- [Network shares](#network-shares)

## Storage classes

When an app asks for disk space, Kubernetes makes a *claim* (you'll see it as a volume),
and the [LXD CSI driver](https://github.com/canonical/lxd-csi-driver) turns it into an LXD
custom volume named `csi-<id>` in the cluster's project. So apps' volumes are ordinary LXD
volumes: they're on the MicroCloud's **Custom volumes** page, count against the project's
limits, and no Ceph keys ever leave MicroCeph.

| Class | What it is | Use it for |
|---|---|---|
| `ceph` (the default) | Ceph RBD. One writer at a time. | Most apps, and single databases |
| `cephfs` | CephFS. Shared by many pods. | Several replicas sharing files |
| `local` | A local LXD pool (ZFS, LVM, btrfs or dir), where a cluster admin sets one up | Databases that replicate themselves ([below](#local-storage)) |

Not sure? Use `ceph`. `ceph` and `cephfs` exist when the MicroCloud has those pools.

## Local storage

A cluster admin can give a cluster a **local** class: on the cluster's **Storage** tab,
**Set up local storage**, and pick a local LXD pool (Ceph pools are refused: they're
replicated already).

A local volume keeps **one copy, on the member running the pod's node**. There's no
network in the write path and no three-fold copies, which suits databases that keep their
own replicas (on `ceph`, with its usual three copies, a three-replica database stores
everything nine times).

What it costs (the form says this too):

- **A pod on a local volume stays on its node,** and the node's VM can't leave its member
  while the volume is attached. When that member is evacuated, the node and its pods stop
  rather than move, until the member is back.
- **If the member's disk or the node is lost, so is that copy.** The database must rebuild
  it from its other replicas.
- A StatefulSet's replicas on `local` are spread over the nodes, one per node when there
  are enough. A Deployment on `local` has one replica, as on `ceph`.

The class can move to another local pool only while nothing uses it, and can't be removed
while claims use it.

## The Volumes page

The cluster's **Storage** tab links to **Volumes and snapshots**, the cluster's Volumes
page. It lists every
claim outside Kubernetes' own namespaces: its stack, size, how full it is
([below](#see-how-much-space-an-app-has-left)), class, the apps whose pods use it, and its
LXD volume.

![Volumes and snapshots](../screenshots/k3s-storage.png)

Cluster admins can, in stacks microcloud-ui made:

- **Grow** a claim, while it's in use: its LXD volume grows, then its filesystem. It counts
  against the project's disk limit. If it fails (a full pool, the limit), its row says so;
  try again at any larger size. Claims can't shrink.
- **Snapshot** it ([below](#snapshots)).
- **Delete** a claim no app uses that has no snapshots, with its LXD volume. An app scaled
  to none still counts as using its claims.

Each claim's LXD volume (`csi-…`) is also on the MicroCloud's own **Custom volumes**
page, in the cluster's project. There it names its claim and the app using it, with links
back.

## See how much space an app has left

An app's page has a **Storage** section: each claim it uses, where its containers mount
it, how full it is, and its LXD volume.

![An app's Storage section: its claim, where it's mounted, how full and when it may fill](../screenshots/k3s-app-storage.png)

- **Used** is how much of the claim the app has filled, against the claim's own size,
  checked on the nodes every few minutes. It says *filling up* at 85% and *nearly full*
  at 95% (the claim alert's levels, below, if you change them).
- **When it may fill:** once there's a day or more of history, a line such as *full in
  about 9 days at this rate* says when the claim fills if it keeps growing as fast as it
  did over the last week (a straight line through that week's figures). Nothing is said
  while it isn't growing, or if it wouldn't fill within a year.
- **Use over time** graphs each claim's use (kept while metric collection is on).
- **Not mounted** means no running pod has the claim mounted right now, so there's
  nothing to measure: an app scaled to none, or a pod that hasn't started. A raw block
  claim (an app given a bare disk rather than a filesystem) is never measured; nor is a
  [share](#network-shares), whose size is the NAS's business.

The same figure is in the **Used** column of the cluster's [Volumes page](#the-volumes-page),
for every claim.

**Running out? Grow it.** When a claim is full, the app's writes fail with *No space left
on device* (or *Disk quota exceeded* on `cephfs`), and many apps stop or crash. Cluster
admins ([roles](../USERS.md#roles)) see **Grow** on the claim's row, here or on the
Volumes page: pick a larger size, and the claim grows while the app keeps running. It
counts against the project's disk limit and can't shrink later.

**If Class says `cephfs`, go by this page, not by `df`.** `df` in the app's pod shows the
whole CephFS filesystem, so the claim looks nearly empty, but the claim stops at its own
size and the app's writes fail there.

**Get alerted before it fills:** a claim at 85% of its size raises a warning, and at 95% a
critical alert. It shows on the bell and goes to any
[notification channels](../ALERTS.md#sending-alerts-out) you've set up, linked to the app
(or to the Volumes page when the claim isn't one app's). A claim that isn't measured
never alerts. The rule on **Settings → Alerts** is *Kubernetes (beta) claims filling up*,
where a cluster admin can change both levels or switch it off ([alerts](../ALERTS.md)).

### Advanced: where the figures come from

Every few minutes microcloud-ui asks each node's kubelet for its volume statistics (the
`/stats/summary` the LXD CSI driver fills in) through the cluster's API, and takes each
claim's size from the claim itself. The kubelet's own capacity figure, as in
`kubelet_volume_stats_capacity_bytes`, is the whole filesystem for `cephfs`, which is why
`df` misleads there. LXD's volume state can't be used instead: it doesn't report use for an
unmounted Ceph volume, and reports a CephFS volume as full. If a node doesn't answer, its
claims show no figure until it does, and their alerts hold meanwhile.

## Snapshots

**Snapshot** on a claim's row takes an LXD snapshot of its volume, named after the claim
and the time, or as you like.

- It's taken as the disk is at that moment. **Stop or flush a database first,** otherwise
  it restores as it would after a power cut.
- On a `dir` pool a snapshot is a full copy.
- In LXD it appears as the volume's snapshot `snapshot-<uuid>`, not the name given here.
  A snapshot deleted in LXD directly stays listed here and can't be restored.

**Restore to a new claim** makes a new claim in the same stack with the snapshot's data,
and leaves the old one alone. To use it, **Edit** the app and choose it as an **existing
claim**, or deploy a new app on it.
- A StatefulSet's replicas can't switch claims: restore one of those with `kubectl`.
- A snapshot of a `local` claim restores only on the same member.

**Delete** a snapshot from its row. LXD deletes a volume's snapshots with it, so deleting
an app without keeping its volume deletes its claims' snapshots too.

These are snapshots of apps' data. To snapshot Kubernetes itself (its apps and settings),
see [etcd snapshots](clusters.md#etcd-snapshots-and-restoring-one).

## Backing up your apps' data

Ceph keeps three copies of everything on different machines, and snapshots let you go back
in time, but both live on the same MicroCloud. A fire, a mistake that deletes the project,
or Ceph itself failing would take them all. Keep a copy somewhere else too:

- **Back up the volume to a file.** Each claim is an LXD volume (`csi-…`) in the project.
  Open it on the MicroCloud's **Custom volumes** page and make a backup under
  **Backups**, then download it ([how](../WORKFLOWS.md#back-up-copy-and-move-volumes)).
  Stop or flush a database first. The file is your copy of the data: getting it back into
  the cluster means importing it as a volume (**Volumes → Import backup**) and pointing a
  claim at it with `kubectl`, by hand for now.
- **Copy the data out on a schedule.** A [scheduled job](apps.md#jobs-and-scheduled-jobs)
  can copy an app's files, or dump its database (`pg_dump -h db …`), onto a
  [network share](#network-shares) on your NAS every night.
- **Snapshot Kubernetes itself** (its apps and settings, not their data):
  [etcd snapshots](clusters.md#etcd-snapshots-and-restoring-one), and copy them off.

## Network shares

Apps can use an **NFS export** or an **SMB (Windows, Samba) share** from your NAS: a media
library for Plex and Jellyfin, a photo folder for Immich, a scans folder for Paperless.
The node running an app mounts the share itself, so nothing changes on the MicroCloud's
members and the app can run on any node.

![The cluster's network shares, and adding one](../screenshots/k3s-shares.png)

### Add a share

On the Volumes page, a cluster admin chooses **Add a network share**:

- **NFS:** the server, the export's path (`/volume1/media`), and the NFS version (4.1 by
  default).
- **SMB:** the server, the share (and optionally a folder in it), a username and password,
  and a domain if the server needs one.
- **Read-only** is the default. Untick it for an app that writes (Immich's uploads, say).

Usually you add it **for the cluster**: defined once (say `films`), then used by any
number of stacks. Or add it **for one stack only**, for a one-off.

### Use it in a stack

A stack gets its own claim of a cluster share, with the same name. Either:
- choose it in a [template](templates.md) (it's added to the stack when you deploy), or
- **Use in a stack** on its row, then mount it in apps with **Also mount another claim**
  or as an **existing claim**.

Every stack's copy points at the same files. Removing a stack's copy leaves the share and
its files alone.

### Set up the NAS

**NFS:**
- The export must allow the cluster's nodes. On a **routed** OVN network (no NAT) the
  server sees the nodes' own addresses; on a **NAT'd** one (MicroCloud's default), the
  network's single address on the uplink. Both are on the network's page (**Networks** →
  the network → its configuration): `ipv4.nat: true` means NAT'd, and
  `volatile.network.ipv4.address` (e.g. `192.168.1.200`) is the address the NAS will see.
  Allow TCP 2049 through any firewall in between.
- NFS has no user mapping: the user the app runs as must be allowed on the export.
  `root_squash` turns an app running as root into `nobody`.
- Linux NFS servers expect a privileged source port by default (`secure`). If mounts are
  refused from a NAT'd network, the export may need `insecure`.
- On a NAS, this is the NFS permission for the shared folder (QNAP: **NFS host access**;
  Synology: **NFS Permissions**; UniFi: the share's NFS settings): allow the address above
  (or a subnet), read-only or read/write as the apps need. In `/etc/exports` on a Linux
  server it looks like `/srv/media 192.168.1.50(ro,no_subtree_check)`.
- Allowing the nodes allows every pod in the cluster, so export only what the apps need.
- Use NFS 4.1 or 4.2; version 3 may need locking set up on the server.

**SMB:**
- SMB 2 and 3 only. Allow TCP 445 from the cluster.
- SMB has no Unix owners, so every file appears to belong to one user and group: give the
  ones the app runs as (1000 by default). Every write reaches the NAS as the SMB account,
  so what that account may do is what the app may do.
- **Use an account just for the cluster,** read-only where you can. Anyone with a
  cluster-admin kubeconfig can read the password from the cluster.
- Put a domain in **Domain**, not as `DOMAIN\user`. Folder names can't have spaces.
- **Account** on the share's row changes the account for every stack. The new one is used
  the next time a node mounts the share: scale its apps to none and back (a restart isn't
  enough, because the new pod reuses the node's mount).

**Both:**
- Use the NAS's DNS name or IPv4 address. Names resolve through the cluster's DNS servers,
  so a `.local` (mDNS) name won't work.
- **The first share needs the internet:** it installs the Kubernetes project's NFS or SMB
  driver from GitHub and registry.k8s.io. Until then, the share's row says its driver is
  being installed.

### Good to know

- A share has no size here and can't be grown or snapshotted: that's the NAS's job.
- **Nothing here ever deletes files on the NAS.** Deleting a share or a stack's copy only
  unmounts it.
- A share's server, path, kind, read-only setting, user and group, and NFS version are
  fixed once added. To change them, take it out of its stacks, delete it, and add it again
  with the same name.
- To delete a cluster share, remove it from every stack first (its row says which).
- If a share won't mount, the app's page shows why in its events (`FailedMount`, with the
  server's answer).

---

Next: [Monitoring](monitoring.md) · Back to [the Kubernetes guide](../KUBERNETES.md)
