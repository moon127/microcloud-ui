# Getting started

From nothing to signed in and looking at your MicroCloud, in about half an hour. You'll
use a terminal (over SSH) on two machines: the one you install microcloud-ui on, and one
of your MicroCloud's machines. For more detail at any step, see
[running it in production](DEPLOY.md). Words you don't know: [glossary](GLOSSARY.md).

## What you need

- **A working MicroCloud,** version 3.4 LTS or 2.x. If you haven't one yet, follow
  [MicroCloud's
  tutorial](https://documentation.ubuntu.com/microcloud/latest/microcloud/tutorial/get_started/)
  first.
- **SSH access to one of its machines (a *member*)**, where you can run `lxc` with `sudo`
  (or as a member of the `lxd` group). You'll run a few commands there once.
- **An Ubuntu 26.04 or 24.04 machine to install microcloud-ui on.** The simplest is one of
  the members themselves. A small VM or computer beside them works too, and keeps working
  when a member is down: [where to run it](DEPLOY.md#1-where-to-run-it) compares the
  options. It must reach every member on port **8443** (LXD's port).
- Your browser will reach microcloud-ui on port **8843** (microcloud-ui's own port; not
  the same as LXD's 8443).

> **Worth knowing first:** microcloud-ui talks to LXD with one certificate that has full
> admin rights, and checks its own users' rights itself. Whoever controls the machine it
> runs on controls your MicroCloud, so protect it as you would the members.
> [Why, and what follows from it](USERS.md#read-this-before-deploying-one-admin-connection-to-lxd).

## 1. Install it

Choose the Ubuntu bundle or the container image. Both serve HTTPS on port 8843, keep their
settings in `/etc/mcui`, and can run on a member.

### The Ubuntu bundle (a systemd service)

On the release page, pick the bundle that matches your machine: `py3.14` for Ubuntu 26.04
or `py3.12` for 24.04, and `x86_64` for most PCs and servers or `aarch64` for ARM (check
with `uname -m`). For example, for 24.04 on x86_64:

```bash
VERSION=0.6.3      # the version on the latest release page
curl -fLO "https://github.com/moon127/microcloud-ui/releases/download/v$VERSION/mcui-$VERSION-py3.12-x86_64.tar.gz"
curl -fLO "https://github.com/moon127/microcloud-ui/releases/download/v$VERSION/SHA256SUMS"
sha256sum -c SHA256SUMS --ignore-missing          # should say: OK (a damaged download fails)
sudo apt install python3-venv openssl
tar xzf "mcui-$VERSION-py3.12-x86_64.tar.gz" && cd "mcui-$VERSION-py3.12-x86_64"
sudo ./install.sh
```

It finishes by checking the service is running. It creates a user `mcui`, which the steps
below use.

### The container image (Podman)

Use Podman on a member. **Don't install Docker on a member:** it changes the firewall in a
way that breaks LXD's networking. Docker is fine on a separate machine
([Docker and Compose](DEPLOY.md#93-docker-and-compose-not-on-a-microcloud-member)).

The container needs two files that come with each release: an example config and the
systemd unit (a Quadlet). Take them from the release's bundle (any of the four), then
pull the same version's image:

```bash
VERSION=0.6.3      # the version on the latest release page
sudo apt install podman
curl -fLO "https://github.com/moon127/microcloud-ui/releases/download/v$VERSION/mcui-$VERSION-py3.12-x86_64.tar.gz"
curl -fLO "https://github.com/moon127/microcloud-ui/releases/download/v$VERSION/SHA256SUMS"
sha256sum -c SHA256SUMS --ignore-missing
tar xzf "mcui-$VERSION-py3.12-x86_64.tar.gz" && cd "mcui-$VERSION-py3.12-x86_64"
sudo podman pull "ghcr.io/moon127/microcloud-ui:$VERSION"
sudo podman tag "ghcr.io/moon127/microcloud-ui:$VERSION" mcui:latest
sudo install -d -o root -g 8843 -m 0750 /etc/mcui
sudo install -d -o 8843 -g 8843 -m 0700 /etc/mcui/certs
sudo install -o root -g 8843 -m 0640 config.example.toml /etc/mcui/config.toml
sudo install -m 0644 container/mcui.container /etc/containers/systemd/
sudo nano /etc/containers/systemd/mcui.container     # see below
sudo systemctl daemon-reload && sudo systemctl start mcui
```

Before that first start, in `mcui.container`, uncomment the `Environment=MCUI_TLS_SAN=…`
line and put in the name and address you'll open it at
(`DNS:mcui.home.example.com,IP:192.168.1.20`): the certificate the container makes for
itself only covers its host name otherwise, so browsers would also complain the address
doesn't match.

The container runs as user id 8843, and sees `/etc/mcui` at the same path, so the config
below is the same as the bundle's. Wherever the steps below say `sudo mcui …`, run
`sudo podman exec -it mcui mcui …` instead; `sudo systemctl restart mcui` is the same.

## 2. Make an admin account

```bash
sudo mcui user add admin --role admin        # asks for a password
```

## 3. Let microcloud-ui into LXD

microcloud-ui needs two certificates of its own, which LXD then trusts: one to manage the
MicroCloud, and one that can only read metrics. Make them on the microcloud-ui machine, so
the private keys never leave it.

**With the bundle:**

```bash
sudo -u mcui bash -c 'cd /etc/mcui/certs &&
  openssl ecparam -name secp384r1 -genkey -noout -out client.key &&
  openssl req -new -x509 -sha384 -days 3650 -key client.key -subj /CN=microcloud-ui -out client.crt &&
  openssl ecparam -name secp384r1 -genkey -noout -out metrics.key &&
  openssl req -new -x509 -sha384 -days 3650 -key metrics.key -subj /CN=microcloud-ui-metrics -out metrics.crt &&
  chmod 600 *.key'
```

**With the container,** the same as root, then hand the files to the container's user:

```bash
sudo bash -c 'cd /etc/mcui/certs &&
  openssl ecparam -name secp384r1 -genkey -noout -out client.key &&
  openssl req -new -x509 -sha384 -days 3650 -key client.key -subj /CN=microcloud-ui -out client.crt &&
  openssl ecparam -name secp384r1 -genkey -noout -out metrics.key &&
  openssl req -new -x509 -sha384 -days 3650 -key metrics.key -subj /CN=microcloud-ui-metrics -out metrics.crt &&
  chmod 600 *.key && chown 8843:8843 *'
```

**Copy the two certificates (not the keys) to a member.** They're public, so a copy in your
home folder is fine:

```bash
sudo cp /etc/mcui/certs/client.crt /etc/mcui/certs/metrics.crt ~/
sudo chown "$USER" ~/client.crt ~/metrics.crt
scp ~/client.crt ~/metrics.crt you@member-1:
```

(Skip the `scp` if microcloud-ui runs on that member.)

**On the member,** trust them, and note the members' addresses:

```bash
lxc config trust add ~/client.crt --name microcloud-ui
lxc config trust add ~/metrics.crt --type=metrics --name microcloud-ui-metrics
lxc cluster list                                   # the URL column has each member's address
sudo cp /var/snap/lxd/common/lxd/cluster.crt ~/lxd-cluster.crt && sudo chown "$USER" ~/lxd-cluster.crt
```

That last file is the MicroCloud's own certificate: microcloud-ui uses it to check it's
really talking to your cluster. **Back on the microcloud-ui machine,** fetch it and put it
in place (if microcloud-ui runs on this member, skip the `scp`):

```bash
scp you@member-1:lxd-cluster.crt ~/
sudo install -m 0644 ~/lxd-cluster.crt /etc/mcui/certs/lxd-cluster.crt
```

More options, such as starting read-only: [LXD certificates](LXD-CREDENTIALS.md).

## 4. Point it at the cluster

The cluster's certificate is usually issued to a name rather than the members' addresses.
Find the names it's valid for:

```bash
openssl x509 -noout -text -in /etc/mcui/certs/lxd-cluster.crt | grep -A1 "Subject Alternative Name"
```

It prints something like:

```
            X509v3 Subject Alternative Name:
                DNS:member-1
```

Use the name after `DNS:` (here `member-1`) as `server_name`.

Then edit the config (`sudo nano /etc/mcui/config.toml`), uncomment the `[lxd]` and
`[metrics]` sections, and fill in the members' addresses (the URLs `lxc cluster list`
showed, as they are) and that name:

```toml
[lxd]
endpoints   = ["https://192.0.2.11:8443", "https://192.0.2.12:8443", "https://192.0.2.13:8443"]
server_cert = "/etc/mcui/certs/lxd-cluster.crt"
server_name = "member-1"            # one of the names from the openssl command
client_cert = "/etc/mcui/certs/client.crt"
client_key  = "/etc/mcui/certs/client.key"

[metrics]
cert = "/etc/mcui/certs/metrics.crt"
key  = "/etc/mcui/certs/metrics.key"
```

Check everything, then restart:

```bash
sudo mcui check
sudo systemctl restart mcui
```

`mcui check` goes through each member: the LXD endpoints, the cluster's members, and a
metrics read from each (an `ok` line per member). All is well when its last line says
**Result: OK**. Any line starting `FAIL` says what's wrong; the usual problems:

| It says | Fix |
|---|---|
| The certificate isn't trusted | The `lxc config trust add` step didn't happen, or was for another file. `lxc config trust list` on a member shows what's trusted |
| A certificate name mismatch | `server_name` isn't one of the names the openssl command printed |
| Connection refused or timed out | The member's address or port 8443 is wrong, or a firewall is in the way |
| Key permissions | A `.key` file readable by others, or not owned by microcloud-ui: `sudo chmod 600 /etc/mcui/certs/*.key`, and with the container `sudo chown 8843:8843 /etc/mcui/certs/*` |
| The container won't start, so `podman exec` fails | Run the check in a throwaway container: `sudo podman run --rm --network host -v /etc/mcui:/etc/mcui:ro mcui:latest check` |

More in [troubleshooting](DEPLOY.md#8-troubleshooting). Every setting is described in
[configuration](CONFIGURATION.md).

## 5. Sign in

Open `https://<machine>:8843/` in your browser, where `<machine>` is the address or name of
the machine you installed microcloud-ui on, and sign in as `admin`.

Your browser warns that the connection isn't private: microcloud-ui made its own
certificate, which nothing trusts yet. Choose **Advanced → Continue** (or similar) for
now, then give it a proper certificate later ([HTTPS](DEPLOY.md#5-https), or [behind a
reverse proxy](DEPLOY.md#10-behind-a-reverse-proxy-nginx-proxy-manager-cosmos-caddy-nginx)).

Have a look round. The menu on the left starts with **Overview** and **Alerts**, then
groups: **Compute**, **Storage**, **Networking** and **Manage**. A **Beta** group appears
once an admin switches on a beta feature (on **Settings → Features (beta)**).

- **Overview:** a row of health tiles at the top: alerts for everyone; for cluster roles
  also the members, Ceph and OVN, plus Kubernetes once you have a cluster and disaster
  recovery once a project is protected. Green is fine; click one that isn't for where it
  needs a look. Below them, the members, their load, and the busiest instances.
- **Alerts:** what's wrong now, with links to where alerts are sent and their rules.
- **Instances** (under Compute): create, start, stop, open a console or terminal, see
  graphs. The list shows each running instance's CPU and memory, from the last reading
  (sort by either to find the busiest). Graphs fill in over the first few minutes, as
  history is collected.
- **Storage pools**, **Custom volumes** and **Ceph** (under Storage): your pools and how
  full each one is on each member; custom volumes, the disks you make yourself and
  attach to instances, and uploaded ISOs; and Ceph's health.
- **Networks** (under Networking): your networks. OVN's health is on the **OVN
  overview** page: open it with the link at the top of **Networks**, or from the OVN
  tile on the Overview.
- **Projects**, **Users**, **Operations** and **Audit** (under Manage): projects and their
  limits, who can sign in, LXD's running tasks, and who did what.
- **Settings** (under Manage, cluster admins), in tabs: **General** (this installation's
  name), **Alerts** (rules and thresholds), **Notifications** (where alerts are sent),
  **Sign-in**, **Features (beta)** (Kubernetes, Ceph maintenance, disaster recovery) and
  **Host devices**.

What you start (creating, starting, copying) shows its progress at the bottom right,
and the top bar counts what's still going ("⏳ 2 changes running"), so you can carry on
elsewhere. A success clears itself after a few seconds; pointing at it or tabbing into it
keeps it. Where there's something new to see (a copy, a new instance), it has **Open**
and stays longer. A failure, or a success with a warning, stays until you close it.

To jump straight to a page, an instance or a project (or a member, for cluster roles),
press **Ctrl+K** (**⌘K** on a Mac), or click **Go to…** at the top, and type part of its
name: the arrow keys pick one and Enter opens it.

![The Go to box, finding instances by part of their name](screenshots/jump.png)

On a phone, or a tablet held upright, the menu folds behind **Menu** at the top. On
**Alerts** each alert is a block with its **Acknowledge** button, and new alerts pop up at
the bottom of the screen. The **Overview** and an instance's page fit the width; wider
tables (hosts, members, the live instances) scroll sideways inside the page: swipe the
table.

![Alerts on a phone](screenshots/phone-alerts.png)

**Project** at the top picks which project you're looking at. With **All projects**,
Instances lists every project you can see; pages kept per project (such as profiles,
images, networks and custom volumes) still show one, and say which.

Long explanations start as one line: **More** (or **What the columns mean**) opens the
rest. The member's own page has its LXD details (uptime, goroutines, where its metrics are
read).

From the keyboard: in a page's row of tabs the arrow keys move between them and Enter
opens one, and a dialog keeps the focus until you close it (Escape cancels it).

Click a table's column header to sort by it: **% used** on Ceph's disks, for example,
puts the fullest first. Sorting and filters stay in the address, so you can bookmark or
share a filtered list.

Some panels stay empty until you switch on two optional extras: **host metrics**
(each member's disks, memory and network) and **Ceph's metrics** (latency, the busiest
disks). See the first two rows below.

## Next steps

| To | Read |
|---|---|
| Create your first instance, then open a shell in it | [Create an instance](WORKFLOWS.md#create-an-instance) |
| See the members' disks, memory and network | [Host metrics](HOST-METRICS.md) |
| See Ceph's latency and the busiest disks | [Ceph metrics](CEPH-METRICS.md) |
| Give other people access, limited to projects | [Users and project access](USERS.md) |
| Add two-factor sign-in, or sign in with Google or Microsoft | [Two-factor sign-in](USERS.md#two-factor-sign-in) and [single sign-on](USERS.md#single-sign-on-with-openid-connect) |
| Get alerts in Slack, Teams, email and more | [Alerts](ALERTS.md) |
| Back up, move and copy instances and volumes | [Workflows](WORKFLOWS.md) |
| Run Kubernetes clusters and apps | [Kubernetes (beta)](KUBERNETES.md) |
| Keep it updated, backed up and secure | [Running it in production](DEPLOY.md#7-day-to-day) |

---

Back to [the docs](README.md) · [Glossary](GLOSSARY.md)
