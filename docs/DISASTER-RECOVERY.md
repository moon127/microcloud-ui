# Disaster recovery (beta)

If you have a second MicroCloud, in another room or another building, it can keep copies
of your most important projects and take over if the first one is lost. LXD does the
copying itself, with **cluster links** (a trusted connection between two MicroClouds) and
**replicators** (a schedule that copies a project's instances across).

microcloud-ui's **Disaster recovery** page shows whether that protection is working:
which projects are copied, how fresh each copy is (so how much you'd lose), and whether
the copies are complete. It alerts you when copies fail or fall behind.

**What it does today:** it watches and checks. You set up the link and the copies with
LXD's own commands, and fail over with them too; this guide gives each one. Doing those
from the page comes in later releases.

**It's a beta:** reviewed and tested to the same standard as the rest of microcloud-ui,
but used on fewer real clusters. It's off until an admin [turns it on](#turn-it-on).
Switching it on or off changes nothing in LXD. If something looks wrong,
[open an issue](https://github.com/moon127/microcloud-ui/issues) with microcloud-ui's
version (`sudo mcui --version`) and what the page said.

![The Disaster recovery page: a linked MicroCloud, a protected project and a standby](screenshots/dr-overview.png)

## What's copied, and what isn't

A replicator copies a project's **instances** (their settings, disks and snapshots) and
the custom volumes attached to **one** instance. Everything else stays behind, and the
other MicroCloud (the **standby**) needs its own, **with the same names**, because an
instance's settings refer to them by name. **If it lacks one, LXD doesn't copy that
instance at all:** the other instances are copied, and the copy is reported as failed.

| What | Copied? | What the standby needs |
|---|---|---|
| Instances, their snapshots, volumes attached to one instance | yes | nothing: they arrive stopped |
| Volumes shared by several instances | no | the same volumes, kept up to date some other way |
| Storage pools | no | pools with the same names (`remote`, `local`) |
| Networks | no | networks with the same names. An instance with a fixed address is only copied if the address fits the standby's network, so give it the same subnet |
| Profiles | no | the same profiles in the project |
| Forwards, load balancers, ACLs, DNS | no | their own, on the standby's own addresses |
| Images | no | nothing for the copies; only to launch new instances there |

**Anything written since the last good copy is lost in a failover.** With hourly copies,
that's up to an hour.

## Before you start

- **Two MicroClouds on version 3.4 or later** (LXD 6.10 or later). Check on a member of
  each:

  ```
  snap list lxd
  ```

  The version must be 6.10 or later. On older versions the switch on Settings says it
  isn't available.
- **microcloud-ui on each MicroCloud**, each managing its own. They don't talk to each
  other: each shows its own side.
- **The two can reach each other** on LXD's port, 8443, both ways.
- **Projects with their own profiles.** A project that uses the default project's
  profiles copies across, but LXD can't bring it back afterwards (an LXD bug). Check with
  `lxc project get <project> features.profiles`: it must say `true`.

## Set up the copies (with LXD's commands, for now)

These examples call the first MicroCloud **A**, the second **B**, and protect a project
`web`. Run A's commands on a member of A, B's on a member of B.

1. **Link the two.** Each side gets a group for the other's access. LXD's own guide gives
   the group full rights, so link only MicroClouds you trust as much as each other:

   ```
   # on A and on B
   lxc auth group create dr-link
   lxc auth group permission add dr-link server admin
   # on A: prints a token
   lxc cluster link create site-b --auth-group dr-link
   # on B, with that token
   lxc cluster link create site-a --token <token> --auth-group dr-link
   ```

2. **Make the project on B, as a standby.** It has the same name, and its own profiles
   with the same devices as A's (here, a root disk on `remote`). Also create any
   networks, storage pools and profiles A's instances use, under the same names.

   ```
   # on B
   lxc project create web -c features.profiles=true -c features.storage.volumes=true -c replica.cluster=site-a
   lxc profile device add default root disk path=/ pool=remote --project web
   lxc project demote-replica web
   ```

3. **On A, name B for the project, add a replicator and make A the leader:**

   ```
   # on A
   lxc project set web replica.cluster=site-b
   lxc replicator create web-hourly cluster=site-b schedule=@hourly --project web
   lxc project promote-replica web
   lxc replicator run web-hourly --project web
   ```

   The last line makes the first copy now, instead of waiting for the hour. The schedule
   takes `@hourly`, `@daily` or a cron line such as `0 */6 * * *`.

Then [turn the page on](#turn-it-on) on both MicroClouds' microcloud-ui and check the
first copy [is complete](#when-copies-fail).

## Turn it on

A cluster admin opens **Settings**, finds **Disaster recovery**, and ticks the box. The
menu gets a **Disaster recovery** entry, and each project's page a **Disaster recovery**
section. Untick it to switch it off: LXD keeps copying, and the app stops watching and
alerting.

## Read the page

**Linked MicroClouds** lists each one this MicroCloud is linked to: its name, the
addresses LXD reaches it on, and the projects and replicators using the link.

**Projects** lists every project taking part, from this side:

| It says | Meaning |
|---|---|
| **Protected** | Live here, copied on a schedule, and the last copy worked |
| **Copies late** | The last good copy is twice its schedule old or more (with the default alert levels) |
| **Copies failing** | The last copy failed. The replicators' table shows LXD's result |
| **Not copied yet** | A replicator exists but no copy has finished |
| **Copied only when asked** | No schedule: copies happen only when someone runs one |
| **Standby** | A copy of the other MicroCloud's project. Its instances can't start here until a [failover](#fail-over) |
| **Not protected** | Live here, with nothing copying it (as after a failover) |

For a live project, **Last good copy** says when the newest complete copy was made. That
is what a failover now would lose. The graph shows that age over the last day: a saw
that drops back at each copy, with a tall tooth where one was missed.

Everyone who can see a project sees its section on the project's page; the
**Disaster recovery** page itself is for cluster admins and viewers.

![A project's page with its disaster recovery section](screenshots/dr-project.png)

## When copies fail

**Copies failing** on the live side usually means the standby lacks something an
instance needs. LXD then skips that instance and copies the rest. The replicators' table
shows LXD's own message, such as "Replication of 1 out of 4 instances failed". It
doesn't say which instance, or why. Check the standby has, under the same names:

- **the networks** the instances' network cards use, with room for their fixed addresses
  in each network's subnet;
- **the storage pools** their disks are on;
- **the profiles** they use, in the project.

Compare the instances on the two sides (`lxc list --project <project>` on each) to find
the one that's missing. Fix it on the standby, then run a copy on the live side
(`lxc replicator run <replicator> --project <project>`). The page reads LXD again within
a couple of minutes.

On the standby, each project says how many instances have been copied there, and is
flagged **Not ready** if something its copies need has gone since (a profile, a network,
a volume shared by several instances). It can't check forwards, load balancers or DNS:
the standby needs its own, on its own addresses, and moving your traffic to them is part
of a failover.

On the live side, a project is also flagged if it uses the default project's profiles
(LXD couldn't [bring it back](#fail-back)). It gets a note if it keeps its volumes in the
default project, as they aren't copied.

## Get alerted

The alert rule **Disaster recovery** (`replication`) raises:

- a **warning** when a project's copies fail;
- a **warning** when its last good copy is twice its schedule old, and **critical** at
  four times (with an hourly schedule: 2 and 4 hours). Change the multiples on
  **Settings → Alerts**;
- a **warning** when a standby is missing something its copies need, or a live project
  couldn't come back after a failover;
- **info** when a project is live here with nothing copying it.

Each links to the project's page, and project users get their own projects' alerts. See [alerts](ALERTS.md) for where alerts go.

## Fail over

When A is lost, on **B**:

```
lxc project promote-replica web
lxc start --all --project web
```

If A can still be reached and its project is still the leader, LXD refuses the
promotion: both sides would be live and change separately ("split brain"). Only if you're
sure A is down for good, add `--force`.

Then move your traffic: point DNS, port forwards or load balancers at B's addresses. LXD
doesn't do that part.

## Fail back

When A is back and you want to return, with B's changes:

```
# on A
lxc stop --all --force --project web
lxc project demote-replica web
# on B
lxc stop --all --force --project web
# on A: copy B's changes back
lxc replicator run web-hourly --restore --project web
# on B
lxc project demote-replica web
# on A
lxc project promote-replica web
lxc start --all --project web
```

A guided failover, failback and planned move from the page come in a later release.

## Limits and troubleshooting

- **Needs LXD 6.10 or later** (MicroCloud 3.4) on both sides.
- **Only instances and their own volumes are copied:** see
  [what's copied](#whats-copied-and-what-isnt).
- **A standby's instances won't start** ("Cannot start instances in a standby replica
  project"): that's by design until you fail over.
- **The restore fails with "Profile … not found"** when failing back a project that uses
  the default project's profiles. Give the project its own profiles before you need them.
- **Switching the page off doesn't stop the copies:** LXD runs them on its own schedule.

---

Back to [the docs](README.md)
