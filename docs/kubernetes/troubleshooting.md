# Troubleshooting Kubernetes

Common problems and what to do about them. Back to the
[Kubernetes guide](../KUBERNETES.md).

- [Making a cluster fails or hangs](#making-a-cluster-fails-or-hangs)
- [The cluster's API can't be reached](#the-clusters-api-cant-be-reached)
- [Images won't pull](#images-wont-pull)
- [A pod won't start or can't be placed](#a-pod-wont-start-or-cant-be-placed)
- [A chart keeps failing](#a-chart-keeps-failing)
- [A certificate is stuck](#a-certificate-is-stuck)
- [A share won't mount](#a-share-wont-mount)
- [An upgrade stopped part-way](#an-upgrade-stopped-part-way)
- [Removing a node fails](#removing-a-node-fails)
- [A restore failed](#a-restore-failed)
- [The cluster restarted itself under load](#the-cluster-restarted-itself-under-load)

## Making a cluster fails or hangs

The cluster's page shows each step as it goes, and the step it stopped at. Refused
straight away, the form says why:

| It says | Fix |
|---|---|
| The project is restricted | Use an unrestricted project ([before you start](../KUBERNETES.md#before-you-start)) |
| The project shares the default project's storage volumes | The project needs its own: `lxc project set <project> features.storage.volumes=true` while it's empty, or make a new one |
| No load balancer address for the API | Add a pool for *Kubernetes APIs* ([address pools](networking.md#address-pools)), or type an address, or choose **none** |
| The API's address needs an OVN network | Pick an OVN network, or choose **none** for the API address |
| High availability needs three cluster members online | Three nodes need three members up; make one node now and grow it later |

If it stops part-way:

- **Downloading the image:** the members fetch Ubuntu 24.04 from
  `cloud-images.ubuntu.com` the first time; check they can reach it.
- **Making the VMs:** the project's limits (CPU, memory, disk, instances) may be too
  small; `lxc project info <project>` shows them. Also check the pool has room.
- **Waiting for the VM's address or agent:** open the VM's console on its instance page
  (`<cluster>-0` in the project). A VM on OVN with no address may be the MicroOVN reboot
  problem in
  [DEPLOY.md](../DEPLOY.md#after-a-reboot-instances-on-ovn-get-no-network-microovn-2603).
- **Installing k3s, or waiting for it to be Ready:** the node fetches k3s from GitHub and
  its images from the registries ([what needs to reach the
  internet](../KUBERNETES.md#what-needs-to-reach-the-internet)). k3s's own log says more,
  from a member:

  ```bash
  lxc exec --project <project> <cluster>-0 -- journalctl -u k3s --no-pager | tail -50
  ```

A cluster that failed can be deleted and made again.

## The cluster's API can't be reached

*"The cluster's API at https://…:6443 can't be reached from the app"* on the Apps or Helm
sections means microcloud-ui couldn't connect to the cluster's API. The cluster itself
may be fine.

- **Check from the machine running microcloud-ui:** `curl -k https://<address>:6443/`
  should answer quickly (with `401 Unauthorized`, which is fine). If it times out, the
  network between them is the problem, not the cluster.
- **The API address is on the uplink but outside its subnet?** It's reached through BGP:
  check your router has learned the route.
- **No API address** (made with **none**)? The API is on the first node's own address,
  inside its OVN network, which microcloud-ui's machine usually can't reach. Give the
  network a route from that machine, or make the cluster again with an API address
  ([spare addresses](../KUBERNETES.md#spare-addresses-for-load-balancers)).
- If it was a passing network problem, reload the page: nothing needs restarting.

## Images won't pull

Pods stuck in `ImagePullBackOff` or `ErrImagePull`:

- **DNS from inside OVN** can be unreliable, depending on the uplink's DNS server. Give the
  cluster **DNS servers** of its own when you make it (a public resolver, or your own).
- `registry.k8s.io` and Docker Hub sometimes fail and then succeed on a retry; Kubernetes
  retries on its own.
- Docker Hub limits anonymous pulls. For a private image, give the app a **private
  registry** login in its form.

## A pod won't start or can't be placed

- **Can't be placed:** **Room for pods** on the cluster's **Capacity** tab lists it with the
  scheduler's reason ([monitoring](monitoring.md#room-for-pods)). Lower the app's
  requests, or add a worker node.
- **Won't start:** the app's page shows its **events** and each pod's **logs**. Common
  causes: a Pod Security refusal (the stack forbids privileged pods and host paths), a
  volume that can't be made (a full pool, or the project's disk limit), or a crash in the
  app itself.
- **Keeps restarting:** check **What pods use** for **near its memory limit**: a pod that
  goes over is killed. A health check with **Also restart it when the check keeps
  failing** ticked restarts an app that's slow to answer too: untick it (**Edit**).
- **Running, but never Ready:** its health check is failing. Look at the pod's **logs**
  for why it doesn't answer; a health check restarts it only if you ticked **Also restart
  it when the check keeps failing**, so otherwise it waits as it is.

## A chart keeps failing

**Health** on the cluster's **Overview** tab lists the chart, and a warning says how long
and how many times Helm has tried. The reason is on the **Helm charts** list, on the
cluster's **Apps** tab (click a chart you installed for its job's log).

- **One of k3s's own charts** (`traefik`, `traefik-crd`, `gateway-api-crd`): often a bug
  in that k3s release. microcloud-ui works round the ones it knows
  ([the cluster's own health](monitoring.md#the-clusters-own-health)); for another, look
  for the error in [k3s's issues](https://github.com/k3s-io/k3s/issues), and upgrade k3s
  when a fixed release is out.
- **A chart you installed:** fix its values or version (**Change version or values**), or
  uninstall it. A chart that needs privileged pods or host paths can't run in a stack.

While it fails, k3s retries it every few seconds, which keeps the nodes busy: a node may
also show as [running hot](monitoring.md#alerts).

## A certificate is stuck

The cluster's **Addresses and web** tab lists its **Certificates**: each one's names,
where it comes from, and, when it isn't ready, the most telling reason, with a hint.

| It says | Check |
|---|---|
| HTTP-01: connection refused, unauthorized, invalid response, timeouts | The name's public DNS; port 80 forwarded to the web address; hairpin NAT or split DNS so it works from inside too |
| `bad authentication`, BADSIG, BADKEY, "didn't accept the key" | The key: its name, secret and algorithm must match the server's key block exactly |
| `REFUSED`, NOTAUTH, NOTZONE | The server's `update-policy` for this key, a frozen zone, or a resolver in between answering for the zone: give the cluster the DNS server's own address |
| DNS-01: timeouts, connection refused | The DNS server's address, and port 53 (UDP and TCP) open from the cluster |
| NXDOMAIN, propagation | Wait a few minutes: a new zone can be cached as missing for a while |
| Rate limits, rejected names | Let's Encrypt's limits (use staging while testing), or a name it won't issue for |

- **Retry now** starts a stuck certificate again at once, without cert-manager's back-off
  (an hour after a failure, then two, four…). Fix what the reason says first. A stuck
  challenge's `_acme-challenge` TXT record may be left in your zone: harmless, and safe to
  delete.
- **Test the key** (DNS-01) checks the key from inside the cluster and shows the DNS
  server's own answer. A key granted only `name _acme-challenge.<zone>.` fails the test,
  though the wildcard would work.
- Changing the cluster's DNS server, zone or key restarts every stuck Let's Encrypt
  certificate.

## A share won't mount

The app's page shows a `FailedMount` event with the server's answer:

- **access denied / permission denied:** NFS: the export must allow the nodes' address
  (on a NAT'd network, the network's uplink address) and may need `insecure`. SMB: check
  the account and its rights on the share.
- **no route / timed out:** allow NFS (TCP 2049) or SMB (TCP 445) from the cluster through
  any firewall; use the NAS's DNS name or IP, not a `.local` name.
- **driver name … not found:** the share's driver is still installing, or couldn't be
  downloaded: the nodes need to reach GitHub and registry.k8s.io.
- **Changed the SMB account and it's still using the old one?** Scale the share's apps to
  none and back.

More in [storage](storage.md#set-up-the-nas).

## An upgrade stopped part-way

The cluster's page names the node that didn't come back (above its tabs), and a warning
alert stays open. The cluster is still ready, with some nodes on the new version
(Kubernetes allows that). Look at that node's VM (its console on its instance page), then
press **Upgrade to …** again on the cluster's **Maintenance** tab: it carries on, skipping
the nodes already done.

If a drain stopped it, a pod no controller manages, or a disruption budget, is in the way:
delete the pod or relax the budget, then carry on.

## Removing a node fails

Removing a worker drains it first. A pod no controller manages, or a disruption budget,
stops the drain; the worker is then made schedulable again and nothing is removed. Deal
with the pod and try again.

## A restore failed

The page says why. k3s may be left stopped on some servers: restore again, or choose
another snapshot. A worker that didn't come back is named in the note: check its VM. If
the first server's VM is lost, restoring is by hand: see k3s's own documentation on
restoring etcd snapshots.

## The cluster restarted itself under load

On a small cluster, deploying several big apps at once (each pulling hundreds of MB of
images and starting databases) can slow etcd enough that k3s restarts itself. It recovers
within a couple of minutes. Deploy big apps one at a time, waiting for **Ready**, or give
the cluster three nodes or a bigger size.

---

Back to [the Kubernetes guide](../KUBERNETES.md) · [the docs](../README.md)
