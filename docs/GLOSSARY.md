# Glossary

The words these docs use, in one or two lines each. Back to [the docs](README.md).

## Home networking basics

| Term | Meaning |
|---|---|
| **IP address** | A machine's number on the network, such as `192.168.1.20` |
| **Subnet, `/24`, `/28`** | A block of addresses. The number after the slash says how big: `/24` is 256 addresses (`192.168.1.0` to `.255`), `/28` is 16, `/29` is 8. A block starts on a multiple of its size |
| **Gateway** | Your router: where machines send traffic for the internet |
| **DHCP, DHCP range** | How your router hands out addresses to devices automatically, and the addresses it uses for that. Pick fixed addresses outside it |
| **Port, TCP, UDP** | A numbered door on an address that one program answers (web servers on 80 and 443). TCP and UDP are the two kinds of traffic |
| **Host name, DNS** | A name for an address (`nextcloud.home.internal`), and the system that turns names into addresses. Your router, Pi-hole or AdGuard Home can answer for names on your LAN |
| **Hosts file** | A file on one computer that maps names to addresses for that computer only (`/etc/hosts`, or `C:\Windows\System32\drivers\etc\hosts`): handy for trying a name out |
| **Port forward** | A rule on your router that sends traffic arriving from the internet on a port to a machine on your LAN |
| **DNS** | How devices turn a name (`example.com`) into an address. Your router usually tells devices which DNS server to ask |
| **Open resolver** | A DNS server that answers anyone on the internet; attackers misuse them to flood others |
| **Upstream DNS server** | The server a DNS server (Pi-hole, say) asks in turn for names it doesn't know |
| **Hairpin NAT, split DNS** | Two ways to make a public name work from inside your own network too: the router loops the traffic back, or your own DNS answers with the LAN address |
| **VPN** | An encrypted link (WireGuard, Tailscale) that puts your phone or laptop on your home network from anywhere |

## MicroCloud and LXD

