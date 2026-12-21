# App templates

Ready-made stacks of apps you deploy by answering a few questions. Back to the
[Kubernetes guide](../KUBERNETES.md).

![Templates](../screenshots/k3s-templates.png)

## The templates

Templates are grouped by what they're for: building blocks, websites, files and
productivity, home life, media, developer tools, monitoring, security and sign-in,
communication, network, home automation and games. Find one by name, by what it does or
by its image with the search box. A cluster admin can hide categories you don't need
([below](#show-only-the-categories-you-use)).

Every card says two things:

- **How well it's been tried:** *Tested end to end* (deployed on a real cluster and
  used), *Deployed, not checked end to end* (its apps started on a real cluster, but
  nobody checked everything works), or *Not yet tried on a real cluster* (it passes the
  automated tests only). The less tried, the
  more likely it needs a fix: please report what you find.
- **Whose images it runs:** *Official image* (the software's own makers publish it) or
  *Community image*, naming who maintains it. A community image is someone else's build
  of the software: check you're happy to run it.

**Where to start:** Uptime Kuma for a first app (one container, nothing to answer), and
Plex for media (tested end to end).

| Category | Template | What it is | Needs | Tried |
|---|---|---|---|---|
| Building blocks | MariaDB | Database (MySQL-compatible) | | Not yet |
| Building blocks | PostgreSQL | Database, for your own apps | | Not yet |
| Building blocks | Valkey | Cache (Redis-compatible) | | Not yet |
| Websites | WordPress | Website and blog | A host name or MicroCloud address | Deployed |
| Files and productivity | Nextcloud | Files, calendar, contacts | A host name with HTTPS is best ([example](networking.md#example-nextcloud-at-a-name-with-a-padlock)); an admin password; minutes to install on first start | Deployed |
| Files and productivity | Paperless-ngx | Document archive | An admin password; optionally shares for documents and a scans folder | Deployed |
| Media | Immich | Photo library | 2 to 4 GiB of memory for its machine learning (on the CPU: no GPU yet); a volume or a writable share for uploads | Not yet |
| Media | Jellyfin | Media server | A network share with your media. Software transcoding only (no GPU yet) | Deployed |
| Media | Plex | Media server | A network share with your media; a MicroCloud address; a claim token ([example below](#example-plex-with-your-nass-films)). Software transcoding only (no GPU yet) | **End to end** (on an SMB share) |
| Developer tools | Forgejo | Git hosting | A MicroCloud address for Git over SSH (port 22) | Not yet |
| Monitoring | Uptime Kuma | Status page and monitoring | | Deployed |
| Security and sign-in | Vaultwarden | Password manager (Bitwarden-compatible) | A host name with HTTPS your devices trust ([how](networking.md#web-addresses-and-https)) | Not yet |
| Games | Minecraft Bedrock | A server for Minecraft's phone, tablet, Windows and console edition, new or with your existing world ([example below](#example-minecraft-bedrock-with-your-existing-world)) | A MicroCloud address (TCP 19132 and UDP 19140 to 19149); accepting Minecraft's EULA. Community image (itzg) | Not yet |

All of them use official images except Minecraft Bedrock: Mojang publishes no container
image, so it uses the community's usual one, `itzg/minecraft-bedrock-server`.

**How big a cluster:** a rough guide, for one node (each node of a three-node cluster
needs the same):

| Running | Size |
|---|---|
| Uptime Kuma, or one light app | Small (2 CPUs, 4 GiB) |
| Plex or Jellyfin, plus Nextcloud or Paperless | Medium (4 CPUs, 8 GiB) |
| All of that plus Immich | Large (8 CPUs, 16 GiB) |

Transcoding video in software takes a lot of CPU: give media servers the bigger size.

**Details for your own apps:** PostgreSQL is reached in its stack as `postgresql:5432`
with the password in the stack secret `postgresql-password`; MariaDB as `mariadb:3306`
(`mariadb-password`, `mariadb-root-password`); Valkey with `valkey-password`. The images
are each project's official ones: `postgres:18`, `mariadb:11.8` (LTS), `valkey/valkey:9`,
`wordpress:7`, `nextcloud:35-apache`, `louislam/uptime-kuma:2`,
`codeberg.org/forgejo/forgejo:15` (LTS), `vaultwarden/server:1.37.5`,
`plexinc/pms-docker:public`, `jellyfin/jellyfin:12`, `ghcr.io/immich-app/immich-server:v3`
and `ghcr.io/paperless-ngx/paperless-ngx:3.5`, with their databases.

## Show only the categories you use

A cluster used for work doesn't need game servers, and a home one may not need developer
tools. A cluster admin chooses which categories the Templates page shows:

1. Go to **Settings → Features (beta)**, under **Kubernetes** (it's there once Kubernetes
   is switched on).
2. Under **App template categories**, untick the ones to hide. Or choose **Home** or
   **Work** to tick a ready-made set, then adjust it; **All** shows everything again.

Each change is saved straight away, for everyone using this microcloud-ui. The Templates
page names the hidden categories, so nobody wonders where a template went.

This only tidies the list. **It doesn't stop anyone deploying:** apps already deployed
from a hidden category keep running, and anyone allowed to deploy can still use a hidden
template through the API. To limit who can deploy, use project access
([users and roles](../USERS.md)).

A category added in a later release is shown until you hide it.

## Deploy one

1. On a ready cluster's **Apps** tab, choose **From a template**, then **Use it** on one.
2. Answer its questions:
   - **the stack:** a new one, or one of the cluster's (**New stack…** names one);
   - **how it's reached:** a host name (with HTTPS, as in the deploy form) or a MicroCloud
     address. Ticking **on a MicroCloud address** fills in the next free one, which some
     apps (Plex, Nextcloud, Forgejo) need to know;
   - sizes, network shares, and where new volumes go (`ceph`, or `local` where the cluster
     has it);
   - **a licence**, if the software asks you to accept one (a game server's EULA, say):
     read it (**Read the licence**), and tick the box to accept it. It's never accepted for you,
     **Check it** waits until you have, and the audit log records who accepted it.
3. **Check it** runs every check the deploy form would, for every app, and lists what it
   will make. Nothing is deployed yet. Change an answer and you need to check again.
4. **Deploy** makes the stack secrets, then the apps, dependencies first.

![Deploying a template](../screenshots/k3s-template.png)

**Passwords:** the ones you'll use (Nextcloud's or Paperless's admin) are asked for and
kept as the app's secret values. The ones the apps use between themselves (databases,
Valkey) are generated: 32 random characters, kept as stack secrets, never shown. An
existing one is never replaced.

**If a deploy stops part-way,** it says which apps were deployed. Delete those (keeping
their volumes if you like) and deploy the template again into the same stack: its stack
secrets are kept, so a kept database volume still matches.

**After deploying,** the apps are ordinary apps: edit them, update their images, scale
them, snapshot their volumes.

## Good to know

- **Images** are each project's own official ones, pinned to a major version (or an exact
  one where there's no major tag), never `latest`. **Update image** moves them on.
  Canonical publishes `ubuntu/*` images for PostgreSQL, MySQL and Valkey, with Ubuntu's
  security maintenance; edit the app to use one after checking its documentation (paths
  and variables can differ).
- **App names** come from the template (`wordpress`, `wordpress-db`), so a stack can hold
  each template once. Use another stack for a second copy.
- **Deploy big templates one at a time on a small cluster.** Nextcloud, Paperless and
  Immich pull hundreds of MB of images each and start databases. Five templates at once on
  one 4-CPU node slowed the cluster's own database enough that k3s restarted itself (it
  recovered within two minutes). Wait for **Ready** between them, or use three nodes.
- **Per app:** Nextcloud upgrades one major version at a time. Vaultwarden: turn sign-ups
  off once your accounts exist. Immich reads existing photos read-only at `/mnt/photos`.
  WordPress and Uptime Kuma set up their admin account on their first page.
- **No health checks on Nextcloud and Paperless:** their first start installs or migrates
  for minutes before they answer, and a check would restart them part-way.
- **Shares and file owners:** Jellyfin and Immich run as root, so on an NFS export with
  `root_squash` they can read but not write. SMB shares appear as user 1000 (Plex and
  Paperless run as 1000 here). Paperless checks a consume folder on a share every minute,
  as network folders send no change events.

## Example: Plex with your NAS's films

You need a cluster with [MicroCloud addresses](networking.md#address-pools) and a NAS with
your films in an SMB (or NFS) share.

1. **On the NAS,** make an account just for the cluster, allowed to read the films share
   (say `mcui-films`). For NFS, allow the cluster instead
   ([setting up the NAS](storage.md#set-up-the-nas)).
2. **Add the share:** on the cluster's **Volumes** page, **Add a network share**: SMB, the
   NAS's address, the share name, that account, read-only, and call it `films`. The first
   share takes a minute or two while its driver installs.
3. **Deploy Plex:** **From a template → Plex → Use it**. Choose a new stack (`media`), pick
   `films` as its media, and leave the address empty for the next free one.
4. **Get a claim token** at [plex.tv/claim](https://plex.tv/claim), signed in to Plex. It
   lasts four minutes, so do this last: paste it in, then **Check it** and **Deploy**
   straight away. (It's optional: without one, or if it expired, claim the server from
   Plex's own setup page.)
5. **Open it:** when its page says **Ready**, it's **Reached at** an address such as
   `192.168.1.241:32400`. Open `http://192.168.1.241:32400/web`, and add a library from
   `/data` (your films, read-only).

Jellyfin is the same, with its media at `/media`.

## Example: Minecraft Bedrock with your existing world

Bedrock is the edition of Minecraft on phones, tablets, Windows and consoles. You need a
cluster with [MicroCloud addresses](networking.md#address-pools). To keep an existing
world, you also need a NAS share you can copy files to.

**Before you start, know what you're running.** The image is a community one, made by
itzg, not by Mojang or Microsoft. Each time it starts, it downloads Mojang's Bedrock
server, always the latest release, so the server keeps up with players' devices.
Running it means accepting the
[Minecraft End User License Agreement](https://www.minecraft.net/en-us/eula): the form
asks you to tick that you do.

**To start a new world,** deploy it: **From a template → Minecraft Bedrock → Use it**.
Tick the EULA, choose a new stack (`games`), and leave the address empty for the next
free one. **Check it** shows the address it will use. Then **Deploy**.

**To bring an existing world and settings:**

1. **Stop the old server,** so its world is saved and nobody plays on while you copy.
2. **Copy its files to a folder on your NAS share.** You want these, all in one folder,
   laid out as on the old server:
   - `worlds/` (your world is the folder inside it, named after the world);
   - `server.properties`, `allowlist.json` and `permissions.json`, if it has them
     (servers older than 1.18 call the allow list `whitelist.json`: rename it
     `allowlist.json`).

   From a server at a hosting company, download these from its control panel. From a
   world on a phone or PC (not a server), export it in the game (in the worlds list,
   the world's **Edit** button, then **Export World**: a `.mcworld` file), rename it to
   `.zip`, and unpack it into `worlds/<world name>/`.
3. **Add the share** on the cluster's **Volumes** page (**Add a network share**;
   read-only is fine), as in [the Plex example](#example-plex-with-your-nass-films).
   Give **that folder** as the share's path (`games/minecraft`, say), not the whole NAS
   share: the top level of the share is what's copied, so `worlds/` must be right there.
4. **Deploy the template,** choosing the share under **Start from an existing server's
   files**. Give the old server's name, world name (its folder under `worlds/`), game
   mode, difficulty and most players: these answers are written into
   `server.properties`, over the copied ones. If the old server had an allow list, tick **Only players on an allow
   list may join**; the copied `allowlist.json` is used, or list players here.

![Deploying Minecraft Bedrock from an existing server's files](../screenshots/k3s-minecraft.png)

Before its first start, the server's new volume gets a copy of the folder. That happens
once: the share isn't changed, and later restarts don't copy anything again. The copied
files belong to the volume's owner, as the server's own would.

**Once it has started,** let go of the share: **Edit** the app, untick **Keep mounting
…**, and save. Until then the share stays mounted, so the server won't start while the
NAS is away, and the share can't be removed.

**If the world didn't come across** (you see a new world, or the files landed a folder
too deep), start again: delete the app **and its volume**, fix the share's folder, and
deploy again. A volume that already has files is never copied into, so deploying again
over the old volume changes nothing.

**Connect:** when its page says **Ready**, it's **Reached at** an address such as
`192.168.1.242`. In Minecraft, **Play → Servers → Add Server**: that address, port
`19132`. Phones, tablets and Windows can add a server like this. Xbox, PlayStation and
Switch can't add one by address without a workaround (a DNS trick or a helper app on
your network).

**Good to know:**

- **Players** each get a UDP port of 19140 to 19149 to play over; beyond ten they share
  them. The server turns players away once **Most players at once** are on. During the
  handshake, it tells each player which address to play on: its MicroCloud address,
  which works on your own network.
- **Playing from the internet:** first tick **Only players on an allow list may join**
  (Edit the app), or anyone who finds the address can play. Then the server must give
  out your public address instead. Edit the app and set `SERVER_UDP_PORTS` to
  `<public address>:19140-19149:19140-19149`, then forward TCP 19132 and UDP 19140 to
  19149 on your router to the MicroCloud address
  ([reaching apps from outside](networking.md#reaching-apps-from-outside-your-home)).
  Players at home then reach it through your public address too, which works only if your
  router sends traffic for its own address back inside (*NAT loopback* or *hairpin NAT*).
  If your public address changes, change the setting again.
- **Back it up** with a [snapshot of its volume](storage.md#snapshots): scale the app to 0 first,
  so the world is saved, then back to 1.
- **The server's console** (commands such as `op`) isn't offered: set permissions in
  `permissions.json`, or use a [shell in its pod](apps.md#open-a-shell-in-a-pod).
- **If players can't join:** "You're not invited to play on this server" means the
  allow list is on and they aren't on it. If they can't connect at all, check the address
  on the app's page matches the one they typed, and that nothing between blocks UDP. The
  address is also written into the app's `SERVER_UDP_PORTS` setting: if you change the
  app's address later, change that too (Edit the app).

**Advanced: copy a world in later, without a NAS.** With [the admin
kubeconfig](access.md#your-own-kubeconfig), copy the files into the running server
while nobody is playing, then restart the app from its page. The pod's name is on the
app's page under **Pods**:
`kubectl -n games cp ./worlds minecraft-bedrock-<pod>:/data/`.

## Your own apps

To run an app that has no template, [import its Docker Compose file](apps.md#import-a-docker-compose-file)
or use **Deploy an app**. (New templates are added to microcloud-ui itself:
[writing a template](../dev/TEMPLATES.md), for developers.)

---

Next: [Reaching your apps](networking.md) · Back to [the Kubernetes guide](../KUBERNETES.md)
