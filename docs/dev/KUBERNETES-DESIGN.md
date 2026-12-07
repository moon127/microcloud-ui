# Kubernetes (k3s): design notes

For developers. The user guide is [`docs/KUBERNETES.md`](../KUBERNETES.md) and the pages
under [`docs/kubernetes/`](../kubernetes/). These are the decisions, findings and phases
behind it (D102, D105–D107 in [`agents.md`](../../agents.md)), kept as they were written,
so they talk of plans that have since been built.

## Live tests

In [`dev/LIVE-TESTS.md`](LIVE-TESTS.md#kubernetes-beta-d102-d105) with the rest of the checks only the
owner can run.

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

## Design notes, part 1: clusters (as planned; the user guide says how it was built)

### Creating one

**Kubernetes → Make a cluster in** *a project* (project admins and cluster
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

## Design notes, part 2: apps (as planned; the user guide says how it was built)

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

## How it's built (D102, D105)

- **Backend:** `backend/mcui/kubernetes/` (until 0.6.0, `backend/mcui/experimental/k3s/`), routes under `/api/kubernetes/…`.
  - It talks to each cluster's Kubernetes API over HTTPS with its admin certificate,
    pinned to the cluster's CA, with a small client of our own over `httpx`, no
    Kubernetes SDK.
  - It falls back to `kubectl` run in a node through LXD exec when the API address can't
    be reached.
  - Its tables (`kube_clusters`, `kube_pools`, `kube_dns`, `kube_shares`,
    `kube_kubeconfigs`; `exp_k3s_*` before 0.6.0, renamed once at the upgrade, which is
    why an older app then refuses the database: back it up first) hold each cluster's
    project, VMs, versions, its write-only token and credentials, and the pools and
    shares. Their steps are versioned in `component_versions`.
  - Its alerts have their own rule, **Kubernetes** (on the Alerts settings; channels
    can leave it out); before 0.6.0 they came under **Experimental features**, and where
    that was switched off on Settings or left out of a channel, so is this one, once
    (open ones move over, acknowledged as they were). Switched off only in the config
    file (`[alerts] disabled`), add `kubernetes` there: a warning at start says so.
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
| **K5m** | What pods use: the hot pods table (now, against requests and limits) and each app's pods over time (the kubelet's metrics in the app's store) | small to medium |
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
