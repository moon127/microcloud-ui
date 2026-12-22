# Apps

How to run apps on a cluster: deploy them from a form, a template, a Docker Compose file
or a Helm chart, then change, update and remove them. Back to the
[Kubernetes guide](../KUBERNETES.md).

- [Stacks](#stacks)
- [Deploy an app](#deploy-an-app)
- [An app's page](#an-apps-page)
- [Open a shell in a pod](#open-a-shell-in-a-pod)
- [Change an app](#change-an-app)
- [Databases and other replicated apps
  (StatefulSets)](#databases-and-other-replicated-apps-statefulsets)
- [Jobs and scheduled jobs](#jobs-and-scheduled-jobs)
- [Image updates](#image-updates)
- [Import a Docker Compose file](#import-a-docker-compose-file)
- [Helm charts](#helm-charts)
- [Limits](#limits)

Ready-made apps are on their own page: [templates](templates.md).

> **Coming from Docker?** A *stack* here is like a Compose project, and you can
> [import your `docker-compose.yml`](#import-a-docker-compose-file) as it is: each service
> becomes an app you can then change in the form. A `docker run` line from an app's
> install guide maps onto [the deploy form](#deploy-an-app) like this:
>
> | `docker run …` | In the form |
> |---|---|
> | the image (`jellyfin/jellyfin:12`) | **Image** |
> | `-p 8096:8096` | a **port** 8096, with **On a MicroCloud address** ticked |
> | `-v config:/config` | a **volume** mounted at `/config` |
> | `-v /mnt/media:/media` (a host folder) | a [network share](storage.md#network-shares), mounted with **Also mount another claim** |
> | `-e TZ=Europe/London` | an **environment variable** (a **secret value** for passwords) |
> | `--restart unless-stopped` | nothing: Kubernetes always restarts apps |

![An app's page](../screenshots/k3s-app.png)

## Stacks

A **stack** is a group of apps that belong together, like a Docker Compose project: a
web app, its database and its cache, say. In Kubernetes it's a namespace.

- Apps in a stack reach each other by name: an app called `db` with port 5432 is `db:5432`
  to the others.
- **Stack secrets** are values kept once in the stack (a database password, say) that
  several apps can use. They're write-only: never shown again.
- Apps in a stack can't reach into the machine they run on: no privileged containers,
  host folders, host networking or host ports (Kubernetes' Pod Security **baseline**).
  Most apps never notice. microcloud-ui deploys only into stacks it made, never into
  `default` or a namespace made some other way.

**Delete a stack…** on the cluster's **Apps** tab deletes one, with its stack secrets.
Delete stays off until you've ticked what goes with it:
- **Delete its apps too**, if it has apps (it names them, including any made some other
  way). Everything in its namespace goes.
- **Delete its volumes too**, if it has claims (it names them). Their LXD volumes go too.

Don't deploy into a stack while it's being deleted: anything that arrives in between goes
with it.

## Deploy an app

On a ready cluster's **Apps** tab, **Deploy an app** (cluster admins) asks for:

- **The stack** (an existing one, or a new name), **the app's name** and **its image**
  (`nginx:1.29`, `ghcr.io/owner/app:2`).
- **Replicas:** how many copies to run.
- **Environment variables**, each one of:
  - a plain value. It can name another app in the stack, which is how an app finds its
    database (`db`, port `5432`);
  - a **secret value**, kept in a Kubernetes Secret and never shown again;
  - a value **from the stack's secrets**.
- **Ports:** reached inside the stack by the app's name. Tick **On a MicroCloud address**
  to reach one from your network, or give it a **host name** for the web
  ([reaching your apps](networking.md)).
- **A volume:** its size, where it's mounted, and its class ([storage](storage.md)). Not
  sure? Leave it on `ceph`, with one replica.
  - `ceph` can be used by one node at a time (ReadWriteOnce), so the app is kept to one
    replica, and an update replaces its pod rather than rolling (right for a database);
  - `cephfs` can be shared by several replicas;
  - `local`, where the cluster has it, keeps one copy on the node's member.
- **CPU and memory** (request and limit), a **health check** (an HTTP path or a TCP port;
  it marks the app **Ready**, or takes it out of service while it fails. Tick **Also
  restart it when the check keeps failing** to have it restarted too. Leave it off for an
  app that starts slowly or gets busy: restarting it only makes things worse),
  and a **command and arguments** if not the image's own.

![Deploy an app](../screenshots/k3s-deploy.png)

More options in the form:

- **Config files:** a path and its contents, mounted read-only (up to 20 files, 96 KiB
  together). **They aren't secret:** anyone who can see the project can read them. Put
  passwords in secret values or stack secrets.
- **An existing claim** instead of a new volume (one kept from a deleted app, say). Only
  claims no app uses are offered. It isn't deleted with the app.
- **Also mount another claim:** another claim of the stack at a path, read-only by
  default: a [network share](storage.md#network-shares) (any number of apps can mount
  one), or a claim kept from an app deleted earlier. Up to eight.
- **A private registry:** its host (`ghcr.io`), a username and a password or token, kept
  write-only.
- **Pull the image:** by its tag (the default: on every start for `latest` or no tag, and
  once per node for a fixed tag), on every start, or once per node.

## An app's page

An app's page shows:

- its image, ready replicas, where it's **Reached at**, its volume, and the names (never
  the values) of its secret values;
- its **pods**: status, restarts, node, and what each uses
  ([monitoring](monitoring.md#what-pods-use));
- a pod's **logs**: the last 500 lines, and **Follow** for new ones (up to ten minutes at a
  time);
- **Shell** on each running pod, for cluster admins ([below](#open-a-shell-in-a-pod));
- its recent **events**: those of its workload and everything Kubernetes says belongs to
  it (its pods, Services, claims), never another app's.

Cluster admins also get **Restart** (a rolling restart), **Scale**,
**Edit**, **Update image** and **Delete** (which asks whether to keep its volume).

**Apps made some other way** (with `kubectl` or Helm) are listed too, and shown read-only.

## Open a shell in a pod

To look inside a running app (its files, its processes, whether it can reach its
database), open a shell in one of its pods from the app's page. It's a terminal in your
browser and works like `docker exec -it` (Kubernetes' `kubectl exec -it`).

**Before you start:** you need to be a cluster admin. **Shell** appears only on the apps
microcloud-ui deployed, and only on their running pods: if it's missing, the pod is
starting, has finished or has failed (check its **Status** and the events). A pod that
keeps restarting (*CrashLoopBackOff*) closes your shell each time it restarts: read its
logs instead. For apps made with `kubectl` or Helm, use `kubectl exec` with
[the admin kubeconfig](access.md#your-own-kubeconfig).

**Is it safe?** Looking is: listing files (`ls`, `df -h`) and processes (`ps`), or testing
a connection, changes nothing. Changing things isn't, because the shell runs as the app
itself, on its live files:

- stopping its main process (`kill 1`) restarts the container;
- a file you edit is lost when the pod is *replaced* (a restart, an update or a move to
  another node), so make real changes with **Edit** instead;
- anything you delete from a volume (`/data` and the like) is gone for good, unless you
  have a [snapshot](storage.md#snapshots);
- anything you start in the background keeps running in the app's container until the pod
  is replaced.

Only this pod is affected, not the app's other pods.

1. On the app's page, under **Pods**, choose **Shell** on the pod.
2. If the pod has more than one container, pick one under **Container**.
3. Choose **Open shell**. The page says *Connected.*, and you get `bash` if the container
   has it, otherwise `sh` (the image needs `sh` either way), with the terminal sized to your
   window. After that the button reads **Open another**, which starts a fresh session.
4. When you're done, type `exit`: the terminal says *[session ended]* (with the exit code if
   the last command failed). Choose **Reconnect** for a new shell, or **Close**.

![A shell in one of an app's pods](../screenshots/k3s-shell.png)

The [**Audit** page](../USERS.md#managing-users) records who opened a shell, in which pod
and container (`k3s.app.shell`). It doesn't record what you type, or when you leave. To
Kubernetes, every shell is microcloud-ui's admin connection, so its own audit log can't
tell people apart: the **Audit** page is the record.

### When the image has no shell: a debug container

Many images are built with no shell at all (*distroless* or `scratch` images: just the
app's program). Opening a shell in one ends at once with *[no shell in this container:
open a debug container instead, which brings its own tools]*. A **debug container** runs
a small image of your choice beside the app's container, in the same pod, where it can see
the app's processes:

1. Tick **In a debug container**.
2. Leave **Image** empty for `busybox:1.37` (the basic Unix tools, from Docker Hub), or
   name another, such as `nicolaka/netshoot` for network tools (`dig`, `curl`, `tcpdump`).
   A large image like that one may time out on the first open while it's pulled: open again
   once it's there.
3. Choose **Open shell**. The image is pulled first, which can take up to a minute (**Close**
   waits until it's done: leaving the page meanwhile leaves the debug container running,
   with nobody in it); then press Enter if you don't see a prompt.

Inside it, `ps` lists the app's processes; the first column is each one's PID, and the
app's is usually `1`. Its files are then under `/proc/1/root` (for example
`ls /proc/1/root/app`). If that says *Permission denied*, the debug image runs as a
different user from the app; looking at processes and the network still works.

The debug container runs under the stack's usual security rules (Kubernetes' *baseline*
Pod Security): not privileged, with no added capabilities, so it can't touch the node or
other pods. It runs as its image's own user (root for `busybox`) unless the pod sets one
user for all its containers; you can't choose the user here. Running as the app's user, it
can stop the app's processes too: the same care as above applies.

It stops when you type `exit`. If you close the page instead, microcloud-ui sends Ctrl-C
and Ctrl-D, which end the shell at its prompt but not a program still running in it
(`top`, `tcpdump`, an editor): that container keeps running, with no way back in from
here, until the pod is replaced. Kubernetes can't remove a debug container from a pod: it
stays listed, stopped, until the pod is replaced. A pod can have at most three debug
containers running at once. The audit entry names the image, including when it failed to
start.

A cluster with no internet access, or one hitting Docker Hub's download limit, needs an
image from a registry it can reach.

### If it doesn't open

Errors starting a shell show as *Could not start: …* above the terminal; a shell the
server ends shows *Session ended: …*.

- **No Shell button:** you aren't a cluster admin (project admins don't get one: see
  [access](access.md#who-can-do-what)), the app wasn't deployed by microcloud-ui, or the
  pod isn't running.
- ***Could not start: … isn't running***: the pod is starting, finished, or failing. Check
  its status and events, or open a shell in another of the app's pods.
- ***Could not start: the debug container can't start: ErrImagePull …***: the image name is
  wrong, or the registry needs a login the app doesn't have. Check the name, with its tag.
- ***Could not start: … isn't an image name***: write it as `name:tag` or
  `registry/name:tag`, without `docker pull` or spaces.
- ***Could not start: the debug container stopped at once***: the image has no `sh`
  either, or exits straight away. Use one with a shell, such as `busybox:1.37`.
- ***CreateContainerConfigError … runAsNonRoot***: the pod requires a non-root user and the
  debug image runs as root. Use an image that runs as a numbered non-root user.
- ***Could not start: … has 3 debug containers running already***: type `exit` in one of
  their shells first, or replace the pod (**Restart** the app).
- ***Could not start: the debug container didn't start within 60 s***: a large image is
  still being pulled. Try again in a minute: that starts a new debug container, quickly
  now the image is on the node. The slow one may still start later and take one of the
  three places.
- ***Session ended: the cluster refused the shell*** or ***can't be reached***: the
  cluster's API isn't answering microcloud-ui
  ([troubleshooting](troubleshooting.md#the-clusters-api-cant-be-reached)).
- ***Session ended: no longer allowed***: you signed out, your role changed, or Kubernetes
  was switched off on **Settings → Features (beta)**, while the shell was open.
- ***Session ended: Kubernetes is switched off***: it was switched off after you chose
  **Open shell**.
- **The shell closed on its own:** the pod was replaced (a restart, an update, scaling
  down, or a crash). Open a shell in the new pod.

### Advanced: what it does in Kubernetes terms

With the admin kubeconfig, the same as a shell and a debug container:

```bash
kubectl exec -it -n <stack> <pod> -c <container> -- \
  sh -c 'command -v bash >/dev/null 2>&1 && exec bash || exec sh'

kubectl debug -it -n <stack> <pod> --image=docker.io/library/busybox:1.37 \
  --target=<container> -- sh -c 'command -v bash >/dev/null 2>&1 && exec bash || exec sh'
```

Both use the cluster's admin credentials ([access](access.md)).

## Change an app

- **Edit** opens the deploy form, filled in. **Save** applies it as a rolling update: pods
  are replaced one by one (all at once with a `ceph` volume). The stack and name can't
  change.
  - Anything you take out of the form goes: a variable, a port, a config file.
  - Secret values aren't shown. Leave one empty to keep it; a new one needs a value.
  - Pods read secret values and config files when they start, so changing either restarts
    them.
  - A volume can grow, not shrink or change class. Taken out of the form, it's kept until
    the app is deleted.
  - If Kubernetes refuses the change, nothing changes.

  ![Editing an app](../screenshots/k3s-edit.png)
- **Update image** changes only the image, as a rolling update.
- **Pull again**, for a tag that moves (such as `latest`), restarts the app so it pulls the
  image again.
- **Show its YAML** (cluster admins) shows the app's Deployment as the cluster has it, and
  you can change it and **Apply**. It's applied as it is,
  and refused if the app changed since you opened it. Two things to know:
  - Pod Security still holds: a change it forbids is "applied", but its pods don't start
    (the app's events say why: see
    [troubleshooting](troubleshooting.md#a-pod-wont-start-or-cant-be-placed)).
  - The form only knows what it set itself: saving the form, Update image and Scale undo
    anything only the YAML set.

## Databases and other replicated apps (StatefulSets)

*Advanced: most home setups won't need this.* Some software keeps its own copies of its
data across replicas: PostgreSQL with replication, MariaDB Galera, MinIO, Elasticsearch,
etcd. For these, tick **A volume for each replica (a StatefulSet)** under a new volume:

- each replica gets its own claim (`data-<app>-0`, `data-<app>-1`…) and its own name in the
  stack, `<app>-0.<app>-peers`, so replicas can find each other;
- `<app>` reaches any *ready* replica, so a client that needs the primary names it
  (`<app>-0.<app>-peers`) or uses the database's own router;
- replicas are spread over the nodes, start in order (each once the one before is ready),
  and are updated one at a time;
- scaling down keeps the dropped replicas' volumes, so scaling up again gets their data
  back. **Delete** asks whether to keep them.

The app doesn't do the replication: the software must. Once made, a StatefulSet stays one,
and its volumes keep their size and class in the form (grow them on the Volumes page). For
a single database, one replica on a `ceph` volume is simpler.

With [local storage](storage.md#local-storage) each replica's data has one copy, on its
node's member, rather than Ceph's usual three: a three-replica database on Ceph stores
everything nine times.

![A StatefulSet on local storage](../screenshots/k3s-statefulset.png)

## Jobs and scheduled jobs

In the deploy form, **It runs** chooses:

- **an app:** runs all the time, and is started again if it stops;
- **a job:** runs once, to the end (a migration, an import);
- **a scheduled job:** runs on a schedule (a backup, a clean-up).

A job uses the same form without replicas, ports or a health check.

- **Schedule:** cron's five fields (minute, hour, day of the month, month, day of the
  week): `30 2 * * *` is 02:30 every day, `*/15 * * * *` every 15 minutes, `0 4 * * 0`
  Sundays at 04:00. Or `@hourly`, `@daily`, `@weekly`, `@monthly`. The **time zone** is a
  name like `Europe/London`; empty means UTC.
- **If a run is due while the last one is still going:** skip the new one (the default),
  stop the last and start the new, or run both. Running both doesn't work with a `ceph` or
  `local` volume, which has one writer.
- **Retries and a time limit:** a run that fails is tried again in a new pod, up to
  **Retries** times (2 by default). A **time limit** stops a run that takes too long. Each
  attempt's pod and log are kept, so you can see why.

A job's page lists its **runs** (newest first: running, succeeded, or failed and why) and
their pods, with each pod's logs. A scheduled job keeps its last three successful and
three failed runs.

- **Run now** starts a scheduled job's run at once.
- **Pause its schedule** stops new runs until **Resume**.
- **Run again** runs a one-off job again from its form. Its last run goes first.
- **Edit** a job and it runs again with the changes; edit a scheduled job and its next
  runs change.
- **Delete** a job and its runs go with it.

**Backing up a database:** a job can't mount a claim that another app writes to (a
database's `ceph` volume). Dump the database over the network instead, for example
`pg_dump -h db` onto a network share or a `cephfs` claim.

![A scheduled job: its runs, pods and logs](../screenshots/k3s-job.png)

## Image updates

Every six hours (or when you press **Check images now** under the cluster's apps), the app
asks each app's image registry whether there's something newer. Nothing is pulled and
nothing changes until you choose.

- **A new build:** the tag (`postgres:17`, `latest`) now points to a different image from
  the one running.
  - For a tag pulled on every start, the app's page offers **Pull again**.
  - For a fixed tag, it offers **Use this build**, which pins the new image by its digest
    (`postgres:17@sha256:…`), since a restart wouldn't pull it.
- **A newer version:** a higher version with the same form of tag. Within the major
  version (`1.27.3` → `1.29.0`) it's offered (**Use 1.29.0**). A new major (`17` → `18`)
  is only mentioned: it often needs an upgrade step (a database's data, Nextcloud one
  major at a time), so read its release notes and use **Update image** yourself. Tags with
  a suffix compare with the same suffix (`16-alpine` → `17-alpine`).
- The cluster's **Apps** tab marks each app's image ("a new build", "1.29.0 out"), and an
  **info alert** names the apps with updates.

Registries: Docker Hub, GitHub (GHCR), Quay and any registry that speaks the standard
registry API, anonymously or with the app's private registry login. The login is only
ever sent to its own registry. Docker Hub doesn't count these checks as pulls.

## Import a Docker Compose file

**Import a Compose file** (on the cluster's **Apps** tab, beside **Deploy an app**) takes a
`docker-compose.yml`, pasted or chosen, and shows each service as the app it would
become: its image, its variables (tick **Secret** for those that are), its volume's size,
its config files, and anything it couldn't bring across, with the reason.

Choose the stack (existing or new), untick any services you don't want, and **Deploy**.
They're deployed one by one, dependencies first. If one fails, the ones before it stay;
fix the problem and **Deploy** again to carry on. Each becomes an ordinary app you can
edit.

- A published port (`8080:80`) starts with **On a MicroCloud address** ticked, on the
  container's port (80). Untick it to keep the app inside the cluster.
- **Refused:** a service that builds its image (`build:`: build and push it first, then
  give the image), or needs the host (`privileged`, `network_mode`, `pid`, `ipc`,
  `devices`, `cap_add`).
- **Left out, with a note:** health checks, `env_file`, `secrets` and `configs` files (add
  them in the form), `networks` and `links` (apps in a stack reach each other by name
  anyway), `extends`, `profiles`, `tmpfs`, labels.
- Variables whose names look secret (`PASSWORD`, `TOKEN`, `KEY`…) start as secret values.

![Importing a Compose file](../screenshots/k3s-compose.png)

## Helm charts

**Helm charts**, on the cluster's **Apps** tab, lists the cluster's Helm releases: name,
namespace, chart and version, app version, status, revision and when. It includes releases
installed with the `helm` command, and the ones k3s and microcloud-ui installed (Traefik,
cert-manager, the storage drivers), which are shown but never changed here. A failed
release shows Helm's reason. Values are never shown: they may hold passwords.

![Helm charts](../screenshots/k3s-helm.png)

**Install a chart** (cluster admins) asks for:

- a **release name** (up to 50 characters, unique in the cluster);
- a **stack**. Pod Security baseline applies, so charts that need privileged pods or host
  paths won't run;
- the **chart** and its repository's `https://` URL, or an `oci://registry/path/chart`
  reference;
- a **version** (empty for the newest; **Show its versions** lists them);
- **values** as YAML.

It's installed by k3s's own Helm controller, so you don't need `helm` anywhere. Click a
release you installed here to see its install job's state and log (where errors show),
**Change version or values**, or **Uninstall** (volumes the chart made usually stay).
There's no rollback: change back to the older version instead.

**Why only cluster admins:** a chart's install job runs with full rights over the cluster,
and a chart can make anything in it. Its values are stored in the cluster as given.

## For kubectl and Helm users

What to know when you bring your own manifests or charts (with a
[cluster-admin kubeconfig](access.md#your-own-kubeconfig)):

- **Ingress:** the class is `traefik` (k3s's own), served on the cluster's
  [web address](networking.md#web-addresses-and-https).
- **Certificates:** cert-manager's ClusterIssuers are `mcui-ca` (the cluster's CA) and
  `mcui-letsencrypt` (when Let's Encrypt is set up), for the
  `cert-manager.io/cluster-issuer` annotation. The default certificate Traefik serves is
  the Secret `mcui-wildcard` in `kube-system`.
- **LoadBalancer Services** get an OVN load balancer from microcloud-ui: k3s's own
  ServiceLB is switched off ([MicroCloud
  addresses](networking.md#put-an-app-on-a-microcloud-address)).
- **Storage classes:** `ceph` (default), `cephfs`, and `local` if set up; VolumeSnapshots
  use the class `lxd` ([storage](storage.md)).
- **Your own workloads** (Deployments, StatefulSets, jobs) in any namespace outside the
  system ones are listed on the cluster's **Apps** tab, read-only. microcloud-ui deploys
  nothing into namespaces you make yourself, and doesn't set Pod Security baseline on
  them: that's only on the stacks it makes (labelled `app.kubernetes.io/managed-by:
  microcloud-ui`). Read-only users' kubeconfigs don't reach them.

## Limits

- An app's name is at most 40 characters, and can't end in `-public`.
- Up to five logs can be followed at once per cluster.
- Reloading the page, **Reconnect** or **Open another** start a new shell; nothing carries
  over (with a debug container, each is a new debug container). Up to three *debug
  containers* can run in one pod at once (plain shells aren't limited).
- **The cluster's API must be reachable from microcloud-ui:** through the cluster's API
  address, or a node's address on a network routed to it. If it isn't, the Apps section
  says so ([troubleshooting](troubleshooting.md#the-clusters-api-cant-be-reached)).
- Deploying, editing and deleting apps is for cluster admins for now
  ([who can do what](../KUBERNETES.md#who-can-do-what)).

---

Next: [App templates](templates.md) · Back to [the Kubernetes guide](../KUBERNETES.md)
