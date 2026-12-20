# Access and security

Who can do what with a cluster, how to get `kubectl` access of your own, and how
clusters are kept apart from the rest of the MicroCloud. Back to the
[Kubernetes guide](../KUBERNETES.md).

## Who can do what

People's roles in microcloud-ui ([users](../USERS.md#roles)) carry over to its clusters:

| Who | Can |
|---|---|
| **Anyone who can see the project:** a project viewer, operator or admin of it, or a cluster viewer | See the cluster, its apps, pods and events (never the cluster's own system pods), the logs of pods in microcloud-ui's stacks (the same stacks as their kubeconfig), Helm releases, and what everything uses. Get a read-only kubeconfig of their own. |
| **Cluster admins** | Everything else: make, upgrade and delete the cluster; add and remove nodes; deploy, edit, restart, scale and delete apps; open a shell in an app's pods (or a debug container beside them; [how](apps.md#open-a-shell-in-a-pod)); jobs; stack secrets; volumes, snapshots and network shares; addresses and address pools; Helm charts; an app's YAML; the cluster's admin kubeconfig. |

Project users can't change clusters yet, even as a project's admin: clusters need
unrestricted projects, and microcloud-ui only lets project users change things in
restricted ones ([why](clusters.md#limits)). A **viewer** grant works on any project, so
to let someone see a cluster, make them a viewer of its project on the **Users** page.

Everything that changes a cluster is in the **Audit** log (actions starting `k3s.`), never
with a secret value.

## Your own kubeconfig

On the **kubectl** tab of the cluster's page, anyone who can see the project can choose **Get
my kubeconfig**, valid for 1, 7, 30 or 90 days. It allows what your role here allows:

- **cluster admins:** everything (Kubernetes' `cluster-admin`);
- **everyone else:** read-only access to the app's stacks (Kubernetes' `view`: no Secrets,
  no `exec`), never the cluster's own namespaces. That's a little more than the web pages
  show: stacks' ConfigMaps (a Helm chart's settings among them) and objects' full YAML.

Then use it with `kubectl`. The file is named after the project and you
(`<project>-<you>-kubeconfig.yaml`); copy it to `~/.kube/config` to leave out
`--kubeconfig`.

```bash
# cluster admins: everything
kubectl --kubeconfig ~/Downloads/k8s-admin-kubeconfig.yaml get pods -A

# everyone else: one stack at a time (the stacks are listed on the cluster's Apps tab)
kubectl --kubeconfig ~/Downloads/k8s-pat-kubeconfig.yaml -n media get pods
```

A read-only kubeconfig can't list namespaces or nodes, or use `-A`: Kubernetes refuses
those (Forbidden). Name the stack with `-n`.

How it works and how to stop it:

- Each is a token for a Kubernetes ServiceAccount of your own (in the namespace
  `mcui-users`). microcloud-ui doesn't keep the token.
- **Revoke mine** (or a cluster admin's **Revoke** in the list of everyone's) deletes the
  account, and every kubeconfig made for it stops working within seconds. A new kubeconfig
  doesn't stop an older one: revoke to stop them all.
- **It follows your role.** Every minute, microcloud-ui checks: someone deleted, or no
  longer able to see the project, loses theirs; a changed role, or a new stack, is applied.

**The cluster's admin kubeconfig** (the shared one k3s made) stays available to cluster
admins, for emergencies. It can't be revoked, so prefer your own.

## Security

- **Nodes are VMs,** so a pod that escapes to its node is still inside a VM, not on a
  MicroCloud member.
- **Every stack enforces Pod Security baseline:** no privileged pods, host paths, host
  networking or host ports. Only the cluster's own drivers run privileged, in
  `kube-system`; anyone with a cluster-admin kubeconfig could add more there.
- **The storage driver's access to LXD.** For volumes, each cluster has an LXD identity of
  its own (`mcui-k3s-<project>`), used from inside the node VMs through LXD's guest API
  (`/dev/lxd`). Its rights are limited to the cluster's project: view it, manage its
  storage volumes, and edit its instances (to attach volumes to them). Anyone with root on
  a node (or a privileged pod) can use it, so they could read, change or delete any custom
  volume in the project and attach volumes to its instances. That's why the project
  should hold the cluster and nothing else. Its rights stop at the project: it has none in
  other projects.
- **No Ceph keys are given out.** Volumes go through LXD.
- **k3s is pinned and checked:** each release's binary is checked against its published
  checksums. That catches a damaged download, not a compromised release. The CSI driver's
  chart is pinned by version.
- **Load balancers stay inside the rules:** only addresses in the pools a cluster admin
  set up, in the cluster's project.
- **microcloud-ui holds each cluster's admin credentials,** stored write-only like its
  other secrets, and checks each person's rights itself, as it does for LXD. Its host is
  as sensitive as the clusters' admin access ([read this before
  deploying](../USERS.md#read-this-before-deploying-one-admin-connection-to-lxd)).

---

Next: [Troubleshooting](troubleshooting.md) · Back to [the Kubernetes
guide](../KUBERNETES.md)
