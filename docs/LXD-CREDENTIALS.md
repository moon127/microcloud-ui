# Creating LXD credentials for microcloud-ui

microcloud-ui talks to LXD over mutual TLS. Both sides prove who they are:

| File | What it is | Where it comes from | Secret? |
|---|---|---|---|
| `client.crt` / `client.key` | microcloud-ui's identity for the **management API** (instances, networks, storage…) | You make it where microcloud-ui runs | key: **yes** |
| `metrics.crt` / `metrics.key` | identity that can **only** read `/1.0/metrics` | You make it where microcloud-ui runs | key: **yes** |
| `lxd-cluster.crt` | the certificate LXD presents, used to **verify** the cluster (pinning) | Copied from the cluster | no (public) |

Only the `.crt` files ever leave that machine. The `.key` files stay where
microcloud-ui runs.

The commands below are for an installed microcloud-ui, with its files in `/etc/mcui/certs`
owned by the `mcui` user. **With the container,** run them as root and then hand the files
to the container's user (`sudo chown 8843:8843 /etc/mcui/certs/*`), as in
[getting started](GETTING-STARTED.md#3-let-microcloud-ui-into-lxd). (A development copy
keeps them in `~/.config/mcui/certs`: [DEVELOPMENT.md](dev/DEVELOPMENT.md).)

All `lxc` commands below run **once, on any one cluster member**. The trust
store is shared across the whole cluster.

---

## 1. Generate the two client key pairs

On the machine that runs microcloud-ui (these work with OpenSSL 1.1+/3.x and macOS's
LibreSSL):

```bash
sudo -u mcui bash        # a shell as the mcui user
cd /etc/mcui/certs

# management identity
openssl ecparam -name secp384r1 -genkey -noout -out client.key
openssl req -new -x509 -sha384 -days 3650 -key client.key \
  -subj "/CN=microcloud-ui" -out client.crt

# metrics-only identity
openssl ecparam -name secp384r1 -genkey -noout -out metrics.key
openssl req -new -x509 -sha384 -days 3650 -key metrics.key \
  -subj "/CN=microcloud-ui-metrics" -out metrics.crt

chmod 600 *.key
exit
```

(The LXD docs' one-liner `openssl req -x509 -newkey ec -pkeyopt …` does the
same thing, but `-pkeyopt` can fail on macOS LibreSSL.)

## 2. Copy the public certificates to a cluster member

The certificates are public, so a copy in your home folder is fine. Use your home folder
rather than `/tmp` on the member: the `lxc` snap has a `/tmp` of its own and can't see the
system's.

```bash
sudo cp /etc/mcui/certs/client.crt /etc/mcui/certs/metrics.crt ~/
sudo chown "$USER" ~/client.crt ~/metrics.crt
scp ~/client.crt ~/metrics.crt <user>@<member-ip>:
```

## 3. Trust them in LXD (on that member)

```bash
# metrics-only certificate: can read /1.0/metrics and nothing else
lxc config trust add ~/metrics.crt --type=metrics --name microcloud-ui-metrics
```

Then choose **one** option for the management certificate.

**Option A: full access (recommended).**
A plain client certificate gets full admin rights, which microcloud-ui needs
to manage networks, storage pools and cluster members, and to make Kubernetes clusters.

```bash
lxc config trust add ~/client.crt --name microcloud-ui
```

**Option B: fine-grained identity (LXD 5.21+).**
Managed through LXD's group-based permissions. With `admin` it's the same as A. With
`viewer`, microcloud-ui is read-only: its pages show everything, and every change fails
with LXD's permission error. Useful to try it out read-only, then grant `admin` later.

```bash
lxc auth group create mcui
lxc auth group permission add mcui server viewer     # read-only to start…
# lxc auth group permission add mcui server admin    # …full access later
lxc auth identity create tls/microcloud-ui ~/client.crt --group mcui
```

> Restricted certificates (`--restricted --projects …`) are **not** suitable.
> They are confined to projects and can't manage cluster-wide objects such as
> storage pools, networks or members.

Check the result and tidy up:

