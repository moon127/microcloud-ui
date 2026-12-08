# Ceph care (experimental)

Ceph care shows Ceph's own view of your MicroCloud's storage: what its warnings mean,
where the space goes and why one disk fills before the others, and what to do about it.
The Ceph page already shows the symptoms from Ceph's metrics; Ceph care asks Ceph itself,
with a key of its own, for the reasons.

**It's experimental:** switched off unless you turn it on, and it may change or be removed.
**What it does today:** it connects to Ceph and shows that it can, nothing more yet.
Explaining warnings, capacity and balance, suggestions and, if you allow it, actions come
next.

![Ceph care's connection check](../screenshots/cephcare-connection.png)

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

**What success looks like:** the **Connection** section on the Ceph care page shows four
ticks: the command and its version, the key, the monitors, and the cluster's health
and version.

**What the read-only key can do:** read the cluster's state and its settings (`ceph
config dump`), which can include addresses and module settings, so treat the key as
you would any read access to Ceph. It can't change anything: Ceph refuses every command
that would (tried on a test cluster: reweighting an OSD, muting a warning, changing a
setting). Nor can it read the secrets in Ceph's key store (`ceph config-key`, also tried
on a test cluster), or other keys.

To take the key away again, on a member: `sudo microceph.ceph auth rm client.mcui`.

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
