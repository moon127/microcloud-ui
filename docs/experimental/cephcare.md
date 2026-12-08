# Ceph care (experimental)

Ceph care asks Ceph itself what's wrong with your MicroCloud's storage and explains it in
plain words, with what to do. The Ceph page already shows the symptoms from Ceph's
metrics; Ceph care asks Ceph, with a key of its own, for the reasons.

**It's experimental:** switched off unless you turn it on, and it may change or be removed.
**What it does today:** it explains Ceph's warnings, shows what Ceph is doing right now,
and shows where the space goes and why one disk fills before the others. Suggestions and,
if you allow it, actions come next.

![Ceph care explaining a down disk and its degraded data](../screenshots/cephcare-health.png)

## Before you start

- **The server running microcloud-ui** needs Ceph's command line, from Ubuntu's own
  package:

  ```
  sudo apt install ceph-common
  ```

  It's only the client: it doesn't install or change Ceph itself, and on a MicroCloud
  member it leaves MicroCeph's snap alone. The container image doesn't include it yet:
  use the [Ubuntu bundle](../DEPLOY.md) to try Ceph care.
- **That server must reach the Ceph monitors** on ports 3300 and 6789. On a MicroCloud
  member it does. On another machine, try both ports against a member's address (it
  should say *succeeded* or *open*):

  ```
  nc -vz 192.0.2.11 3300
  nc -vz 192.0.2.11 6789
  ```
- **Ceph's metrics must be on** ([Ceph metrics](../CEPH-METRICS.md)): Ceph care finds the
  monitors' addresses there, so it needs no Ceph config file.

## Turn it on

In `/etc/mcui/config.toml`, then restart (`sudo systemctl restart mcui`):

```toml
[experimental]
features = ["cephcare"]
```

If there's already an `[experimental]` section, add `"cephcare"` to its `features` list
rather than writing a second one.

**Ceph care** appears in the menu, marked *experimental*, for anyone with a cluster-wide
role, viewers included.

## Give it a key

Ceph care uses a Ceph key of its own, which can only read. On any MicroCloud member:

```
(umask 077; sudo microceph.ceph auth get-or-create client.mcui mon 'allow r' mgr 'allow r' > mcui.keyring)
```

