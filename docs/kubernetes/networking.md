# Reaching your apps

How apps on a Kubernetes cluster get addresses on your network, host names and HTTPS
certificates. Back to the [Kubernetes guide](../KUBERNETES.md).

- [How it fits together](#how-it-fits-together)
- [Address pools](#address-pools)
- [Put an app on a MicroCloud address](#put-an-app-on-a-microcloud-address)
- [Web addresses and HTTPS](#web-addresses-and-https)
- [Example: Nextcloud at a name with a padlock](#example-nextcloud-at-a-name-with-a-padlock)
- [Let's Encrypt](#lets-encrypt)
- [Reaching apps from outside your home](#reaching-apps-from-outside-your-home)
- [Advanced](#advanced): BGP, pools inside an OVN network, one DNS zone for all clusters,
  a wildcard certificate, a bind9 example

## How it fits together

A cluster's nodes sit on an OVN network, which your LAN can't usually reach directly.
microcloud-ui bridges the gap with **load balancers**: an address on your LAN that
forwards some ports into the cluster, much like a port-forward on your router.

```mermaid
flowchart LR
    you["Your browser or app<br/>(on your LAN)"] --> lb["Load balancer<br/>192.168.1.241:3001<br/>(an address on your LAN)"]
    lb --> n1["Node VM"]
    lb --> n2["Node VM"]
    n1 --> pod["The app's pods"]
    n2 --> pod
```

There are three kinds:

- **The cluster's API** gets one, so `kubectl` and microcloud-ui can reach the cluster.
- **An app's port** gets one when you tick **On a MicroCloud address**: any TCP or UDP port
  (a game server, SSH, a database).
- **The web address** is one shared address for all the cluster's web apps, on ports 80
  and 443. Each app gets a **host name**, and k3s's built-in web server (Traefik) sends
  each name to the right app.

The addresses come from **address pools** a cluster admin sets up once.

![The Kubernetes page's Addresses and DNS tab: pools on an uplink and inside an OVN network](../screenshots/k3s-clusters.png)

## Address pools

On the **Kubernetes** page's **Addresses and DNS** tab, cluster admins see each uplink's pools and the
next free address in each, with a form to add one. A pool's addresses must be inside the
uplink's **`ipv4.routes`**, which LXD uses to know which addresses it may hand out: see
[spare addresses](../KUBERNETES.md#spare-addresses-for-load-balancers) for setting that.

**On most home networks:** pick addresses on your LAN's own subnet that nothing else uses:
outside your router's DHCP range, outside the uplink's `ipv4.ovn.ranges` (OVN's own
routers), and not the gateway. For example, with `ipv4.routes=192.168.1.240/28`: one pool
`192.168.1.240` for *Kubernetes APIs*, and `192.168.1.241-192.168.1.247` for *Services*
(as in [Try it](../KUBERNETES.md#try-it)), leaving the rest for later.

To add a pool, give:

- **Addresses:** a range (`192.168.1.241-192.168.1.247`), a subnet (`192.168.1.240/28`,
  without its first and last addresses), an open range (`192.168.1.241-`, up to OVN's
  range or the end of the subnet) or a single address.
- **For:** *Kubernetes APIs* (each cluster's API) or *Services* (apps on MicroCloud
  addresses, and web addresses).
- **Cluster:** *all* (shared), or one project's cluster, which uses its own pools before
  the shared ones.

The form refuses a pool LXD wouldn't accept, and says why. A new address is the first in
the pools that nothing in LXD already uses (forwards, load balancers, instances,
networks, OVN routers). IPv4 only.

## Put an app on a MicroCloud address

Tick **On a MicroCloud address** for a port in the deploy form, and the app is reachable
from your network at an address from the cluster's *Services* pools, on the same port.
Leave **The address** empty for the next free one, or give one. The app's page says where
it's **Reached at**, and the cluster's **Addresses and web** tab lists every address.

What happens underneath:

- The app's port gets a Kubernetes Service of type LoadBalancer (`<app>-public`), and
  microcloud-ui makes an OVN load balancer for it, sending to every Ready node. Kubernetes
  takes it from there to wherever the pods are. `kubectl get svc` shows the address.
- **Any** LoadBalancer Service gets an address the same way, including ones made with
  `kubectl` or Helm. Ask for a particular address with the annotation
  `microcloud-ui/address: 192.168.1.250` (or `spec.loadBalancerIP`). A Service with a
  `loadBalancerClass` is left alone.
- **Traffic never goes through microcloud-ui**, so apps stay reachable while it's stopped.
  Only changes wait for it (a new Service, changed ports, nodes coming or going); it looks
  every 15 seconds, and at once after a deploy or edit.
- A load balancer is removed only once its Service is known to be gone. Deleting the
  cluster removes them all. Load balancers microcloud-ui didn't make are never touched.

Good to know:

- TCP and UDP, IPv4 only. With `externalTrafficPolicy: Local`, only nodes running the app's
  ready pods get its traffic.
- OVN load balancers have no health checks: a node stopped without microcloud-ui knowing
  gets some new connections until it's seen not Ready.
- **Anyone with a cluster-admin kubeconfig** (or a chart in the cluster) can make
  LoadBalancer Services, and each takes an address. A cluster has at most 32. Give a
  cluster a pool of its own when others share the uplink.
- An address you ask for must be in a *Services* pool the project may use, and free.
  Deploying (from the form or a template) refuses an address another app has or has
  asked for, one another deploy has just taken, or the cluster's
  [web address](#web-addresses-and-https). Leave it empty for the next free one. Editing
  an app keeps its own address. Changing it moves the app only once the new address
  works.

## Web addresses and HTTPS

To reach web apps by name (`photos.home.example.com`) rather than by address and port:

1. On the cluster's **Addresses and web** tab, switch on its **Web address**. It takes an address from the
   *Services* pool, on ports 80 and 443.
2. Give an app's port a **host name** in the deploy form.
3. Make the name lead to the web address. Any of these works:
   - **your router's or your own DNS** (Pi-hole, AdGuard Home, UniFi, bind9): a record
     for the name, or a wildcard such as `*.home.example.com`, pointing at the web
     address;
   - **a hosts file** on each device, to try it out
     (`192.168.1.242 photos.home.example.com` in `/etc/hosts`, or
     `C:\Windows\System32\drivers\etc\hosts`);
   - **public DNS**, for names reached from the internet.

Many apps share the one address. Then choose HTTPS for each app:

- **None:** plain HTTP.
- **The cluster's CA** (the easiest at home): give the cluster a domain (e.g.
  `home.internal`) when you switch the web address on. microcloud-ui installs
  [cert-manager](https://cert-manager.io), makes a private certificate authority (CA) for
  the cluster, and a certificate for every name under the domain. **Download its
  certificate** on the cluster's **Addresses and web** tab and trust it once on each device (search for
  "install a trusted root certificate" for Windows, macOS, iPhone or Android): every app's
  name is then trusted, renewals included.
  - The CA can only sign names under its domain, and no IP addresses: current browsers and
    systems refuse anything else it signs. Some older clients (old Android versions, Java,
    embedded devices) don't check that, so trust it only on devices you control.
  - An app's host name must be under the domain. A new domain makes a new CA, which you
    trust again.
- **Let's Encrypt:** certificates every device already trusts, with nothing to install
  ([below](#lets-encrypt)).
- **A certificate of mine:** paste a certificate (its chain after it) and its key, such as
  a wildcard you already have. It's kept write-only, and you renew it.

Good to know:

- With HTTPS on, HTTP on the same name redirects to HTTPS.
- A host name belongs to one app.
- Switching the web address off keeps apps' host names, but they stop answering until
  it's back on.
- `.internal` is reserved for private networks, so `home.internal` won't clash with a real
  name (`home.arpa` is the other).

## Example: Nextcloud at a name with a padlock

`https://nextcloud.home.internal` on your LAN, with the cluster's own certificate authority.

1. **Switch on the web address:** on the cluster's **Addresses and web** tab, **Web address**, with the domain
   `home.internal`. It takes the next address from the *Services* pool, say
   `192.168.1.242` (shown on the page).
2. **Make the name work:** in your router's or Pi-hole's local DNS, add
   `nextcloud.home.internal` → `192.168.1.242` (or a wildcard `*.home.internal`, so every
   app's name works). To try it on one computer first, add
   `192.168.1.242 nextcloud.home.internal` to its hosts file.
3. **Trust the cluster's CA:** **Download its certificate** on the cluster's **Addresses and web** tab and
   install it as a trusted root certificate on your laptop and phone (search for "install
   a trusted root certificate" and your system).
4. **Deploy Nextcloud:** **From a template → Nextcloud → Use it**, host name
   `nextcloud.home.internal`, HTTPS **The cluster's CA**, an admin user and password, then
   **Check it** and **Deploy**. Its first start installs it, which takes a few minutes.
5. **Open** `https://nextcloud.home.internal`: there's a padlock, and you sign in with the
   admin account.

Vaultwarden and the other web apps work the same way.

## Let's Encrypt

You only need this if you want certificates every browser and device trusts without
installing anything; otherwise the cluster's CA is simpler. You need a domain name of your
own.

Under the web address on the cluster's **Addresses and web** tab, **Set up Let's Encrypt**, then choose **Let's
Encrypt** as an app's HTTPS. cert-manager proves you own each name in one of two ways, and
renews certificates on its own.

![Let's Encrypt on the cluster's page](../screenshots/k3s-letsencrypt.png)

**HTTP-01** (for names reachable from the internet): Let's Encrypt fetches a file from
`http://<name>/.well-known/…`.
- The name must be in public DNS, pointing at your public address, and your router must
  forward port 80 (and 443) to the cluster's web address.
- cert-manager first fetches the file itself, from inside the cluster, so the name must
  work from there too: your router looping back (hairpin NAT), or your own DNS answering
  with the web address (split DNS). Without either, the challenge waits for ever.
- If the name has an IPv6 (AAAA) record, Let's Encrypt tries it first: it must reach the
  cluster too, or remove it.

**DNS-01** (works for names only on your LAN too, and for wildcards): cert-manager writes a
TXT record into a DNS zone you run, and Let's Encrypt reads it from your public DNS. No
port needs opening.
- It needs a DNS server that takes **RFC 2136 dynamic updates** signed with a TSIG key:
  bind9, Knot, PowerDNS and similar. Hosted DNS APIs (Cloudflare, Route 53 and the like)
  aren't supported. The [bind9 example](#example-a-zone-for-dns-01-with-bind9) sets one
  up.
- Give the form the DNS server's address, the zone, the key's name and secret. Names in
  the zone use DNS-01; others use HTTP-01 if it's on.
- cert-manager checks the record on the DNS server you give. Every public nameserver of
  the zone must serve it too, and quickly: secondaries need NOTIFY and zone transfers set
  up (`also-notify`, `allow-transfer` in bind9), or the check waits.
- Give the DNS server's own LAN address, not a public one: a router in between may answer
  DNS itself from a cache (UniFi and others do).
- **Test the key** checks it from inside the cluster, where cert-manager runs, and says
  whether it's accepted (or the server's answer, such as `NOTAUTH(BADKEY)`). It needs the
  cluster to reach Docker Hub and Ubuntu's archive, and takes up to 90 seconds.

**Staging first.** Staging's certificates aren't trusted, but its limits are generous.
Once a name works there, switch to **Production**: every app's Let's Encrypt certificate
is reissued. Production allows 5 certificates a week for the same names, 50 a week per
registered domain (`example.com` and everything under it), and 5 failed checks an hour per
name.

The email address is optional. The TSIG secret is write-only: leave it empty when editing
to keep it. If a certificate doesn't arrive, see
[troubleshooting](troubleshooting.md#a-certificate-is-stuck).

## Reaching apps from outside your home

The safest way is not to open anything: run a VPN on your router or a small machine
(WireGuard, Tailscale or your router's own), and your phone reaches the apps' LAN
addresses and names as if it were at home.

To open an app to the internet instead, forward a port on your router to it:

- **A web app:** forward TCP 443 (and 80, for Let's Encrypt's HTTP-01 and the redirect to
  HTTPS) to the cluster's web address, give the app a public name in DNS pointing at your
  public address, and use [Let's Encrypt](#lets-encrypt) for its certificate.
- **Any other app:** forward its port to the app's MicroCloud address.

Anything you open, the whole internet can try: keep the apps up to date
([image updates](apps.md#image-updates)), use strong passwords and two-factor sign-in
where the app has it, and open only what you need. Never open microcloud-ui itself, or the
cluster's API.

## Advanced

### Pools outside your LAN's subnet (BGP)

A pool can be outside the uplink's own subnet (say a separate `203.0.113.0/24` your router
routes to the MicroCloud), as long as it's inside `ipv4.routes`. Then nothing answers for
those addresses on the LAN: LXD announces each load balancer's address to the uplink's
BGP peers (`bgp.peers.*` on the uplink), and your router learns the route. A pool can't be
partly inside the subnet and partly out.

For example, on a BGP uplink routing `203.0.113.0/24`: `203.0.113.0/26` for the clusters'
APIs, `203.0.113.64/26` for shared Services, and `203.0.113.128/26` for one project's
Services.

> **Why not let LXD pick?** Asked for a load balancer on `0.0.0.0`, LXD picks at random
> anywhere in the uplink's `ipv4.routes`, which on a BGP uplink can cover networks LXD
> knows nothing about. And OVN's routers' range can't be shared: LXD gives routers the
> next address there without checking load balancers. So microcloud-ui keeps pools of its
> own.

### Pools inside an OVN network

**Inside OVN networks**, under the uplinks on the Kubernetes page's **Addresses and DNS** tab, does the same for an
OVN network's own subnet, for clusters on that network. Their load balancers then use none
of the uplink's addresses. This only makes sense when your router sends that subnet to the
network:

- the network mustn't be NAT'd (`ipv4.nat` not `true`; see it on the **Networks** page):
  otherwise the address only answers inside it. NAT'd networks are listed on one line,
  saying why;
- the pool must be clear of the network's DHCP ranges (`ipv4.dhcp.ranges`) and its own
  address. OVN hands out addresses from the whole subnet outside those ranges (even with
  DHCP off), so **a network without DHCP ranges can't have a pool**: give it ranges that
  leave room. Instances' fixed addresses are skipped when picking.

A cluster on such a network uses its pools first (its project's, then shared), then the
uplink's.

### One DNS zone for all clusters

Rather than a zone and key per cluster, a cluster admin can set one zone for the whole
MicroCloud on the **Kubernetes** page's **Addresses and DNS** tab (**DNS for Let's Encrypt**: its DNS server, its zone,
e.g. `k3s.example.com`, and the key algorithm). A cluster's Let's Encrypt form then offers
**The MicroCloud's zone**: the cluster gets its own subdomain,
`<cluster>.k3s.example.com`, and a key microcloud-ui makes for it.

**Its key for bind9** (cluster admins) shows the two pieces to add to bind9: the cluster's
key, and a grant that lets it write TXT records under its subdomain only. Added to a zone
set up as in the [bind9 example](#example-a-zone-for-dns-01-with-bind9) (whose own key is
`mcui-acme`), it looks like:

```
key "k3s-lab." { algorithm hmac-sha256; secret "…"; };

zone "k3s.example.com" {
    …
    update-policy {
        grant mcui-acme. zonesub TXT;                       # the zone's own key, if any
        grant k3s-lab. subdomain lab.k3s.example.com. TXT;  # this cluster's
    };
};
```

Then `named-checkconf && rndc reload`. A leaked cluster key can only get certificates for
its own cluster's names.

- A new key (another zone or algorithm, or a cluster made again) has a new name, and its
  lines say to remove the old key and its grant from bind9.
- Two clusters of the same name in different projects can't both use the zone; give one
  its own.
- Changing the MicroCloud's zone moves no cluster until its form is saved again.

### A wildcard certificate for a cluster

With DNS-01 on, tick **A wildcard for the zone**. Let's Encrypt issues
`*.lab.k3s.example.com`, and Traefik serves it by default. An app then picks **The
cluster's wildcard certificate** as its HTTPS: any name directly under the zone
(`wiki.lab.k3s.example.com`) is HTTPS at once, with no certificate of its own and none of
Let's Encrypt's limits used.

Until Let's Encrypt has issued it (bind9 needs the cluster's key first), the cluster CA's
wildcard is served and the page says it's waiting.

### Example: a zone for DNS-01 with bind9

This sets up `apps.example.com`, delegated from `example.com`, on the bind9 server that
serves `example.com` publicly.

1. **Make a TSIG key** that only bind can read:

   ```bash
   tsig-keygen -a hmac-sha256 mcui-acme | sudo tee /etc/bind/mcui-acme.key >/dev/null
   sudo chown root:bind /etc/bind/mcui-acme.key && sudo chmod 640 /etc/bind/mcui-acme.key
   ```

   Add `include "/etc/bind/mcui-acme.key";` to `named.conf`. The `secret` in that file is
   what the form asks for.
2. **Make a zone** that only that key may change, and only its TXT records:

   ```
   zone "apps.example.com" {
       type primary;                 # "type master;" before BIND 9.16
       file "/var/lib/bind/apps.example.com.db";   # writable: bind keeps a journal
       update-policy { grant mcui-acme. zonesub TXT; };
   };
   ```

   The zone file needs its SOA and NS records, and an A record for each app's name
   (pointing at the web address, or your public address). Prefer one A record per name to
   a wildcard: while a challenge's `_acme-challenge.wiki` record exists, a wildcard stops
   answering for `wiki`.
3. **Delegate it** from the parent: add `apps NS ns1.example.com.` to `example.com`'s zone
   and bump its serial.
4. **Check and reload** without a restart, so a mistake can't take `example.com` down:
   `sudo named-checkconf && sudo rndc reload`.
5. **Let the cluster's nodes reach bind9** on port 53 (UDP and TCP), and fill in the form:
   the address (`192.0.2.53`), the zone, the key's name and its secret.
6. **Check it** from a laptop with the key file: `nsupdate -k mcui-acme.key`, add then
   delete a TXT record `_acme-challenge.test.apps.example.com`, and `dig TXT` it at a
   public resolver in between. Or use **Test the key** on the cluster's **Addresses and web** tab.

The key can only write TXT records in this one zone, so a leaked key can't change anything
else.

---

Next: [Storage](storage.md) · Back to [the Kubernetes guide](../KUBERNETES.md)
