# Disaster recovery (beta)

If you have a second MicroCloud, in another room or another building, it can keep copies
of your most important projects, ready to take over if the first one is lost. LXD does the
copying itself, with **cluster links** (a trusted connection between two MicroClouds) and
**replicators** (a schedule that copies a project's instances across).

**Taking over isn't automatic.** If the first MicroCloud is lost, you tell the second to
take over with two commands ([Fail over](#fail-over)), and you move your traffic to it
yourself.

microcloud-ui's **Disaster recovery** page shows whether that protection is working:
which projects are copied, how fresh each copy is (so how much you'd lose), and whether
the copies are complete. It alerts you when copies fail or fall behind.

**What it does today:** you link the two MicroClouds and protect projects from the page,
and it watches the copies. Failing over and back is done with LXD's commands, which this
guide gives; doing those from the page comes in a later release.

**It's a beta:** reviewed and tested to the same standard as the rest of microcloud-ui,
but used on fewer real clusters. It's off until an admin [turns it on](#turn-it-on).
Switching it on or off changes nothing in LXD. If something looks wrong,
[open an issue](https://github.com/moon127/microcloud-ui/issues) with microcloud-ui's
version (`sudo mcui --version`) and what the page said.

![The Disaster recovery page: a linked MicroCloud, a protected project and a standby](screenshots/dr-overview.png)

## How it works

Each protected project exists on both MicroClouds, under the same name:

- On one it's the **leader**, the live copy: its instances run, and its replicator copies
  them across.
- On the other it's the **standby**: it receives the copies, and won't start them.

`lxc project promote-replica` makes a side's project the leader; `lxc project
demote-replica` makes it the standby. A failover is promoting the standby. Copies always
go from the leader to the standby, and a link works both ways: one MicroCloud can be the
leader for some projects and the standby for others.

## What's copied, and what isn't

A replicator copies a project's **instances** (their settings, disks and snapshots) and
the storage volumes you added to **one** instance (not ones shared by several).
Everything else stays behind, and the standby needs its own, **with the same names**,
because an instance's settings refer to them by name. **If it lacks one, LXD doesn't copy
that instance at all:** the other instances are copied, and the copy is reported as
failed.

| What | Copied? | What the standby needs |
|---|---|---|
| Instances, their snapshots, volumes added to one instance | yes | nothing: they arrive stopped |
| Volumes shared by several instances | no | the same volumes. LXD and microcloud-ui don't copy them: plan for them yourself (a backup restored there, say) |
| Storage pools | no | pools with the same names (`remote`, `local`) |
| Networks | no | networks with the same names. An instance with a fixed IP address (`ipv4.address` set on its network card) is only copied if that address fits the standby's network of that name, so give it the same subnet there |
| Profiles | no | the same profiles in the project, **with the same devices** (the network card, the root disk) |
| The project's settings and limits | no | the same, or looser |
| Forwards, load balancers, ACLs, DNS | no | their own, on the standby's own addresses |
| Images | no | nothing for the copies; only to launch new instances there |
| microcloud-ui's users, project access and alert channels | no | set them up on the standby's microcloud-ui too, before you need them |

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
- **microcloud-ui on each MicroCloud**, each managing its own, with its https address set
  as `public_url`, and each able to reach the other's.
- **Every member of each MicroCloud can reach every member of the other** on TCP 8443,
  both ways: the link holds all their addresses. Test from a member, for each member on
  the other side:

  ```
  curl -k https://<other-member>:8443/1.0
  ```

  Any JSON reply means it's reachable.
- **A shell on a member of each**, as root or a user in the `lxd` group, to run `lxc`.
- **Room on the second MicroCloud** for a full copy of each protected project's instances
  and snapshots.
- **Projects with their own profiles and volumes.** On the first MicroCloud, both of
  these must say `true`:

  ```
  lxc project get web features.profiles
  lxc project get web features.storage.volumes
  ```

  Without its own profiles, LXD copies the project but can't bring it back after a
  failover (an LXD bug); without its own volumes, its volumes aren't copied. LXD only
  lets you change these on an empty project. If either says `false`, create a new project
  with both set (`lxc project create web2 -c features.profiles=true -c
  features.storage.volumes=true`), give it the same profiles, [move the
  instances](WORKFLOWS.md#move-an-instance) into it, and protect that one.

## Turn it on

A cluster admin opens **Settings**, finds **Disaster recovery**, and ticks the box. The
menu gets a **Disaster recovery** entry, and each project's page a **Disaster recovery**
section. Untick it to switch it off: LXD keeps copying, and the app stops watching and
alerting.

## Link the two MicroClouds

Each MicroCloud's microcloud-ui needs its **https address** set as `public_url` (in
`/etc/mcui/config.toml`, under `[server]`), and the two must reach each other on it: they
exchange what each holds, signed with a key only they share, so each page can say what's
missing on the other side. Neither gets the other cloud's credentials.

1. On **A**, a cluster admin opens **Disaster recovery** and chooses **Link another
   MicroCloud**. Give B a name, as A will call it (`site-b`), and choose **Get a link
   code**.
2. Copy the code. It's shown once and works like a password: paste it straight into B
   and don't keep it. It works once: linking spends it, and it expires if it isn't used
   (after 15 days).
3. On **B**, choose **I have a link code**, give A a name as B will call it (`site-a`),
   paste the code and choose **Link**.

![Pasting a link code into the other MicroCloud's microcloud-ui](screenshots/dr-link.png)

When it's done, each side's **Linked MicroClouds** shows the other, with its
microcloud-ui's address in **Its microcloud-ui** (or **Not answering**, with why, when
it can't be reached). The link gives each side's LXD an identity on the other, in a group
of its own with **no rights** until you protect a project, and then only on that project:
to see it and to make and change instances in it, which is what copying needs. Inside an
unrestricted project that's a lot of power (privileged instances, host folders), so
**link only MicroClouds run by the same people with the same care**.

**What the two microcloud-ui need from each other:**

- each can reach the other's `public_url` (outgoing https from where each runs);
- clocks within 5 minutes of each other (a signed request older than that is refused,
  and looks like "it refused the request (HTTP 401)");
- a certificate the other trusts: one from a CA the host trusts, or microcloud-ui's own
  self-signed one, which is remembered at linking. A renewed self-signed certificate is
  accepted when the other side confirms it, signed with the link's key;
- behind a reverse proxy: pass `/api/replication/peer/` through unchanged, with its
  `Authorization` request header and `X-MCUI-Signature` response header, and leave it out
  of any single sign-on in front of the app (the two apps sign their requests instead).

The key the two share is kept in each app's database (`/var/lib/mcui`): its backups carry
it, so keep them as you'd keep the app's other secrets.

### Unlink

On the Disaster recovery page, **Unlink** removes this side's half of a link made from
microcloud-ui, with its group. It's refused while a project is still protected over it:
stop protecting those first. The other MicroCloud keeps its half until it unlinks too, and
its requests are refused from then on. A link made with LXD's commands has no Unlink
here: remove it with `lxc cluster link delete`.

## Protect a project

1. On **A**, open the project's page and choose **Protect this project** in its
   **Disaster recovery** section. Choose the linked MicroCloud and how often to copy (not
   sure? every hour), then **Protect**.

   ![Protecting a project: the linked MicroCloud and how often to copy](screenshots/dr-protect.png)
2. On **B**, the Disaster recovery page lists the project under **Waiting to be accepted
   here**. Choose **Accept as a standby**: B makes the project with the same settings and
   A's profiles (devices and settings), and sets it to receive copies. Accepting trusts
   A's admins with what will run on B after a failover. If LXD refuses a profile (it uses
   a network or pool B doesn't have), the finished message says which: create what it
   needs, then copy the profile by hand.
3. Back on **A**, the project says B holds it as a standby. Choose **Finish: make this
   the live copy and copy now**.

When it's working, A's page shows the project **Protected** with a recent **Last good
copy**, and B's shows it as a **Standby** with its instances copied. If an instance
couldn't be copied, A's page names it and says why: see
[When copies fail](#when-copies-fail).

From then on, A's page offers **Copy now**, **Change schedule** and **Stop protecting**
for the project. Stopping takes away B's rights on it and stops the copies; the copies on
B stay until removed there (**Stop being a standby** on B makes it an ordinary project).

## Read the page

**Linked MicroClouds** lists each one this MicroCloud is linked to: its name, the
addresses LXD reaches it on, its type (**bidirectional** when copies can go both ways
over it), the projects using it, and how many of this side's replicators copy over it (a
standby project has none here).

**Projects** lists every project taking part, from this side. In the screenshot, this
MicroCloud is the leader for `web` and the standby for the other site's `lab`:

| It says | Meaning |
|---|---|
| **Protected** | Live here, copied on a schedule, and the last copy worked |
| **Copies late** | The last good copy is older than the alert's warning level allows (twice its schedule, unless changed) |
| **Copies failing** | The last copy failed. The replicators' table shows LXD's result |
| **Not copied yet** | A replicator exists but no copy has finished |
| **Copied only when asked** | No schedule: copies happen only when someone runs one, and nothing can be late |
| **Standby** | A copy of the other MicroCloud's project. Its instances can't start here until a [failover](#fail-over) |
| **Not protected** | Live here, with nothing copying it (as after a failover) |

For a live project, **Last good copy** says when the newest complete copy was made:
anything changed since then (23 minutes, in the screenshot) isn't on the standby, and is
what a failover now would lose. **Schedule** is the longest gap between copies the
schedule allows. The graph shows the copy's age over the last day: a saw that drops back
at each copy, with a tall tooth where one was missed.

Everyone who can see a project sees its section on the project's page; the
**Disaster recovery** page itself is for cluster admins and viewers.

![A project's page with its disaster recovery section](screenshots/dr-project.png)

## When copies fail

**Copies failing** on the live side usually means the standby lacks something an
instance needs. LXD then skips that instance and copies the rest, and says only how many
failed ("Replication of 1 out of 4 instances failed", also in `lxc warning list`).

When the two were linked from microcloud-ui, the live side's page lists each instance
that isn't on the standby, with what the standby lacks for it, such as "network web-net
doesn't exist there". Fix that on the standby and choose **Copy now**. An instance listed
with nothing missing hasn't been copied yet, or LXD refused it for another reason.

For a link made with LXD's commands, the page can't see the other side. Check the
standby has, under the same names:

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
  uses the default project's profiles, so LXD couldn't fail it back;
- **info** when a project is live here with nothing copying it.

Each links to the project's page, and project users get their own projects' alerts. See
[alerts](ALERTS.md) for where alerts go.

## Practise a planned move

The commands below use `to-site-b`, the name microcloud-ui gives the replicator of a
project protected towards `site-b`; `lxc replicator list --project web` shows yours.

Try it before you need it. With both MicroClouds up, move `web` to B with nothing lost:

```
# on A: a last copy, then stop and step down
lxc replicator run to-site-b --project web
lxc stop --all --project web
lxc project demote-replica web
# on B: take over
lxc project promote-replica web
lxc start --all --project web
```

No `--force` is needed: A is no longer the leader. Move back with [Fail back](#fail-back).

## Fail over

When A is lost:

1. **Make sure A is really down, or cut off from your users.** LXD only refuses to
   promote B while B can still reach A and A's project is still the leader. **If the
   link between the sites is down but A is still running, LXD promotes B without
   complaint, and both sides are live ("split brain"):** users write to both, and
   whatever is written on A from then on is lost when you fail back. If A is running but
   must not be used, power it off or stop its instances from its own console first.
2. **Check B.** On B's Disaster recovery page, the project should say **Standby**, with
   all its instances copied. The last good copy you saw on A is how much you'll lose.
3. **On B, promote and start:**

   ```
   lxc project promote-replica web
   lxc start --all --project web
   ```

   `lxc start --all` also starts instances that were stopped on purpose on A; to start only
   some, name them: `lxc start <name> <name> --project web`. Only if B can still reach A
   and you're sure A must not be used, add `--force` to the promotion.
4. **Move your traffic:** point DNS, port forwards or load balancers at B's addresses.
   LXD doesn't do that part.

**When A comes back, deal with it before anything else.** LXD on A starts the instances
that were running when it went down, with their old data, and A's project still thinks
it's the leader. Keep A away from your users and run the first two commands of
[Fail back](#fail-back) on it (stop its instances, demote its project). A's replicator
can't overwrite B meanwhile: LXD refuses to copy to a project that's the leader, and the
page shows A's copies as failing.

## Fail back

Failing back copies B's project over A's. **Anything A wrote after its last good copy,
before it was lost, is overwritten.** If you need any of it, take it off A first (an
[export or backup](WORKFLOWS.md) of the instance). Your services are down from stopping
B until A starts.

```
# on A
lxc stop --all --force --project web
lxc project demote-replica web
# on B (it stays the leader until the copy back is done)
lxc stop --all --project web
# on A: copy B's changes back
lxc replicator run to-site-b --restore --project web
# on B
lxc project demote-replica web
# on A
lxc project promote-replica web
lxc start --all --project web
```

On A, `--force` stops the old instances at once: their data is about to be replaced. On
B, stop them cleanly so their data is consistent before it's copied back (add `--force`
only for one that won't stop). Keep this order: LXD refuses the copy back once B is
demoted ("Project on the remote cluster must be in leader mode").

Then point your traffic back at A. A's replicator copies to B again on its schedule; the
page shows the project **Protected** after the next copy.

A guided failover, failback and planned move from the page come in a later release.

## Advanced: set it up with LXD's commands

For a link not made from microcloud-ui (the page then shows it, but can't say which
instances are missing on the other side), or to see what the page does. These examples
call the first MicroCloud **A**, the second **B**, and protect a project `web` that
already exists on A with its instances. Run A's commands in a shell on any member of A,
and B's on any member of B.

1. **Link the two.** Each side puts the other in a group of its own. LXD's own guide gives
   that group the `server admin` permission, so whoever controls one MicroCloud can do
   anything on the other. It needs much less: `can_view` and `operator` on each protected
   project (step 2 and 3 give them), as microcloud-ui does.

   The name you give a link is this side's name for the other one: on A the link to B is
   `site-b`, on B the link to A is `site-a`. Choose your own; the page shows them.

   ```
   # on A and on B
   lxc auth group create dr-link
   # on A: prints a token
   lxc cluster link create site-b --auth-group dr-link
   # on B, with that token
   lxc cluster link create site-a --token <token> --auth-group dr-link
   ```

   The token works like a password: copy it straight to B and don't keep it. It expires
   if it isn't used (after 15 days, as LXD sets it).

   Check: `lxc cluster link list` on each side shows the other.

2. **Make the project on B, as a standby,** with the same name, the same settings
   (compare `lxc project show web` on A) and the same profiles, **copied, not retyped**:

   ```
   # on B
   lxc project create web -c features.profiles=true -c features.storage.volumes=true -c replica.cluster=site-a
   lxc auth group permission add dr-link project web can_view
   lxc auth group permission add dr-link project web operator
   # on A: save each profile the project's instances use
   lxc profile show default --project web > default.yaml
   # on B: copy default.yaml across, then
   lxc profile edit default --project web < default.yaml
   # on B, once the profiles are there
   lxc project demote-replica web
   ```

   Repeat the profile lines for each profile the instances use. Also create the networks
   (with the same subnets, if instances have fixed addresses) and storage pools they use,
   under the same names. The page checks that each profile exists, not what's in it.

3. **On A, name B for the project, add a replicator and make A the leader:**

   ```
   # on A
   lxc project set web replica.cluster=site-b
   lxc auth group permission add dr-link project web can_view
   lxc auth group permission add dr-link project web operator
   lxc replicator create web-hourly cluster=site-b schedule=@hourly --project web
   lxc project promote-replica web
   lxc replicator run web-hourly --project web
   ```

   The last line makes the first copy now, instead of waiting for the hour. (Fail over
   and Fail back above use `to-site-b`, the name microcloud-ui gives it: use yours.) The schedule
   takes `@hourly`, `@daily` or a cron line such as `0 */6 * * *`. Not sure? Use
   `@hourly`.

   Check: the `lxc replicator run` line finishes without an error ("One or more child
   operations failed" means some instances weren't copied: see
   [When copies fail](#when-copies-fail)), and `lxc list --project web` on B lists every
   instance A has, stopped.

When it's working, A's Disaster recovery page shows `web` as **Protected** with a recent
**Last good copy**, and B's shows it as **Standby**, with the number of instances copied
there.

## Limits and troubleshooting

- **Needs LXD 6.10 or later** (MicroCloud 3.4) on both sides.
- **Only instances and their own volumes are copied:** see
  [what's copied](#whats-copied-and-what-isnt).
- **A standby's instances won't start** ("Cannot start instances in a standby replica
  project"): that's by design until you fail over.
- **"Project on the remote cluster must be in standby mode to run replicator"**: the
  other side is the leader (after a failover). Fail back, or make this side the standby.
- **The restore fails with "Profile … not found"** when failing back a project that uses
  the default project's profiles. Give the project its own profiles before you need them.
- **Switching the page off doesn't stop the copies:** LXD runs them on its own schedule.

---

Back to [the docs](README.md)