`umask 077` keeps the file private from the moment it's made. Check it worked:
`head -1 mcui.keyring` should print `[client.mcui]`. If the command failed, it leaves an
empty `mcui.keyring` behind: delete it (`rm mcui.keyring`) before trying again. If it says
the key exists but the caps don't match, the key was made before with other rights: see
`Error EACCES` under [When it doesn't connect](#when-it-doesnt-connect).

If microcloud-ui runs on another machine, copy the file there, e.g.
`scp mcui.keyring you@ui-server:` (then work in your home folder there), and delete the
copy on the member. On the server running microcloud-ui, put it beside the config,
readable by the app alone:

```
sudo install -d -o mcui -g mcui -m 700 /etc/mcui/ceph
sudo install -o mcui -g mcui -m 600 mcui.keyring /etc/mcui/ceph/mcui.keyring
rm mcui.keyring
```

The app refuses a key that others can read, or a link to some other file. The UI never
sends the key anywhere: not to the page, not in a download, not even to cluster admins.

Who else can read it: anyone with root on that server. If that server is a MicroCloud
member, that includes anyone who can give an instance access to the member's own files
(the same is true of the app's LXD certificate kept there).

**What success looks like:** the **Connection** section at the bottom of the Ceph care
page shows four ticks: the command and its version, the key, the monitors, and the
cluster's health and version. Until it does, that section is all the page shows, with the
steps to set it up.

![Ceph care's Right now section and its connection check](../screenshots/cephcare-connection.png)

**What the read-only key can do:** read the cluster's state and its settings (`ceph
config dump`), which can include addresses and module settings, so treat the key as
you would any read access to Ceph. It can't change anything: Ceph refuses every command
that would (tried on a test cluster: reweighting an OSD, muting a warning, changing a
setting). Nor can it read the secrets in Ceph's key store (`ceph config-key`, also tried
on a test cluster), or other keys.

To take the key away again, on a member: `sudo microceph.ceph auth rm client.mcui`.

## Read Ceph's warnings

The page asks Ceph for its health every 30 seconds. With nothing wrong it says **Ceph
reports nothing wrong**. Otherwise each warning gets a card, the most urgent first
(errors, then data out of reach or at risk, then what can lead there), with:

- a plain title and **Ceph says:** Ceph's own one-line summary;
- **What it means**, **Why it matters** and **What to do**, with commands to run on a
  member where one helps;
- **Ceph's detail**, the lines Ceph gives (which disks, which pools), and a link to
  Ceph's own page on that check (for Ceph's latest release, which may be newer than
  yours).

A warning this page has no explanation for yet shows Ceph's own words and the link.
Warnings someone muted (`sudo microceph.ceph health mute <CODE>`) are folded away at the
end; to bring one back, on a member: `sudo microceph.ceph health unmute <CODE>`.

**Right now** shows how many disks (OSDs) are up (answering) and in (holding data), how many monitors are in
quorum, any recovery under way (how much data is a copy short, how fast it's being
copied), and Ceph's placement groups (PGs) by state, each state in plain words. Healthy
ones are `active+clean` (sometimes also scrubbing or trimming snapshots, which is
routine); the rest are listed first.

**Not sure where to start?** Read the top card first: the list is ordered so that fixing
it often clears the ones below (a down disk causes the card about data a copy short).
Ceph usually heals itself; when **Right now** shows no recovery and every PG
`active+clean`, you're healthy again.

**The page only reads:** it changes nothing in Ceph. The commands it shows run on a
MicroCloud member with `sudo`, and many of them change the cluster (unset a flag, repair
data, change a pool). Read the whole card, and Ceph's own page for the check, before
running one. Ceph care's own key can't run them.

Ceph's detail lines can name members and their addresses (a monitor that's down, a slow
network link). Everyone with a cluster-wide role sees them, as they see the members on
other pages.

## See where the space goes

**Space and balance**, under the warnings, answers "how much more fits?" and "why is this
one disk so full?". It's read once a minute.

![Ceph care explaining why one disk fills first](../screenshots/cephcare-space.png)

The first line says how much of the disks is used, which pool uses most of it, and about
how much more data fits before the first warning (the first disk reaching nearfull),
beside Ceph's own figure for what fits before a disk is full. Ceph's figure is the one
Ceph acts on; the first-warning figure is an estimate from how the data is spread now.

Then a card for each thing worth knowing, the most serious first:

- **The fullest disk**, against the three ratios Ceph acts on: nearfull (a warning,
  85%), backfillfull (Ceph stops copying data onto it, 90%) and full (writes stop, 95%).
- **Bigger members can't use all their space.** With 3 copies on 3 members, every member
  holds one copy of everything, so the smallest member sets the limit and a bigger
  member's extra space stays empty. That's expected, not a fault.
- **A disk holding more than its share**: how full it would be with the data spread
  evenly by size, and how many of the main pool's placement groups (PGs) it carries
  against its share. Ceph moves data a whole PG at a time, so with big PGs and small
  disks the spread can't be perfect.
- **A failed disk's data**: where it would go once Ceph marks the failed disk out (after
  10 minutes), and whether it fits. On a member with two disks and one copy per member,
  it has to fit on the member's other disk, which often isn't possible.
- **The balancer**, Ceph's tool that evens out the disks: whether it's on, what it says,
  and why it may report nothing to do while a disk is still over its share.

The **Disks** table shows every disk by member: size, how full it is, how full it would
be with an even spread, the main pool's PGs on it against its share, and what its failure
would mean. **Pools** shows each pool's data, the space its copies take on the disks,
what Ceph says still fits, and its PGs.

These are numbers to plan with. To act on them: free space, add a disk (to a smaller
member first, when the members differ in size), or ask on MicroCeph's forum before
changing weights or PG counts. Each of those moves data around.

## When it doesn't connect

| The page says | What to do |
|---|---|
| `no ceph command on this server` | `sudo apt install ceph-common` on the server running microcloud-ui |
| `no key at /etc/mcui/ceph/mcui.keyring` | Make and copy the key (above) |
| `cannot read key file … Permission denied` | The folder or file isn't the app's: `sudo chown -R mcui:mcui /etc/mcui/ceph` |
| `… is accessible by group/other … chmod 600` | `sudo chmod 600 /etc/mcui/ceph/mcui.keyring` |
| `the monitors' addresses aren't known yet` | Turn Ceph's metrics on, or wait a minute after starting |
| `Error EACCES: access denied` | The key lacks read rights. On a member: `sudo microceph.ceph auth caps client.mcui mon 'allow r' mgr 'allow r'` (the key itself stays the same) |
| `couldn't reach the Ceph monitors` | The server can't reach them: check ports 3300 and 6789 (above) |

## Limits

- Works with `ceph-common` from Ubuntu 24.04 and 26.04, against MicroCloud's Ceph.
- The container image doesn't include `ceph-common` yet.

---

Back to [the docs](../README.md)
