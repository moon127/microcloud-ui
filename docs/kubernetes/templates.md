# App templates

Ready-made stacks of apps you deploy by answering a few questions. Back to the
[Kubernetes guide](../KUBERNETES.md).

![Templates](../screenshots/k3s-templates.png)

## The templates

| Template | What it is | Needs | Status |
|---|---|---|---|
| PostgreSQL | Database, for your own apps | | Not yet tried on a real cluster |
| MariaDB | Database (MySQL-compatible) | | Not yet tried on a real cluster |
| Valkey | Cache (Redis-compatible) | | Not yet tried on a real cluster |
| WordPress | Website and blog | A host name or MicroCloud address | Deployed; not checked end to end |
| Nextcloud | Files, calendar, contacts | A host name with HTTPS is best; an admin password; minutes to install on first start | Deployed; not checked end to end |
| Uptime Kuma | Status page and monitoring | | Deployed; not checked end to end |
| Forgejo | Git hosting | A MicroCloud address for Git over SSH (port 22) | Not yet tried on a real cluster |
| Vaultwarden | Password manager (Bitwarden-compatible) | A host name with HTTPS your devices trust ([how](networking.md#web-addresses-and-https)) | Not yet tried on a real cluster |
| Plex | Media server | A network share with your media; a MicroCloud address; a claim token ([below](#plex-the-claim-token)) | **Tested end to end** (on an SMB share) |
| Jellyfin | Media server | A network share with your media | Deployed; not checked end to end |
| Immich | Photo library | 2 to 4 GiB of memory for its machine learning; a volume or a writable share for uploads | Not yet tried on a real cluster |
| Paperless-ngx | Document archive | An admin password; optionally shares for documents and a scans folder | Deployed; not checked end to end |

Every template is checked by the automated tests; "deployed" means its apps started on a
real cluster. Please report what you find.

**Details for your own apps:** PostgreSQL is reached in its stack as `postgresql:5432`
with the password in the stack secret `postgresql-password`; MariaDB as `mariadb:3306`
(`mariadb-password`, `mariadb-root-password`); Valkey with `valkey-password`. The images
are each project's official ones: `postgres:18`, `mariadb:11.8` (LTS), `valkey/valkey:9`,
`wordpress:7`, `nextcloud:35-apache`, `louislam/uptime-kuma:2`,
`codeberg.org/forgejo/forgejo:15` (LTS), `vaultwarden/server:1.37.5`,
`plexinc/pms-docker:public`, `jellyfin/jellyfin:12`, `ghcr.io/immich-app/immich-server:v3`
and `ghcr.io/paperless-ngx/paperless-ngx:3.5`, with their databases.

## Deploy one

1. On a ready cluster's page, choose **From a template**, then **Use it** on one.
2. Answer its questions:
   - **the stack:** a new one, or one of the cluster's (**New stack…** names one);
   - **how it's reached:** a host name (with HTTPS, as in the deploy form) or a MicroCloud
     address. Ticking **on a MicroCloud address** fills in the next free one, which some
     apps (Plex, Nextcloud, Forgejo) need to know;
   - sizes, network shares, and where new volumes go (`ceph`, or `local` where the cluster
     has it).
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

## Plex: the claim token

Plex links a new server to your Plex account with a *claim token*. It's optional, but saves
a step, and lasts only four minutes. Fill in the rest of the template's questions first, then open
[plex.tv/claim](https://plex.tv/claim) (signed in to Plex), copy the token, paste it into
the template, and **Check it** and **Deploy** straight away. Without one, or if it expired,
the server starts unclaimed: claim it from Plex's own setup page.

## Your own apps

To run an app that has no template, [import its Docker Compose file](apps.md#import-a-docker-compose-file)
or use **Deploy an app**. (New templates are added to microcloud-ui itself:
[writing a template](../dev/TEMPLATES.md), for developers.)

---

Next: [Reaching your apps](networking.md) · Back to [the Kubernetes guide](../KUBERNETES.md)
