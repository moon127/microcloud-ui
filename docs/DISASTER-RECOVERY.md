# Disaster recovery (beta)

If you have a second MicroCloud, in another room or another building, it can keep copies
of your most important projects, ready to take over if the first one is lost. LXD does the
copying itself, with **cluster links** (a trusted connection between two MicroClouds) and
**replicators** (a schedule that copies a project's instances across).

**Taking over isn't automatic.** If the first MicroCloud is lost, you tell the second to
take over on its page ([Fail over](#fail-over)), and you move your traffic to it
yourself.

microcloud-ui's **Disaster recovery** page shows whether that protection is working:
which projects are copied, how fresh each copy is (so how much you'd lose), and whether
the copies are complete. It alerts you when copies fail or fall behind.

**What it does:** you link the two MicroClouds, protect projects, fail over and fail back
from the page, and it watches the copies. LXD's own commands for each are in this guide
too.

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
- **microcloud-ui on each MicroCloud**, each managing its own, with a cluster admin
  account on each ([users](USERS.md)). [Linking](#link-the-two-microclouds) says what
  each needs set up.
- **Every member of each MicroCloud can reach every member of the other** on TCP 8443,
  both ways: the link holds all their addresses as each member has them set
  (`lxc config get core.https_address`), so there's no NAT between the sites: use a
  routed link or a VPN. Test from a member, for each member on the other side:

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

On **each** MicroCloud's microcloud-ui, a cluster admin opens **Settings**, finds
**Disaster recovery**, and ticks the box. The
menu gets a **Disaster recovery** entry, and each project's page a **Disaster recovery**
section. Untick it to switch it off: LXD keeps copying, and the app stops watching and
alerting.

## Link the two MicroClouds

Here **A** is the MicroCloud your projects run on now, and **B** the second one that will
hold the copies. It doesn't matter which makes the link code: a link works both ways, so
B can later protect projects towards A over the same link.

**Before you link, on each side:**

- Set `public_url` under `[server]` in `/etc/mcui/config.toml` to the address you open
  microcloud-ui at in your browser, for example
  `public_url = "https://mcui.site-a.example.org"`, then restart:
  `sudoedit /etc/mcui/config.toml && sudo systemctl restart mcui` (the same file and
  command with the container). It's the bare address (a port is fine, a path such as
  `/mcui/` isn't), and it must resolve and be reachable both from your browsers and from
  the other site's microcloud-ui. Set it before linking: each side remembers the other's
  address then, and changing it later means stopping protection, unlinking and linking
  again. If it wasn't set before, use the exact address browsers already use: security
  keys and consoles are tied to it.
- Check the clock is right (`timedatectl` says "System clock synchronized: yes"): the two
  refuse each other's requests more than 5 minutes apart.
- From the machine where this microcloud-ui runs, call the other one:

  ```
  curl -si https://<other public_url>/api/replication/peer/whoami
  ```

  Success is an `HTTP 401` saying "not a signed request from a linked microcloud-ui":
  that proves its name, firewall, certificate and proxy path. A certificate error, a
  redirect or a sign-in page: see [Advanced: proxies and certificates](#advanced-proxies-and-certificates).

**Then:**

1. On **A**, a cluster admin opens **Disaster recovery** and chooses **Link another
   MicroCloud**. Give B a name, as A will call it (`site-b`), and choose **Get a link
   code**.
2. A shows the code once, with **Copy** (copying needs the page on https; otherwise
   select it). Paste it straight into B and don't keep it: it works like a password, works
   once, and expires after 15 days if it isn't used. Until it's used, A's **Its
   microcloud-ui** column says *waiting for its link code to be used*. Lost it? **Unlink**
   that row on A and start again.
3. On **B**, choose **I have a link code**, give A a name as B will call it (`site-a`),
   paste the code and choose **Link**.

![A's link code, shown once to paste into B](screenshots/dr-link.png)

Nothing more is needed on A: both pages show the other's address under **Its
microcloud-ui** (or **Not answering**, with why: see [When the link doesn't
work](#when-the-link-doesnt-work)).

If **Link** fails on B, read its message. One that starts "The other microcloud-ui:" means
B couldn't reach A's microcloud-ui and nothing was spent: fix that and paste the same code
again. Any other means the code is spent: on A, **Unlink** `site-b` and make a new code.
If a code may have leaked, Unlink it on A the same way: that cancels it.

**What a link allows.** Linking alone gives the other side nothing: its LXD gets an
identity here, in a group of its own with **no rights**. Protecting a project gives each
side, on that project only, the right to see it and to create, change and run commands
in its instances (LXD's `operator`): that's what copying needs, and it applies both ways,
so the standby's MicroCloud can act on the live project too. If the project isn't
restricted, an instance in it can be given access to the host it runs on, so whoever runs
the other MicroCloud can, in effect, reach this one's hosts through that project. **Link
only MicroClouds run by the same people with the same care.**

Neither app gets credentials for the other cloud; the two LXDs trust each other through
the link, and the two apps share a key, kept in each app's database (`/var/lib/mcui`, or
the container's data volume). Anyone holding the key can read what the other side shares
about the protected projects, including their profiles in full (cloud-init user data and
environment variables too), but can change nothing through it. Backups of the database
carry it, so keep them as you'd keep the app's other secrets. If it leaks, stop
protecting, unlink on both sides and link again.

### When the link doesn't work

| The page says | Usually |
|---|---|
| not reachable at …: ConnectTimeout or ConnectError | a firewall, DNS, or the wrong `public_url` |
| its certificate at … isn't trusted here and none was pinned at linking | a certificate from a CA this side doesn't trust: see [Advanced: proxies and certificates](#advanced-proxies-and-certificates) |
| it refused the request (HTTP 401): is it still linked? | the other side unlinked; a clock more than 5 minutes off; or a proxy drops the `Authorization` header |
| its answer isn't signed with the link's key (HTTP …) | a proxy redirects, shows a sign-in page, or drops the `X-MCUI-Signature` header; or this side's clock is off |
| its certificate isn't the one it was linked with, and it can't vouch for it | the other side's certificate changed to one not from a trusted CA: unlink and link again |
| this link code was used already, or has expired | make a new code on the other side |
| hasn't said where it is yet | the code hasn't been used on the other side yet |

### Unlink

On the Disaster recovery page, **Unlink** removes this side's half of a link made from
microcloud-ui, with its group. It's refused while a project is still protected over it.
To take everything down: **Stop protecting** each project on the live side, **Stop being
a standby** on the other, then **Unlink** on both sides. The other MicroCloud's requests
are refused as soon as this side unlinks. A link made with LXD's commands has no Unlink
here: remove it with `lxc cluster link delete`.

## Protect a project

1. On **A**, open the project's page and choose **Protect this project** in its
   **Disaster recovery** section. Choose the linked MicroCloud and how often to copy (not
   sure? every hour), then **Protect**. If it says the project uses the default project's
   profiles or volumes, see [Before you start](#before-you-start): protect a new project
   with its own instead.

   ![Protecting a project: the linked MicroCloud and how often to copy](screenshots/dr-protect.png)
2. On **B**, the Disaster recovery page lists the project under **Waiting to be accepted
   here**. Choose **Accept as a standby**: B makes the project with the same features
   (its own profiles, volumes, networks…) and A's profiles, and sets it to receive copies.
   Limits and restrictions aren't copied: set them on B (the same, or looser). Accepting
   lets A's instances, with A's settings, run on B after a failover. If LXD refuses a
   profile (it uses a network or pool B doesn't have), the finished message says which:
   create what it needs, then copy the profile by hand (`lxc profile show` on A, `lxc
   profile edit` on B: see [the commands](#advanced-set-it-up-with-lxds-commands), step 2).
3. Back on **A**, reopen the project's page. Its Disaster recovery section now says
   *site-b holds it as a standby now* (until then, *Waiting for site-b to accept it…*).
   Choose **Finish: make this the live copy and copy now**.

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
- **critical** when a project is live on both MicroClouds (split brain);
- **info** when a project is live here with nothing copying it.

Each links to the project's page, and project users get their own projects' alerts. See
[alerts](ALERTS.md) for where alerts go.

## Practise a planned move

Try it before you need it. With both MicroClouds up, move `web` to B with nothing lost:

1. On **A**, the project's **Disaster recovery** section: **Stand down here**, with
   **Make a last copy first** ticked. A stops the instances (so nothing is written after
   the copy), makes the last copy, and becomes the standby. If the copy fails, it stops
   there: the instances stay stopped and A stays live, and the message says what to do.
2. On **B**: **Take over here**, with **Start its instances** ticked. B's page can take a
   minute or two to show A as a standby; the take-over asks A itself.
3. Move your traffic to B.

While B is live, nothing copies back to A: [fail back](#fail-back) when you want to return.

## Fail over

When A is lost:

1. **Make sure A is really down, or cut off from your users.** LXD only refuses to
   promote B while B can still reach A and A's project is still the leader. **If the
   link between the sites is down but A is still running, B can take over without
   complaint, and both sides are live ("split brain"):** users write to both, and
   whatever is written on A from then on is lost when you fail back. If A is running but
   must not be used, power it off or stop its instances from its own console first.
2. **Check B.** On B's Disaster recovery page, the project should say **Standby**, with
   all its instances copied. The last good copy you saw on A is how much you'll lose.
3. **On B: Take over here.** The dialog says whether A answers. If A still answers that
   it's live, it refuses unless you tick **Take over anyway** (only if A must not be used).
   **Start its instances** is ticked unless you untick it.

   ![Taking over on the standby: A doesn't answer](screenshots/dr-takeover.png)
4. **Move your traffic:** point DNS, port forwards or load balancers at B's addresses.
   LXD doesn't do that part.

**When A comes back, deal with it before anything else.** LXD on A starts the instances
that were running when it went down, with their old data, and A's project still thinks
it's the leader. A's page then shows **Live on both**, with a critical alert. Keep A away
from your users: on A, **Stand down here**, without a last copy, ticking **Stop instances
at once**. A's replicator can't overwrite B meanwhile: LXD refuses to copy to a project
that's the leader.

## Fail back

Failing back copies B's project over A's. **Anything A wrote after its last good copy,
before it was lost, is overwritten.** If you need any of it, take it off A first (an
[export or backup](WORKFLOWS.md) of the instance). Your services are down from stopping
B until A takes over.

With A a standby again (above), each page shows the steps, and what the other side has
done:

1. On **B**: **Stop for hand-back**. Its instances stop, cleanly, and B stays live, so A
   can copy from it.
2. On **A**: **Copy back from site-b** (it waits until A sees B's instances stopped:
   within a minute).
3. On **B**: **Stand down here**, ticking **site-a has copied back** (it's refused
   without: nothing is copied from B, so standing it down first would lose what was
   written there since it took over).
4. On **A**: **Take over here**, then move your traffic back.

A's replicator copies to B again on its schedule; the page shows the project
**Protected** after the next copy.

### The same with LXD's commands

If a microcloud-ui isn't there to use (the replicator is `to-site-b` when the project was
protected from the page; `lxc replicator list --project web` shows yours):

```
# fail over, on B (add --force to the promotion only if A must not be used)
lxc project promote-replica web
lxc start --all --project web

# fail back: on A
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

Keep this order: LXD refuses the copy back once B is demoted ("Project on the remote
cluster must be in leader mode").

## Advanced: proxies and certificates

**Certificates.** Each microcloud-ui must trust the certificate the other presents at its
`public_url`:

- **Behind a reverse proxy**, that must be a certificate from a CA the other side trusts:
  a public CA such as Let's Encrypt, or your private CA added to the trust store of the
  machine (or, for the container, the image) where that microcloud-ui runs.
- **When microcloud-ui serves https itself** (`tls_cert` set), its own self-signed
  certificate is remembered at linking. A renewed one is accepted when the other side
  confirms it, signed with the link's key.
- Putting a proxy in front later changes the certificate the other side sees: unless
  it's from a trusted CA, unlink and link again.

**Reverse proxies.** Route `/api/replication/peer/` to microcloud-ui with the path,
query and body as sent: no rewrite and no redirect (an http→https or trailing-slash
redirect fails). Pass the `Authorization` request header and the `X-MCUI-Signature`
response header (nginx and Caddy do by default). Exempt the path from anything that
expects a browser: single sign-on (oauth2-proxy, Authelia, Cloudflare Access), basic auth
at the edge, client certificates. If you limit by source address, allow the other site's
outgoing one. The two apps sign every request with the link's key instead.

## Advanced: set it up with LXD's commands

For a link not made from microcloud-ui, or to see what the page does. For such a link the
page shows it and offers **Copy now** and the schedule, but not Protect or Accept, and
can't say which instances are missing on the other side. These examples
call the first MicroCloud **A**, the second **B**, and protect a project `web` that
already exists on A with its instances. Run A's commands in a shell on any member of A,
and B's on any member of B.

1. **Link the two.** Each side puts the other in a group of its own. LXD's own guide gives
   that group the `server admin` permission, so whoever controls one MicroCloud can do
   anything on the other. It needs much less: `can_view` and `operator` on each protected
   project (steps 2 and 3 give them), as microcloud-ui does.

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

   The last line makes the first copy now, instead of waiting for the hour. (The commands under
   [Fail back](#the-same-with-lxds-commands) use `to-site-b`: use `web-hourly`, or yours.) The schedule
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
- **A step that fails part-way says how far it got:** a stand-down whose last copy fails
  leaves the instances stopped and the project still live there (stand down again, or
  without a last copy); a take-over whose instances don't start is still a take-over
  (start them from the Instances page); a copy back that fails can be run again.
- **Long steps behind a proxy:** a stand-down with a last copy takes as long as the copy.
  Behind a proxy with a short timeout the page may say it failed while it carries on: see
  the Operations page and wait. A second step on the same project is refused while one
  runs.
- **A project made with `features.images=false` can't have its settings changed in LXD
  afterwards** (an LXD bug): Stop protecting and Stop being a standby fail on it. Protect
  projects that use LXD's default, `true`.

---

Back to [the docs](README.md)