```bash
lxc config trust list        # option A + metrics appear here
lxc auth identity list       # all identities, including option B
rm ~/client.crt ~/metrics.crt
```

## 4. Fetch the cluster certificate (for verifying LXD)

In a cluster, every member answers on 8443 with the **same shared certificate**,
`cluster.crt`, not the member's own `server.crt`. That is the file to pin.

On the member, copy it where you can fetch it, and note its fingerprint:
```bash
sudo cp /var/snap/lxd/common/lxd/cluster.crt ~/lxd-cluster.crt && sudo chown "$USER" ~/lxd-cluster.crt
openssl x509 -noout -fingerprint -sha256 -in ~/lxd-cluster.crt
```

Then on the microcloud-ui machine (skip the `scp` if it's the same machine):
```bash
scp <user>@<member-ip>:lxd-cluster.crt ~/
sudo install -m 0644 ~/lxd-cluster.crt /etc/mcui/certs/lxd-cluster.crt
```

Or from the microcloud-ui machine, then compare the fingerprint with the one above:
```bash
openssl s_client -connect <member-ip>:8443 </dev/null 2>/dev/null | openssl x509 -out lxd-cluster.crt
openssl x509 -noout -fingerprint -sha256 -in lxd-cluster.crt
sudo install -m 0644 lxd-cluster.crt /etc/mcui/certs/lxd-cluster.crt
```

Check which names the certificate is valid for:
```bash
openssl x509 -noout -text -in /etc/mcui/certs/lxd-cluster.crt | grep -A1 "Subject Alternative Name"
```
If your member IPs aren't listed (usual for the self-signed cluster cert),
set `server_name` in microcloud-ui's config to one of the listed DNS names.
The connection is still fully verified against the pinned cert.

## 5. Optional: dedicated metrics port (LXD side)

Not needed: by default metrics are read on the normal API port 8443.

A dedicated metrics listener serves **only** `/1.0/metrics`, so you can open
it to a monitoring host without exposing the full API. `core.metrics_address`
is a **per-member** setting, so set it on every member. Run this on any member:

```bash
# enable on all members
for m in $(lxc cluster list -f csv -c n); do
  lxc config set core.metrics_address ":8444" --target "$m"
done

# check
for m in $(lxc cluster list -f csv -c n); do
  echo "$m: $(lxc config get core.metrics_address --target "$m")"
done
```

To bind to one address instead of all, use e.g. `"10.0.0.11:8444"` per member.
Allow TCP 8444 from wherever microcloud-ui runs (host firewall or any ACLs in
between).

Check from the microcloud-ui machine which certificate the new port presents. Normally it's the
same cluster certificate, so the fingerprint should match step 4:

```bash
openssl s_client -connect <member-ip>:8444 </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256
```

To turn it off again:

```bash
for m in $(lxc cluster list -f csv -c n); do
  lxc config unset core.metrics_address --target "$m"
done
```

Then switch microcloud-ui over by setting `[metrics] port = 8444`. See
"Metrics port (tool side)" in `docs/CONFIGURATION.md`.

## 6. Quick test with curl (optional)

```bash
sudo -u mcui bash
cd /etc/mcui/certs
IP=<member-ip>; SNI=<name-from-SAN>     # SNI only if step 4 said you need it

# management API: should return your identity, with "auth": "trusted"
curl -s --cacert lxd-cluster.crt --cert client.crt --key client.key \
  --resolve "$SNI:8443:$IP" "https://$SNI:8443/1.0" | python3 -m json.tool | head -20

# metrics: should return Prometheus text (lxd_cpu_seconds_total …)
curl -s --cacert lxd-cluster.crt --cert metrics.crt --key metrics.key \
  --resolve "$SNI:8444:$IP" "https://$SNI:8444/1.0/metrics" | head
```
(Use port 8443 for metrics if you skipped step 5. If the SAN already contains the IP, drop `--resolve` and use `https://$IP:8443`.)

## Revoking

```bash
lxc config trust list                       # find fingerprints
lxc config trust remove <fingerprint>
lxc auth identity delete tls/microcloud-ui  # if you used option B
```

---

Back to [the docs](README.md) · [Glossary](GLOSSARY.md)