| Term | Meaning |
|---|---|
| **MicroCloud** | Canonical's small private cloud: three or more Ubuntu machines clustered together, running LXD, MicroCeph and MicroOVN. [Its documentation](https://documentation.ubuntu.com/microcloud/) |
| **Member** | One of the machines in the MicroCloud (LXD calls it a cluster member). Sometimes called a host |
| **LXD** | The part of MicroCloud that runs virtual machines and containers. You talk to it with the `lxc` command on a member, or through microcloud-ui |
| **Instance** | One virtual machine (VM) or system container in LXD. A **VM** has its own kernel; a **container** shares the member's kernel and is lighter |
| **Project** | A group of instances, volumes, networks and images in LXD, kept apart from other projects, with its own limits (CPU, memory, disk) |
| **Restricted project** | A project with `restricted=true`: LXD itself refuses anything that could reach the member underneath (privileged containers, host folders and devices, containers inside containers), and blocks snapshots and backups unless a cluster admin allows them on the project's **Restrictions** form. Project operators and project admins need one; Kubernetes clusters need an **unrestricted** project of their own. See [Preparing a project](USERS.md#preparing-a-project) |
| **Evacuate** | Move every instance off a member (for maintenance), then **restore** them when it's back |
| **noout** | A Ceph flag that stops Ceph marking disks *out* (and copying their data elsewhere) while they're down. microcloud-ui offers to set it on one member's disks while that member is down for maintenance, and to unset it after |
| **Profile** | A named set of settings and devices, such as the root disk, a network card or CPU limits, applied to instances. An instance can have several; LXD applies them in order, a later one overriding an earlier one, and the instance's own settings override them all |
| **Cluster group** | A named set of members: placing an instance on a group lets LXD pick a member in it, like a node selector in Kubernetes. Every member is in `default`; others are made with `lxc cluster group` on a member |
| **Placement group (LXD)** | A rule for where a project's instances go: spread over members or kept together, strictly or as far as it can. Not the same as a Ceph placement group |
| **Image** | The starting point an instance is made from, such as Ubuntu 24.04 |
| **LXD agent** | A small program inside a VM (containers don't need one) that the terminal, the Files tab and often the VM's addresses go through. VM images from LXD's image servers include it; a Linux VM installed from an ISO needs it installed ([how](WORKFLOWS.md#no-terminal-button-on-a-vm)) |
| **Console** | An instance's own screen: its boot messages and login prompt (text console), or for a VM, its display (graphical console). Unlike the terminal, you log in as one of the instance's users ([open a shell](WORKFLOWS.md#open-a-shell-in-an-instance)) |

## Storage

| Term | Meaning |
|---|---|
| **Ceph, MicroCeph** | Storage spread over the members' disks, kept in three copies, so a disk or member can fail without losing data. MicroCeph is Canonical's packaging of Ceph |
| **OSD** | One disk in Ceph |
| **Monitor** | One of the Ceph services that keep the map of the cluster; clients ask them first. A MicroCloud runs one on each of its first three machines
| **Manager (mgr)** | The Ceph service that serves the metrics and runs modules such as the balancer; one is active at a time |
| **Caps** | The list of what a Ceph key may do (`mon`, `mgr`, …), set when the key is made or with `ceph auth caps` |
| **Keyring** | A file holding a Ceph key (cephx) and the client's name, e.g. `client.mcui`; whoever has it can do what that key allows
| **Up, in, out (an OSD)** | *Up*: running and answering. *In*: Ceph keeps data on it. A disk that's been down 10 minutes is marked *out*, and Ceph copies its data to the others
| **Placement group (Ceph, PG)** | A slice of a pool's data; Ceph places, copies and checks data a PG at a time. Healthy ones are *active+clean*
| **Degraded, recovery** | *Degraded*: data a copy short, e.g. while a disk is down. *Recovery*: Ceph copying it back
| **Scrub, deep scrub** | Ceph's regular check that the copies match; a deep scrub reads every byte
| **Quorum** | More than half of the monitors agreeing (two of three); without it Ceph stops
| **Muted warning** | A Ceph health warning someone told Ceph to stop reporting for a while (`sudo microceph.ceph health mute`)
| **Nearfull, backfillfull, full** | The three fill levels Ceph acts on for each disk: a warning, no more data copied onto it, and writes to its pools stopped (85%, 90% and 95% by default; `sudo microceph.ceph osd dump \| grep ratio` shows yours)
| **Balancer** | Ceph's tool that evens out how full the disks are by moving placement groups between them
| **Reweight** | A number from 0 to 1 that tells Ceph to put less on a disk than its size (its *weight*) suggests; 1 is normal. Set with `ceph osd reweight`, often as a quick fix for a full disk
| **CephFS** | Ceph's shared filesystem, which many machines (or pods) can use at once; the `cephfs` storage class |
| **Ceph pool** | A named share of Ceph's space with its own number of copies. MicroCloud makes `lxd_remote` for LXD's instances and volumes; LXD's storage pool sits on top of it
| **Autoscaler** | The part of Ceph that picks how many placement groups a pool has, and changes it as the pool grows
| **Upmap (`pg-upmap-items`)** | A note in Ceph's map saying "keep this PG's copy on that disk instead". The balancer makes them; you can too. `rm-pg-upmap-items` removes them
| **Remapped, backfilling, misplaced** | A PG being copied to a new disk (remapped, backfilling), and the data not yet where it should be (misplaced). The old copies serve the data until it's done
| **Balancer tolerance (`upmap_max_deviation`)** | How close, in PGs, the balancer brings each disk to its target before it stops: 5 by default, 1 for the closest
| **Storage pool** | Where LXD keeps instances' disks: on Ceph (shared by all members) or on one member's local disks (ZFS, LVM, btrfs or a folder) |
| **Volume** | A disk in a storage pool. A **custom volume** is one you make yourself and attach to instances |
| **Snapshot** | A copy of an instance or volume as it was at a moment, to go back to |

## Networking

| Term | Meaning |
|---|---|
| **OVN, MicroOVN** | Software networking across the members: instances on an OVN network can talk to each other whichever member they're on. MicroOVN is Canonical's packaging of OVN |
| **Uplink** | The network an OVN network uses to reach the outside world: usually your LAN. MicroCloud calls it `UPLINK` |
| **`ipv4.routes`** (on the uplink) | The address ranges on your LAN that LXD may hand out for load balancers and forwards. Empty by default |
| **NAT** | An OVN network with NAT (`ipv4.nat=true`, MicroCloud's default) hides its instances behind one address on the uplink. Without NAT (a *routed* network) your router must know how to reach it |
| **BGP** | A way for LXD to tell your router about addresses it uses, so they can be outside your LAN's own range. Most home labs don't need it |
| **Load balancer** | An address on your LAN that forwards ports to one or more instances: think of a port-forward from your LAN into the cluster |
| **ACL, forward, peer** | Firewall rules for OVN networks; single addresses forwarded to an instance; two OVN networks joined directly |

## microcloud-ui

| Term | Meaning |
|---|---|
| **Cluster admin, cluster viewer** | microcloud-ui roles for the whole MicroCloud: change anything, or see everything. Not the same as Kubernetes' `cluster-admin` |
| **Project user** | Someone limited to some projects, as a viewer, operator or admin of each ([users](USERS.md#roles)) |
| **The name of this installation** | Set on **Settings → General**, it heads alerts and the browser tab, so you can tell two microcloud-ui installations apart |
| **Beta (a feature)** | Finished and supported, but used on fewer real clusters than the rest; off until an admin switches it on in **Settings → Features (beta)**; its menu entry appears under **Beta** |
| **Disaster recovery, standby** | Keeping copies of projects on a second MicroCloud so it can take over if the first is lost. The **standby** is the copy waiting to take over; the **leader** is the live one ([disaster recovery](DISASTER-RECOVERY.md)) |
| **Planned move** | Moving a project's live copy to the other MicroCloud on purpose, with both up, so nothing is lost ([disaster recovery](DISASTER-RECOVERY.md#practise-a-planned-move)) |
| **Leader, promote, demote** | The live copy of a protected project. `lxc project promote-replica` makes a side's project the leader; `demote-replica` makes it the standby |
| **Cluster link, replicator** | LXD's trusted connection between two MicroClouds, and its schedule that copies a project's instances across one. A link made from microcloud-ui gives each side's LXD rights only on the projects protected over it; LXD's own guide gives full admin ([disaster recovery](DISASTER-RECOVERY.md#link-the-two-microclouds)) |
| **Link code** | What one microcloud-ui gives you to paste into the other's to link two MicroClouds: it carries LXD's token and a one-time key, so treat it as a password until it's used |
| **Failover, failback** | Making the standby the live copy when the first MicroCloud is lost, and later moving back |
| **Take over, stand down** | On the Disaster recovery page: make this MicroCloud's copy of a project the live one (the leader), or the standby |
| **Stop for hand-back, copy back** | Failing back: stop the live side's instances so the original side can copy their data back to itself |
| **Split brain** | Both MicroClouds live for the same project at once, each taking writes the other doesn't have: one side's changes will be lost |
| **Last good copy (RPO, recovery point objective)** | When the newest complete copy was made: what a failover now would lose |
| **Edge** | Builds of the latest development version, for trying what's next; releases are the stable ones |

## Kubernetes

| Term | Meaning |
|---|---|
| **Kubernetes** | Software that runs apps as containers across several machines, restarts them if they fail, and gives them storage and addresses |
| **k3s** | A small, complete Kubernetes, which microcloud-ui installs in LXD VMs |
| **Kubernetes cluster** | One Kubernetes installation: a few VMs (its **nodes**) working together. Not the MicroCloud cluster it runs on |
| **Server, worker** | Nodes that run Kubernetes itself (its API and database) as well as apps, and nodes that only run apps |
| **Pod** | One running copy of an app (one or more containers together) |
| **Debug container** | A container added to a running pod to look inside it, with tools the app's own image lacks. It stays listed in the pod until the pod is replaced. Kubernetes calls it an *ephemeral container* (`kubectl debug`) |
| **Container image** | The packaged app a container runs, named `registry/name:tag`, such as `busybox:1.37` (from Docker Hub). Not the same as an LXD image |
| **Replaced (pod)** | Kubernetes throws a pod away and starts a fresh one from its image: on a restart, an update or a move to another node. Changes made inside the old one are lost |
| **Stack** | A group of apps that belong together, like a Docker Compose project. Kubernetes calls it a namespace |
| **App template** | A ready-made stack of apps you deploy by answering a few questions ([templates](kubernetes/templates.md)) |
| **Template category** | The group a template is listed under (media, games, developer tools and so on). A cluster admin can hide categories on Settings; that tidies the list, it doesn't stop anyone deploying |
| **Official image, community image** | A container image published by the software's own makers, or one someone else builds and maintains |
| **Zigbee coordinator** | The radio your Zigbee devices talk to; Zigbee2MQTT talks to it over the network |
| **JetStream** | NATS's way of keeping messages on disk, so they can be read later |
| **MQTT** | A light messaging system smart-home devices use to talk to each other through a *broker* (such as Mosquitto) |
| **Subsonic** | A way for music apps to stream from your own server; many phone apps speak it |
| **Hash (of a password)** | A scrambled form of a password that it can be checked against but not read back from |
| **Single sign-on, OpenID Connect** | One account to sign in to many apps; OpenID Connect is the usual way apps ask a sign-in service (such as Keycloak) who you are |
| **Federation (Matrix)** | Matrix servers talking to each other, so people on different servers can chat |
| **Realm** | In Keycloak: a separate set of users and the apps they sign in to |
| **Allow list** | A game server's list of the players allowed to join (by their gamertag); anyone else is turned away |
| **EULA** | End User License Agreement: the terms some software (a game server, say) asks you to accept before it runs |
| **Claim** (PVC) | An app's request for disk space, which becomes a volume. Kubernetes calls it a PersistentVolumeClaim |
| **Mounted** | A claim a running pod has attached, as a folder (or a disk) inside its containers. Only a mounted claim can be measured |
| **Raw block claim** | A claim given to the app as a bare disk, with no filesystem; the app formats and manages it itself |
| **CSI driver** | The plug-in that gives Kubernetes its volumes: here, from LXD |
| **etcd** | The database where Kubernetes keeps everything it knows |
| **kubectl, kubeconfig** | Kubernetes' command-line tool, and the file that tells it where a cluster is and who you are |
| **Helm, chart** | A package manager for Kubernetes apps, and one of its packages |
| **Traefik** | The web server k3s includes, which sends each host name to the right app |
| **cert-manager** | The add-on that gets and renews HTTPS certificates in the cluster |

## Certificates and DNS

| Term | Meaning |
|---|---|
| **TLS certificate** | What proves a website (or LXD) is who it says it is, and makes the connection encrypted: the padlock in the browser |
| **CA** (certificate authority) | Something that signs certificates. Browsers trust public CAs such as Let's Encrypt; a private CA, like a cluster's own, must be trusted on each device once |
| **Let's Encrypt** | A free public CA. It checks you control a name before signing, by HTTP (**HTTP-01**) or by a DNS record (**DNS-01**) |
| **DNS zone** | The names one DNS server is in charge of, such as everything under `home.example.com` |
| **TSIG key, RFC 2136** | A shared secret that lets a program change records in a DNS zone (bind9 and similar servers), and the standard for doing so |

---

Back to [the docs](README.md)
