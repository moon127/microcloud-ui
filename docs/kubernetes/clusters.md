# Clusters

How to make a Kubernetes cluster, look after it, and delete it. Back to the
[Kubernetes guide](../KUBERNETES.md).

- [Make a cluster](#make-a-cluster)
- [The cluster's page](#the-clusters-page)
- [Add and remove nodes](#add-and-remove-nodes)
- [Upgrade k3s](#upgrade-k3s)
- [etcd snapshots, and restoring one](#etcd-snapshots-and-restoring-one)
- [Delete a cluster](#delete-a-cluster)
- [Limits](#limits)

## Make a cluster

Go to **Kubernetes**, and under **Create a cluster** choose the project in **In the
project**, then **Continue** (or open `/kubernetes/<project>`). The form asks for:

| Field | What to choose |
|---|---|
| **Name** | Anything short; it names the VMs. |
| **Nodes** | **One** for development and home labs (no high availability), or **three**, one per cluster member, so the cluster carries on if a member is lost. You can grow one to three later. |
| **Size** | **Small** (2 CPUs, 4 GiB of memory, 20 GiB disk), **Medium** (4, 8 GiB, 50 GiB), **Large** (8, 16 GiB, 100 GiB), or custom. Each node gets this. [How big for your apps](templates.md#the-templates). |
| **Pool** | Where the nodes' root disks go: Ceph RBD or a local pool (not CephFS). |
| **Network** | The network for the nodes. An OVN network lets the cluster use load balancers. |
| **API address** (OVN only) | Where `kubectl` and the app reach the cluster: **the next free one** in the uplink's address pools (the default, when there's a pool for APIs), **this one** (an address you type), or **none** (the first node's own address, reachable only from its network). |
| **k3s release** | The `stable` channel unless you need another. |
| **DNS servers** (optional) | For the nodes, if your network's own DNS is unreliable from inside OVN. |

Making a cluster takes a few minutes; the page shows each step. The app creates the VMs,
installs k3s (checked against the release's checksums), sets up the
[LXD CSI driver](storage.md) so volumes come from LXD, and makes the API's load balancer.

When it's **ready**, check it from your machine with your own kubeconfig
([access](access.md#your-own-kubeconfig)):

```bash
kubectl --kubeconfig <file> get nodes
```

That works from anywhere the API's address can be reached.

> **Address pools:** to use "the next free one", a cluster admin first adds a pool of
> addresses for *Kubernetes APIs* on the Kubernetes page's **Addresses and DNS** tab. See
> [address pools](networking.md#address-pools).

## The cluster's page

A ready cluster's page is in tabs. Until it's ready, only **Overview** and **Maintenance**
show: Overview shows the step it's on, and an error shows above the tabs.

- **Overview:** the cluster's shape and state, the API's address, and its **nodes**: each
  VM's state, the cluster member it runs on, its address, whether Kubernetes says it's
  Ready, its k3s version, and what it uses ([monitoring](monitoring.md)). Its health, and
  a line when a k3s upgrade is available.
- **Apps:** apps by stack, Helm charts, jobs and image updates ([apps](apps.md)).
- **Capacity:** **Room for pods** and **What pods use** ([monitoring](monitoring.md)).
- **Addresses and web:** the addresses apps are reached on, the **web address** and
  **certificates** ([networking](networking.md)).
- **Storage:** local storage, and a link to **Volumes and snapshots**, the cluster's
  Volumes page ([storage](storage.md)).
- **kubectl:** the API's address and kubeconfigs ([access](access.md)).
- **Maintenance:** upgrades, **etcd snapshots** ([below](#etcd-snapshots-and-restoring-one))
  and deleting the cluster.

## Add and remove nodes

Under the nodes on a ready cluster's **Overview** tab (cluster admins):

- **Add a worker node:** another VM of the cluster's size, on the member with the fewest
  of its nodes, joined as a k3s *agent*. It runs pods but not the control plane (not etcd,
  not the API). Up to ten nodes in all. It counts against the project's limits; its disk
  is thin, so only what it writes takes space.
- **Make it highly available** (a one-node cluster): adds two more servers, each on a
  member without one, so there are three and the cluster carries on if one is lost (etcd
  needs two of three). Both are added together, because two servers are less safe than
  one: losing either would stop the cluster. The API's load balancer then sends to all
  three. There's no way back to one server here.
  - A cluster made with no API address keeps using the first server's address, so its API
    isn't highly available.
  - If one new server joins and the other fails, the page says the cluster has two (less
    safe than one) and offers the third again.
- **Remove** a worker: its pods are moved to other nodes (drained), it leaves Kubernetes,
  and its VM is deleted.
  - If the drain fails (a pod no controller manages, or a disruption budget that won't
    allow it), nothing is removed and the worker takes pods again.
  - Servers can't be removed here; etcd's membership is k3s's to change.
  - A pod on a `local` volume on that node can't move: its volume stays on that member.

While nodes are added or removed, the cluster says **changing its nodes** and its apps
carry on. If adding fails, the cluster stays ready and says why; remove the half-made
worker and add it again.

Workers join with a token of their own, which can't join a server. (Clusters made before
microcloud-ui 0.5.5 are different: see
[upgrading](../DEPLOY.md#upgrading-from-older-releases).)

## Upgrade k3s

The app checks k3s's release channels every hour. When there's a newer release, the
cluster's **Overview** tab says so ("k3s v1.38.2+k3s1 is available") and an **info alert**
is raised; the upgrade itself is on the **Maintenance** tab. It offers what Kubernetes
allows: the newest release of the cluster's own minor version, and the newest of the next
minor (never skipping one).

**Upgrade to …** (cluster admins) then:

1. **Takes an etcd snapshot** on the first node, named
   `mcui-before-<version>-<node>-<time>`. If that fails, nothing changes.
2. **Upgrades each node in turn**, servers first, then workers:
   - with three or more nodes, drains it first (its pods move to the others; `emptyDir`
     data on it is lost). A pod nothing manages, or a disruption budget that won't allow
     it, stops the upgrade (after at most five minutes);
   - installs the new k3s binary (checked against the release's checksums) and restarts
     k3s;
   - waits until the node is Ready on the new version, then lets pods back on.

What to expect:

- **One node:** its pods keep running through the restart, but the API is down for about
  a minute.
- **Three servers with an API address:** each node is taken out of the API's load balancer
  while it's upgraded, so `kubectl` keeps working.
- **If a node doesn't come back,** the upgrade stops and says which. The cluster stays
  ready, with some nodes on each version (Kubernetes allows that), and **Upgrade** carries
  on from where it stopped. Until every node is on the new version, it's the only one
  offered. A **warning** alert stays until it's finished.
- The cluster can't be deleted during an upgrade. If the app restarts during one, the
  cluster says so.
- Don't edit the API's load balancer in LXD while an upgrade runs.

To go back, restore the snapshot it took ([below](#etcd-snapshots-and-restoring-one)).

## etcd snapshots, and restoring one

Kubernetes keeps everything it knows (apps, Services, claims, secrets, its nodes) in its
etcd database. **etcd snapshots and restoring one**, on a ready cluster's **Maintenance**
tab (cluster admins), lists the snapshots on the first server, newest first:

- k3s's own, every 12 hours;
- the ones taken before each upgrade;
- ones you take with **Take a snapshot now**.

k3s keeps the newest five of each kind, so older ones go as new ones are taken.

![Restoring an etcd snapshot](../screenshots/k3s-restore.png)

**Restore** puts Kubernetes back as the snapshot had it:

1. k3s stops on every server. Workers and running pods carry on, but the API is down.
2. On the first server, etcd is reset to the snapshot and k3s starts again.
3. Kubeconfigs are put back as the app has them now: one revoked since is revoked again,
   and roles changed since are applied.
4. Each other server's etcd data is moved aside (to `db/etcd-before-restore`) and it
   rejoins, one at a time.
5. Each worker's k3s restarts (its pods keep running), so it registers again.
6. Nodes the cluster no longer has are removed from Kubernetes.

**What it means for changes made since the snapshot:**

| Made or changed since | After the restore |
|---|---|
| Apps, Services, claims, secrets made since | Gone |
| Ones deleted since | Back |
| Kubeconfigs made since | Stop working: get a new one |
| Volumes made since | Stay in LXD (on **Custom volumes**), with no claim |
| A claim deleted since | Back, but without its volume |
| Network shares | As Kubernetes had them; set an account again if it changed since |

**Your volumes' data isn't in etcd.** Snapshot volumes on the cluster's Volumes page
([storage](storage.md#snapshots)).

Only the first server's snapshots are offered, because the others rejoin it. A restore
that fails says why and may leave k3s stopped on some servers: restore again, or pick
another snapshot.

**The snapshots live on the first server's own disk** (in
`/var/lib/rancher/k3s/server/db/snapshots`). If its disk is on Ceph, it survives a member
being lost, and the VM can be started again on another member. If it's on a local pool, or
the VM itself is deleted, the snapshots go with it. To keep copies elsewhere, copy them
off from a member now and then:

```bash
lxc file pull -r --project <project> <cluster>-0/var/lib/rancher/k3s/server/db/snapshots ./
```

(The first server is the VM named `<cluster>-0`.) Restoring a cluster whose first server
is gone is by hand, from such a copy:
[k3s's backup and restore guide](https://docs.k3s.io/datastore/backup-restore).

## Delete a cluster

**Delete the cluster**, on its **Maintenance** tab, removes its VMs, the API's load
balancer, its apps' load balancers, and the CSI driver's access to LXD.

- **Keep its volumes** (on by default) leaves the apps' volumes (`csi-…`) in the project,
  on **Custom volumes**.
- Without it, only the cluster's own volumes are deleted (asked of the cluster before its
  VMs go), never every `csi-…` volume in the project. If the cluster can't be asked
  (broken, or no VM answering), its volumes are kept and the audit log says so.
- The Ubuntu image LXD pulled for the nodes stays in the project's images; delete it there
  if you won't make another cluster.

**What a cluster changes in its project:** the app sets
`restricted.virtual-machines.lowlevel=allow` on the project if it isn't set, and removes it
when the cluster is deleted (only if it set it). That works round an LXD bug: LXD checks a
setting the storage driver writes on the node VMs against the project's restrictions even
in an unrestricted project, and refuses it unless this key allows it. In an unrestricted
project the key grants nothing new, since nothing is restricted there.

## Limits

- **Unrestricted projects only.** In a restricted project, that LXD bug's workaround would
  allow low-level VM options, a way to the host, so the app refuses. And because
  microcloud-ui lets project users change things only in restricted projects
  ([users](../USERS.md#roles)), **only cluster admins can make and change clusters** for
  now. Project users can see them.
- **One cluster per project**, with nothing else in the project: anyone with root on a
  node could use the CSI driver's LXD access ([security](access.md#security)).
- **VMs only.** Nodes are always LXD VMs, for isolation; there are no container nodes.
- **No GPUs yet.**
- **IPv4 only** for load balancers.

---

Next: [Apps](apps.md) · Back to [the Kubernetes guide](../KUBERNETES.md)
