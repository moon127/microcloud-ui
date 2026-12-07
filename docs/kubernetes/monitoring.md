# Monitoring a cluster

How busy a cluster's nodes are, whether there's room for more pods, and which pods are
running hot. Back to the [Kubernetes guide](../KUBERNETES.md).

There are three views on the cluster's page, and they answer different questions:

| View | Answers | From |
|---|---|---|
| [What the nodes use](#what-the-nodes-use) | Are the VMs busy? | LXD's metrics of each VM |
| [Room for pods](#room-for-pods) | Will Kubernetes place another pod? | What pods reserve, against what each node can give |
| [What pods use](#what-pods-use) | Which pods are running hot? | What each pod actually uses |

A node can be nearly idle and still have no **room for pods**, because Kubernetes places
pods by what they reserve, not by what they use.

All three are visible to anyone who can see the project.

## What the nodes use

The nodes table shows each running VM's:

- **CPU:** % of its CPUs;
- **memory:** used, of its total (page cache it can free isn't counted);
- **disk:** its root filesystem, which holds the container images and pod logs. Apps'
  volumes aren't in this figure: the [Volumes page](storage.md#the-volumes-page) has
  those.

They refresh every 30 seconds, with a meter that turns amber from 60% and red from 85%.
**Graphs**, under the table, draws all three over a time range, one line per node. A
node's name opens its VM's own page, with every graph LXD has for it.

These need metric collection on (it is by default) and the LXD agent in the VM (Ubuntu's
images have it). A dash means no figure in the last 90 seconds, such as a stopped VM.

## Room for pods

Under the nodes: for each node, the CPU and memory its pods **request** (reserve), against
what it can give them (its *allocatable*: the VM's size less what k3s and the system
keep), their **limits**, and its pods against the most it takes (110 by default).
**All** adds up the Ready nodes that take new pods.

![Room for pods, and a pod that can't be placed](../screenshots/k3s-capacity.png)

- **Kubernetes places a pod only where its requests fit,** however busy the node is, so a
  quiet node can be full.
- Limits can add up to more than a node has (shown as a percentage over). A pod with no
  memory limit may take all of it.
- **Pods that can't be placed** are listed with the scheduler's reason (`0/3 nodes are
  available: 3 Insufficient memory`). Give the app smaller requests, or the cluster
  another worker ([add a node](clusters.md#add-and-remove-nodes)).

## What pods use

**What pods use**, under room for pods, lists the cluster's pods by the CPU and memory they
use now, hottest first (or by memory, with **Most memory**). Each is shown against its
limit (or its request, if not every container has a limit), with its node and restarts.

![The cluster's pods by what they use](../screenshots/k3s-hotpods.png)

Two flags to look for:

- **Near its memory limit** (90% or more): the pod is killed if it goes over, and its
  restarts count up. Give it more memory, or find the leak.
- **Over its CPU request:** it's using more than it reserved. That's fine while the node
  has spare CPU; when the node is busy it's squeezed back to its share, and it's always
  capped at its limit.

Memory is the *working set*, which is what counts towards the limit.

A pod of one of your apps links to its app's page. Pods in the cluster's own namespaces
(and ones made with `kubectl` or Helm outside your stacks) are summed per namespace, so
no one sees names they couldn't otherwise read.

**On an app's page,** its pods table shows the same for each pod, and **Use over time**
draws each pod's CPU and memory over a time range. A job's runs are one line, since each
run is a new pod.

![An app's pods: their use now and over time](../screenshots/k3s-app-usage.png)

The figures now come from k3s's metrics-server, which needs about a minute after the
cluster starts. The history is microcloud-ui reading each node every 30 seconds into its
own metric store, so it needs metric collection on (the page says when it's off).

## Alerts

Kubernetes raises these on the **Alerts** page (and to your notification channels, like
any alert):

- **info:** a k3s upgrade is available;
- **info:** apps have a new image build or version ([image updates](apps.md#image-updates));
- **warning:** an upgrade stopped part-way, until it's finished.

They come under the alert rule **Kubernetes**, which can be switched off on **Settings →
Alerts** like any other. Info alerts go only to channels set to "everything, info too".
See [alerts](../ALERTS.md).

---

Next: [Access and security](access.md) · Back to [the Kubernetes guide](../KUBERNETES.md)
