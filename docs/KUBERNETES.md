# Kubernetes on your MicroCloud (beta)

Run Kubernetes clusters on the MicroCloud you already have, and deploy apps onto them from
the same web UI, without writing YAML.

![A cluster's page: its nodes and health](screenshots/k3s-cluster.png)

**Kubernetes** runs apps as containers across several machines: it restarts them if they
fail, and gives them storage and network addresses. If you've used Docker Compose, it's
the same idea, built to run on more than one machine. microcloud-ui builds each Kubernetes
cluster from [k3s](https://k3s.io), a small, complete Kubernetes, in LXD virtual machines,
and joins it to the rest of your MicroCloud:

- **Storage:** apps' data goes on Ceph (or local disks) through LXD, so it shows on the
  Volumes page, counts against the project's limits, and can be snapshotted.
- **Networking:** apps get addresses on your LAN from OVN load balancers, and web apps get
  host names with HTTPS (the cluster's own certificate authority, or Let's Encrypt).
- **Looking after it:** rolling upgrades with a snapshot first, snapshots of the cluster's
  database you can restore, worker nodes added and removed, graphs of what the nodes and
  apps use, alerts when a node runs hot, and known k3s bugs worked round for you.

Then run apps on it from a form, one of twelve ready-made
[templates](kubernetes/templates.md) (Nextcloud, Immich, Jellyfin, Plex, Paperless-ngx and
others), a Docker Compose file, or a Helm chart. Anyone you give access to the project can
see the apps and their logs, and get a `kubectl` login of their own, limited to what their
role allows.

New to the words? See the [glossary](GLOSSARY.md#kubernetes). In these pages a
*Kubernetes cluster* is the k3s installation; the *MicroCloud* is what it runs on.

## What "beta" means

Kubernetes support is reviewed and tested to the same standard as the rest of
microcloud-ui, and its tests run against a real k3s cluster on every change. It has had
less use on real clusters than the MicroCloud pages, and the app templates less still
(each says how far it's been tested). Its settings and data carry forward from release to
release.

If something goes wrong, [open an issue](https://github.com/moon127/microcloud-ui/issues)
with microcloud-ui's version (`sudo mcui --version`, or `sudo podman exec mcui mcui
--version` with the container), the k3s version from the cluster's page, and the message
the page showed.

## Before you start

| You need | How to check or get it |
|---|---|
| **MicroCloud 3.4 LTS** (LXD 6.6 or newer) | `lxc version` on a member says the server's version. MicroCloud's tutorial installs 3.4 today; if it says 5.21, you're on MicroCloud 2.x, which can't run these clusters (its LXD can't give VMs volumes the way the storage driver needs) until it's upgraded. The form to make one says so too |
| **microcloud-ui** set up, and a **cluster admin** account in it | [Getting started](GETTING-STARTED.md). Its LXD certificate must have full access ([option A](LXD-CREDENTIALS.md#3-trust-them-in-lxd-on-that-member)): it makes VMs and LXD identities for each cluster |
| **An LXD project for the cluster** | One cluster per project, and the project should hold nothing else ([why](kubernetes/access.md#security)). Step 1 of [Try it](#try-it) makes one. If it has limits, they must leave room for the VMs |
| **Room for the VMs** | A small one-node cluster takes 2 CPUs, 4 GiB of memory and a 20 GiB disk. Three nodes take three times that, on three members |
| **An OVN network** | MicroCloud makes one called `default` when it's set up. The **Networks** page shows its type |
| **Spare addresses on your LAN** | On a normal home network there's nothing to change on your router. Needed to reach the cluster and its apps, and for microcloud-ui to manage the apps: its machine must reach the cluster's API address on port 6443. See below |
| **Internet access** | See [what needs to reach what](#what-needs-to-reach-the-internet) |

### Spare addresses for load balancers

The cluster's API and your apps are reached through load balancers, each on an address of
your LAN. LXD only hands these out from the uplink's **`ipv4.routes`**, which is empty
unless someone has set it. To see it, on a member:

```bash
lxc network list                 # the uplink is the one of type "physical", usually UPLINK
lxc network show UPLINK
```

Look under `config:` for these three:

```yaml
config:
  ipv4.gateway: 192.168.1.1/24              # your router, and your LAN's size (/24: 256 addresses)
  ipv4.ovn.ranges: 192.168.1.200-192.168.1.219  # kept for OVN's own routers
  ipv4.routes: ""                            # empty: no addresses for load balancers yet
```

On a typical home network the uplink is your LAN, say `192.168.1.0/24` with your router at
`192.168.1.1` handing out `.100` to `.199` by DHCP (your router's admin page shows its DHCP
range, usually under LAN or DHCP settings). Pick a small block that nothing else uses,
outside the DHCP range and outside `ipv4.ovn.ranges`, and give it to LXD:

```bash
lxc network set UPLINK ipv4.routes=192.168.1.240/28     # .240 to .255
```

`/28` is a block of 16 addresses, and must start on a multiple of 16 (`.240/28` is fine,
`.245/28` isn't); `/29` is 8 addresses. That's a setting on the MicroCloud's uplink, used
by every OVN network. If `ipv4.routes` already has a value, add yours after a comma rather
than replacing it. OVN then answers for those addresses on your LAN itself, as long as the
uplink's `ovn.ingress_mode` is left at its default (`l2proxy`). Then, in
microcloud-ui, add **address pools** from that block (step 3 below). Addresses outside
your LAN's subnet work too, if your router learns them by BGP:
[address pools](kubernetes/networking.md#address-pools).

### What needs to reach the internet

If you have an outbound firewall, allow HTTPS (443) to:

| From | To | For |
|---|---|---|
| The microcloud-ui machine | `update.k3s.io` | Checking for new k3s releases |
| | Your apps' image registries (Docker Hub, `ghcr.io`, `quay.io`…) | Checking for image updates |
| | The Helm chart repositories you use | **Show its versions** when installing a chart |
| The members | `cloud-images.ubuntu.com` | The nodes' Ubuntu image |
| The nodes (the cluster's VMs) | `github.com`, `release-assets.githubusercontent.com`, `raw.githubusercontent.com` | k3s itself, and the NFS and SMB drivers |
| | `registry.k8s.io`, `ghcr.io`, Docker Hub (`registry-1.docker.io`, `auth.docker.io`, `production.cloudflare.docker.com`), `quay.io` | Container images: k3s's own, the storage drivers, cert-manager, your apps |
| | `charts.jetstack.io` | cert-manager, when HTTPS is switched on |
| | `acme-v02.api.letsencrypt.org`, `acme-staging-v02.api.letsencrypt.org` | Let's Encrypt, if you use it |
| | `archive.ubuntu.com` | Only for **Test the key** (DNS-01) |
| | The Helm chart repositories you use | Charts you install |

And between your own machines:

| From | To | Port |
|---|---|---|
| The microcloud-ui machine | The cluster's API address | TCP 6443 |
| Your computer, for `kubectl` | The cluster's API address | TCP 6443 |
| Your devices | Apps' MicroCloud addresses; the web address | The apps' ports; TCP 80 and 443 |
| The nodes | Your DNS server, for Let's Encrypt DNS-01 | UDP and TCP 53 |
| The nodes | Your NAS, for network shares | TCP 2049 (NFS) or 445 (SMB) |

## Try it

About ten minutes once the Ubuntu image is cached on your MicroCloud; the first cluster
takes a few minutes longer while it downloads.

1. **Make a project for it.** On a member: `lxc project create k8s`. A new project is
   unrestricted and has its own storage volumes, which is what a cluster needs.
2. **Switch Kubernetes on.** As a cluster admin, open **Settings → Features (beta)** and
   tick **Kubernetes**. There's no Save button: it takes effect at once, and
   **Kubernetes** appears in the menu under **Beta**.
3. **Give the clusters some addresses.** Open **Kubernetes** in the menu. The page has
   two tabs: **Clusters**, where you make and list clusters, and **Addresses and DNS**,
   for the uplink's **address pools**. On the **Clusters** tab, a checklist says what's
   ready: an address pool for clusters' APIs is recommended, the rest is optional.
   **Set up addresses** takes you to the **Addresses and DNS** tab. Add two pools from
   the block you routed above: one address for *Kubernetes APIs* (`192.168.1.240`) and a
   few for *Services* (`192.168.1.241-192.168.1.247`).
4. **Make a cluster.** Back on the **Clusters** tab, under **Create a cluster**, choose
   `k8s` in **In the project**, then **Continue**. Pick one node, the **Small** size, the
   `default` network, and leave the rest as offered. The page shows each step. It's done
   when it says **ready** and its node is **Ready**. The cluster's page then has tabs:
   **Overview**, **Apps**, **Capacity**, **Addresses and web**, **Storage**, **kubectl**
   and **Maintenance** (only Overview and Maintenance show until it's ready).
5. **Deploy an app.** On the cluster's **Apps** tab, choose **From a template**, then
   **Use it** on **Uptime Kuma**. Leave the host name empty, tick **Or, without a host
   name, on a MicroCloud address**, then **Check it** and **Deploy**. When its page says
   **Ready** (a minute or two, while the image downloads), it shows where it's **Reached
   at**, e.g. `192.168.1.241:3001`: open `http://192.168.1.241:3001` in your browser. If
   it doesn't get there, the app's page shows its events: see
   [troubleshooting](kubernetes/troubleshooting.md#a-pod-wont-start-or-cant-be-placed).
6. **Use kubectl, if you like,** from your own computer (install it with
   `sudo snap install kubectl --classic`, or see the
   [Kubernetes docs](https://kubernetes.io/docs/tasks/tools/)). On the cluster's
   **kubectl** tab, choose **Get my kubeconfig**, then:

   ```bash
   kubectl --kubeconfig ~/Downloads/k8s-admin-kubeconfig.yaml get pods -A
   ```

   (The file is named after the project and you: here `k8s` and `admin`. Copy it to
   `~/.kube/config` and plain `kubectl get pods -A` works.) Your computer must reach the
   cluster's API address (`192.168.1.240` here). As a cluster admin you see everything;
   others see only the apps' stacks ([their
   kubeconfig](kubernetes/access.md#your-own-kubeconfig)).

When you're done, **Delete the cluster** on its **Maintenance** tab removes its VMs and
load balancers. Your apps' volumes are kept unless you untick **Keep its volumes**.

## Under the hood

| | |
|---|---|
| Kubernetes | k3s from its current `stable` channel, or a release you choose |
| Nodes | LXD VMs running Ubuntu 24.04: one, or three for high availability, plus workers |
| Networking inside | k3s's defaults: Flannel between pods, CoreDNS |
| Reaching apps | OVN load balancers on your LAN (for any port), and k3s's Traefik for host names |
| Storage | Storage classes `ceph` (the default), `cephfs`, and `local` if you add it |
| HTTPS | cert-manager, installed when you first switch HTTPS on |
| Metrics | k3s's metrics-server, plus microcloud-ui's own history |
| GPUs | Not yet: apps transcode media in software |

## Who can do what

**Today, only cluster admins can make and change clusters and their apps.** Anyone else
who can see the project (a project viewer, operator or admin, or a cluster viewer) can
look at the cluster and its apps, read the logs in microcloud-ui's stacks, and get a
read-only `kubectl` login. That's because clusters need unrestricted projects, and
microcloud-ui lets project users change things only in restricted ones. Details: [access
and security](kubernetes/access.md).

## The guide

| Page | What's in it |
|---|---|
| [Clusters](kubernetes/clusters.md) | Making a cluster, its page, adding and removing nodes, upgrades, snapshots of the cluster, deleting it, limits |
| [Apps](kubernetes/apps.md) | Deploying and changing apps, stacks, coming from Docker Compose, jobs and scheduled jobs, image updates, Helm charts |
| [App templates](kubernetes/templates.md) | The twelve templates, what each needs, and how far each is tested |
| [Reaching your apps](kubernetes/networking.md) | Addresses on your LAN, host names and HTTPS, Let's Encrypt (with a bind9 example) |
| [Storage](kubernetes/storage.md) | Volumes, local storage, growing and snapshots, NFS and SMB shares from your NAS |
| [Monitoring](kubernetes/monitoring.md) | What the nodes use, room for more apps, the busiest pods, alerts |
| [Access and security](kubernetes/access.md) | Who can do what, your own kubeconfig, how clusters are kept apart |
| [Troubleshooting](kubernetes/troubleshooting.md) | When the API can't be reached, a certificate is stuck, a share won't mount and more |

## Switching it on and off

A cluster admin switches Kubernetes on or off with the **Kubernetes** tick on
**Settings → Features (beta)**. No restart is needed.

- **Off** (the default): there's no menu entry, its API answers 404, and nothing of it
  runs in the background. The rest of microcloud-ui works the same either way.
- **It can't be switched off while any cluster exists.** Delete the clusters first:
  otherwise nothing would look after their apps' addresses or revoke their logins.

Upgrading microcloud-ui from a version before 0.6.0, when Kubernetes was experimental:
see [upgrading](DEPLOY.md#upgrading-from-older-releases).

---

Next: [Clusters](kubernetes/clusters.md) · Back to [the docs](README.md)
