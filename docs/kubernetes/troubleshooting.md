# Troubleshooting Kubernetes

Common problems and what to do about them. Back to the
[Kubernetes guide](../KUBERNETES.md).

- [The cluster's API can't be reached](#the-clusters-api-cant-be-reached)
- [Images won't pull](#images-wont-pull)
- [A pod won't start or can't be placed](#a-pod-wont-start-or-cant-be-placed)
- [A certificate is stuck](#a-certificate-is-stuck)
- [A share won't mount](#a-share-wont-mount)
- [An upgrade stopped part-way](#an-upgrade-stopped-part-way)
- [Removing a node fails](#removing-a-node-fails)
- [A restore failed](#a-restore-failed)
- [The cluster restarted itself under load](#the-cluster-restarted-itself-under-load)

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

- **Can't be placed:** **Room for pods** on the cluster's page lists it with the
  scheduler's reason ([monitoring](monitoring.md#room-for-pods)). Lower the app's
  requests, or add a worker node.
- **Won't start:** the app's page shows its **events** and each pod's **logs**. Common
  causes: a Pod Security refusal (the stack forbids privileged pods and host paths), a
  volume that can't be made (a full pool, or the project's disk limit), or a crash in the
  app itself.
- **Keeps restarting:** check **What pods use** for **near its memory limit**: a pod that
  goes over is killed.

## A certificate is stuck

The cluster's page lists its **Certificates**: each one's names, where it comes from, and,
when it isn't ready, the most telling reason, with a hint.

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

The cluster's page names the node that didn't come back, and a warning alert stays open.
The cluster is still ready, with some nodes on the new version (Kubernetes allows that).
Look at that node's VM (its console on its instance page), then press **Upgrade** again:
it carries on, skipping the nodes already done.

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
