# Kubernetes clusters with k3s (beta)

*Agreed with the owner (D102, 2026-11-28). K1 (clusters), K2 (upgrades) and K3 (apps, stacks, editing, Compose files) are built; K4 (exposing apps) next. Part of the app from 0.6.0, as a beta (D105; experimental
feature `k3s` before, D101): off by default, switched on by a cluster admin on the
Settings page.*

## Using it (K1)

![A k3s cluster's page](../screenshots/k3s-cluster.png)

**Switch it on:** a cluster admin ticks **Kubernetes** on the **Settings** page (it's
off by default). A **Kubernetes** link, badged beta, appears in the menu at once; no
restart. Off, it isn't in the menu, its API answers 404 and nothing of it runs in the
background; MicroCloud's instances, storage and networks are the same either way. It
can't be switched off while any cluster exists: delete them first, or their apps'
addresses and the kubeconfig checks would stop being looked after. **Beta** means
supported, reviewed and tested like the rest of the app, but tried on real clusters
less. An install that had the experimental switch (`[experimental] features = ["k3s"]`,
before 0.6.0), or clusters, has it switched on once, at its first start with 0.6.0
(0.6.0.dev2 on edge); after that the line is ignored, and can go (a warning at start
says so): use Settings.

**Make a cluster:** **Kubernetes → Make a cluster in** *a project* → **Continue**, or go
to `/kubernetes/<project>`. The form asks for:
- a name;
- one node (development, no high availability) or three (one per cluster member);
- the node size (Small, Medium, Large or custom);
- the pool for the root disks (Ceph RBD or local; not CephFS);
- the network;
- on an OVN network, the API's address, for an OVN load balancer on the uplink:
  - **the next free one in the uplink's pools** (the default on a network whose uplink
    has an API pool; see below). Otherwise the form says why there's none;
  - **this one:** an address you type;
  - **none:** the API is on the first node's address, reachable only from its network;
- the k3s release (the `stable` channel by default);
- the nodes' DNS servers (optional).

Making one takes a few minutes; the page shows each step. When it's **ready**: the nodes
(VM state, cluster member, address, Ready and version), the API address and **kubectl**
(your own kubeconfig, below). Then `kubectl --kubeconfig <file> get nodes` from anywhere
the API's address is reachable.

