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

All of these use official images.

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

## Your own apps

To run an app that has no template, [import its Docker Compose file](apps.md#import-a-docker-compose-file)
or use **Deploy an app**. (New templates are added to microcloud-ui itself:
[writing a template](../dev/TEMPLATES.md), for developers.)

---

Next: [Reaching your apps](networking.md) · Back to [the Kubernetes guide](../KUBERNETES.md)
