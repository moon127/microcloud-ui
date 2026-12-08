# Ceph care (experimental)

Ceph care shows Ceph's own view of your MicroCloud's storage: what its warnings mean,
where the space goes and why one disk fills before the others, and what to do about it.
The Ceph page already shows the symptoms from Ceph's metrics; Ceph care asks Ceph itself,
with a key of its own, for the reasons.

**It's experimental:** switched off unless you turn it on, and it may change or be removed.
So far it connects to Ceph and shows that it can. Explaining warnings, capacity and
balance, suggestions and, if you allow it, actions come next.

![Ceph care's connection check](../screenshots/cephcare-connection.png)

## Before you start

- **The server running microcloud-ui** needs Ceph's command line, from Ubuntu's own
  package:

  ```
  sudo apt install ceph-common
  ```

  The container image doesn't include it yet: use the [Ubuntu bundle](../DEPLOY.md) to
  try Ceph care.
- **That server must reach the Ceph monitors** on ports 3300 and 6789. On a MicroCloud
  member it does. Elsewhere, check with `nc -vz <member address> 3300`.
- **Ceph's metrics must be on** ([Ceph metrics](../CEPH-METRICS.md)): Ceph care finds the
  monitors' addresses there, so it needs no Ceph config file.

## Turn it on

In `/etc/mcui/config.toml`, then restart (`sudo systemctl restart mcui`):

```toml
[experimental]
features = ["cephcare"]
```

**Ceph care** appears in the menu, marked *experimental*, for anyone with a cluster-wide
role.

## Give it a key

Ceph care uses a Ceph key of its own, which can only read. On any MicroCloud member
(`umask 077` keeps the file private from the start):

```
(umask 077; sudo microceph.ceph auth get-or-create client.mcui mon 'allow r' mgr 'allow r' > mcui.keyring)
```

Copy `mcui.keyring` to the server running microcloud-ui (if that's another machine), and
put it beside the config, readable by the app alone:

```
sudo install -d -o mcui -g mcui -m 700 /etc/mcui/ceph
sudo install -o mcui -g mcui -m 600 mcui.keyring /etc/mcui/ceph/mcui.keyring
rm mcui.keyring
```

The app refuses a key that others can read, or a link to some other file. The UI never
sends the key anywhere: not to the page, not in a download. (Anyone who can read files on
that server can, so if it's a MicroCloud member, so can anyone who can give an instance
access to the member's files; that's as true of the app's LXD certificate.)

**What success looks like:** the **Connection** section on the Ceph care page shows four
ticks: the command and its version, the key, the monitors, and the cluster's health
and version.

**What the read-only key can do:** read the cluster's state and its settings (`ceph
config dump`). It can't change anything: Ceph refuses every command that would (tried on
a test cluster: reweighting an OSD, muting a warning, changing a setting). Nor can it read
the secrets in Ceph's key store (`ceph config-key`), or other keys.

To take the key away again, on a member: `sudo microceph.ceph auth rm client.mcui`.

## When it doesn't connect

| The page says | What to do |
|---|---|
| `no ceph command on this server` | `sudo apt install ceph-common` on the server running microcloud-ui |
| `no key at /etc/mcui/ceph/mcui.keyring` | Make and copy the key (above) |
| `cannot read key file … Permission denied` | The folder isn't the app's: `sudo chown mcui:mcui /etc/mcui/ceph` |
| `… is accessible by group/other … chmod 600` | `sudo chmod 600 /etc/mcui/ceph/mcui.keyring` |
| `the monitors' addresses aren't known yet` | Turn Ceph's metrics on, or wait a minute after starting |
| `Error EACCES: access denied` | The key was made without `mon 'allow r' mgr 'allow r'`: make it again |
| `couldn't reach the Ceph monitors` | The server can't reach them: check ports 3300 and 6789 |

## Limits

- Ubuntu 24.04's `ceph-common` is Ceph 19 (Squid). It works with MicroCloud's Ceph 20
  (Tentacle); Ubuntu 26.04's is Ceph 20 itself.
- The container image doesn't include `ceph-common` yet.

## For developers

Ceph care runs `ceph` locally. On a machine without it (a Mac), point the app at a small
Ubuntu VM that has it, with [Lima](https://lima-vm.io), sharing only the key's folder:

```
brew install lima
limactl start --name=ceph --set '.mounts=[{"location":"~/.config/mcui/ceph"}]' template://ubuntu-lts
limactl shell ceph sudo apt-get install -y ceph-common
MCUI_CEPH_COMMAND="limactl shell --workdir / ceph ceph" make serve
```

Put the key at `~/.config/mcui/ceph/mcui.keyring` (`chmod 600`). `MCUI_CEPH_COMMAND` is
an environment variable on purpose, never a setting: a command line editable in the UI
would run anything on the server.

---

Back to [the docs](../README.md)