**What the nodes use (K5j):** the nodes table also shows each running VM's **CPU** (% of
its CPUs), **memory** (used of its memory, as `MemTotal` less `MemAvailable` inside the
VM, so page cache it can free isn't counted) and **disk** (its root filesystem, which
holds the container images and pod logs): the latest figures, refreshed every 30 seconds,
with a meter that turns amber from 60% and red from 85%. **Graphs** under the table draws
the three over a time range, a line per node; a node's name opens its VM's own page, with
all its graphs (disk and network throughput, processes, OOM kills). The numbers are the
app's own metrics of LXD's instances, so they need metrics collection on (it is by
default) and the LXD agent in the VM (Ubuntu's images have it). A dash means no figure in
the last 90 seconds (a stopped VM has none); when the metrics can't be read the page says
why. Volumes (Ceph, local pools, network shares) aren't in the disk figure: the Volumes
page has those. Kubernetes' own view (what pods ask for against what a node can give)
isn't shown: `kubectl describe nodes` has it.

**Room for pods (K5k):** Kubernetes' own view, under the nodes: for each node, the CPU
and memory its pods **request** against what it can give them (its *allocatable*: the
VM's less what k3s and the system keep), their **limits**, and its pods against the
most it takes (110 by default). Kubernetes places a pod only where its requests fit,
whatever the node is using at the moment (the figures above), so a node can be nearly
idle and still full. Limits can add up to more than a node has (said with a
percentage); a pod with no memory limit may take all of it (counted). **All** adds up
the Ready nodes that take new pods (not cordoned). Pods the scheduler can't place
anywhere are listed with its reason (`0/3 nodes are available: 3 Insufficient
memory`): give the app smaller requests, or the cluster another worker. The cluster's
own pods count in the figures. Pods that can't be placed are named only in the app's
stacks (which every viewer may read); elsewhere (the cluster's own namespaces, ones
made with kubectl or Helm) they're counted. Anyone who sees the project sees it.

![Room for pods, and a pod that can't be placed](../screenshots/k3s-capacity.png)

**etcd snapshots and restoring one (K5l):** Kubernetes keeps everything it knows (apps,
Services, claims, secrets, its nodes) in etcd. Under **etcd snapshots and restoring one**
on a ready cluster's page (those who manage the project), the snapshots on its first
server, newest first: k3s's own (every 12 hours), the ones taken before each upgrade,
and ones taken with **Take a snapshot now**. k3s keeps the newest five of each name
(its retention), so older ones go as new ones are taken. **Restore** puts
Kubernetes back as the snapshot had it, k3s's way:

1. k3s is stopped on every server (workers and running pods carry on; the API is down);
2. on the first server, etcd is reset to that snapshot, and k3s starts again;
3. kubeconfig accounts are put back as the app has them now: one revoked since (it
   comes back with the snapshot, and its old tokens would work again) is deleted
   again, and roles changed since are applied;
4. each other server's etcd data is moved aside (`db/etcd-before-restore`), and it
   joins the first again, one at a time, as when it was added;
5. each worker's k3s is restarted (its pods keep running), so one the snapshot doesn't
   know registers again; the snapshot's node passwords are forgotten first, as a
   worker removed and added again since has a new one;
6. nodes of the cluster's naming that it no longer has are removed from Kubernetes (a
   node you joined by hand is left alone).

What it means for what you made since: apps, Services, claims and secrets made since
are gone, and ones deleted since come back; kubeconfigs made since stop working (get a
new one: the kubeconfigs list still shows them until they expire); volumes made since
stay in LXD (on the Volumes page) with no claim; a claim deleted since comes back
without its volume; a network share is as Kubernetes had it (change it again if its
account changed since; a share deleted since comes back in its stacks). A worker that
doesn't come back is said in the note. Your volumes' data isn't in etcd: snapshot
those on the Volumes page. Only the first server's snapshots are offered: its config
starts etcd, the others join it, so it's the one to restore on. If the first server's
VM is lost, restoring is by hand (k3s's docs). A restore that fails says why and leaves
k3s maybe stopped on some servers: restore again, or another snapshot. Restores and
snapshots are audited (`k3s.restore`, `k3s.snapshot`).

![Restoring an etcd snapshot](../screenshots/k3s-restore.png)

**Adding and removing nodes (K5g):** under the nodes on a ready cluster's page (those who
manage the project):

- **Add a worker node:** another VM the cluster's size, on the member with the fewest of
  its nodes, joined as a k3s agent: it runs pods, not the control plane (not etcd, not
  the API). Up to ten nodes in all. It's counted against the project's limits, and its
  disk is on the cluster's pool (thin: only what it writes takes space).
- **Make it highly available** (a one-server cluster): two more servers, each on a member
  without one, so three in all and the cluster carries on if one is lost (etcd needs two
  of three). Two at once: two servers would be worse than one (either lost stops it).
  They join the first's etcd (clusters are made ready for it), and the API's load
  balancer gets all three; a cluster with no API address keeps its kubeconfig on the
  first server, so its API isn't highly available. There's no way back to one here. If
  one joins and the other fails, the page says the cluster has two (less safe than one)
  and offers the third again; a server that never joined is deleted.
- **Remove** (a worker): its pods are moved off (drained), it leaves Kubernetes, and its
  VM is deleted; one that never joined, or whose VM is gone, is removed all the same. A
  drain that fails (a pod no controller manages, a disruption budget) stops it, and the
  worker is made schedulable again. Servers aren't removed here: etcd's membership is
  k3s's to change. A pod on a `local` volume on that node can't move: the LXD volume
  stays on that member's pool.
- **The workers' token:** clusters made from this version give workers a token of their
  own (k3s's agent token), which can't join a server. Older clusters' workers join with
  the cluster's server token (kept on the worker in `/etc/rancher/k3s/config.yaml`):
  anyone with root on such a worker could join a server; make the cluster again to
  change that.
- While nodes are added or removed, the cluster says **changing its nodes** and its apps
  carry on. If adding fails, the cluster stays ready and says why; a half-made worker
  can be removed and added again. Upgrades take the servers one by one, then the
  workers; only servers are behind the API's load balancer, while Services' addresses
  reach every Ready node.

**Your own kubeconfig (K5f):** under **kubectl** on the cluster's page, anyone who can see
the project gets a kubeconfig of their own (**Get my kubeconfig**, valid 1, 7, 30 or 90
days), allowed what their role here allows:

- **cluster admins:** everything (Kubernetes' `cluster-admin`);
- **anyone else who sees the project** (project admins too: a project user's manage
  right needs a restricted project, which a cluster's never is): read the app's stacks
  (Kubernetes' `view`: no Secrets, no exec), never the cluster's own namespaces. That's
  a little more than the app shows readers: a stack's ConfigMaps (a Helm chart's
  configuration among them) and its objects' full YAML.

Each is a token for a ServiceAccount of your own in the namespace `mcui-users`; the app
doesn't keep it. **Revoke mine** (or a cluster admin's **Revoke**, in the list of
everyone's) deletes the account, and every kubeconfig made for it stops working within
seconds. The app checks every minute, on its own (alerts switched off or not): someone
deleted (or a new user of that name since), or no longer able to see the project, loses
theirs; a changed role is bound again (a new stack is added to a viewer's). A new
kubeconfig doesn't stop an older one (and doesn't cut it short): revoke to stop them
all. **The cluster's admin
kubeconfig** (the shared one k3s made, for those who manage the project) stays, for
emergencies: it can't be revoked, so prefer your own. Making one is audited.

**Load balancer address pools (cluster admins):** at the bottom of the **Kubernetes**
page, each uplink lists its pools and the next free address in each, with a form to add
one; under it, **Inside OVN networks** does the same for each OVN network's own subnet
(K4c, below).

![The Kubernetes page with address pools on an uplink and inside an OVN network](../screenshots/k3s-clusters.png)

- **Addresses:** a subnet (`192.0.2.64/26`, without its network and broadcast
  addresses), a range (`192.0.2.11-192.0.2.49`), an open range (`192.0.2.11-`, up to the
  address before the next OVN routers' range, or the end of the uplink's subnet) or one
  address.
- **For:** *Kubernetes APIs* (each cluster's API load balancer) or *Services* (apps on
  MicroCloud addresses, and the web address).
- **Cluster:** *all* (shared), or one project's cluster, which takes from its own pools
  before the shared ones.

A pool is refused unless LXD would take load balancers there and something routes to it:
- it must be inside the uplink's **`ipv4.routes`**. LXD refuses a load balancer anywhere
  else, even in the uplink's own subnet;
- it must be clear of the OVN routers' range (`ipv4.ovn.ranges`), the gateway, the
  subnet's network and broadcast addresses, and the uplink's other pools;
- **inside the uplink's subnet** it's answered on that subnet. **Outside it** it's
  reached only through BGP: LXD advertises each load balancer's address to the uplink's
  BGP peers (`bgp.peers.*`), so a pool there needs those. A pool can't be partly in.

**Network pools (K4c):** inside an OVN network's own subnet, for clusters on that
network. Its load balancers then use none of the uplink's addresses.
- Only for a network that isn't NAT'd (`ipv4.nat` isn't `true`) and whose subnet your
  router or BGP sends to it: else the address answers only inside the network, so a
  NAT'd network's pools aren't used. The page lists the others on one line, saying why.
- Clear of its DHCP ranges (`ipv4.dhcp.ranges`), its own address, and the subnet's
  network and broadcast addresses. OVN gives instances addresses from the whole subnet
  bar what's outside those ranges, even with DHCP off, so a network without ranges
  can't have a pool: give it ranges that leave room. Instances' fixed addresses
  (`ipv4.address` on a NIC, running or not) and the network's other load balancers and
  forwards are skipped when picking. An open range `first-` ends before the next
  DHCP range, or the subnet's end; the example offered starts where there's room.
- A cluster on the network takes its pools first (its project's, then shared), then
  the uplink's. A pool for one project is refused if that project's clusters can't use
  the network (a project with its own networks doesn't see default's, and the other way
  round).

So, for example, on a BGP uplink routing `203.0.113.0/24`, `203.0.113.0/26` could take the
clusters' APIs, `203.0.113.64/26` shared Services, and `203.0.113.128/26` one project's
Services. On an uplink without BGP, a range below the OVN routers' range does.

A new cluster takes the first address in the pools that LXD doesn't already count as in
use in any project: forwards and load balancers, instances' addresses, networks' subnets,
OVN routers' uplink and SNAT addresses, and NICs' external routes. One pick at a time:
LXD doesn't serialise load balancers on different networks. If something outside the app
takes the address meanwhile, LXD refuses it and the job tries the next, up to five. If
the uplink changes so that a pool no longer fits, the page says why and nothing is
picked from it. A pool on an uplink that's gone is listed so it can be deleted. IPv4 only.

Why not LXD's own pick (a load balancer asked for on `0.0.0.0`)? LXD chooses at random
anywhere in the uplink's `ipv4.routes`, which on a BGP uplink can be broad and cover
networks LXD knows nothing about. And the OVN routers' range can't be shared: LXD gives
routers the next address there without checking load balancers.

**Apps and stacks (K3a):** a ready cluster's page lists its **Apps**, by stack, with
**Deploy an app** for those who may manage the project (for now cluster admins).

![An app's page](../screenshots/k3s-app.png)

- **A stack** is a namespace of related apps, like a Docker Compose project. The app
  makes it with Pod Security "baseline" enforced (no privileged pods, host paths, host
  networking or host ports), and deploys only into stacks it made: never into `default`
  or a namespace made otherwise. **Delete a stack…** on the cluster's page deletes one,
  with its stack secrets: choose it, and Delete stays off until you've ticked what goes
  with it. If it has apps, it names them (and any made otherwise, "not ours"): **Delete
  its apps too** deletes them and everything else in its namespace. If it has claims
  (its apps' volumes, or ones kept when their apps were deleted), it names them: **Delete
  its volumes too** deletes them and their LXD volumes. A stack being deleted is shown
  so until Kubernetes has finished. Don't deploy into a stack while deleting it: what
  arrives in between goes with it.
- **Deploy an app** asks for:
  - the stack (an existing one, or a new name), the app's name and its image;
  - replicas;
  - environment variables: a plain value; a **secret value**, kept in a Kubernetes
    Secret and never shown again (only its name); or one **from the stack's secrets**;
  - **another app's address**: a plain value can be filled in with another app's name in
    the stack, which is how an app finds its database (`db`, port `5432`);
  - **stack secrets**: a value kept once in the stack, write-only, which several apps can
    use (the database's password, say);
  - ports, reached in the stack by the app's name (a ClusterIP Service);
  - a volume: its size, mount path and class. `ceph` has one writer, so the app has one
    replica, and an update replaces its pod rather than rolling (a database); `cephfs` is
    shared by replicas;
  - CPU and memory (request and limit), a health check (HTTP path or TCP port), and the
    command and arguments, if not the image's own.

  ![Deploy an app](../screenshots/k3s-deploy.png)
- **An app's page:** its image, ready replicas, what it's reached as, its volume and the
  names of its secret values; its pods (status, restarts, node); a pod's **logs**, the
  last 500 lines and **Follow** for new ones (for up to ten minutes at a time); its recent
  events: its workload's and what Kubernetes says it owns (a Deployment's ReplicaSets
  and their pods, a scheduled job's runs and theirs, a StatefulSet's pods and claims),
  its Services, Ingresses and own claim (where a volume that can't be made says why),
  never another app's in the stack, however alike their names. **Restart** (a rolling restart), **Scale** and **Delete** (which asks whether to
  keep its volume) for those who may manage.
- **Apps made otherwise** (with kubectl or Helm) are listed, and shown read-only.
- **Limits:** an app's name is at most 40 characters (its pods' names stay whole); at
  most five logs followed at once per cluster.
- **The cluster's API must be reachable from the app:** the cluster's API address (its
  load balancer), or a node's address on a network routed to it. If it isn't, the Apps
  section says so.
- Deploys, restarts, scaling, deletes and stack secrets are audited (`k3s.app.*`,
  `k3s.stack.*`), never with a value.
- **Editing an app (K3b):** **Edit** on its page opens the same form, filled in; **Save**
  applies it as a rolling update (pods replaced one by one, all at once with a `ceph`
  volume). Its stack and name don't change. What the form no longer sets goes: a
  variable, a port, a config file, the registry (the app owns its fields through
  Kubernetes' server-side apply; apps deployed before this are taken over on their
  first edit). Secret values aren't shown: one left empty keeps its value, a new one
  needs a value. Pods read secret values and config files when they start, so a change
  to either restarts them. A volume can grow, not shrink or change storage; taken out of
  the form, it's kept until the app is deleted (the page says so). Scale goes through
  the form too, so an edit or a new image keeps the replica count. A refused edit
  changes nothing: what it no longer needs goes only once the update is applied.
  ![Editing an app](../screenshots/k3s-edit.png)
- **Update image** changes only the image (a rolling update). **Pull again** (for a tag
  that moves, such as `latest`) restarts the app, which pulls it again. **Pull the
  image** in the form: by its tag (the default: `latest` or no tag on every start, a
  fixed tag once), on every start, or once.
- **Config files:** a path and its content, mounted read-only from a ConfigMap (at most
  20, 96 KiB together: the form, files included, is kept on the app). **Not secret:**
  anyone who can see the project can read them; put passwords in secret values or stack
  secrets.
- **An existing claim** in the stack instead of a new volume (one kept from a deleted
  app, say): only claims no app uses are offered, one app per claim, and the claim's own
  storage decides one writer or shared. It isn't deleted with the app that uses it (the
  app's own `-data` claim is, when asked).
- **A private registry:** its host (e.g. `ghcr.io`), a username and a password or token,
  kept write-only in a pull secret; editing, an empty password keeps the one set (a new
  host needs both again).
- **YAML:** **Show its YAML** shows the app's Deployment as the cluster has it (as JSON,
  which is YAML), to those who manage the project. Cluster admins can change it and
  **Apply**: it's applied as it is (what's taken out goes), refused if its spec changed
  since it was shown. In stacks made here Pod Security still holds, but it refuses the
  pods, not the Deployment: a change it forbids is "applied" and its pods don't start
  (see the app's events). The form shows only what it set itself: saving the form,
  Update image and Scale drop what only the YAML set.
- Edits, image changes and YAML are audited (`k3s.app.edit`, `.image`, `.yaml`).
- **A volume for each replica (StatefulSets, K5a):** with a new volume, tick **A volume
  for each replica (a StatefulSet)**. Each replica gets its own claim (`data-<app>-0`,
  `data-<app>-1`…) and its own name in the stack, `<app>-0.<app>-peers`, ready or not
  (a headless Service, for replicas to find each other); `<app>` itself reaches any
  *ready* replica, like an app's usual Service, so a client that needs the primary
  names it (`<app>-0.<app>-peers`) or the database's own router. Replicas are spread
  evenly over the nodes. For databases and stores that copy data between replicas
  themselves (PostgreSQL with replication, MariaDB Galera, MinIO, Elasticsearch,
  etcd…): the app doesn't do it for them. Replicas start in order, each once the one
  before is ready (Kubernetes' default, fixed when the app is made), and are updated
  one by one. Scaling down keeps the
  dropped replicas' volumes, so scaling up again gets their data back; **Delete** asks
  whether to keep them all. A StatefulSet's volumes keep their size and class in the
  form (Kubernetes won't change its volume template); it's a StatefulSet for good (a new
  app to change that). Apps of one replica on a `ceph` volume remain the simple way to
  run a single database.
- **Local storage (K5a):** a cluster admin can give the cluster a **local** class on the
  cluster's page (**Storage**, **Set up local storage**), on a local LXD pool (ZFS, LVM,
  btrfs or dir; Ceph pools are refused, being replicated already). Its volumes keep **one
  copy, on the member running the pod's node**: no network in the write path and no
  three-fold copies, which suits databases that replicate themselves (on `ceph`, a
  three-replica database stores everything nine times). What it costs, as the form
  says: a pod on a local volume stays on its node (the class binds when the pod is
  placed, and the volume can't be attached from another member). The node's VM can't
  leave its member either while the volume is attached: when the member is evacuated,
  that node, and every pod on it, is stopped rather than moved, until the member is
  back. If the member's disk or the node is lost, so is the replica's copy, and the
  database must rebuild it from the others. With `local`, a StatefulSet's replicas are
  spread evenly over the nodes as a rule (with `ceph`, as a preference): with no more
  replicas than nodes, one per node. Nodes are spread over members, so with fewer
  members up than nodes, two can share one. Another local pool remakes the class, only
  while nothing uses it (claims, or StatefulSets that would make them). A Deployment on
  `local` has one replica, as on `ceph`. The local class is offered in the form only
  when the cluster has one; it can't be removed while claims use it.

  ![A StatefulSet on local storage](../screenshots/k3s-statefulset.png)

**Volumes and snapshots (K5b):** the cluster page's **Storage** section links to the
cluster's **Volumes** page. It lists every claim outside Kubernetes' own namespaces:
its stack, size (and "growing" while a larger size is on its way), class, the apps
whose pods use it, and its LXD custom volume (`csi-…`, also on the MicroCloud's Volumes
page). Those who may manage the project can, in stacks the app made (others' are shown
only):
- **Grow** a bound claim: its LXD volume grows, then its filesystem, while it's in use.
  It counts against the project's disk limit; a grow that fails (a full pool, the
  limit) is said on its row, and can be tried again at any size above what it has. A
  claim can't shrink. Growing an app's own claim updates the app's form too, so editing
  it shows the new size. A StatefulSet's replicas are grown one claim at a time; new
  replicas still get the size it was made with.
- **Snapshot** a claim (named after it and the time, or as you like): an LXD snapshot of
  its volume, as it is on disk at that moment, through the CSI driver. A database is
  best stopped, or flushed, first; otherwise it restores as it would after a power cut.
  The first snapshot in a cluster makes its snapshot class (`lxd`). In LXD it's the
  volume's snapshot `snapshot-<uuid>`, not the name given here; on a `dir` pool it's a
  full copy. Only claims on the LXD CSI driver's classes have snapshots.
- **Restore to a new claim:** a new claim in the same stack with the snapshot's data and
  its source's size, class and access, as they were when it was taken; the old claim is
  left alone. Like every claim here it's made when an app first uses it, so a problem
  shows on that app's pod. To use it, edit a (Deployment) app and choose it as an
  **existing claim**, or deploy one on it. A StatefulSet's replicas can't take another
  claim: restore one with kubectl. A snapshot of a `local` claim is only known to
  restore on the same member (not yet tested live).
- **Delete** a snapshot (refused while a claim restored from it hasn't been used yet: its
  data is copied then), or a claim no app uses (none of its pods, nor an app scaled to
  none) and has no snapshots, with its LXD volume. LXD deletes a volume's snapshots with
  it, so deleting an app without keeping its volume deletes its claims' snapshots first;
  a stack deleted with its volumes takes its snapshots too. A snapshot deleted in LXD
  directly stays listed here and can't be restored.

Grows, snapshots, restores and deletes are audited (`k3s.storage.*`).

![Volumes and snapshots](../screenshots/k3s-storage.png)

**Network shares (K5c):** on the Volumes page, a cluster admin can **Add a network share**:
an NFS export or an SMB (Windows, Samba) share on your network. The node running an app
mounts it itself, so nothing changes on the MicroCloud members and the app can run on any
node.

- **For the cluster (the usual):** the share is defined once (say `films`) and listed
  under **Network shares**; nothing is mounted yet. A stack that uses it gets its own
  claim of it, named the same: choose it in a template (the template adds it to the
  stack on **Deploy**), or **Use in a stack** on its row (an existing stack, or
  **New stack…**), then mount it in apps with **Also mount** or as an **existing claim**.
  Any number of stacks can use one share, and any number of apps in each (a media
  library for Plex and Jellyfin, say). Kubernetes binds a volume to one claim, which is
  why each stack has a copy; they all point at the same files.
- **For one stack only:** the share goes straight into that stack as a claim (the way
  before 0.5.5), for a one-off. Other stacks can't use it.
- **Who:** cluster admins add, change and delete the cluster's shares (they point the
  cluster at a server on your LAN, with an account). Anyone who manages the project can
  use one in a stack, from a template or **Use in a stack**, and remove a stack's copy
  (the claim; the share and its files stay). A share added for one stack is cluster
  admins' to remove, as before. These are the page's rules: anyone with the cluster's
  kubeconfig can do anything in it, including reading a share's account.
- **A stack's own claim with a share's name** (a one-stack share, or a volume) is never
  used in place of the cluster's share: a template choosing that share for that stack is
  refused (choose another stack), and so is **Use in a stack**. A copy made before the
  cluster's share was deleted and added again elsewhere is refused too: remove the
  stack's copy first.
- **The SMB account** belongs to the cluster's share: **Account** on its row changes it
  once, and it's given to every stack's copy (a stack that can't be reached is named:
  set it again to retry).
- **Deleting** one of the cluster's shares needs it out of every stack first (its row
  says which; delete their claims on the Volumes page once no app uses them). Deleting
  the cluster forgets its shares.
- **NFS:** the server and the export's path (e.g. `/volume1/media`), and the NFS version
  (4.1 by default). The export must allow the cluster's nodes: on a **routed** OVN
  network (no NAT) the server sees the nodes' own addresses; on a **NAT'd** one, the
  network's address on the uplink (its `volatile.network.ipv4.address`). Where the
  cluster reaches your LAN through a router or firewall, allow NFS (TCP 2049) from
  there too. NFS has no user mapping: the app's user must be allowed on the export
  (`root_squash` turns an app running as root into `nobody`). Linux NFS servers want a
  privileged source port by default (`secure`); if mounts are refused behind NAT, the
  export may need `insecure`. Allowing the nodes allows every pod in that cluster, so
  export only what the apps need. Version 4.1 or 4.2 is best; 3 may need locking set up
  on the server.
- **SMB:** the server, the share (and a folder in it, optionally), a username and
  password (and a domain, if the server wants one). SMB has no Unix owners, so every file
  appears to belong to one user and group: give the ones the app runs as (1000 by
  default). That only changes how files look: every write reaches the NAS as the SMB
  account, so what that account may do is what the app may do. The password is never
  shown again: the app keeps it for the cluster's share (with the cluster's other
  secrets), and each stack using the share has it in a Secret. Anyone with the cluster's
  kubeconfig (project and cluster admins) can read those Secrets, so an account just for
  the cluster, read-only on the NAS, is best; only cluster admins see the account's name
  on the page. Put a domain in **Domain**, not as `DOMAIN\user`; a password can't start
  or end with a space. **Account** on the cluster's share's row (or **Credentials** on a
  one-stack share's claim) replaces all three (type the domain again if it has one);
  they're used the next
  time a node mounts the share, which is once no app on that node uses it: scale its apps
  to none and back (a restart isn't enough: the new pod joins the node's existing mount;
  seen live). SMB 2 and 3 only. Allow TCP 445 from the
  cluster.
- **Read-only** is the default; untick it for an app that writes (Immich's uploads, say).
- The first NFS or SMB share installs the Kubernetes project's CSI driver for it
  (`csi-driver-nfs` 4.13.6, `csi-driver-smb` 1.20.4) in `kube-system`, through k3s's
  Helm controller; it mounts shares on the nodes, so it runs privileged there (never in
  your stacks, whose Pod Security is unchanged).
- A share has no size here and can't be grown or snapshotted: that's the server's job.
  **Delete** (once no app uses it) unmounts it from the cluster: nothing here ever
  deletes files on the server (its volume is `Retain`). Host names must resolve from the
  nodes (the cluster's DNS servers); IPv6 servers by name only.
- If a share won't mount, the app's page shows its events (`FailedMount` with the
  server's answer: wrong password, access denied, no route).
- Deleting a stack with its volumes unmounts its shares too, leaving their files (a
  stack holding a share added for it alone needs a cluster admin). An app scaled to
  none still counts as using one.
- **Fixed once added:** the server, path, kind, read-only, user and group, and NFS version
  can't be changed (only the SMB account): take it off its apps and stacks (a share in
  use can't be deleted), delete it, add it again under the same name, and give it back.
- **Names:** host names resolve through the cluster's DNS servers, so a NAS's `.local`
  (mDNS) name won't work: use its DNS name or IPv4 address. SMB folders can't have spaces
  (the share's name can).
- **First use needs the internet:** the drivers come from GitHub and registry.k8s.io. Until
  one is installed the share's row says its driver is being installed; if it can't be,
  mounts fail with "driver name … not found". The drivers stay when the last share goes.

![The cluster's network shares, and adding one](../screenshots/k3s-shares.png)

**Also mount (K5c):** in the deploy form, **Also mount another claim** adds another claim
of the stack at a path, read-only by default: a network share (any number of apps can
mount one), or a claim kept from an app deleted earlier (one app at a time, one replica
if it has one writer). Up to eight. A claim mounted so can't be deleted while the app
has it.

**Templates (K5c):** the cluster's **Apps** section has **From a template**: ready-made
stacks of apps with a few questions.

| Template | Apps (images) | Notes | Tested live |
|---|---|---|---|
| PostgreSQL | `postgres:18` | reached as `postgresql:5432`; password the stack secret `postgresql-password` | no |
| MariaDB | `mariadb:11.8` (LTS) | `mariadb:3306`; `mariadb-password`, `mariadb-root-password` | no |
| Valkey | `valkey/valkey:9` | Redis-compatible, with a password (`valkey-password`) | no |
| WordPress | `wordpress:7`, `mariadb:11.8` | its first page sets up the site | deployed; not checked working |
| Nextcloud | `nextcloud:35-apache`, `mariadb:11.8`, `valkey/valkey:9` | the admin account asked for; installs on first start (minutes); upgrade one major at a time | deployed; not checked working |
| Uptime Kuma | `louislam/uptime-kuma:2` | | deployed; not checked working |
| Forgejo | `codeberg.org/forgejo/forgejo:15` (LTS), `postgres:17` | Git over SSH on a MicroCloud address (port 22) | no |
| Vaultwarden | `vaultwarden/server:1.37.5` | needs a host name with HTTPS the devices trust; turn sign-ups off once your accounts exist | no |
| Plex | `plexinc/pms-docker:public` | media from a network share; on a MicroCloud address; a claim token from plex.tv/claim (4 minutes) | no |
| Jellyfin | `jellyfin/jellyfin:12` | media from a network share, at `/media` | deployed; not checked working |
| Immich | `ghcr.io/immich-app/immich-server:v3`, `…/immich-machine-learning:v3`, Immich's PostgreSQL, `valkey/valkey:9` | heavy (machine learning wants 2 to 4 GiB); uploads on a volume or a read-write share; existing photos read-only at `/mnt/photos` | no |
| Paperless-ngx | `ghcr.io/paperless-ngx/paperless-ngx:3.5`, `postgres:17`, `valkey/valkey:9`, optionally `gotenberg/gotenberg:8` and `apache/tika:3.3.1.0` | the admin account asked for; documents and a consume folder can be shares | deployed; not checked working |

**Untested templates (0.5.4):** five templates were deployed on a test cluster, but none
was checked working end to end (logging in, Nextcloud finishing its install, Paperless
on PostgreSQL, Jellyfin reading a share); the other seven weren't deployed at all.
Treat them all as untested until LIVE-TESTS K23 has been run. Tested since: **Plex**, on a
real NAS's SMB share as a cluster share (the owner, 2026-12-06): it works.

- **Choose one** (**Use it**), then answer its questions: the stack (a new one, or one of
  the cluster's, chosen from the list; **New stack…** names one), host name (with the
  HTTPS choice the deploy form has) or a MicroCloud address, sizes, shares, and where new
  volumes go (`ceph`, or `local` where the cluster has it). Ticking "on a MicroCloud
  address" fills in the next free one (which Plex, Nextcloud and Forgejo also need to know
  to trust or advertise it). **Check it** runs the deploy form's checks for every app
  (names, ports, host names, addresses, and that each share or claim it uses is in the
  stack and free) and lists what it'll make; nothing is deployed until **Deploy**, and a
  changed answer needs checking again. Share questions offer the cluster's network
  shares (one the stack hasn't got yet is added to it first: **Check it** says so), then
  the stack's own claims; choosing another stack keeps a cluster share and clears a
  stack claim.
- **Passwords:** those you'll use (Nextcloud's or Paperless's admin) are asked and kept
  as the app's write-only secret values; the apps' own (databases, Valkey, Paperless's
  secret key) are generated as stack secrets, 32 random characters, never shown, and an
  existing one is never replaced.
- **Deploy** makes the stack secrets, then the apps in order (what's needed first); the
  first refusal stops it and says which were deployed (audited either way). To try again,
  delete the apps it made (keeping their volumes, if you like) and deploy it again into
  the same stack: its stack secrets are kept, so a kept database volume still matches
  (delete a stack secret only with the volume that uses it). Its apps are then ordinary apps
  (edit, Update image, scale, snapshot their volumes); each keeps which template made it
  (`<id>@<version>`), for information only.
- **Images** are the projects' own official ones, pinned to a major version (an exact one
  where none is published), never `latest`: **Update image** moves them on. Canonical's
  `ubuntu/*` images exist for PostgreSQL, MySQL and Valkey (with Ubuntu's security
  maintenance, at Ubuntu's versions): edit the app to use one, after checking its
  documentation (paths and variables can differ).
- An app's name is the template's (`wordpress`, `wordpress-db`…): deploying one into a
  stack that has those apps is refused (choose another stack).
- **One at a time on a small cluster:** each template pulls its images (Nextcloud,
  Paperless and Immich are hundreds of MB each) and starts its databases. Seen live: five
  templates at once (eleven apps) on one 4-CPU node with its disk on Ceph slowed the
  cluster's own database enough that k3s restarted itself; it recovered within two
  minutes. Deploy big ones one after another (wait for **Ready**), or give the cluster
  three nodes.
- **Health checks:** Nextcloud and Paperless have none: their first start installs or
  migrates for minutes before they listen, and a check would restart them part-way.
  Nextcloud runs its background jobs as pages are used ("AJAX"); set up cron later if
  wanted.
- **Shares and owners:** Jellyfin and Immich run as root, so on an NFS export with
  `root_squash` they can read but not write; SMB shares appear as user 1000 (Plex and
  Paperless run as 1000 here). Paperless's consume folder on a share is looked at every
  minute (a network folder sends no file events).

![Templates](../screenshots/k3s-templates.png)

![Deploying a template](../screenshots/k3s-template.png)

**Writing a template:** a template is a YAML file in
`backend/mcui/kubernetes/templates/`, named after its `id`; the module
`templates.py` describes the format, and the twelve files are examples. In short:
`questions` (kinds `text`, `password`, `host`, `size`, `share`, `bool`, `address`;
`default`, `required`, `help`, `when` naming a tick question), `secrets` (stack secrets
generated when missing), `https: true` if a host name needs HTTPS, and `apps` in order,
each as the deploy form has it: `name`, `image`, `env` (`value`, `secret` for a stack
secret, or `answer` for a password question), `ports` (`port`, `protocol`, `name`,
`host`, `public`: true or a tick question), `address`, `volume` (`path`, `size`,
`claim`, `class`), `mounts` (`claim`, `path`, `read_only`), `check` (`tcp`, or `port`
and `path`), `command`, `args`, `cpu`, `memory`, `replicas`; anything else is refused.
`{{id}}` puts an answer in, only in env values, port host names, the address, a volume's
size and claim, a mount's claim, the command and args; a password never goes in a slot
(it would be in plain sight), only as `answer:`. `when`/`unless` (a question, or `_tls`
for HTTPS) leave apps, variables, ports and mounts out. Bump its `version` when it changes.
The tests load every file and render it with sample answers through the deploy form's
checks (`make test`), so a mistake shows there. Templates ship inside the app: on a bundle
or container install, a new one means building it again (a file dropped into an install
goes with the next upgrade). Pull requests with new templates are welcome once
microcloud-ui is released for others.

**Jobs and scheduled jobs (K5d):** in the deploy form, **It runs** chooses an app (all the
time, started again if it stops), a **job** (once, to the end: a migration, an import)
or a **scheduled job** (on a schedule: a backup, a clean-up). A job is the same form
without replicas, ports or a health check: an image, its command, variables, secret
values, a volume or other claims of the stack (a network share for backups, say), config
files and resources.

- **Schedule:** cron's five fields (minute, hour, day of the month, month, day of the
  week): `30 2 * * *` is 02:30 daily, `*/15 * * * *` every 15 minutes, `0 4 * * 0`
  Sundays at 04:00; or `@hourly`, `@daily`, `@weekly`, `@monthly`. The **time zone** is
  an IANA name (`Europe/London`); empty, UTC (the nodes'). Kubernetes checks the rest
  of the schedule when it's deployed, and says what's wrong.
- **When a run is due and the last is still going:** skip the new one (the default),
  stop the last and start the new, or run both (not with a one-writer volume or claim,
  `ceph` or `local`: the second run would wait for it).
- **Retries and a time limit:** a run whose command fails (exits non-zero) is tried
  again in a new pod, up to **Retries** times (2 by default); a **time limit** stops a
  run that takes longer, as failed. Each attempt's pod and log are kept, to see why.
- **Its page** lists its **Runs** (newest first: running, succeeded, or failed and why,
  "by hand" for one started with Run now) and their pods, with each pod's logs. A
  scheduled job keeps its last three runs that succeeded and three that failed; a run
  missed while the cluster was down starts within ten minutes of its time, or waits for
  the next.
- **Run now** (a scheduled job) starts a run at once, as `kubectl create job --from=cronjob`
  does; refused while one runs if its runs don't overlap. **Pause its schedule** stops
  new runs until **Resume** (Run now still works); Edit keeps it paused. **Run again** (a
  job) makes the job again from its form: its last run, pods and logs go first (one
  still running is stopped). **Edit** of a job runs it again with the new form; of a
  scheduled job, changes its next runs. **Update image** likewise. There's no Restart
  or Scale.
- **Volumes:** a job's own new volume works as an app's; a claim another app uses with
  one writer (a database's `ceph` volume) can't be mounted by a job too: dump the
  database over the network instead (`pg_dump -h db`, as in the demo) onto a share or a
  `cephfs` claim.
- **Deleting** a job deletes its runs and their pods with it.

![A scheduled job: its runs, pods and logs](../screenshots/k3s-job.png)

**Image updates (K5d):** the app asks each app's image registry, every six hours (and on
**Check images now** under the cluster's apps, by anyone who can manage the project, at
most once a minute), whether there's something newer. Nothing is pulled, and nothing
changes until you choose it.

- **A new build:** the tag now names a different image from the one the pods run
  (`postgres:17` after a patch release, `latest` after any build), from the pods'
  image digests against the tag's. The app's page offers **Pull again** for a tag
  pulled on every start (latest, or "on every start" in the form), else **Use this build**,
  which pins the image to the new digest (`postgres:17@sha256:…`, the tag kept to read;
  a restart alone wouldn't pull a fixed tag again). A scheduled job that pulls on every
  start gets it on its next run. With no pod running (scaled to none, a job between
  runs) it can't compare, and says nothing.
- **A newer version:** a tag of the same form and a higher version, from the registry's
  tag list: `1.27.3` → `1.29.0` in its major (**Use 1.29.0**), and the newest major
  apart (`17` → `18`), which is only said: a new major often needs an upgrade step (a
  database's data, Nextcloud one major at a time), so read its release notes and use
  **Update image** yourself. Tags with a suffix compare with the same suffix
  (`16-alpine` → `17-alpine`); `latest` and other words have no versions.
- **The cluster's page** marks each app's image ("a new build", "1.29.0 out") and says
  when they were last checked; an **info alert** names the apps with a new build or a
  newer version in their major (channels set to "everything, info too" get it), but not
  jobs that run once (updating one runs it again: its page asks first).
- **Registries:** Docker Hub, GHCR, Quay and any registry speaking the Distribution API,
  anonymously or with the app's private registry credentials (read from its pull Secret
  by the app, never shown). The credentials go only to their own registry, as kubelet's
  do: not when the image is on another (it's then checked anonymously), nor after a
  redirect, nor to a sign-in address or next page another host names. Docker Hub doesn't
  count these checks as pulls. Only https, to hosts whose addresses aren't loopback or
  link-local (checked when asked; a name that changes its address between the check and
  the connection isn't caught). A registry that can't be reached, refuses or answers
  oddly says why on the app's page; one image takes at most a minute, the whole check
  five. A tag list is read up to 5,000 tags.

**Helm charts (K5e):** **Helm charts** under the cluster's apps lists the cluster's Helm
releases (anyone who can see the project): name, namespace, chart and version, app
version, status, revision and when. It reads them from where Helm keeps them in the
cluster, so releases installed with the `helm` command show too, as do the cluster's own
(k3s's Traefik, cert-manager, the storage and share drivers); those are shown, never
changed here. A release's values are never listed (they may hold passwords).

- **Install a chart** (cluster admins): a release name (at most 50 characters, so its
  install Job's name fits; unique in the cluster; not one of
  the cluster's own charts' names, `cert-manager`, `traefik`, `traefik-crd`,
  `lxd-csi-driver`, `csi-driver-nfs`, `csi-driver-smb`, which the app may install later;
  nor a release the stack has from the `helm` command, which would be taken over), a stack
  (an existing one or a new one: Pod Security baseline applies to the chart's pods, so
  charts that need privileged pods or host paths fail there), the chart's name and its
  repository's https URL, or an `oci://registry/path/chart` reference, a version (empty
  for the newest; **Show its versions** reads the repository's index) and values as
  YAML. It goes through k3s's own Helm controller (no `helm` in the app): a HelmChart in
  `kube-system` that the controller installs from a Job.
- **A chart installed here:** click its name for its controller Job's state and the end
  of its log (where an install's error shows), **Change version or values** (an upgrade
  in place; its stack and chart stay: another chart is another release) and
  **Uninstall** (the controller runs `helm uninstall`; volumes the chart made usually
  stay, as the chart says). There's no rollback: change back to the older version.
- **Deleting a stack** with charts in it is for cluster admins; it asks, as for its apps,
  and uninstalls them first (Helm keeps a release in its stack). If they take over a
  minute, that's said and the stack is left: delete it again shortly. An uninstall that
  keeps failing (a chart's broken hook) shows in its job's log on the Helm page.
- **A failed release** shows Helm's reason under its status, to anyone who can see the
  project (Helm's message, not its values).
- **Why cluster admins:** a chart's install Job runs with cluster-wide rights, and a
  chart can make anything (cluster roles, other namespaces' objects), as YAML can; its
  values are kept in the cluster as given, readable with the kubeconfig.

![Helm charts](../screenshots/k3s-helm.png)

**MicroCloud addresses (K4a):** tick **On a MicroCloud address** for a port, and the app
is reached from outside the cluster at an address of the cluster's **services** pool
(cluster admins add one on the Kubernetes page, beside the API pools), on that same
port. Leave **The address** empty for the next free one, or give one in a services pool
the project may use. The app's page says where it's **Reached at** (or why it has no
address yet), and the cluster's page lists every address under **Addresses**.

![A cluster's apps and their addresses](../screenshots/k3s-cluster.png)

- The app makes an OVN load balancer for the port's own Service (`<app>-public`, of type
  LoadBalancer), to every Ready node's NodePort: Kubernetes takes it on from there to
  wherever the pods are. Its address is written into the Service, so `kubectl get svc`
  shows it.
- The same goes for any Service of type LoadBalancer made with `kubectl` or Helm. Ask
  for an address with the annotation `microcloud-ui/address: 203.0.113.20` (or
  `spec.loadBalancerIP`); a Service with a `loadBalancerClass` is left to that class.
- **What waits for microcloud-ui:** the load balancers are LXD's, and traffic never
  goes through the app, so they keep working while it's stopped (pods restarting,
  rollouts, nodes rebooting). Only changes wait for it: a new Service, changed ports,
  a removed Service's load balancer, and nodes coming or going. It looks every 15 s, and
  at once after a deploy, an edit or an app's delete; an upgrade takes each node out and
  puts it back.
- A load balancer is removed only when its Service is known to be gone: a cluster it
  can't reach changes nothing. Deleting the cluster removes them all. Each is tagged in
  LXD (`user.mcui.k3s.*`) with its cluster and Service; others on the network are never
  touched.
- TCP and UDP, IPv4 only; a Service needs its NodePorts (the default). With
  `externalTrafficPolicy: Local`, only the nodes running its ready pods get its
  traffic. k3s's own Traefik (`kube-system`) isn't given an address yet: web addresses
  for it come with K4b. OVN's load balancers have no health checks: a node that's
  stopped without the app knowing gets some new connections until the app sees it isn't
  Ready.
- **Anyone with the kubeconfig** (or a chart running in the cluster) can make
  LoadBalancer Services, and each takes a pool address: a cluster has at most 32. Give a
  cluster its own pool (a pool for one project) when others share the uplink.
- An app's name can't end in `-public` (the name of another app's public Service), and
  an app never takes over or deletes a `<app>-public` Service it didn't make.
- An asked-for address is checked when you deploy or save: it must be in a services pool
  the project may use. Changing it moves the app only once the new address is made; if
  it can't be, the app keeps the old one and says why.
- Compose files: a published port (`8080:80`) starts ticked, on the container's port
  (80); untick it to keep the app inside the cluster.

**Web addresses and certificates (K4b):** a cluster's **Web address** (its page) is k3s's
own Traefik on a MicroCloud address from the services pool, ports 80 and 443. Switch it
on, then give an app's port a **host name** (e.g. `wiki.lab.internal`) and point that
name, or a wildcard, at the web address in your DNS. Many apps share the one address:
Traefik picks the app by the name asked for.

- **HTTPS for its host names**, per app:
  - **None:** plain http.
  - **The cluster's CA:** give the cluster a domain (e.g. `lab.internal`) when you switch
    the web address on. The app installs cert-manager (v1.21.3, through k3s's own Helm
    controller), makes a CA for the cluster and a wildcard for the domain, which Traefik
    serves by default. **Download its certificate** on the cluster's page and trust it
    once on your devices: every name it signs is then trusted, renewals included. The
    CA carries **name constraints**: names under its domain only, and no IP addresses,
    so a certificate it signs for anyone else's name (cert-manager will sign one if
    asked through the kubeconfig) is refused by your devices. Clients enforce that
    (checked here with OpenSSL, as curl and Python use; browsers enforce it too,
    untested here). An app's host name must be under the domain. A new domain makes a
    new CA (trust it again), and is refused while apps use the old one: give them no
    HTTPS or a certificate of yours first.
  - **A certificate of mine:** paste a certificate (its chain after it) and its key, e.g.
    a wildcard you already have. They must belong together and be in date. Write-only;
    editing, empty keeps the one set. You renew it.
- A host name is one app's: another app's (any stack, or an Ingress made otherwise) is
  refused.
- Switching the web address off keeps apps' host names, but they stop answering until
  it's on again; their edits still save.
- With HTTPS, http on the same name is sent on to https (a permanent redirect).
- `.internal` is reserved for private networks (ICANN, 2024), so `lab.internal` or
  `home.internal` won't clash with a real name; `home.arpa` is the other.

**Let's Encrypt (K4b-2):** under the web address on the cluster's page, **Set up Let's
Encrypt**, then pick **Let's Encrypt** as an app's HTTPS. cert-manager proves each name
one of two ways, and renews the certificate on its own:

![Let's Encrypt on the cluster's page](../screenshots/k3s-letsencrypt.png)

- **HTTP-01:** Let's Encrypt fetches a file from `http://<name>/.well-known/...` on port
  80. The name must be in **public** DNS, pointing at your public address, and your
  router must forward that address's port 80 (and 443, to be reached) to the cluster's
  web address. With a block of public addresses (a /29, say), forward one of them
  one-to-one. cert-manager first fetches the file itself, from inside the cluster, so
  the name must work from there too: your router looping back (hairpin NAT), or your
  own DNS answering the name with the web address inside (split DNS). Without either
  the challenge waits for ever. If the name has an AAAA record, Let's Encrypt tries
  IPv6 first: it must reach the cluster too, or go.
- **DNS-01 through RFC2136:** cert-manager writes a TXT record into a DNS zone you run,
  with updates signed by a TSIG key; Let's Encrypt reads it from your public DNS. No
  port is opened, so it also works for names only on the LAN. Names in the zone given
  use DNS-01; any others use HTTP-01 if it's on, else they're refused when you deploy.
  cert-manager checks the record is there by asking the DNS server you give (not the
  zone's public nameservers, which the cluster may not reach); every public nameserver
  of the zone must serve it too, as Let's Encrypt asks from several places.
- **Staging first:** its certificates aren't trusted, but its limits are generous. Once a
  name works there, switch to **Production** (trusted). Switching reissues every app's
  Let's Encrypt certificate at once. Production's limits: 5 certificates a week for the
  same set of names, 50 a week for one registered domain (all of `example.com`,
  `apps.example.com` included), and 5 failed checks an hour for one name.
- The account's email is optional (Let's Encrypt no longer sends expiry mail).
- The app's page says where its certificate is: the account Let's Encrypt refused, a
  challenge that failed (with Let's Encrypt's or the DNS server's reason), or ready.
- The TSIG secret is write-only (stored by the app, and as a Secret in cert-manager's
  namespace); editing, empty keeps it; clearing the DNS server forgets it and removes
  it from the cluster. Changes are audited (`k3s.acme`), never the key.

**The MicroCloud's zone for clusters (K4b-3):** rather than a zone and key per cluster,
cluster admins can set one zone on the **Kubernetes** page (**DNS for Let's Encrypt**:
its DNS server, e.g. `192.0.2.53`, its zone, e.g. `k3s.example.com`, and the keys'
algorithm). A cluster's Let's
Encrypt form then offers **The MicroCloud's zone**: the cluster gets its own subdomain,
`<cluster>.k3s.example.com`, and a TSIG key the app makes for it. **Its key for bind9**
(cluster admins, audited) shows the two pieces to add to bind9: the key, and a grant
that lets it write TXT records under that subdomain only:

```
key "k3s-lab." { algorithm hmac-sha256; secret "…"; };

zone "k3s.example.com" {
    …
    update-policy {
        grant mcui-acme. zonesub TXT;                       # any others, one per line
        grant k3s-lab. subdomain lab.k3s.example.com. TXT;
    };
};
```

then `named-checkconf && rndc reload`. A leaked cluster key can only get certificates
for its own cluster's names. Two clusters of the same name in different projects can't
both use it (one of them uses a zone and key of its own). Saving the form again keeps
the key. A new key (another zone or algorithm for the MicroCloud, a cluster made
again) has a new name, `k3s-<cluster>-<6 hex>`, and its lines say to remove the
earlier key and its grant from bind9: an old key mustn't keep its rights. Each key
made is audited (`k3s.dns.key-made`, with the one it replaces). Changing the
MicroCloud's zone moves no cluster until its form is saved again; clearing it leaves
the clusters on it as they are. No cluster can use a zone of its own inside the
MicroCloud's.

**A cluster's wildcard:** with DNS-01 on, tick **A wildcard for the zone**: Let's
Encrypt issues `*.lab.k3s.example.com` (and the zone itself), and Traefik serves it by
default, instead of the cluster CA's. An app then picks **The cluster's wildcard
certificate** as its HTTPS: a name directly under the zone (`wiki.lab.k3s.example.com`;
a wildcard covers one level) needs no certificate of its own, so a new app is HTTPS at
once and uses none of Let's Encrypt's limits. Apps with their own certificates keep
them. The same choice serves the cluster CA's wildcard when there's no Let's Encrypt
one. Until Let's Encrypt has issued the wildcard (bind9 needs the cluster's key
first), the CA's stays the default and the cluster's page says it's waiting. What the
default covers can't change (the wildcard on or off, the CA's domain) while apps use
it: give them another HTTPS first.

**When a certificate is stuck (K4b-4):** the cluster's page lists its **Certificates**:
each one's names, where it comes from (Let's Encrypt, the cluster's CA), and, when it
isn't ready, the most telling reason (a challenge's, else its order's, else its own)
with a hint for the reasons met in practice:

| It says | Look at |
|---|---|
| HTTP-01: connection refused, unauthorized, invalid response, timeouts | the name's public DNS, port 80 forwarded to the web address, and from the LAN hairpin NAT or split DNS |
| `bad authentication`, BADSIG, BADKEY, "didn't accept the key" | the key: its name, secret and algorithm must match the server's key block exactly |
| `REFUSED`, NOTAUTH, NOTZONE | the server's `update-policy` for this key, a frozen zone, or a resolver in between that answered for the zone (updates then go to the parent zone): give the cluster the DNS server's own address |
| DNS-01: timeouts, connection refused | the DNS server's address and port 53 (UDP and TCP) from the cluster |
| NXDOMAIN, propagation | wait a few minutes: a new zone can be cached as missing for its parent SOA's last number, in seconds |
| rate limits, rejected names | Let's Encrypt's limits (use staging), or a name it won't issue for |

- **Retry now** starts a stuck certificate again at once: its challenges (their clean-up
  included, which can't succeed against a zone or key that's gone), orders and requests
  go, and the Certificate is deleted, then made again by its Ingress (or, for the
  cluster's wildcard, by the app) with none of cert-manager's back-off (an hour
  after a failure, then two, four...). Fix what its reason says first. It's offered only
  for certificates something makes again: not for one applied by hand. A stuck
  challenge's clean-up is skipped, so its `_acme-challenge` TXT record may be left in
  the zone: harmless, and safe to delete. Changing the cluster's DNS-01 server, zone or
  key restarts every stuck Let's Encrypt certificate once the new settings are in
  place.
- **Test the key** (Let's Encrypt, with DNS-01 on) runs a short-lived pod in the
  cluster, where cert-manager runs, so it reaches the DNS server the way cert-manager
  does (not through the app's host or a resolver on its way): it asks
  which zone the server answers for, sends one signed update adding and removing a TXT
  `_acme-challenge.mcui-test-….<zone>`, and says whether the key is accepted, and if
  not, the server's own answer (e.g. `NOTAUTH(BADKEY)`: it doesn't know the key). The
  pod is `ubuntu:24.04` with `dig` and `nsupdate` installed when it starts (the cluster
  needs to reach Docker Hub and Ubuntu's archive), in `kube-system`, and goes afterwards
  with its key's Secret. A test takes up to a minute and a half (it's stopped at 80 s):
  behind a reverse proxy, its read timeout must be longer (90 s, as in DEPLOY, is). A key granted only
  `name _acme-challenge.<zone>.` (the zone's own name) fails it though the wildcard
  would work. If removing the test record fails, it says so and names it. Each test is
  audited (`k3s.dns.test`).
- An app on the cluster's wildcard shows the wildcard's state on its page; the
  cluster's page says while it's waiting for it.
- **Give the cluster the DNS server's own (LAN) address,** not a public one: on the way
  through a router a resolver may answer DNS in its place (UniFi and others can
  intercept LAN DNS), from a cache that may still think a new zone doesn't exist.

**A zone for DNS-01 with bind9** (an example: `apps.example.com`, delegated from
`example.com`, on the bind9 that serves `example.com` publicly):

1. Make a TSIG key, readable by bind only:

   ```
   tsig-keygen -a hmac-sha256 mcui-acme | sudo tee /etc/bind/mcui-acme.key >/dev/null
   sudo chown root:bind /etc/bind/mcui-acme.key && sudo chmod 640 /etc/bind/mcui-acme.key
   ```

   and `include "/etc/bind/mcui-acme.key";` in `named.conf`. The `secret` in it is what
   the form asks for (pasted as it is: quotes and `;` are dropped).
2. A zone of its own, which only that key may change, and only its TXT records:

   ```
   zone "apps.example.com" {
       type primary;                 # "type master;" before BIND 9.16
       file "/var/lib/bind/apps.example.com.db";   # writable: bind keeps a journal
       update-policy { grant mcui-acme. zonesub TXT; };
   };
   ```

   with a zone file holding its SOA and NS records, and an A record for each app's
   name (pointing at the web address, or your public address). Prefer one A record per
   name to a wildcard `*.apps.example.com`: while a challenge's `_acme-challenge.wiki`
   record exists, a wildcard stops answering for `wiki` (RFC 4592).
3. Delegate it from the parent: `apps NS ns1.example.com.` in `example.com`'s zone (bump
   its serial). If the nameserver's own name were inside `apps.example.com`, the
   parent would also need its A record (glue).
4. Check and load without a restart, so a mistake can't take `example.com` down:
   `sudo named-checkconf && sudo rndc reload`.
5. Let the cluster's nodes reach bind9 on port 53 (UDP and TCP), and give the form its
   address (`192.0.2.53` or `192.0.2.53:53`), the zone, the key's name and its secret.
6. Check from a laptop with the key file (not the secret on the command line):
   `nsupdate -k mcui-acme.key`, adding then deleting a TXT
   `_acme-challenge.test.apps.example.com`, and `dig TXT` it at a public resolver
   between.

The key can only write TXT records in this one zone, so a leaked key can't change
anything else. (Narrower still: a separate zone just for challenges, with each name's
`_acme-challenge` a CNAME into it, which cert-manager can follow; not set up here.)

**Compose files (K3c):** **Import a Compose file** (on the cluster's page, beside Deploy
an app) takes a `docker-compose.yml`, pasted or chosen, and shows each service as the app
it would become: its image, variables (tick **Secret** for those that are), its volume's
size, its config files' contents, and what wasn't taken and why. Choose the stack (an
existing one or a new name), untick any you don't want, and **Deploy**: one by one, those
depended on first. If one fails, those before it stay deployed, the stack is fixed, and
Deploy again carries on with the rest. Each becomes an ordinary app you can then Edit.

![Importing a Compose file](../screenshots/k3s-compose.png)

**Volumes:** two StorageClasses, `ceph` (Ceph RBD, ReadWriteOnce, the default) and
`cephfs` (ReadWriteMany), when the pools exist, and `local` on a local LXD pool when a
cluster admin sets one (K5a, above). A claim becomes an LXD custom volume
`csi-<id>` in the project, so it's on the Volumes page and counts against the project's
limits.

**Upgrades (K2):** the app reads k3s's release channels (hourly) and, on a ready cluster,
offers what Kubernetes allows: the newest release of its own minor version and the newest
of the next minor, never skipping one ("k3s v1.38.2+k3s1 available"). Those who may manage
the project see **Upgrade to …** (for now cluster admins: clusters are in unrestricted
projects, which project users can't manage, D81); others see that one is available. An
upgrade:

1. takes an etcd snapshot, kept on the first node in
   `/var/lib/rancher/k3s/server/db/snapshots` (on its root disk). k3s names the file
   `mcui-before-<version>-<node>-<unix time>`; the cluster page gives its name. If the
   snapshot fails, nothing is changed;
2. then for each node in turn:
   - with three nodes, drains it: its pods move to the others, and emptyDir data on it is
     lost. A pod no controller manages, or a disruption budget that won't allow it,
     stops the drain (at most five minutes) and the upgrade;
   - puts in the new k3s binary, checked against the release's checksums, and restarts
     k3s;
   - waits until it's Ready on the new version. A drained node is uncordoned whatever
     happened, and one found already done is uncordoned too.

With one node its pods keep running through the restart, but the API is down for it (a
minute or so). With three and an API address, each node is taken out of the API's load
balancer before it's drained and put back once it's Ready (and whatever happened), as
LXD's OVN load balancers have no health checks; tested live, the API answered 75 of 76
polls, the one miss a slow answer during a drain.
It stops at the first node that doesn't come back, says which, and leaves
the cluster ready: the nodes before it on the new version, the rest on the old, which
Kubernetes allows. Until every node is on it, that version is the only one offered (an
older one would take the upgraded nodes back, which Kubernetes doesn't support), and
**Upgrade** carries on, skipping nodes already done. An upgrade is never to a version
older than a node runs. The cluster
can't be deleted while an upgrade runs; a restart of the app during one says so on the
cluster. The API address and the kubeconfig stay available throughout. The app asks for
the channels in the background: a page never waits on update.k3s.io. The CSI driver's chart is pinned and isn't changed. The snapshot can be restored
from the cluster's page (below). Upgrades are audited (`k3s.upgrade`). While an
upgrade is available, an **info alert** says so ("k3s v1.38.2+k3s1 available for lab's
cluster", linking to the cluster). It stays open through the upgrade and clears when
there's nothing newer to offer. An upgrade that stopped part-way also raises a
**warning** until it's carried on. Don't edit the API's load balancer while an upgrade
runs: the upgrade sets its port 6443's targets (other ports are left alone). It's sent out only to
notification channels set to "everything, info too"; it's under the alert rule
*Experimental features*, which can be switched off like any other.

**Delete the cluster:** removes its VMs, the API's load balancer and the CSI driver's
identity. **Keep its volumes** (on by default) leaves the `csi-…` volumes in the project.
The Ubuntu image LXD pulled for the nodes stays in the project's images; delete it there
if you won't make another.

**What it changes in the project:** to get past LXD's volatile-key check (see the spike),
it sets `restricted.virtual-machines.lowlevel=allow` on the project if it isn't set, and
removes it again when the cluster is deleted (only if it set it). The app also treats a
restricted project with low-level options allowed as unsafe for project users (D81): they
get read-only there.

**Delete and volumes:** only the volumes of the cluster's own PersistentVolumes go (asked
of the cluster before its VMs), never every `csi-…` volume in the project. If the cluster
can't be asked (broken, or none of its VMs' agents is up), its volumes are kept: they
stay on the Volumes page, and the audit log says so. Only the VMs it
made, by name, are deleted. The project must have its own storage volumes
(`features.storage.volumes`): else they'd be the default project's, shared.

**Limits for now:**
- **Unrestricted projects only** (decision 7 below). And because a project user's manage
  right needs a restricted project (D81), **only cluster admins can make one** until LXD
  is fixed. Until then a project admin can see a cluster, and nothing more: making,
  upgrading and deleting one, and its kubeconfig, are for cluster admins.
- **One cluster per project.** Nodes are VMs only.
- **Not yet:** GPUs are parked; container nodes are dropped (VMs only, owner
  2026-12-07). Restoring when the first server's VM is lost is by hand.

## Live tests

Switch it on (Settings, see above), in an unrestricted project with room for the VMs. The session ran K1's create and delete jobs against `mcui-test` (one node, an API load balancer, the API reached through it); the UI itself is yours to try.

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
| K16 | Let's Encrypt **staging**, DNS-01: the bind9 zone and key above; an app with a name in the zone, LAN-only | The TXT record written and removed by cert-manager; the certificate issued with no port open |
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
| K33 | (0.6.0) Settings: switch Kubernetes on, then off; make a cluster and try to switch it off; upgrade an install that had `features = ["k3s"]` | On: the menu entry at once, its pages; off: gone, `/api/kubernetes/clusters` 404; refused while the cluster exists, naming its project; the upgraded install has it on, with a warning to take the line out |
| K28 | A small one-node cluster: add a worker, deploy an app with two replicas; remove the worker; (with the headroom) make a one-node cluster highly available | The worker Ready with no control-plane role, a pod on it; removed: drained, gone from `kubectl get nodes` and LXD; HA: three servers, etcd three members, the API's load balancer on all three |
| K20 | A local LXD pool (ZFS, say) on each member; **Set up local storage** on it; a three-replica StatefulSet on `local`; evacuate one member | One replica per member, its LXD volume on that member's pool; during the evacuation that node is stopped (not moved) and the other replicas serve; back after restore. Removing the local class while claims use it is refused |
| K9 | An app's page: Follow its logs, Restart, Scale, Delete keeping its volume; then delete the stack | Each does what it says; deleting the stack names the kept volume and deletes it only when asked |

## What it's for

MicroCloud gives you LXD system containers and VMs. More and more software comes as app
containers, and Kubernetes is the standard way to run those. Canonical's own routes are
MicroK8s, which is deprecated, and Canonical Kubernetes, which is deployed with Juju; we
want neither. **k3s** is a single binary, certified Kubernetes, and runs well on small
machines.

The feature lets a project's admins:

1. **Create a k3s cluster in their project:** one node for development (with a warning:
   no high availability), or three for HA. Its nodes are LXD VMs, sized from a few
   presets.
2. **Use the MicroCloud underneath it:**
   - Ceph volumes for persistent volume claims, through LXD;
   - OVN load balancers to reach apps from outside the cluster;
   - placement groups to spread the nodes over the cluster members.
3. **Upgrade k3s** when new releases come out.
4. **Run apps without writing YAML:** a simple, complete UI for deployments, image
   updates, environment variables, volumes and exposing apps. Think Portainer, but our
   own, built around this app's projects and roles. A kubeconfig is there for anyone who
   wants `kubectl`.

## The findings that shape it

| Question | Finding | So |
|---|---|---|
| Containers or VMs for nodes? | k3s in an LXD container needs a privileged container, nesting, extra kernel modules and `raw.lxc` mounts, and a `/dev/kmsg` workaround. That turns off the container's confinement: root in it is root on the host. MicroK8s's own docs recommend VMs. Restricted projects (`restricted=true`), the default for projects here, refuse privileged containers anyway. | **VMs only** to start. Container nodes, if ever, only in unrestricted projects, as a "dev, not isolated" option. |
| Ceph for volumes? | Canonical publishes an **LXD CSI driver** (`lxd.csi.canonical.com`). Kubernetes asks LXD for volumes through the guest's DevLXD socket, with a bearer token limited to one project. It supports RBD (ReadWriteOnce, block), CephFS (ReadWriteMany, ReadOnlyMany), expansion, snapshots and clones. It needs LXD 6.6 or newer and Kubernetes 1.31 or newer. | **Use the LXD CSI driver, not ceph-csi.** Our cluster has LXD 6.10.1 with `devlxd_volume_management`, and pools `remote` (Ceph RBD) and `remote-fs` (CephFS). No Ceph keys leave MicroCeph, and **no admin commands are needed on the hosts**. Volumes are ordinary LXD custom volumes in the project, so they show up on our Volumes page, count against project limits and are backed up like any other. |
| One cluster per what? | The CSI driver supports one Kubernetes cluster per LXD project. | **A cluster belongs to a project, one per project.** The project should be given over to it. |
| HA | k3s HA is three server nodes with embedded etcd (`--cluster-init`). | Always start with `--cluster-init`, so a one-node cluster can grow to three later. |
| Reaching apps | k3s's own ServiceLB puts services on the nodes' addresses, which on OVN are inside the network. A layer-2 announcer like MetalLB doesn't work on OVN, which only answers for addresses it knows. LXD OVN **network load balancers** take an address from the uplink and spread ports over instances. This app already manages them. | **The app acts as the cluster's load-balancer controller:** a Service of type LoadBalancer gets an OVN load balancer on an uplink address, and its address is written back to the Service. ServiceLB is switched off. |
| Upgrades | k3s publishes release channels (`stable`, `latest`, `v1.33`…) at update.k3s.io. Upgrades go servers first, one minor version at a time, with an etcd snapshot before. The system-upgrade-controller can do it; so can a rolling replacement of the binary. | **The app drives the rolling upgrade itself,** so the UI can show each step: snapshot, then each node in turn (drain, install the new version, wait until it's Ready, uncordon). |

## What a live spike showed (2026-11-28)

One node built by hand in `mcui-test` (VM: 2 CPU, 4 GiB, 20 GiB on `remote`, NIC on an
OVN network), then removed with everything it made:

- **k3s:** pinned `v1.37.2+k3s1`, checked against the release's `sha256sum-amd64.txt`, and
  installed with the install script from the same tag (`INSTALL_K3S_SKIP_DOWNLOAD`). Ready
  seconds after starting, with embedded etcd (`cluster-init`) and `servicelb` off.
- **The LXD CSI driver** installs through **k3s's own Helm controller** (a `HelmChart`
  resource with `chart: oci://ghcr.io/canonical/charts/lxd-csi-driver`), so the app needs
  no Helm. Pin the chart (`v0.0.8` today), not `v0`. Its token goes into the
  `lxd-csi/lxd-csi-secret` Secret, straight from the LXD API to the cluster, never
  printed. The DevLXD identity is made with `POST /1.0/auth/groups` (project
  permissions `can_view`, `storage_volume_manager`, `can_edit_instances`),
  `POST /1.0/auth/identities/bearer` (`type: "DevLXD token bearer"`) and
  `POST /1.0/auth/identities/bearer/<name>/token`.
- **Volumes work:**
  - **Ceph RBD** (class `ceph`, `storagePool: remote`): one pod wrote, and read back.
  - **CephFS** (class `cephfs`, `storagePool: remote-fs`): shared by two pods.
  - Each claim is an LXD custom volume `csi-<id>` in the project, sized as asked and used
    by the node. Deleting the claim deletes it.
  - A CephFS claim's mount shows the whole filesystem's size, not its quota. Check whether
    LXD enforces the quota.
- **Two things the nodes need, found the hard way:**
  1. **`migration.stateful=false`** at creation. MicroCloud sets
     `instances.migration.stateful=true` server-wide, and LXD refuses shared-filesystem
     disks on a stateful VM ("Shared filesystem are incompatible with
     migration.stateful=true"); CSI volumes attach as such disks. It can't be changed
     while the VM runs. Kubernetes moves pods itself, so nodes don't need live migration.
  2. **An LXD bug** (6.10.2 and `main` today): attaching a volume through DevLXD sets
     `volatile.<device>.devlxd.owner` on the instance, and LXD's restriction check on
     `volatile.*` keys refuses it ("Setting … is forbidden") in **every** project. The
     check's early exit tests `project.Config["restrict"]`, a key that doesn't exist,
     instead of `restricted`. The only way past it is
     `restricted.virtual-machines.lowlevel=allow`:
     - in an **unrestricted** project that grants nothing new (low-level options are
       already allowed there), so the app may set it;
     - in a **restricted** project it would open `raw.qemu` and the like, a way to the
       host, so the app must **refuse** to make a cluster there until LXD is fixed. It
       says why.
- **Image pulls need patience:** pulls from `registry.k8s.io` failed and then succeeded
  on retry. The app waits for system pods with a generous deadline, and reports
  "still pulling images" rather than failing.
- **The test network's DNS:** from inside OVN, about three in four queries to the DNS
  server the uplink names (the site's gateway) timed out, while a public resolver answered
  every one. From a cluster member on the uplink VLAN, the same gateway answered every
  query. So it's the path between OVN and the gateway's own DNS service: possibly the
  return route to the OVN network, learned over BGP. The owner is looking into it; the
  app's answer is the **node DNS servers** option (decision 8). That alone kept Docker Hub
  pulls failing, since each needs four lookups.

## The plan, part 1: clusters (K1 built as "Using it" says; the rest planned)

### Creating one

**Projects → the project → Kubernetes → Create cluster** (project admins and cluster
admins):

- **Name.**
- **Shape:**
  - **Development:** one node. It warns: no high availability, and losing the node loses
    the cluster (its volumes stay in Ceph).
  - **High availability:** three server nodes, each also running workloads. They're
    spread over cluster members with a placement group, and refused if the project has
    fewer than three members to use.
- **Node size:**

  | Preset | CPU | Memory | Root disk |
  |---|---|---|---|
  | Small | 2 | 4 GiB | 20 GiB |
  | Medium | 4 | 8 GiB | 50 GiB |
  | Large | 8 | 16 GiB | 100 GiB |
  | Custom | 2 or more | 3 GiB or more | 20 GiB or more |

  The form checks against the project's limits before anything is made.
- **Root disk pool:** a local pool if there is one (the default then: faster etcd), else
  `remote`. It notes that etcd on Ceph works but is sensitive to latency.
- **Network:** an OVN network in the project (needed for exposing apps), or a bridge
  (internal only).
- **k3s version:** the newest on the `stable` channel by default, or a chosen minor.

What the app does:

1. Makes the VMs (with `migration.stateful=false` and
   `security.devlxd.management.volumes=true`; see the spike above): Ubuntu 24.04 cloud
   image, with cloud-init that installs a **pinned k3s release**. The binary is downloaded from GitHub and checked against the release's
   published `sha256sum`, not piped from `curl | sh`. Options:
   `--cluster-init --disable servicelb --tls-san <API address>`, and a
   server token the app generates and keeps write-only.
2. Sets `security.devlxd.management.volumes=true` on the nodes. It creates a DevLXD
   identity with `can_view`, `storage_volume_manager` and `can_edit_instances` on **this
   project only**, issues its token, and installs the LXD CSI driver (Helm chart
   `oci://ghcr.io/canonical/charts/lxd-csi-driver`, pinned) with two StorageClasses:
   - `ceph` (RBD, ReadWriteOnce, the default);
   - `cephfs` (ReadWriteMany), when the project can use a CephFS pool.
3. Gives the Kubernetes API an address: an OVN load balancer on the uplink, port 6443,
   to the three nodes (or the one). The app and `kubectl` use it. On a bridge network,
   the nodes' own addresses are used instead.
4. Waits until every node is Ready, shows progress as it goes, and records it all in the
   audit log.

### The cluster page

- Nodes: Ready or not, version, CPU and memory, and which member each runs on.
- k3s version, and whether an upgrade is available.
- API address, and **Download kubeconfig** (project admins; audited).
- Storage classes, and volumes in use (each linked to its LXD volume).
- The cluster's events, and warnings: a node not Ready, certificates near expiry, etcd
  without quorum.
- Actions:
  - **Add nodes** (one to three);
  - **Upgrade**;
  - **Take an etcd snapshot** (kept in a custom volume);
  - **Delete**: removes the VMs. It asks whether to keep the cluster's volumes, listed,
    or delete them too.

### Upgrades

The app checks the channels daily and shows "k3s v1.34.2 available" on the cluster and as
an info alert (so the bell and notifications can carry it, D91, D94). **Upgrade** offers:

- the next patch of the same minor;
- the next minor, never skipping one.

It then:

1. takes an etcd snapshot;
2. upgrades each server in turn: cordon, drain, put in the new binary (checked), restart,
   wait until it's Ready and every system pod is healthy, then uncordon;
3. upgrades the CSI driver, if the chart needs it for the new version.

It stops at the first node that doesn't come back, and says which, leaving the rest on the
old version, which Kubernetes allows. The guest OS keeps its own security updates through
`unattended-upgrades`.

## The plan, part 2: apps (K3a built; the rest planned)

Kubernetes is complicated. This part covers the common 90% with forms, and keeps YAML as
an escape hatch.

### How the app reaches a cluster, and what it allows (owner, 2026-11-29)

- **The Kubernetes API directly,** over HTTPS with the cluster's admin certificate,
  pinned to its CA, by a small client of our own (no SDK). So the API must be reachable
  from the app: the cluster's API address (its load balancer), or a node's address on a
  network routed to it. A cluster without one says so in its Apps section, and asks for
  an API address. Making and upgrading clusters keep using `kubectl` in a node (LXD exec).
- **Pod Security "baseline"** on every namespace the app manages: no privileged pods, host
  paths, host networking or host ports. Root on a node reaches the CSI driver's LXD token,
  which can edit instances in a project that allows low-level options, so a privileged
  pod could lead out to a MicroCloud host. The forms never need any of it.
- **YAML editing is for cluster admins only,** as YAML can ask for anything.
- **Who:** viewers see apps, pods, logs and events. Deploying and changing apps needs
  manage in the project, which for now means cluster admins (clusters are in unrestricted
  projects, D81).
- **No tables:** the cluster is the record. What the app makes is labelled
  `app.kubernetes.io/managed-by: microcloud-ui`, and an app keeps its form's values in an
  annotation, so Edit reopens the form. Apps made otherwise (kubectl, Helm) are listed,
  read-only, with their YAML.

### Stacks

A **stack** is a namespace of related apps, like a Docker Compose project: an app and its
database, say. Every app is deployed into a stack, new or existing, and gets a Service
named after it, so the others in the stack reach it by name (`db:5432`), as under Compose.

- **"The address of another app"**: an environment variable can be filled in from another
  app in the stack (its name and port).
- **Stack secrets**: a value kept once in the stack, write-only, such as a generated
  database password, used by several apps (`POSTGRES_PASSWORD` in the database,
  `DB_PASSWORD` in the app).
- A database gets its own Ceph volume (`ceph`, one writer). In K3a that's a Deployment of
  one replica, replaced rather than rolled; StatefulSets later (K5).

### Compose files (K3c, built)

How to use it is under "Using it", above. What's taken, by our own translator (not
Kompose, so it fills our forms and keeps our rules):

| Compose | Becomes |
|---|---|
| `image`, `entrypoint`, `command`, `environment` | the image, command, arguments and variables (`${VAR:-default}` takes the default; a variable with none is left empty, and said) |
| `ports`, `expose` | the app's ports (the container's); published ones are noted for exposing (K4) |
| a named or anonymous volume | the app's volume on Ceph (one per app; 5 GiB to start, size set on the page) |
| a file bind-mounted from the project (`./uploads.ini`, `../site.conf`, `.env`) | a config file, its content pasted on the page |
| a directory bind-mounted from the project (`./html`) | the app's volume, empty to start (copy its files in, or bake them into the image) |
| `depends_on` | the order they're deployed in (the database first) |
| `deploy.replicas`, `deploy.resources.limits` (or `cpus`, `mem_limit`) | replicas, CPU and memory |
| `pull_policy: always` | pulled on every start |

Refused, with the reason, per service: `build:` (an image is needed: build and push it
first); the host's own paths (`/srv/data:/data`, `/etc/app.conf`, the Docker socket),
`privileged`,
`network_mode`, `pid`, `ipc`, devices and added capabilities (Pod Security refuses
them); a service whose fields aren't shaped as Compose's are. Noted and not taken:
`env_file`, `secrets` and `configs` (their files aren't here), `healthcheck` (add one in
the form if you want one: the owner prefers not to restart a busy app by default),
`extends`, `profiles`, `networks`, `links`, `tmpfs` and `labels`. Variables whose names
look secret (PASS, SECRET, TOKEN, KEY, CREDENTIAL) start ticked **Secret** (write-only);
one with no value in the file must be given one before Deploy. Two services that would
get the same app name are numbered (`web`, `web-2`). A file is at most 256 KiB, 30
services, and its YAML aliases may not expand past 100,000 values (an "alias bomb" is
refused at once).

### An app

**Kubernetes → the cluster → Apps → Deploy an app.** An app is one Deployment, or a
StatefulSet if it has volumes that need stable identities. Its form:

- **Image:** e.g. `ghcr.io/org/app:1.4`. Private registries take a pull secret the app
  keeps write-only.
- **Replicas.**
- **Environment variables:** plain values, or **secret values**, kept in a Kubernetes
  Secret and never shown again, like channel secrets.
- **Ports:** name, port, protocol.
- **Volumes:**
  - a new claim (size, `ceph` or `cephfs`, mount path), or an existing one;
  - plus config files (a ConfigMap) mounted at a path.
- **Resources:** CPU and memory requests and limits, with sensible defaults.
- **Command and arguments** (optional), and a **health check** (HTTP path or TCP port).
- **Namespace:** `default`, or one the app is grouped under.

### The app's page

- Pods, their status and restarts, and which node each is on.
- **Logs:** follow, per pod or all.
- Events.
- Actions:
  - **Restart** (a rolling restart);
  - **Scale**;
  - **Delete** (asks whether to keep its volumes).
- **Update image:**
  - a new tag, or **pull again** for a moving tag;
  - **Check for updates**, which lists newer tags from Docker Hub or GHCR (semantic
    versions only), so "1.4 → 1.5 available" shows without anyone looking.
- **Edit:** the same form. Saving is a rolling update, followed until it's done or rolled
  back.
- **YAML:** see and edit what the form made, for anything the form doesn't cover.

### Exposing an app

Per port, one of:

| Choice | How |
|---|---|
| **Inside the cluster only** | A ClusterIP Service (the default). |
| **On a MicroCloud address** | A Service of type LoadBalancer. The app makes an OVN load balancer on an uplink address (chosen or the next free one), with that port to every node's NodePort, and writes the address into the Service's status. Any TCP or UDP. |
| **Web address (HTTP/HTTPS)** (K4b) | An Ingress through k3s's Traefik. The cluster has one OVN load balancer for ports 80 and 443. You give a host name and point DNS at that address. TLS comes from a certificate you upload, or later from Let's Encrypt with cert-manager. |

The same controller handles LoadBalancer Services made with `kubectl` or Helm, so
standard charts get real MicroCloud addresses. Removing the Service removes its load
balancer.

**Where a load balancer's address comes from (owner, 2026-11-29): two kinds of pool.**

- **Uplink pools** (built, for the API): addresses in the uplink's routes. Always
  reachable from outside, whatever the network; the only choice for a NAT'd network.
- **Network pools** (K4c, built): a range inside an OVN network's own subnet, clear of
  its DHCP ranges (`ipv4.dhcp.ranges`), its own address and its instances'. LXD takes a
  load balancer on an internal address (API extension `ovn_internal_load_balancer`). On
  a **routed** network (`ipv4.nat` not `true`: its subnet routed or advertised to it)
  that address is reachable from outside too, using no uplink address; on a NAT'd one
  it'd be reachable only from inside the network, so its pools aren't used.

The app reads the network: routed, a cluster on it takes the network's own pools first
(its project's, then shared), then the uplink's; NAT'd, the uplink's only, and says
why when there's none. The API's address and Services' come from either. A network
whose DHCP hands out its whole subnet (no `ipv4.dhcp.ranges`) can't have a pool: give
it ranges that leave room. Checked live (2026-11-29) on a temporary routed network
`mcui-test-routed` (a /24, DHCP .100–.199): the API on .10 and an app on .20,
both reached from the LAN; a pool overlapping DHCP refused; the network deleted after.

### Storage (K5b, built: "Volumes and snapshots" above)

### Also

- Secrets and ConfigMaps (values hidden).
- Namespaces.
- CronJobs and Jobs: the apps' form (K5d, built: "Jobs and scheduled jobs" above).
- Helm releases: listed; charts installed through k3s's controller (K5e, built: "Helm
  charts" above).

## Who can do what

The app's project grants (D81) carry over:

| Role in the project | Can |
|---|---|
| viewer (any role that can see the project) | See clusters, apps, pods, their logs and events (an app's own pods only, never the cluster's system ones), Helm releases; get a read-only kubeconfig of their own (the app's stacks, no Secrets). |
| cluster admin | Also: installing, changing and uninstalling Helm charts (K5e), and editing an app's YAML. |
| manage (project admin or cluster admin) | Everything else: deploying, restarting, scaling and deleting apps, running and pausing jobs, checking images for updates now, stack secrets, creating, upgrading and deleting clusters, exposing apps, and downloading the kubeconfig. |

For now, manage means cluster admins: clusters are in unrestricted projects, and a
project user's manage right needs a restricted one (D81). Operators doing apps but not
clusters was the first plan; with only two levels in use today, it waits for clusters in
restricted projects.

The app holds each cluster's admin credentials, stored write-only like other secrets, and
does the checking itself, as it does for LXD. Per-user kubeconfigs (K5f) carry each
person's role into Kubernetes: `cluster-admin` for cluster admins, `view` in the app's
stacks for the rest, revocable, following role changes within a minute.

## Security

- **Isolation:**
  - nodes are VMs, so a pod escaping to its node is still inside a VM;
  - the DevLXD token can manage volumes and edit instances **in this project only**,
    which is why the project should be given over to the cluster;
  - nothing else in the project should live next to it, since anyone root on a node could
    use the token.
- **No Ceph keys** are given out; volumes go through LXD.
- **Supply chain:** the k3s release is pinned and its binary checked against the release's
  `sha256sum-<arch>.txt`, which comes from the same GitHub release: that catches a damaged
  download, not a compromised release. The app writes k3s's systemd unit itself rather
  than running `install.sh`. The CSI chart is pinned by version tag (`v0.0.8`), not by
  digest; its images come from `ghcr.io/canonical` and `registry.k8s.io`.
- **The load-balancer controller only acts on what the app checks:** addresses in the
  network's uplink ranges, in this project, counted against the project's limits.
- **Audited:** kubeconfig downloads, image changes, exposures and upgrades.

## How it's built (D101)

- **Backend:** `backend/mcui/kubernetes/` (until 0.6.0, `backend/mcui/experimental/k3s/`), routes under `/api/kubernetes/…`.
  - It talks to each cluster's Kubernetes API over HTTPS with its admin certificate,
    pinned to the cluster's CA, with a small client of our own over `httpx`, no
    Kubernetes SDK.
  - It falls back to `kubectl` run in a node through LXD exec when the API address can't
    be reached.
  - Its tables (`exp_k3s_clusters`, `exp_k3s_exposures`…) hold each cluster's project,
    VMs, versions, its write-only token and credentials, and the load balancers it made.
  - The load-balancer controller and the upgrade check run in the app's existing
    background loop.
- **Frontend:** `frontend/src/pages/kubernetes/`: a **Kubernetes** tab on the project page,
  plus a **Kubernetes** link in the menu, badged beta.
- **Tests:** fixtures recorded from a real k3s cluster (scrubbed, D26), and a CI job with
  k3s itself (it runs in a GitHub runner in a minute) for the app part.

## Phases

| Step | What | Rough size |
|---|---|---|
| **K1** | Clusters: create (one or three VMs), the CSI driver and storage classes, the API address, the cluster page, the kubeconfig, delete | large |
| **K2** | Upgrades: channels, the info alert, rolling upgrade with an etcd snapshot | medium |
| **K3a** | Apps and stacks: the API client, Pod Security baseline, the apps list, the deploy form (image, replicas, env and secret values, ports in the cluster, a new claim, resources, health check, stack secrets, another app's address), the app's page (pods, logs and follow, events, restart, scale, delete) | large |
| **K3b** | Edit, image updates and pull again, YAML view and edit (cluster admins), config files, existing claims, private registries | medium |
| **K3c** | Compose import into a stack | medium |
| **K4** | Exposing: the load-balancer controller (OVN), network pools beside uplink pools, web addresses through Traefik with uploaded certificates | medium |
| **K5a** | StatefulSets (a volume per replica, stable names, spread over nodes) and a `local` StorageClass on a local LXD pool | medium |
| **K5b** | The Volumes page: claims, growing, snapshots and restoring to a new claim | medium |
| **K5c** | Network shares (NFS, SMB) as claims; other claims mounted too; twelve app templates (media ones on shares); shares defined once per cluster and added to stacks as used, a stack picker | medium |
| **K5d** | Jobs and scheduled jobs (CronJobs): run once, on a schedule, run now, pause, runs and their logs; image update checks: a tag's new build and newer versions, every six hours, an info alert | medium |
| **K5e** | Helm: the cluster's releases listed (however installed); charts installed, upgraded and uninstalled by cluster admins through k3s's Helm controller, into stacks | medium |
| **K5f** | Per-user kubeconfigs: a ServiceAccount and token each, `cluster-admin` or `view` in the stacks as the role says, revocable, kept in step with roles | small |
| **K5g** | Nodes: a worker added (a k3s agent) or removed (drained, deleted); one server to three; upgrades take workers after servers | medium |
| **K5j** | What the nodes use: each VM's CPU, memory and root disk in the nodes table, and graphs (the app's own instance metrics) | small |
| **K5k** | Room for pods: Kubernetes' requests and limits against each node's allocatable, the pods it can't place; an app's events by ownership | small |
| **K5l** | etcd snapshots listed and taken, and restoring one (one server or three) | medium |
| **K5** | Later: GPUs for transcoding (parked: no member has one; owner, 2026-12-07). Container nodes dropped (owner, 2026-12-07: VM isolation for Kubernetes) | small to medium |

Each step is reviewed, tested and documented, with screenshots from the demo cluster. Each
pushes to edge with the feature switched off.

## What testing needs from the owner

- **Resources:** a three-node HA cluster of Small VMs needs 6 CPU, 12 GiB of memory and
  60 GiB of disk, plus volumes. That's more than `mcui-test`'s usual limits and may be
  tight on the test MicroCloud. A one-node cluster needs 2 CPU, 4 GiB and 20 GiB. The
  plan: develop on one node, and try HA once, briefly.
- **One cluster per project:** testing uses `mcui-test` (or `mcui-test-2`) for one
  cluster at a time.
- **Uplink addresses** for the API and app load balancers on an OVN network in the test
  project. Load balancers on the owner's network `legacy-infra` are an agreed exception
  (D84); this would use a few more of its addresses.
- **The DevLXD identity:** creating an auth group and identity is cluster-wide access
  management. Like other cluster-wide actions, the owner runs that step (LIVE-TESTS), or
  agrees to it.

## Decided (owner, 2026-11-28)

1. **VMs only** for nodes.
2. **One cluster per project,** and only when someone makes one: a project admin can create
   one; a project never gets one by itself.
3. The cluster's **API on an uplink address,** so `kubectl` works from outside.
4. **Kubeconfig:** project admins and cluster admins. (K5f: everyone who sees the project
   gets one of their own, `cluster-admin` for cluster admins and `view` in the stacks for
   the rest; the shared admin one stays for those who manage.)
5. **Testing:** `mcui-test`'s limits may be raised for k3s runs (restored afterwards), a
   few `legacy-infra` uplink addresses used for its load balancers, and the CSI driver's
   DevLXD identity and group created by us (deleted afterwards).
6. **K1 and K2 first** (clusters, upgrades), then the apps UI.
7. **Unrestricted projects only, for now** (after the spike): because of the LXD bug
   below, volumes can attach only where `restricted.virtual-machines.lowlevel=allow`
   costs nothing, which is a project that isn't restricted. The app refuses a cluster in
   a restricted project and says why, until LXD is fixed. A project left unrestricted
   lets its admins reach the host (privileged containers, `raw.*` options), so it should
   be one whose admins you'd trust with that, as `docs/USERS.md` warns.
8. **Node DNS servers:** an option when creating a cluster, empty by default (the
   network's own DNS). Set, the nodes use them (systemd-resolved: k3s's image pulls), and
   k3s gets a resolv.conf with only those servers for the pods' CoreDNS (else k3s hands it
   systemd's full list, the DHCP ones too). Wanted during development because of the
   test network's DNS (below).
9. **Apps (2026-11-29):** the Kubernetes API reached directly (the cluster's API
   address, or a routed node address), Pod Security baseline on the app's namespaces,
   YAML editing for cluster admins only, K3 in three parts (K3a apps and stacks, K3b
   edit/images/YAML, K3c Compose import), and a k3s CI job for the client. Stacks
   (namespaces as Compose projects) and Compose import were the owner's idea, for apps
   that come with a database.

## Sources

- [The LXD CSI driver](https://documentation.ubuntu.com/lxd/latest/explanation/csi), [how to use it](https://documentation.ubuntu.com/lxd/latest/howto/storage_csi/), [reference](https://documentation.ubuntu.com/lxd/latest/reference/driver_csi)
- [k3s automated upgrades](https://docs.k3s.io/upgrades/automated)
- [k3s in LXD containers](https://github.com/corneliusweig/kubernetes-lxd/blob/master/README-k3s.md), [MicroK8s in LXD](https://discuss.kubernetes.io/t/microk8s-in-lxd/11520)
- [ceph-csi with Canonical Kubernetes](https://documentation.ubuntu.com/canonical-kubernetes/latest/snap/howto/storage/ceph/) (the route not taken)
