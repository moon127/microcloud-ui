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

Each card shows the app's logo (its maker's trademark; a card without one shows the
name's first letter), and says two things:

- **How well it's been tried:** *Tested end to end* (deployed on a real cluster and
  used), *Deployed, not checked end to end* (its apps started on a real cluster, but
  nobody checked everything works), or *Not yet tried on a real cluster* (it passes the
  automated tests only). The less tried, the
  more likely it needs a fix: please report what you find.
- **Whose images it runs:** *Official image* (the software's own makers publish it) or
  *Community image*, naming who maintains it. A community image is someone else's build
  of the software: check you're happy to run it.

Web apps open at the **Reached at** address on the app's page, once it says **Ready**.
Many are on a [MicroCloud address](networking.md#address-pools): one from your network,
set aside for the cluster's apps.

**Where to start:** Uptime Kuma for a first app (one container, nothing to answer), and
Plex for media (tested end to end). For a small team: Mattermost, BookStack and Ghost,
then Keycloak last, to sign in to them all.

| Category | Template | What it is | Needs | Tried |
|---|---|---|---|---|
| Building blocks | MariaDB | Database (MySQL-compatible) | | Not yet tried |
| Building blocks | MongoDB | Document database, for your own apps | | Deployed, not checked end to end |
| Building blocks | NATS | Messaging with kept streams (JetStream), for your own apps | | Deployed, not checked end to end |
| Building blocks | PostgreSQL | Database, for your own apps | | Not yet tried |
| Building blocks | RabbitMQ | Message broker, for your own apps | An admin password ([more](#rabbitmq)) | Deployed, not checked end to end |
| Building blocks | Valkey | Cache (Redis-compatible) | | Not yet tried |
| Websites | Ghost | Website, blog and newsletter | Claim its owner account at once ([how](#ghost)) | Deployed, not checked end to end |
| Websites | Static website | A website of plain files from a network share | A network share with your site ([more](#static-website)) | Deployed, not checked end to end |
| Websites | Umami | Website statistics, without cookies | First sign-in `admin` / `umami`: change it at once ([more](#umami)) | Deployed, not checked end to end |
| Websites | WordPress | Website and blog | A host name or MicroCloud address | Deployed, not checked end to end |
| Files and productivity | BookStack | A wiki: shelves, books and pages | First sign-in `admin@admin.com` / `password`: change both at once ([more](#bookstack)). Community image (linuxserver.io) | Deployed, not checked end to end |
| Files and productivity | FreshRSS | A reader for news and blog feeds | Set it up at once ([more](#freshrss)) | Deployed, not checked end to end |
| Files and productivity | Karakeep | Bookmarks, notes and pictures, with full-text search | Make your account at once ([more](#karakeep)) | Deployed, not checked end to end |
| Files and productivity | Nextcloud | Files, calendar, contacts | A host name with HTTPS is best ([example](networking.md#example-nextcloud-at-a-name-with-a-padlock)); an admin password; minutes to install on first start | Deployed, not checked end to end |
| Files and productivity | Paperless-ngx | Document archive | An admin password; optionally shares for documents and a scans folder | Deployed, not checked end to end |
| Files and productivity | Stirling-PDF | Merge, split, convert and OCR PDFs | Open to anyone who reaches it ([more](#stirling-pdf)) | Deployed, not checked end to end |
| Files and productivity | Syncthing | Keeps folders in sync between your devices | A MicroCloud address (8384 web, 22000 sync); set its sign-in at once ([more](#syncthing)) | Deployed, not checked end to end |
| Files and productivity | Vikunja | To-do lists and projects (lists, kanban, Gantt) | Sign-ups are on until you turn them off ([more](#vikunja)) | Deployed, not checked end to end |
| Home life | Actual Budget | Household budgeting, synced between devices | A host name with HTTPS your browsers trust; set its password at once ([more](#actual-budget)) | Deployed, not checked end to end |
| Home life | Grocy | Cupboards, shopping lists, chores and meal plans | First sign-in `admin` / `admin`: change it at once. Community image (linuxserver.io) ([more](#grocy)) | Deployed, not checked end to end |
| Home life | LubeLogger | Your vehicles' mileage, fuel, services and running costs | Open to anyone until you turn on its sign-in ([how](#lubelogger)) | Deployed, not checked end to end |
| Home life | Mealie | Recipes, meal plans and shopping lists | First sign-in `changeme@example.com` / `MyPassword`: change both at once ([more](#mealie)) | Deployed, not checked end to end |
| Home life | TeslaMate | Your Tesla's drives, charging and battery health, with dashboards | Two MicroCloud addresses. No sign-in: your network only, never the internet ([more](#teslamate)) | Not yet tried |
| Home life | Traccar | GPS tracking: trips, distances and mileage reports | A MicroCloud address (8082 web, 5055 for phones); claim it at once ([more](#traccar)) | Deployed, not checked end to end |
| Media | Audiobookshelf | Audiobooks and podcasts, your place kept on every device | A network share with your audiobooks ([more](#audiobookshelf-and-navidrome)) | Deployed, not checked end to end |
| Media | Calibre-Web | Your Calibre e-book library in a browser | A network share with your Calibre library; first sign-in `admin` / `admin123`: change it at once. Community image (linuxserver.io) ([more](#calibre-web)) | Deployed, not checked end to end |
| Media | Immich | Photo library | 2 to 4 GiB of memory for its machine learning (on the CPU: no GPU yet); a volume or a writable share for uploads | Not yet tried |
| Media | Jellyfin | Media server | A network share with your media. Software transcoding only (no GPU yet) | Deployed, not checked end to end |
| Media | Navidrome | Your music, in a browser or [Subsonic](../GLOSSARY.md#kubernetes) phone apps | A network share with your music ([more](#audiobookshelf-and-navidrome)) | Deployed, not checked end to end |
| Media | Plex | Media server | A network share with your media; a MicroCloud address; a claim token ([example below](#example-plex-with-your-nass-films)). Software transcoding only (no GPU yet) | **Tested end to end** (on an SMB share) |
| Media | VinylFlow | Splits a recording of a record side into tagged tracks, with the tracklist and cover from Discogs | A network share it can write to (SMB with the default user, 1000, is easiest); a free Discogs token. No sign-in: keep it on your network. Community image, built by this project from VinylFlow's releases ([more](#vinylflow)) | Not yet tried |
| Developer tools | code-server | Visual Studio Code in your browser, with a terminal | A password; a host name with HTTPS ([more](#code-server)) | Deployed, not checked end to end |
| Developer tools | Container registry | Your own container images | A user name and password; a host name with HTTPS for Docker and Podman ([more](#container-registry)) | Deployed, not checked end to end |
| Developer tools | Forgejo | Git hosting | A MicroCloud address for Git over SSH (port 22) | Not yet tried |
| Developer tools | JupyterLab | Notebooks in your browser, with Python's scientific libraries | A sign-in token; a host name with HTTPS ([more](#jupyterlab)) | Deployed, not checked end to end |
| Developer tools | n8n | Workflow automation between your apps | Claim its owner account at once; it runs code ([more](#n8n)) | Deployed, not checked end to end |
| Monitoring | Gatus | A status page that checks your sites | An address to watch; no sign-in ([more](#gatus)) | Deployed, not checked end to end |
| Monitoring | Grafana | Dashboards for your own data sources | An admin password ([more](#grafana)) | Deployed, not checked end to end |
| Monitoring | Healthchecks | Alerts when backups and cron jobs stop checking in | Make your account from its pod's shell ([more](#healthchecks)) | Deployed, not checked end to end |
| Monitoring | ntfy | Push notifications to your phone, from scripts and microcloud-ui's alerts | Open to anyone unless you tick **Only signed-in users** ([more](#ntfy)) | Deployed, not checked end to end |
| Monitoring | Prometheus | Metrics from your own exporters | No sign-in: your own network only ([more](#prometheus)) | Deployed, not checked end to end |
| Monitoring | Uptime Kuma | Status page and monitoring | | Deployed, not checked end to end |
| Security and sign-in | Authentik | Single sign-on and user management for your apps | A host name with HTTPS your browsers trust; an admin password ([more](#authentik)) | Not yet tried |
| Security and sign-in | Keycloak | Single sign-on for your apps | A host name with HTTPS your browsers trust; an admin password ([more](#keycloak)) | Not yet tried |
| Security and sign-in | Pocket ID | Simple single sign-on with passkeys | A host name with HTTPS your browsers trust ([more](#pocket-id)) | Not yet tried |
| Security and sign-in | Vaultwarden | Password manager (Bitwarden-compatible) | A host name with HTTPS your devices trust ([how](networking.md#web-addresses-and-https)) | Not yet tried |
| Communication | Matrix (Synapse and Element) | Chat of your own: Synapse with the Element web app | Two host names with HTTPS your browsers trust ([more](#matrix-synapse-and-element)) | Not yet tried |
| Communication | Mattermost | Team chat with channels and threads | Claim its admin account at once ([more](#mattermost)) | Deployed, not checked end to end |
| Network | AdGuard Home | [DNS](../GLOSSARY.md#home-networking-basics) for your network that blocks ads and trackers | A MicroCloud address (port 53). Set it up at once, then try it on one device before your router ([how](#adguard-home)) | Deployed, not checked end to end |
| Network | Pi-hole | [DNS](../GLOSSARY.md#home-networking-basics) that blocks ads and trackers | A MicroCloud address (port 53); an admin password; try one device first ([more](#pi-hole)) | Deployed, not checked end to end |
| Network | Unbound | A private DNS resolver, upstream for Pi-hole or AdGuard Home | A MicroCloud address (port 53). Community image (klutchell) ([more](#unbound)) | Deployed, not checked end to end |
| Home automation | ESPHome | Firmware for your ESP32 and ESP8266 devices | A password ([more](#esphome)) | Deployed, not checked end to end |
| Home automation | evcc | Charge your car from solar surplus or cheap tariffs | Set its password at once ([more](#evcc)) | Deployed, not checked end to end |
| Home automation | Mosquitto | [MQTT](../GLOSSARY.md#kubernetes) broker: the messages smart-home devices use to talk | A MicroCloud address (port 1883). No password: your own network only ([more](#mosquitto)) | Deployed, not checked end to end |
| Home automation | Node-RED | Flow-based automation, its editor behind a password | A password ([more](#node-red)) | Deployed, not checked end to end |
| Home automation | Zigbee2MQTT | Your Zigbee devices on MQTT | A network Zigbee coordinator; an MQTT broker; set it up at once ([more](#zigbee2mqtt)) | Deployed, not checked end to end |
| Games | Factorio | A Factorio server, its map made on the first start | A MicroCloud address (UDP 34197). Community image (factoriotools) ([more](#factorio)) | Deployed, not checked end to end |
| Games | Minecraft Bedrock | A server for Minecraft's phone, tablet, Windows and console edition, new or with your existing world ([example below](#example-minecraft-bedrock-with-your-existing-world)) | A MicroCloud address (TCP 19132 to join, UDP 19140 to 19149 to play); accepting Minecraft's EULA. Community image (itzg) | Deployed, not checked end to end |
| Games | Minecraft Java | A server for Minecraft's Java edition (PC and Mac), new or with your existing world | A MicroCloud address (port 25565); accepting Minecraft's EULA; 2 GiB for Java plus about 1 GiB. Community image (itzg) ([more](#minecraft-java)) | Deployed, not checked end to end |

Most use official images; the community ones are labelled: Minecraft's from itzg, as
Mojang publishes none; BookStack's, Calibre-Web's and Grocy's from linuxserver.io;
Unbound's from klutchell; Factorio's from factoriotools. VinylFlow publishes no image, so
this project builds one from VinylFlow's releases ([more](#vinylflow)).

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
(`mariadb-password`, `mariadb-root-password`); Valkey with `valkey-password`;
MongoDB as
`mongodb://root:<mongodb-root-password>@mongodb:27017/?authSource=admin` (MongoDB 8
needs a CPU with AVX: a VM with a generic CPU model won't start it); NATS as
`nats:4222`, with no password (any app on this cluster can reach it, and its monitoring
on 8222); RabbitMQ as `rabbitmq:5672`, user `admin`, with the
password you gave. These generated passwords are never shown, and your apps use them by
name; to see one, run `env` in a [shell in the pod](apps.md#open-a-shell-in-a-pod). The images, each pinned to a major version or an exact one, never `latest`. The
Minecraft images are pinned, but each start downloads Mojang's latest server.

| Template | Images | Whose |
|---|---|---|
| MariaDB | `mariadb:11.8` | official |
| MongoDB | `mongo:8.0` | official |
| NATS | `nats:2.15-alpine` | official |
| PostgreSQL | `postgres:18` | official |
| RabbitMQ | `rabbitmq:4.3-management-alpine` | official |
| Valkey | `valkey/valkey:9` | official |
| Ghost | `ghost:6`, `mysql:8.4` | official |
| Static website | `nginx:1.30` | official |
| Umami | `ghcr.io/umami-software/umami:3.5.1`, `postgres:18` | official |
| WordPress | `mariadb:11.8`, `wordpress:7` | official |
| BookStack | `lscr.io/linuxserver/bookstack:v26.12.1-ls306`, `mariadb:11.8` | community (linuxserver.io) |
| FreshRSS | `freshrss/freshrss:1.31.0` | official |
| Karakeep | `getmeili/meilisearch:v1.60.2`, `ghcr.io/karakeep-app/karakeep-chrome:159.0.8154.112-r1`, `ghcr.io/karakeep-app/karakeep:0.36.0` | official |
| Nextcloud | `mariadb:11.8`, `nextcloud:35-apache`, `valkey/valkey:9` | official |
| Paperless-ngx | `apache/tika:3.3.1.0`, `ghcr.io/paperless-ngx/paperless-ngx:3.5`, `gotenberg/gotenberg:8`, `postgres:17`, `valkey/valkey:9` | official |
| Stirling-PDF | `ghcr.io/stirling-tools/stirling-pdf:3.6.2` | official |
| Syncthing | `syncthing/syncthing:2.2` | official |
| Vikunja | `vikunja/vikunja:2.9.1` | official |
| Actual Budget | `actualbudget/actual-server:26.12.0` | official |
| Grocy | `lscr.io/linuxserver/grocy:v4.8.0-ls355` | community (linuxserver.io) |
| LubeLogger | `ghcr.io/hargata/lubelogger:v1.7.5` | official |
| Mealie | `ghcr.io/mealie-recipes/mealie:v3.33.0` | official |
| TeslaMate | `postgres:18`, `teslamate/grafana:4.5.0`, `teslamate/teslamate:4.5.0` | official |
| Traccar | `traccar/traccar:6.18` | official |
| Audiobookshelf | `ghcr.io/advplyr/audiobookshelf:2.39.0` | official |
| Calibre-Web | `lscr.io/linuxserver/calibre-web:0.6.28` | community (linuxserver.io) |
| Immich | `ghcr.io/immich-app/immich-machine-learning:v3`, `ghcr.io/immich-app/immich-server:v3`, `ghcr.io/immich-app/postgres:14-vectorchord0.4.3-pgvectors0.2.0`, `valkey/valkey:9` | official |
| Jellyfin | `jellyfin/jellyfin:12` | official |
| Navidrome | `deluan/navidrome:0.65.0` | official |
| Plex | `plexinc/pms-docker:public` | official |
| VinylFlow | `ghcr.io/moon127/vinylflow:0.2.0-beta19-r2` | community (built by this project) |
| code-server | `codercom/code-server:4.151.0` | official |
| Container registry | `registry:3` | official |
| Forgejo | `codeberg.org/forgejo/forgejo:15`, `postgres:17` | official |
| JupyterLab | `quay.io/jupyter/scipy-notebook:lab-4.7.0` | official |
| n8n | `n8nio/n8n:2.50.17` | official |
| Gatus | `twinproduction/gatus:v5.38.0` | official |
| Grafana | `grafana/grafana:13.3` | official |
| Healthchecks | `healthchecks/healthchecks:v5.1` | official |
| ntfy | `binwiederhier/ntfy:v2` | official |
| Prometheus | `prom/prometheus:v3.17.0` | official |
| Uptime Kuma | `louislam/uptime-kuma:2` | official |
| Authentik | `ghcr.io/goauthentik/server:2026.11.1`, `postgres:18` | official |
| Keycloak | `postgres:18`, `quay.io/keycloak/keycloak:26.8` | official |
| Pocket ID | `ghcr.io/pocket-id/pocket-id:v2.5.0` | official |
| Vaultwarden | `vaultwarden/server:1.37.5` | official |
| Matrix (Synapse and Element) | `matrixdotorg/synapse:v1.167.1`, `vectorim/element-web:v1.12.38` | official |
| Mattermost | `mattermost/mattermost-team-edition:11.11`, `postgres:18` | official |
| AdGuard Home | `adguard/adguardhome:v1.0.3` | official |
| Pi-hole | `pihole/pihole:2026.12.0` | official |
| Unbound | `klutchell/unbound:1.26.3` | community (klutchell) |
| ESPHome | `esphome/esphome:2026.12.2` | official |
| evcc | `evcc/evcc:0.321.1` | official |
| Mosquitto | `eclipse-mosquitto:2` | official |
| Node-RED | `nodered/node-red:4.1.20-22` | official |
| Zigbee2MQTT | `koenkk/zigbee2mqtt:2.14.4` | official |
| Factorio | `factoriotools/factorio:2.1.28` | community (factoriotools) |
| Minecraft Bedrock | `itzg/minecraft-bedrock-server:2026.12.1` | community (itzg) |
| Minecraft Java | `itzg/minecraft-server:2026.12.0` | community (itzg) |

## Show only the categories you use

A cluster used for work doesn't need game servers, and a home one may not need developer
tools. A cluster admin chooses which categories the Templates page shows:

1. Go to **Settings → Features (beta)**, under **Kubernetes** (it's there once Kubernetes
   is switched on).
2. Under **App template categories**, untick the ones to hide. Or choose **Home** or
   **Work** to tick a ready-made set, then adjust it; **All** shows everything again.

Each change is saved straight away, for everyone who uses this app. The Templates
page names the hidden categories, so nobody wonders where a template went.

This only tidies the list. **It doesn't stop anyone deploying:** apps already deployed
from a hidden category keep running, and anyone allowed to deploy can still use a hidden
template through the API. To limit who can deploy, use project access
([users and roles](../USERS.md)).

A category added in a later release is shown until you hide it.

## Deploy one

**Claim it before you share it.** Several apps give their admin account to whoever opens
them first (Ghost, Mattermost, n8n, AdGuard Home), or start with a known password
(Umami, BookStack, Mealie). Open each one as soon as it's **Ready** and make it yours:
success is seeing the app, signed in as yourself.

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
     **Check it** stays off until you tick it, and the audit log records who accepted it.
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

- **Images** are each project's own official ones (except those marked community above), pinned to a major version (or an exact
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
- **Per app:** see [Setting up each app](#setting-up-each-app) for the newer templates. Nextcloud upgrades one major version at a time. Vaultwarden: turn sign-ups
  off once your accounts exist. Immich reads existing photos read-only at `/mnt/photos`.
  WordPress and Uptime Kuma set up their admin account on their first page.
- **Health checks only mark an app Ready:** like any new check, a template's doesn't
  restart the app unless you tick **Also restart it when the check keeps failing**, so an
  app that takes minutes to start (installing, migrating, downloading) isn't restarted
  part-way. Some, such as Nextcloud and Paperless, and Factorio (UDP only), have none.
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

Bedrock is the edition of Minecraft on phones, tablets, Windows and consoles. This runs
a server for it on your cluster, either with a new world or with the one from your old
server.

**Before you start:**

- You need a [Kubernetes cluster](clusters.md) with
  [MicroCloud addresses](networking.md#address-pools). A Small node is enough.
- **Consoles:** Xbox, PlayStation and Switch can't add a server by its address without a
  workaround, which isn't covered here. Phones, tablets and Windows can.
- **The image is a community one,** made by itzg, not by Mojang or Microsoft. Each time
  it starts, it downloads Mojang's Bedrock server, always the latest release, so it
  keeps up with players' devices.
- **Running it means accepting the
  [Minecraft End User License Agreement](https://www.minecraft.net/en-us/eula).** The form
  asks you to tick that you do.
- To keep an existing world, you need a NAS share you can copy files to.

**Its ports:** players join on TCP 19132, then each plays over a UDP port of 19140 to
19149. (Older Bedrock servers used UDP 19132; servers since version 1.26.50 join over
TCP instead.)

### A new world

**From a template → Minecraft Bedrock → Use it.** Tick the licence, choose a new
[stack](../GLOSSARY.md#kubernetes) (`games`), and leave the address empty for the next
free one. **Check it** shows the address it will use. Then **Deploy**. Then
[connect](#connect).

### Bring your existing world and settings

1. **Stop the old server,** so its world is saved and nobody plays on while you copy.
2. **Copy its files into a folder on your NAS share,** laid out as on the old server.
   On an old PC, that's the folder holding `bedrock_server` (or `bedrock_server.exe`)
   and `server.properties`. You want:
   - `worlds/` (your world is the folder inside it, named after the world);
   - `server.properties`, `allowlist.json` and `permissions.json`, if it has them
     (servers older than 1.18 call the allow list `whitelist.json`: rename it
     `allowlist.json`).

   From a server at a hosting company, download these from its control panel. From a
   world on a phone or PC (not a server), export it in the game (in the worlds list,
   the world's **Edit** button, then **Export World**: a `.mcworld` file), rename it to
   `.zip`, and unpack it into `worlds/<world name>/`.
3. **Add the share** on the cluster's **Volumes** page (**Add a network share**;
   read-only is fine), as in [the Plex example](#example-plex-with-your-nass-films), so
   that it points at **that folder**, not the whole NAS share: for SMB, give the share and
   the folder in **Share (and folder, optionally)** (`games/minecraft`, say); for NFS,
   the **Export path** down to the folder. `worlds/` and `server.properties` must be right
   inside it.
4. **Deploy the template,** choosing the share under **Start from an existing server's
   files**. Make **Its worlds and settings (GiB)** bigger than the folder. Copy these
   answers from your old `server.properties`, as the form's answers replace those lines:
   **Server name** (`server-name`), **World name** (`level-name`: it must match the folder
   under `worlds/` exactly, spaces included), **Game mode** (`gamemode`), **Difficulty**
   (`difficulty`) and **Most players at once** (`max-players`). If the old server had an
   [allow list](../GLOSSARY.md#kubernetes), tick **Only players on an allow list may
   join**: the copied `allowlist.json` is used, or list the players here.

![Deploying Minecraft Bedrock from an existing server's files](../screenshots/k3s-minecraft.png)

Before its first start, the server's new volume gets a copy of the folder: once only.
The share isn't changed, and later restarts don't copy anything again.

### Connect

The first start takes a few minutes: it downloads Mojang's server. When the app's page
says **Ready**, it's **Reached at** an address such as `192.168.1.242`. In Minecraft,
**Play → Servers → Add Server**: that address, port `19132`.

**You should see your world, not a new one.** If you see a new world (the files landed a
folder too deep, or the world name doesn't match), start again: delete the app **and its
volume** (deleting an app asks whether to keep its volume: don't), fix the share's
folder or the world name, and deploy again. A volume that already has files is never
copied into, so deploying again over the old volume changes nothing.

**Once your world is there,** let go of the share: **Edit** the app, untick **Keep
mounting old-minecraft** (your share's name), and save. Until then the share stays
mounted, so the server won't start while the NAS is away, and the share can't be removed.

**If it never gets to Ready,** look at the app's events and logs on its page, and
[troubleshooting](troubleshooting.md).

### Good to know

- **It updates itself:** every start fetches the latest Mojang server. Back the world up
  before restarting after a Minecraft update: a [snapshot of its
  volume](storage.md#snapshots), taken while it's stopped (**Scale** on the app's page,
  to 0 to stop it, then back to 1; it needs manage in the project).
- **The server's console** (commands such as `op`) isn't offered: set permissions in
  `permissions.json`, or use a [shell in its pod](apps.md#open-a-shell-in-a-pod).
- **"You're not invited to play on this server"** means the allow list is on and that
  player isn't on it.

### Advanced

**Why the address matters.** During the handshake, the server tells each player which
address and UDP port to play on. It gives its MicroCloud address, which players on your
own network can reach. That address is also written into the app's `SERVER_UDP_PORTS`
variable (**Edit** the app, under **Environment**): if you change the app's
address later, change that too. If players can join but not play, something between
them and the server is blocking UDP 19140 to 19149. Ten ports are set aside; more
players than that at once may not all get on.

**Playing from the internet.** First tick **Only players on an allow list may join**, or
anyone who finds the address can play. The server must then give out your public
address instead: set `SERVER_UDP_PORTS` to `<public address>:19140-19149:19140-19149`,
and forward TCP 19132 and UDP 19140 to 19149 on your router to the MicroCloud address
([reaching apps from outside](networking.md#reaching-apps-from-outside-your-home)). Check
first that your router does [hairpin NAT](../GLOSSARY.md#home-networking-basics):
players at home then also reach the server through your public address, and without it
they can't connect. If your public address changes, change the setting again.

**Copy a world in later, without a NAS.** With [the admin
kubeconfig](access.md#your-own-kubeconfig):
`kubectl -n games cp ./worlds/<world> <pod name>:/data/worlds/`, with the pod's name as
the app's page shows it under **Pods**. Then **Edit** the app so **World name** matches
the folder, and save: the app restarts with it. To replace the world the server is
running, have everyone leave first: the server saves its loaded world when it stops.

## Setting up each app

What to do first, and what to know, for the newer templates.

### RabbitMQ

Other apps in the stack reach it as `rabbitmq:5672`, signed in as `admin` with the
password you gave. Its management page is on port 15672, by host name or MicroCloud
address: on an address it's plain http, so the password travels unencrypted. The password
is set on the first start only: change it later in the management page.

### Ghost

**Open `/ghost` on its address straight after deploying** to make the owner account: until
then, anyone who reaches it can. Staff invitations and Ghost's emailed check on a new
device's sign-in need mail, which you add by editing the app, under **Environment**
([changing an app](apps.md#change-an-app)): `mail__transport` and `mail__options__*`
(Ghost's own docs list them). The template turns the device check off until then, so
you can't be locked out; once mail works, set `security__staffDeviceVerification` to
`true`. Newsletters are set up in Ghost's own settings.

### Static website

Choose the [network share](storage.md#add-a-share) holding your site: its top level is the
site's root, with `index.html` there. It only reads the share, so a read-only share is
enough, and changes there show at once. Success: its **Reached at** address shows your
`index.html`; a *403* means there's no `index.html` at the share's top. It serves files
only, no PHP or other code, and never hidden files such as `.git` or `.env` (except
`.well-known/`, for `security.txt` and app links).

### Umami

Sign in first as `admin` with the password `umami`, then change it at once. Add your
websites in its settings and put its tracking script on their pages. Your visitors must
reach the address the script loads from, and a website on HTTPS won't load an http
script: give it a host name with HTTPS for a public website.

### BookStack

Sign in first as
`admin@admin.com` with the password `password`, then change both at once. Its address is
written into its links: give the host name people will use from the start. If you change
it later, links and images break until `APP_URL` is updated (**Edit** the app, under
**Environment**) and BookStack's own command for changing it is run.

### FreshRSS

**Open it straight after deploying:** its first page sets it up and makes the admin
account, and until then anyone who reaches it can. It fetches feeds every 20 minutes.
For phone apps, tick **Allow API access** under **Administration → Authentication**, then
set an API password in each user's **Profile**.

### Karakeep

**Make your account straight after deploying:** the first becomes the admin, and anyone
who reaches it can sign up until you turn sign-ups off (**Edit** the app, under
**Environment**: `DISABLE_SIGNUPS` to `true`). It keeps a copy of each page you save,
through a headless Chrome in the same stack, and searches them all. Phone apps and
browser extensions connect to its address.

### Stirling-PDF

Anyone who can reach it can use it. It keeps no documents (each is processed and handed
back), but keep it on your own network. Converting office documents and OCR use a lot of
CPU and memory.

### Syncthing

**Open its web page (port 8384) straight after deploying** and set its sign-in, as it
asks at the top: until then, anyone who reaches it can see and change what you sync. On
its MicroCloud address the page is plain http, so also tick **Use HTTPS for GUI** in its
settings (your browser then warns about its own certificate: accept it).

**To pair a device:** in its web page, **Actions → Show ID** gives its device ID. On your
computer or phone, in Syncthing, **Add Remote Device**, paste the ID, and under
**Advanced → Addresses** enter `tcp://<its address>:22000` (local discovery doesn't cross
the cluster's load balancer). Accept the device on the cluster's side, then share a
folder between them.

**To keep it on your NAS,** choose a read-write network share when you deploy, and when
you accept a shared folder on the cluster's side, set its **Folder Path** to
`/var/syncthing/share/<name>`. Anywhere else, it's on the app's own volume and counts
against its size. Success: the folder shows **Up to Date**, and the files appear on the
NAS.

### Vikunja

To-do lists and projects, as lists or kanban boards (cards in columns). Anyone who
reaches it can make an account while sign-ups are on. Make yours first. Then turn them
off: **Edit** the app and, under **Environment**, set
`VIKUNJA_SERVICE_ENABLEREGISTRATION` to `false`.

To start with sign-ups off instead, untick **Anyone who reaches it may make an account**
and make accounts with [the admin kubeconfig](access.md#your-own-kubeconfig) (its image
has no shell): `kubectl -n <stack> exec -it <pod name> -- /app/vikunja/vikunja user
create -u <name> -e <email>`.

### Actual Budget

It needs a host name with HTTPS your browsers trust: its web app won't load over plain
http. **Open it straight after deploying** to set its server password: until then, anyone
who reaches it can. Each device keeps a copy of your budgets and syncs through it.

### Grocy

Sign in first as `admin` with the password `admin`, then change it at once (top right,
user settings). Phones use it in the browser, or with a Grocy app pointed at its
address.

### LubeLogger

It's open to anyone who can reach it until you turn on its sign-in: **Settings → Enable
Authentication**, and make a password. After a restart you sign in again.

### Mealie

Sign in first as `changeme@example.com` with the password `MyPassword`, then change both
at once. Sign-ups are off: invite your household from its settings.

### TeslaMate

**Anyone on your network can see where your car has been:** TeslaMate's own page has no
sign-in, and anyone who reaches it can change its settings too. Never forward it from
the internet. It takes two MicroCloud addresses: one for TeslaMate (port 4000) and one for
its dashboards, Grafana (port 3000), which is reachable on your network as well, behind
its password.

1. Open TeslaMate's page and sign in to Tesla with an access token and a refresh token,
   which you get from a token app as [TeslaMate's docs](https://docs.teslamate.org/docs/faq)
   describe, and paste in. Success: your car shows as asleep or online.
2. In TeslaMate's **Settings**, set the dashboards' address to
   `http://<Grafana's address>:3000`, so its links work.
3. Sign in to Grafana as `admin` with the password you gave. It's set on the first start
   only: change it later in Grafana.

MQTT is off, so Home Assistant can't connect to it.

### Traccar

It records where your phones and vehicles go, with trips, distances and mileage reports:
the readings come in on their own (LubeLogger is for typing them in). **Open it on port
8082 straight after deploying** to make the first account, which becomes the admin, then
turn off **Registration** under **Settings → Server**.

Phones report with the **Traccar Client** app, to its address on port 5055; success is
the device showing as online under **Devices**. A phone off your home network can't reach
it unless you forward the port. GPS trackers use other ports, often UDP as well as TCP,
which you add by editing the app. It holds your family's movements, over plain http on
its address: give it a strong password, and keep it on your own network.

### Audiobookshelf and Navidrome

Each reads your files from a network share, read-only. In Audiobookshelf, add a library
from `/audiobooks`; podcasts it downloads need a share it can write to. Navidrome finds
your music at `/music`; phone apps that speak [Subsonic](../GLOSSARY.md#kubernetes)
connect to the same address. Each makes its admin account on its first page.

### VinylFlow

VinylFlow turns a recording of a record side (a WAV or AIFF) into tagged tracks: it finds
where each track starts, fetches the tracklist and cover from Discogs, and saves FLAC,
MP3 or AIFF to your NAS. It hasn't been tried on a real cluster yet with a real record:
tell us how it goes.

**Before you start:**
- **A free Discogs account and its token.** Sign in on discogs.com, open **Settings →
  Developers** and choose **Generate new token**. Copy it and keep it private, like a
  password.
- **A NAS account just for the cluster,** that can write to the folder your albums go in
  (say `mcui-vinyl`).

**Then:**
1. **Add the share** (a cluster admin, on the cluster's Volumes page: **Add a network
   share**, [how](storage.md#add-a-share)). **Not sure? Use SMB**, the kind of share
   Windows and Macs use: give it the NAS account, **untick Read-only** (VinylFlow
   writes to it), and leave **Files appear as user** and group at 1000, the defaults
   (VinylFlow runs as user 1000). Call it `albums`.
2. **From a template → VinylFlow → Use it.** Choose `albums`, paste the token, and tick
   **on a MicroCloud address** (a host name needs the cluster's [web
   address](networking.md#web-addresses-and-https) set up first). **Check it**, then
   **Deploy**.
3. When it's **Ready**, open `http://<its address>:8000`. Success: VinylFlow's upload
   page.
4. Upload a recording, check the tracks it found, choose the Discogs release and export.
   The album lands in the share as `Artist - Album/A1-Track.flac` (or MP3 or AIFF), with
   `folder.jpg`, ready for Plex, Jellyfin or Navidrome.

**Where things are kept:**
- **The token:** given in the form, it's kept as the app's secret. Typed on VinylFlow's
  own page instead, it's saved in plain text in VinylFlow's settings on its volume, and
  from then on it's used instead of the form's. Not sure? Give it in the form.
- **Recordings:** an upload is a copy, kept on VinylFlow's own volume while you work and
  deleted after two hours. A 24-bit/96 kHz side is about 1 GB: the default 20 GiB holds a
  good stack of them.
- **Recordings to import (optional):** to skip uploading large files through your
  browser, copy them into a folder on the NAS, add it as a share (read-only is fine), and
  choose it as **Recordings to import**. VinylFlow only reads it: your originals are
  never changed.

**VinylFlow has no sign-in.** Anyone who can reach it can upload, write anywhere in your
albums share (it can change where it saves), change its settings, and use your Discogs
token. Keep it on your own network: don't forward a port on your router to it, and don't
give it a host name in public DNS.

**With NFS instead of SMB:** VinylFlow writes as user and group 1000, and NFS passes those
numbers to the NAS as they are. Either make the export's folder writable by 1000 (on a
Linux server, `chown -R 1000:1000` on it), or have the NAS treat every client user as one
account that can write: **Squash all users** (QNAP and Synology; UniFi has it in the
share's NFS settings), or `all_squash,anonuid=<uid>,anongid=<gid>` in `/etc/exports`.
`root_squash` alone isn't enough, since VinylFlow doesn't run as root. Untick
**Read-only** when you add the share.

**About its image:** VinylFlow publishes none, so this project builds
`ghcr.io/moon127/vinylflow` from VinylFlow's latest release, at its exact code on
GitHub (MIT licence), with a public [GitHub Actions
workflow](https://github.com/moon127/microcloud-ui/blob/main/.github/workflows/vinylflow.yml):
an Ubuntu base, run as an ordinary user rather than root. Before it's published it must
pass VinylFlow's own tests (all but two that need files outside the image) and a
locked-down run. It's rebuilt weekly for security fixes, as `<version>-r2`, `-r3` and so
on, and a published tag never changes. A new image reaches the template only after it's
been reviewed here, in a later release of this app.

### Calibre-Web

Choose the network share holding your Calibre library (the folder with `metadata.db`),
read-write if you want to upload books. Sign in first as `admin` with the password
`admin123`, change it at once, then point it at `/books`. Don't change the library in
desktop Calibre while Calibre-Web is running: its database can be corrupted over SMB or
NFS.

### code-server

Anyone who signs in gets a terminal in the app and its files, so give it a host name
with HTTPS: on a MicroCloud address it's plain http, and the password travels
unencrypted. Your projects live in `/home/coder`, on its volume.

### Container registry

Push and pull with the user name and password you gave; only the password's hash is
kept, in the app's write-only secret values.

**Not sure? Give it a host name with HTTPS** your computers trust. Then `docker login
registry.example.com`, and success is `docker push registry.example.com/myimage:1`
working. On a plain MicroCloud address the password travels unencrypted, and every
client must be told to allow it: Docker with `"insecure-registries"` in
`/etc/docker/daemon.json`, Podman with `insecure = true` for it in
`/etc/containers/registries.conf`.

**Apps on this cluster** pull from it only if its nodes trust it: with the cluster's own
CA or an http address, that needs `/etc/rancher/k3s/registries.yaml` on each node; with Let's Encrypt it just works.

**To change its password:** on any Linux machine, `htpasswd -nB <your user name>` (from
`apache2-utils`, or `httpd-tools`) asks for the new one and prints `<user>:<hash>`. Then
**Edit** the app and, under **Environment**, paste the part after the colon as
`REGISTRY_HASH`.

**Freeing space:** deleting an image (by digest, with a tool such as `skopeo delete`)
frees nothing until a garbage collection, in a [shell in its pod](apps.md#open-a-shell-in-a-pod):
`registry garbage-collect /etc/distribution/config.yml`. Run it when nothing is pushing:
a push during it can corrupt images.

### JupyterLab

Sign in with the token you gave. Anyone who signs in can run any code in the app, with a
terminal: give it a host name with HTTPS (on a MicroCloud address the token travels
unencrypted), and share the token only with people you'd trust with that. Only `work/`
is kept, on its volume: the rest of the home folder, packages you install with `pip`
included, is lost when the app restarts, so keep a requirements file in `work/`.

### n8n

**Open it straight after deploying** to make the owner account: until then, anyone who
reaches it can. Its workflows run code (its **Code** node runs JavaScript or Python) that
can reach anything the cluster can. Webhooks (other services calling n8n) need a host
name the senders can reach. On a MicroCloud address it's plain http, so your sign-in
travels unencrypted.

Its stored credentials are encrypted with a generated stack secret. Keep the stack's
secrets whenever you keep its volume: with the volume but a new secret, n8n won't start;
with the secret but no volume, its credentials are gone.

### Gatus

It starts by watching the one address you gave. Add more by editing the app's config file
(**Edit**, under **Config files**: `/config/config.yaml`), one entry each under
`endpoints:`:

```yaml
  - name: nas
    url: "http://192.168.1.10"
    interval: 5m
    conditions: ["[STATUS] == 200"]
```

Keep the `storage:` block, or its history is lost. The status page has no sign-in: anyone
who reaches it sees what you watch.

### Grafana

Sign in as `admin` with the password you gave. It's set on the first start only:
changing it by editing the app does nothing, so change it in Grafana itself.

### Healthchecks

Make your account from a [shell in its pod](apps.md#open-a-shell-in-a-pod):
`/opt/healthchecks/manage.py createsuperuser`, then sign in with that email and password.
Sign-ups are off, as they email a link: to use them, add its `EMAIL_*` settings and set
`REGISTRATION_OPEN` to `True` (**Edit** the app, under **Environment**). Your scripts ping
its address when they run. To be told when one misses, add an integration first (ntfy, a
webhook, Telegram…) or its email settings: until then a missed ping only shows on its
page.

### ntfy

It's open to anyone who finds it unless you tick **Only signed-in users**. Then, in a
[shell in its pod](apps.md#open-a-shell-in-a-pod):

- `ntfy user add --role=admin <name>` makes a user (one who isn't an admin also needs
  `ntfy access <name> <topic> rw`);
- `ntfy token add <name>` makes an access token, for scripts and for microcloud-ui.

To send microcloud-ui's alerts there, make a cluster channel ([alerts](../ALERTS.md)), with
a token if it's private. iPhones get instant notifications from your own server only
through ntfy.sh's relay, which the template doesn't set up.

### Prometheus

It starts by collecting its own metrics. Add *exporters* (small programs, such as
node_exporter, that publish a machine's metrics) by editing the app's config file
(**Edit**, under **Config files**: `/etc/prometheus/prometheus.yml`):

```yaml
  - job_name: nas
    static_configs:
      - targets: ["192.168.1.10:9100"]
```

Metrics are kept for the time you chose (30 days by default), with no cap on size: a
full volume stops it, so size the volume to match. It has no sign-in: keep it on your own
network. Grafana in the same stack reaches it as `http://prometheus:9090`.

### Authentik

Single sign-on and user management. It needs a host name with HTTPS your browsers trust;
its first start takes a minute or two, and a blank page meanwhile is normal. Open
`https://<host>/` and sign in as `akadmin` with the password you gave: it's set on the
first start, so nobody can claim it before you (change it later in Authentik itself).

**To connect an app:** make a **Provider** (choose OAuth2/OpenID), then an
**Application** that uses it, and give the app the client ID and secret Authentik shows.
microcloud-ui connects the same way ([single
sign-on](../USERS.md#single-sign-on-with-openid-connect)). Uploaded icons and custom
templates aren't kept over a restart.

### Keycloak

Single sign-on: one account to sign in to all your apps. It needs a host name with HTTPS
your browsers trust ([web addresses and HTTPS](networking.md#web-addresses-and-https)),
and the first start takes a minute or two. Still not **Ready** after five? Look at the
app's log on its page: the usual cause is the host name or its certificate.

1. Sign in to its admin console as `admin` with the password you gave. That account is
   temporary: make a permanent admin, then delete it (changing its password by editing
   the app does nothing).
2. Make a *realm* for your team (`team`, say): a separate set of users and apps. Keep
   `master` for Keycloak's own admins. Add your people to it.
3. Connect each app to it through its own guide's OpenID Connect sign-in. The issuer is
   `https://<host>/realms/<realm>`.

**microcloud-ui** can sign in through it too ([single sign-on](../USERS.md#single-sign-on-with-openid-connect)):
its server must trust Keycloak's certificate, not only your browsers. Keycloak marks email
addresses unverified by default, so if microcloud-ui only lets in addresses at your
domain, nobody gets in until you tick **Email verified** on each user, or turn on the
realm's email check.

### Pocket ID

Single sign-on with *passkeys*: you sign in with your phone's or laptop's fingerprint or
PIN instead of a password. It needs a host name with HTTPS your browsers trust: passkeys
work only there, and they're tied to that name, so changing it later means registering
them again. **Open `/setup` straight after deploying** to make the admin account and its
passkey; until then, anyone who reaches it can. Register a second passkey (another
device) in case you lose one. Apps (microcloud-ui too,
[single sign-on](../USERS.md#single-sign-on-with-openid-connect)) connect to it through
OpenID Connect.

### Matrix (Synapse and Element)

Chat of your own. It needs two host names with HTTPS your browsers trust, [set up
first](networking.md#web-addresses-and-https): one for the server, `matrix.example.com`
say (users are `@you:matrix.example.com`, and that can't change later), and one for
Element, the web app, `chat.example.com` say.

**Make each account** in a [shell in the **synapse** pod](apps.md#open-a-shell-in-a-pod):
`register_new_matrix_user -c /data/homeserver.yaml http://localhost:8008`. It asks for a
user name, a password and "Make admin": answer `yes` for your own account and `no` for
the family's. Nobody can sign up on their own.

**Success:** you sign in to Element and send a message. Phone apps (Element X, say) sign
in with the server's host name; `https://<server>/.well-known/matrix/client` should
answer with its address, which they need to find it.

*Federation*, chatting with people on other Matrix servers such as matrix.org, is off:
other servers can't reach yours, as they look for port 8448 or the server's
`/.well-known/matrix/server`. It keeps its data in SQLite, fine for a family; for a team,
plan a move to PostgreSQL (Synapse's `synapse_port_db`). Its settings are
`/data/homeserver.yaml`, made on the first start.

### Mattermost

**Open it straight after deploying** to make the first account, which becomes the system
admin: until then, anyone who reaches it can. Its settings are kept in its database.
Phone and desktop apps connect to the same address; phone apps want a host name with
HTTPS. Phone notifications go through Mattermost's own free service, with no guarantee
of delivery, and the message text goes with them unless you choose **Generic
description** (**System Console → Push Notifications**).

### AdGuard Home

1. **Set it up straight away,** at `http://<its address>:3000` (keep its DNS on port 53,
   put the admin page on port 80). Until then, anyone on your network who opens that page
   can make its admin account.
2. **Set its rate limit to 0** (**Settings → DNS settings → Rate limit**). Every query
   reaches it from one of the cluster's few nodes, not from each device, so the default
   limit would throttle your whole house. For the same reason, per-device statistics and
   rules don't work.
3. **Try it on one device** first: set that device's DNS server to the address. Success
   looks like a page full of ads showing none, and AdGuard's **Query log** filling up.
4. **Then your router:** in its [DHCP](../GLOSSARY.md#home-networking-basics) settings,
   set the DNS server it gives your devices to the address, with a second DNS server
   (your router's own, or your provider's) for while the app restarts.

It answers anyone who reaches its address: never put it on one the internet can reach,
where it would be an open resolver used in attacks.

**If the cluster stops,** devices using it can't look names up and "the internet is
down". To undo it, set your router's DNS back.

### Pi-hole

Not sure whether this or [AdGuard Home](#adguard-home)? Use AdGuard Home, and run only
one of them for your network. Pi-hole answers DNS on port 53 at its MicroCloud address,
with its admin page at `http://<its address>/admin`: plain http, so its password travels
unencrypted. It sees every query as coming from one of the cluster's nodes, so
per-device statistics and rules don't work. It answers anyone who reaches its address:
never put it on one the internet can reach.

1. **Try it on one device** first: set that device's DNS server to the address. Success
   looks like a page full of ads showing none, and Pi-hole's **Query Log** filling up.
2. **Then your router:** set the DNS server it gives your devices to the address, with a
   second one (your router's own, or your provider's) for while the app restarts.

**If the cluster stops,** devices using it can't look names up. To undo it, set your
router's DNS back. Its admin password is set on every start from the one you gave:
change it by **Edit**ing the app (under **Environment**,
`FTLCONF_webserver_api_password`), not in Pi-hole's own settings.

### Unbound

A DNS resolver of your own: it asks the internet's root servers itself, not your
provider. It answers on port 53 at its MicroCloud address, to anyone who reaches it:
never put it on an address the internet can reach.

**As the upstream of Pi-hole or AdGuard Home** (the server they ask in turn), use
Unbound's MicroCloud address, which stays the same when it's redeployed; they can't look
up names inside the cluster:

- **Pi-hole:** **Settings → DNS**, untick every upstream server, and under **Custom DNS
  servers** enter `<Unbound's address>#53`.
- **AdGuard Home:** **Settings → DNS settings → Upstream DNS servers**,
  `<Unbound's address>:53`.

Success: their query log shows answers forwarded to that address.

### ESPHome

Sign in as `admin` with the password you gave. It checks each device by its name
(`<name>.local`), which doesn't reach it through the cluster's load balancer (the
cluster's front door, which your network's broadcasts don't cross): give each device a
fixed address (`wifi: use_address:` in its config) or a name your router resolves. It
updates devices over the network; a device's first flash is over USB from your own
computer. Building firmware uses a lot of CPU and memory for a minute or two.

### evcc

**Open it straight after deploying** to set its admin password: until then, anyone who
reaches it can. Then add your charger, meters and car in its own setup pages, by their
addresses: it can't discover them through the cluster's load balancer.

### Mosquitto

It takes connections without a password, speaks plain MQTT only (no encryption or
websockets), and keeps no messages over a restart, retained ones included (Home
Assistant's discovery goes with them). Keep it on your own network; never forward it from
the internet. Other apps in the stack reach it as `mosquitto:1883`.

### Node-RED

Sign in to its editor as `admin` with the password you gave. Only a *hash* of it is kept
(a scrambled form the password can be checked against, but not read back from), in the
app's write-only secret values. Its flows run code (the **function** node) that can reach
anything the cluster can, so share the password only with people you'd trust with that,
and give it a host name with HTTPS (on a MicroCloud address the password travels
unencrypted). Mosquitto in the same stack is `mosquitto:1883`.

**To change its password:**

1. On the app's page, open a [shell in its pod](apps.md#open-a-shell-in-a-pod).
2. Run `cd /usr/src/node-red && npx node-red admin hash-pw` and type the new password.
   It prints a line starting `$2`: that's the hash.
3. **Edit** the app and, under **Environment**, paste it as the new value of
   `NODE_RED_ADMIN_HASH`, then save. The app restarts; sign in with the new password.

Only the first 72 bytes of a password count.

### Zigbee2MQTT

It needs a Zigbee coordinator on your network (the radio your Zigbee devices talk to,
one with Ethernet or Wi-Fi such as an SLZB-06: the cluster has no USB) and an MQTT
broker: deploy [Mosquitto](#mosquitto) first, into the same stack. **Open it straight
after deploying:** its first page asks for both. The coordinator is
`tcp://<the coordinator's address>:6638` (SLZB-06; check yours), and the MQTT server
`mqtt://mosquitto:1883`. Success: the coordinator shows under **Settings → About**, and
**Permit join** pairs a device. Its web page has no sign-in until you set one (an auth
token, under **Settings → Frontend**): until then, anyone who reaches it can change your
devices.

### Factorio

Players connect with their own copy of the game (the server is free): **Multiplayer →
Connect to address**, its **Reached at** address. It makes a new map on its first start;
its server settings are in `config/` on its volume. For friends outside your home, first
set `game_password` in `config/server-settings.json`, then forward UDP 34197 on your
router: otherwise anyone who finds it can join.

**To bring a save:** get it onto its volume, either with [the admin
kubeconfig](access.md#your-own-kubeconfig) (`kubectl -n <stack> cp ours.zip <pod
name>:/factorio/saves/ours.zip`) or, in a [shell in its pod](apps.md#open-a-shell-in-a-pod),
by downloading it from a link (`curl -o /factorio/saves/ours.zip <link>`). Then **Edit**
the app and, under **Environment**, add `LOAD_LATEST_SAVE` = `false` and `SAVE_NAME` =
`ours`, and save: the app restarts on your save. (Left alone it loads the newest save,
which is the map it saves as it stops.)

### Minecraft Java

The Java edition (PC and Mac) works like
[Bedrock's](#example-minecraft-bedrock-with-your-existing-world): the same licence to
accept, the community image, a new world or an old server's files copied in once, and
letting go of the share afterwards. What's different:

- **For children,** type their names under **Only these players may join**: that's the
  *whitelist*, Java's name for an [allow list](../GLOSSARY.md#kubernetes). Names are
  checked with Mojang. Never forward port 25565 from the internet without it. Emptying
  the field later doesn't turn it off: change `whitelist.json` and `server.properties`
  from a [shell in its pod](apps.md#open-a-shell-in-a-pod).
- **Its files:** the world is a folder named after it at the top level (`world/`, no
  `worlds/`), with `server.properties`, `ops.json` and `whitelist.json` beside it. A Paper
  or Spigot server also has `world_nether/` and `world_the_end/`: copy those too. It runs
  the plain (vanilla) server, so plugins and mods don't come across. Left empty, the
  whitelist answer keeps a copied `whitelist.json` as it was.
- **Copy these answers from your old `server.properties`:** **World name** (`level-name`),
  **Server description** (`motd`), **Game mode** (`gamemode`), **Difficulty**
  (`difficulty`) and **Most players at once** (`max-players`).
- **Memory:** 2 GiB for Java by default (**Java heap**), plus about 1 GiB more on the
  node. A Small node is enough for a few players; give a big world or many players
  Medium ([how big a cluster](#the-templates)).

**Connect:** when the app's page says **Ready**, open Minecraft: **Multiplayer → Add
Server**, the **Reached at** address (port 25565). You should see your world; if you see
a new one, [start again](#connect) as for Bedrock.

**It updates itself:** every start runs the latest Minecraft release, which upgrades the
world for good, and players need the same version to join. Before restarting after an
update, stop it (**Scale** to 0) and [snapshot its volume](storage.md#snapshots).

## Your own apps

To run an app that has no template, [import its Docker Compose file](apps.md#import-a-docker-compose-file)
or use **Deploy an app**. (New templates are added to microcloud-ui itself:
[writing a template](../dev/TEMPLATES.md), for developers.)

---

Next: [Reaching your apps](networking.md) · Back to [the Kubernetes guide](../KUBERNETES.md)
