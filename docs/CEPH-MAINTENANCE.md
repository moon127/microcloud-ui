# Ceph maintenance (beta)

Ceph maintenance asks Ceph itself what's wrong with your MicroCloud's storage and explains
it in plain words, with what to do. The Ceph page's **Status** tab already shows the
symptoms from Ceph's metrics; its **Health & space** tab asks Ceph, with a key of its own,
for the reasons.

It explains Ceph's warnings, shows what Ceph is doing right now, shows
[where the space goes](#see-where-the-space-goes) and why one disk fills before the
others, and [suggests what to do](#follow-a-suggestion), with the commands. It also
[raises alerts](#get-alerted) the app's other Ceph alerts can't.

**Is it safe?** On its own it only reads: its key can't change anything in Ceph, and the
commands it suggests are for you to run. Only if you give it a
[second key](#let-ceph-maintenance-run-a-suggestion) can cluster admins run a few of them
(moving data between disks, the balancer) from the page, each with an **Undo**.

**Do you need it?** If the Ceph page shows a warning you don't understand, or one disk is
much fuller than the others, yes. With a healthy Ceph it still warns you before a disk
fills.

**It's a beta:** reviewed and tested to the same standard as the rest of microcloud-ui,
but used on fewer real clusters. Its settings and its history carry forward from release
to release. It's off until an admin [turns it on](#turn-it-on). If something looks
wrong, [open an issue](https://github.com/moon127/microcloud-ui/issues) with
microcloud-ui's version (`sudo mcui --version`, or `sudo podman exec mcui mcui --version`
with the container) and what the page said.

![Ceph maintenance explaining a down disk and its degraded data](screenshots/ceph-maintenance-health.png)

## Before you start

- **You're a cluster admin** in microcloud-ui, and can `ssh` to a MicroCloud member and
  use `sudo` there.
- **The server running microcloud-ui** needs Ceph's command line, from Ubuntu's own
  package (the container image already has it):

  ```
  sudo apt install ceph-common
  ```

  It's only the client: it doesn't install or change Ceph itself, and on a MicroCloud
  member it leaves MicroCeph's snap alone.
- **That server must reach the Ceph monitors** on ports 3300 and 6789. On a MicroCloud
  member it does: skip this check. On another machine, try both ports against a
  monitor's address, from the **Monitors** table on the Ceph page's **Status** tab (it
  should say *succeeded* or *open*; if there's no `nc`, `sudo apt install
  netcat-openbsd`):

  ```
  nc -vz 192.0.2.11 3300
  nc -vz 192.0.2.11 6789
  ```
- **Ceph's metrics must be on**: if the Ceph page's **Status** tab shows `HEALTH_OK` or a
  warning, they are. If not, see [Check it's enabled](CEPH-METRICS.md#1-check-its-enabled).
  Ceph maintenance finds the monitors' addresses there, so it needs no Ceph config file.

## Turn it on

On **Settings** (cluster admins), open the **Features (beta)** tab and tick **Ceph
maintenance**. It takes effect at once, with no restart. A **Health & space** tab, marked
*beta*, appears on the **Ceph** page for cluster admins and cluster viewers.

Switched off, there's no tab and it reads nothing from Ceph: see [Turn it off](#turn-it-off).

## Give it a key

Ceph maintenance uses a Ceph key of its own, which can only read. On any MicroCloud member:

```
(umask 077; sudo microceph.ceph auth get-or-create client.mcui mon 'allow r' mgr 'allow command "osd df", allow command "pg stat", allow command "pg ls-by-pool", allow command "balancer status", allow command "osd pool autoscale-status"' > mcui.keyring)
```

`umask 077` keeps the file private from the moment it's made. Check it worked:
`head -1 mcui.keyring` should print `[client.mcui]`. If the command failed, it leaves an
empty `mcui.keyring` behind: delete it (`rm mcui.keyring`) before trying again. If it says
the key exists but the caps don't match, the key was made before with other rights: see
[Update the key's rights](#update-the-keys-rights).

If microcloud-ui runs on this member, go straight to the commands below. If it runs on
another machine, copy the file there, e.g. `scp mcui.keyring you@ui-server:` (then work in
your home folder there), and delete the copy on the member.

Not sure which install you have? If you set it up with `docker compose`, or
`systemctl status mcui` mentions `podman`, it's the container; otherwise it's the bundle.

**With the bundle**, put the key beside the config, readable by the app alone:

```
sudo install -d -o mcui -g mcui -m 700 /etc/mcui/ceph
sudo install -o mcui -g mcui -m 600 mcui.keyring /etc/mcui/ceph/mcui.keyring
rm mcui.keyring
```

**In the container** ([Podman Quadlet or
Compose](DEPLOY.md#9-containers-podman-quadlet-docker-compose)), the app runs as uid 8843
and the host has no `mcui` user, so the key's folder and file belong to that uid instead
(as the LXD certificates do). With the Quadlet, the host's `/etc/mcui` is the container's,
so the commands are as below; with Compose, use `etc-mcui/ceph` (beside `compose.yaml`)
instead of `/etc/mcui/ceph`:

```
sudo install -d -o 8843 -g 8843 -m 700 /etc/mcui/ceph
sudo install -o 8843 -g 8843 -m 600 mcui.keyring /etc/mcui/ceph/mcui.keyring
rm mcui.keyring
```

The same goes for the [second key](#set-up-the-second-key), if you allow actions, and for
the `chown` commands under [When it doesn't connect](#when-it-doesnt-connect): `8843:8843`
in the container where they say `mcui:mcui`.

The app refuses a key that others can read, or a link to some other file. The UI never
sends the key anywhere: not to the page, not in a download, not even to cluster admins.

Who else can read it: anyone with root on that server. If that server is a MicroCloud
member, that includes anyone who can give an instance access to the member's own files
(the same is true of the app's LXD certificate kept there).

**What success looks like:** the **Connection** section at the bottom of the **Health &
space** tab shows four ticks: the command and its version, the key, the monitors, and the
cluster's health and version. Until it does, that section is all the tab shows, with the
steps to set it up.

![The Connection section with its four ticks: what a working setup looks like](screenshots/ceph-maintenance-connection.png)

The key can only read: [what exactly it can read](#what-the-read-only-key-can-read).

## Read Ceph's warnings

The page asks Ceph for its health every 30 seconds. With nothing wrong it says **Ceph
reports nothing wrong**. Otherwise each warning gets a card, the most urgent first
(Ceph's errors, marked **critical**, then data out of reach or at risk, then what can
lead there), with:

- a plain title and **Ceph says:** Ceph's own one-line summary;
- **What it means**, **Why it matters** and **What to do**, with commands to run on a
  member where one helps;
- **Ceph's detail**, the lines Ceph gives (which disks, which pools), and a link to
  Ceph's own page on that check (for Ceph's latest release, which may be newer than
  yours).

A warning this page has no explanation for yet shows Ceph's own words and the link.
Warnings someone muted (`sudo microceph.ceph health mute <CODE>`) are folded away at the
end; to bring one back, on a member: `sudo microceph.ceph health unmute <CODE>`.

**Right now** shows how many disks (OSDs) are up (answering) and in (holding data), how
many monitors are in quorum, any recovery under way (how much data is a copy short, how
fast it's being copied), and Ceph's placement groups (PGs) by state, each state in plain
words. Healthy ones are `active+clean` (sometimes also scrubbing or trimming snapshots,
which is routine); the rest are listed first.

**Not sure where to start?** Read the top card first: the list is ordered so that fixing
it often clears the ones below (a down disk causes the card about data a copy short).
Ceph usually heals itself; when **Right now** shows no recovery and every PG
`active+clean`, you're healthy again.

**The page only reads:** it changes nothing in Ceph. The commands it shows run on a
MicroCloud member with `sudo`, and many of them change the cluster (unset a flag, repair
data, change a pool). Read the whole card, and Ceph's own page for the check, before
running one. Ceph maintenance's own key can't run them.

Ceph's detail lines can name members and their addresses (a monitor that's down, a slow
network link). Everyone with a cluster-wide role sees them, as they see the members on
other pages.

## See where the space goes

**Space and balance**, under the warnings, answers "how much more fits?" and "why is this
one disk so full?". Ceph maintenance asks Ceph for these numbers once a minute.

![Ceph maintenance explaining why one disk fills first](screenshots/ceph-maintenance-space.png)

Ceph calls each disk an OSD; the page names them `osd.0`, `osd.1`… with the member each is
on. The main pool is the one holding most data: on MicroCloud usually `lxd_remote`, where
LXD keeps instances' disks.

The first line says how much of the disks is used, counting every copy (with 3 copies,
1 GiB of data takes 3 GiB of disk), then about how much more data you can write before
the first warning (the first disk reaching nearfull). **Plan with that figure.** It's
far smaller than the free space because the fullest disk reaches its limit first, and a
bigger member's extra space can't be used (below). It's an estimate that assumes new
data spreads the way the current data does. Beside it is Ceph's own figure for what fits
before the first disk is full (the MAX AVAIL column of `sudo microceph.ceph df`); don't
plan on all of it, as past nearfull there's little room left to copy a failed disk's data
back.

Then a card for each thing worth knowing, the most serious on your cluster first.
**critical** means act now, **warning** act soon, **info** is something to know, and a
✓ means that check is fine:

- **The fullest disk**, against the three [fill levels](GLOSSARY.md#storage) Ceph acts
  on: nearfull (a warning), backfillfull (Ceph stops copying data onto it) and full
  (writes to its pools stop), 85%, 90% and 95% unless changed. The card is info close to
  nearfull, a warning from nearfull, and critical from backfillfull: act then, before
  full makes its pools read-only.
- **Bigger members can't use all their space.** With 3 copies on 3 members, every member
  holds one copy of everything, so the smallest member sets the limit and a bigger
  member's extra space stays empty. That's expected, not a fault.
- **A disk holding more than its share**: how full it would be with its member's data
  spread evenly by disk size, and how many of the main pool's placement groups (PGs) it
  carries against its share. Ceph moves data a whole PG at a time, so with big PGs and
  small disks the spread can't be perfect.
- **A failed disk's data**: where it would go once Ceph marks the failed disk out
  (normally after 10 minutes), and whether it fits. On a member with two disks and one
  copy per member, it has to fit on the member's other disk, which often isn't possible.
  With one disk per member there's nowhere on that member to copy it, so the data stays a
  copy short until the disk is back or replaced; that's safe while the other copies are
  fine. If this card is orange, nothing is wrong yet, but a failed disk would need
  replacing quickly: add space or free some before it happens.
- **The balancer**, Ceph's tool that evens out the disks: whether it's on, what it says,
  and why it may report nothing to do while a disk is still over its share.

Further down, after the suggestions, the **Disks** table shows every disk by member: size,
how full it is, how full it would be with an even spread, the main pool's PGs on it
against its share, and what its failure would mean (*osd.4 at 88%*: its data fits, and
leaves that disk the fullest of those taking it; *doesn't fit*: see the card; *stays a
copy short*: no other disk on its member can take it). A disk showing *reweight* below 1
has been told to take less than its size suggests; someone set that by hand. **Pools**
shows each pool's data, the space its copies take on the disks, what Ceph says still
fits, and its PGs.

These are numbers to plan with. To act on them:

- **Free space:** delete instances, snapshots, volumes or images you no longer need.
  Files deleted inside an instance free Ceph's space only once its disk is trimmed (e.g.
  `sudo fstrim -av` inside it).
- **Add a disk**, on the smallest member first when the members differ in size:
  `sudo microceph disk add /dev/sdX` on that member. Ceph then moves data onto it for a
  while.
- **Changing weights or PG counts:** ask first in [MicroCeph's chat
  room](https://matrix.to/#/#ubuntu-ceph:matrix.org). Done wrong, it moves a lot of data
  at once.

To see the same numbers yourself, on a member: `sudo microceph.ceph df detail` (pools and
what fits), `sudo microceph.ceph osd df tree` (each disk, its PGs and how full it is),
`sudo microceph.ceph balancer status` and `sudo microceph.ceph osd pool autoscale-status`.

## Follow a suggestion

Under the space cards, **Suggestions** lists what would help, one step at a time, each
with the commands to run on a MicroCloud member. Ceph maintenance doesn't run them unless
you [allow it](#let-ceph-maintenance-run-a-suggestion): its key can only read. While the
balancer can still do more, the suggestion is about the balancer; moving data by hand
comes only once it can't.

![Suggestions as a cluster viewer sees them: commands to copy (cluster admins also get Run it from here… once actions are allowed)](screenshots/ceph-maintenance-suggest.png)

Each suggestion says why, what it changes (with an estimate of how full the disks end
up), what to check first, the commands with a **Copy** button, and under **Undo** the
commands that put things back, where there are any. Copying needs the page on https (or
on the machine itself); otherwise select the text. Nothing runs when you paste: press
Enter yourself.

The balancer suggestions are steps, in order. The last two (room for a failed disk, the
spare space) are separate, longer-term options: pick what suits you.

The suggestions you may see:

- **Turn the balancer on**, or **let it even out the disks more closely** (its
  [tolerance](GLOSSARY.md#storage), `upmap_max_deviation`, down to 1 PG): tried before
  anything by hand. Its check before you start asks whether the cluster still allows
  clients older than *luminous*: if it does, see
  [Clients older than luminous](#clients-older-than-luminous) first.
- **Turn the balancer off, to move PGs by hand.** With the balancer on, it removes
  hand-made moves it disagrees with, usually within a minute. Only when it says it has
  nothing more it can do does the page suggest turning it off
  (`sudo microceph.ceph balancer off`). It stays off for every pool, across restarts,
  until you turn it on, and Ceph shows no warning meanwhile (the space section's balancer
  card says it's off). Turn it on again when the disks change, e.g. after adding one; it
  may then undo hand-made moves.
- **Move some of a pool's placement groups (PGs) to the other disk on a member.** When one
  disk on a member is much fuller than the other disk there, and the balancer can't fix it
  (common when your members differ in size), the page picks a few PGs to move from the
  fuller disk to the emptier one. They stay on the same member, so every member still
  holds a copy. Each line is `sudo microceph.ceph osd pg-upmap-items <pg> <from> <to>`:
  for example `… 1.0 2 9` moves PG `1.0`'s copy from `osd.2` to `osd.9` (the disks' numbers,
  as in the **Disks** table). Each line replaces any moves already set on that PG, so the
  command includes them, and the undo restores them as they were when the page loaded.
- **Make room for a failed disk:** how much data to free, or how big a disk to add to each
  member, so a failed disk's data would fit on its member's other disks. Nothing is wrong
  now; it's about being ready.
- **Use the bigger member's spare space:** how much to add to the smaller members. A disk
  big enough for this and the suggestion above covers both.

To add a disk, find it on that member with `sudo microceph disk list` (the ones it can
use) and `lsblk` (which is which), prefer its `/dev/disk/by-id/…` name (`sdX` names can
change after a reboot), and replace `/dev/sdX` in the command. Everything on that disk is
lost. Ceph then moves data onto it for a while.

### Before you run a move

Reload the page so the commands match the cluster as it is now (don't keep them for
later), and make sure **Right now** shows every PG active+clean and nothing recovering
(`sudo microceph.ceph pg stat`). The page suggests no moves while a disk is down or a
pool's PG count is changing. Pasting all the lines at once is fine, as Ceph limits how
much it copies at a time; to go slower, run one, wait for every PG to be active+clean
again, then run the next.

### What happens next

Each line returns at once; Ceph then copies that PG in the background, from minutes to
hours depending on its size, the disks and the network. Your instances keep working, if a
little slower on busy disks. Ceph keeps the old copy in use until the new one is
complete, so your data never has a copy fewer while it moves. `sudo microceph.ceph -s`
shows the progress: PGs *remapped* and *backfilling*, and objects *misplaced*. It's done
when every PG is active+clean again; this page then shows the disks nearer each other.

To back out, even halfway, run the **Undo** lines: Ceph cancels the moves and the PGs go
back where they were. Undoing a move that has finished copies the data back, which takes
as long as the move did; undoing a setting (the balancer, its tolerance) changes only the
setting, and data already moved stays. If a new warning appears while it's copying, stop
running further lines.

## Get alerted

With Ceph maintenance on, these join the app's [alerts](ALERTS.md): the bell, the banner,
the Alerts page and any channels you send alerts to (chat, email and the rest). They
cover what the app's other Ceph alerts can't see. Each is listed by the title you'll see:

- **"osd.N on <member> is 91.0% full"**: a disk at or past
  [backfillfull](GLOSSARY.md#storage) (90% by default). **Critical**: act now. Ceph no
  longer copies data onto that disk, and at full (95%) writes to its pools stop. Free
  space (delete snapshots, instances or images you don't need) or add a disk, then see
  [the suggestions](#follow-a-suggestion). Ceph's own `OSD_BACKFILLFULL` arrives too, as a
  warning, for the same disk: this is the one to go by.
- **"About N GiB more data before osd.N reaches nearfull"**: less than 5% of what's in
  the [main pool](#see-where-the-space-goes) still fits before Ceph's first warning. A
  warning: plan now (free space, add a disk, or follow a suggestion). Once a disk reaches
  nearfull, Ceph's own `OSD_NEARFULL` takes over.
- **"The balancer has been off for N days"**: a week or more after Ceph maintenance turned
  the [balancer](GLOSSARY.md#storage) off to move placement groups by hand. A warning:
  while it's off, nothing evens out the disks as data grows. When the moves no longer
  matter (say, after adding a disk), undo *Turn the balancer off* under **Actions**.
- **"Ceph maintenance can't read Ceph"**: for 10 minutes or more. A warning that names the
  reason (its key, what the key may do, or the monitors): see
  [When it doesn't connect](#when-it-doesnt-connect). Until it reads again, its other
  alerts stay as they were: they don't clear, and new problems don't raise new ones.
- **"A Ceph maintenance action stopped partway: …"** (or its undo): some of its commands
  ran, then one failed. A warning. Undo it from **Actions** and the alert clears. If you
  finish it by hand instead, acknowledge it: that hides it (and lets you switch Ceph
  maintenance off); it clears once another action has run.

Each links to its part of the Health & space tab, and clears by itself when the reason goes,
a little past its line, so a disk sitting at 90% doesn't raise and clear it again and
again. Their limits are fixed. They're all under one rule on **Settings → Alerts**,
*Ceph maintenance* (`ceph_maintenance`): switch it off there to mute them, or name it in a
channel's filters to send them to that channel only. To raise them, Ceph maintenance
reads Ceph once a minute while it's on, whether or not anyone has the page open.

## When it doesn't connect

| The page says | What to do |
|---|---|
| ``no `ceph` command on this server: install ceph-common`` | `sudo apt install ceph-common` on the server running microcloud-ui |
| `no key at /etc/mcui/ceph/mcui.keyring` | Make and copy the key (above) |
| `the keyring has no [client.<name>] section` | The file is empty or isn't a keyring: make the key again (`head -1` should print `[client.mcui]`) and copy it again |
| `… isn't a plain file (a link or a folder)` | Put the key file itself there, not a link to it |
| `cannot read key file … Permission denied` | The folder or file isn't the app's: `sudo chown -R mcui:mcui /etc/mcui/ceph` |
| `… is accessible by group/other … chmod 600` | `sudo chmod 600 /etc/mcui/ceph/mcui.keyring` |
| `the monitors' addresses aren't known yet` | Turn Ceph's metrics on, or wait a minute after starting |
| `Error EACCES: access denied` | The key lacks a right Ceph maintenance needs (a newer version may read something more): see [Update the key's rights](#update-the-keys-rights) (the key itself stays the same) |
| `couldn't reach the Ceph monitors` | The server can't reach them: check ports 3300 and 6789 ([Before you start](#before-you-start)) |
| `couldn't reach the Ceph monitors` with Compose, though `nc` works on the host | The container's network MTU: see the note at the end of `compose.yaml` (`deploy/container/compose.yaml`) |
| **Actions** says *Off* after you copied the second key | It must be `/etc/mcui/ceph/mcui-act.keyring`, owned by `mcui`, mode 600: `sudo chown mcui:mcui /etc/mcui/ceph/mcui-act.keyring && sudo chmod 600 /etc/mcui/ceph/mcui-act.keyring`; the page says what's wrong with it |
| `Error EACCES` when you run an action | The second key lacks a right: make it again with the command under [Set up the second key](#set-up-the-second-key) (or `auth caps client.mcui-act …` with the same rights) |

## Let Ceph maintenance run a suggestion

Off unless you allow it: by default the page only shows commands. To let cluster admins
run the balancer suggestions and the moves from the page, give Ceph maintenance a second
key, which can read like the first and change only those things: move placement groups,
turn the balancer on or off and set its mode, set its tolerance
(`upmap_max_deviation`), and set or unset `noout` on a member's disks, for
[that member's maintenance](WORKFLOWS.md#take-a-member-down-for-maintenance). Ceph refuses
it anything else, such as taking a disk out, changing a pool, setting any other flag,
other settings or listing keys.

**Should you?** Running from the page does exactly what pasting the commands does, plus
the checks below before it starts and a one-click **Undo**. If you're at ease at a shell
on a member, you don't need it. **Not sure? Leave it off** and copy the commands: you
can add the key any time.

**What the key could do in the wrong hands:** anyone holding it could move a lot of data,
enough to fill a disk to *full*, which stops writes to its pools, or leave the balancer
off without a warning, or set `noout` on any or every member's disks, so disks that die
there aren't replaced by copies elsewhere until someone unsets it (Ceph warns while it's
set). They couldn't delete data, take a disk out or change a pool. Ceph
maintenance itself moves only the placement groups it suggests, within one member, and
only when the cluster is calm. Keep the file as private as the first key: readable only
by the app (and root on that server).

### Set up the second key

You need the first key in place ([Give it a key](#give-it-a-key)): Ceph maintenance still
reads with it. On any member, make the second one:

```
(umask 077; sudo microceph.ceph auth get-or-create client.mcui-act mon 'allow r, allow command "osd pg-upmap-items", allow command "osd rm-pg-upmap-items", allow command "config set" with who=mgr name=mgr/balancer/upmap_max_deviation, allow command "config rm" with who=mgr name=mgr/balancer/upmap_max_deviation, allow command "osd set-group" with flags=noout, allow command "osd unset-group" with flags=noout' mgr 'allow command "osd df", allow command "pg stat", allow command "pg ls-by-pool", allow command "balancer status", allow command "osd pool autoscale-status", allow command "balancer on", allow command "balancer off", allow command "balancer mode"' > mcui-act.keyring)
```

Check it worked: `head -1 mcui-act.keyring` should print `[client.mcui-act]`. If the
command failed, delete the empty file (`rm mcui-act.keyring`) before trying again.

If microcloud-ui runs on another machine, copy the file there (e.g.
`scp mcui-act.keyring you@ui-server:`) and delete it on the member. On the server running
microcloud-ui, put it beside the first key, with exactly this name, readable by the app
alone:

```
sudo install -o mcui -g mcui -m 600 mcui-act.keyring /etc/mcui/ceph/mcui-act.keyring
# in the container: -o 8843 -g 8843 instead (and etc-mcui/ceph with Compose)
rm mcui-act.keyring
```

No restart: the **Actions** part of the page, under the suggestions, then says *On*, and
the suggestions Ceph maintenance can run get a **Run it from here…** button (adding a disk
stays yours to do). Only cluster admins see **Actions** and the button; cluster viewers
still see the suggestions, and the audit log (**Audit**) shows every action.

![Ceph maintenance's actions, with one to undo](screenshots/ceph-maintenance-actions.png)

### What happens when you press Run

The page shows the exact commands and asks you to confirm. Ceph maintenance then runs them
only if, at that moment:

- a fresh look at the cluster still gives the same suggestion, with exactly the commands
  and undo you confirmed (the page sends which suggestion, never the commands); if
  anything has changed, it runs nothing and asks you to reload;
- every placement group is [active+clean](GLOSSARY.md#storage) (scrubbing is fine), every
  disk is up and in, and none is at or past [backfillfull](GLOSSARY.md#storage);
- the last action or undo was more than 30 seconds ago, so Ceph's state has caught up;
- for moves, the balancer is off (it would remove them).

Otherwise it says why and runs nothing. If a disk is already past backfillfull, Ceph
maintenance won't run anything: free space or add a disk first (the commands are still
there to run by hand if you know why). After a move runs, the data moves in the background
just as in [What happens next](#what-happens-next); the page catches up by itself.

If Ceph refuses a line, the rest don't run and the action shows *stopped*; the lines that
did run stay, and **Undo** puts them back.

### Undo, and what's kept

Each action is kept in the app's database (under `/var/lib/mcui`) with its undo, listed
under **Actions** (the last 20) with who ran it and what Ceph answered, and written to the
audit log. **Undo** runs its undo commands, without those checks, so you can back out
halfway through a move. It puts things back as they were when the action ran, so only the
newest action can be undone, newest first. For a move that stopped partway, it undoes only
the moves that ran. Undoing a finished move copies the data back.

While the balancer is off because Ceph maintenance turned it off, the page doesn't suggest
turning it on, since that could reverse your moves. Leave it off while you want the moves
to stay; when the disks change (e.g. you add one), undo the moves you no longer need and
then **Undo** *Turn the balancer off*; the balancer may move some PGs back.

Ceph maintenance knows only the actions it ran itself. Commands run by hand, or by another
microcloud-ui on the same cluster, aren't in its list: it checks the cluster before each
run, but it won't stop someone else changing the same thing at the same time.

## Turn it off

### Turn actions off only

1. First **Undo** anything you want put back, above all *Turn the balancer off*: without
   the key there's no Undo, and the balancer stays off until you run
   `sudo microceph.ceph balancer on`.
2. On the server running microcloud-ui: `sudo rm /etc/mcui/ceph/mcui-act.keyring` (with
   Compose: `etc-mcui/ceph/mcui-act.keyring` beside `compose.yaml`). **Actions** then
   says *Off* and the Run buttons go. No restart needed.
3. So the key works nowhere, remove it from Ceph, on any member:
   `sudo microceph.ceph auth rm client.mcui-act`.

### Turn it off completely

Untick **Ceph maintenance** on **Settings → Features (beta)**. The tab goes, and it stops
reading Ceph and raising its alerts; its history is kept for when you turn it on again.

While actions are allowed, **Settings → Features (beta)** won't switch it off, and says
why, if it has turned Ceph's balancer off or an action stopped partway: switched off,
you'd lose the **Undo** for it. Undo that first under **Actions**, or finish a stopped
action by hand and acknowledge its alert.

To take the read-only key away too, on a member: `sudo microceph.ceph auth rm client.mcui`,
and delete `/etc/mcui/ceph/mcui.keyring` on the server running microcloud-ui.

## Advanced

### What the read-only key can read

It can read the cluster's state and its settings (`ceph config dump`), which can include
addresses and module settings, so treat the key as you would any read access to Ceph. Its
manager rights list the five commands it reads, one by one: the shorter `mgr 'allow r'`
would also let it start Ceph's balancer, which moves data between disks, not something a
read-only key should do. With these rights Ceph refuses changes: reweighting an OSD,
muting a warning, changing a setting and running a balancer plan were all refused in
testing. Nor can it read the secrets in Ceph's key store (`ceph config-key`) or other
keys.

### Update the key's rights

If the page says `Error EACCES` (a newer version reads something Ceph hasn't allowed the
key yet), or making the key said its caps don't match, give it the current rights, on a
member. The key itself stays the same: nothing to copy again or restart.

```
sudo microceph.ceph auth caps client.mcui mon 'allow r' mgr 'allow command "osd df", allow command "pg stat", allow command "pg ls-by-pool", allow command "balancer status", allow command "osd pool autoscale-status"'
```

The **Connection** section shows four ticks again.

If a member's page says *The actions' key can't set noout yet*, update the second key's
rights the same way:

```
sudo microceph.ceph auth caps client.mcui-act mon 'allow r, allow command "osd pg-upmap-items", allow command "osd rm-pg-upmap-items", allow command "config set" with who=mgr name=mgr/balancer/upmap_max_deviation, allow command "config rm" with who=mgr name=mgr/balancer/upmap_max_deviation, allow command "osd set-group" with flags=noout, allow command "osd unset-group" with flags=noout' mgr 'allow command "osd df", allow command "pg stat", allow command "pg ls-by-pool", allow command "balancer status", allow command "osd pool autoscale-status", allow command "balancer on", allow command "balancer off", allow command "balancer mode"'
```

### Clients older than luminous

Moving PGs, by the balancer or by hand, needs every client to be at least Ceph's
*luminous* release. If `sudo microceph.ceph osd dump | grep require_min_compat_client`
says older than luminous, `sudo microceph.ceph features` shows whether any older clients
are connected. If none are, `sudo microceph.ceph osd set-require-min-compat-client
luminous`; otherwise ask first in [MicroCeph's chat
room](https://matrix.to/#/#ubuntu-ceph:matrix.org).

## Limits

- Tested with `ceph-common` from Ubuntu 24.04 and 26.04, against MicroCloud's Ceph; older
  clients, such as Ubuntu 22.04's, are untested.
- It knows only the actions it ran itself: run actions from one microcloud-ui only
  ([Undo, and what's kept](#undo-and-whats-kept)).
- Its alerts' limits are fixed ([Get alerted](#get-alerted)).
- It reads the Ceph of the MicroCloud this microcloud-ui manages, and no other.
- **Copy** needs the page on https, or on the machine itself.

---

Back to [the docs](README.md)
