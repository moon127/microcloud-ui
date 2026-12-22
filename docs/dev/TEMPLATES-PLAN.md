# Kubernetes app templates: categories and more of them (D116)

The owner's go-ahead, 2026-12-21: "+1 to implement". Towards **0.10.0**. Users' guide:
[templates](../kubernetes/templates.md); writing one: [TEMPLATES.md](TEMPLATES.md).

## Decisions (owner, 2026-12-21)

- **Categories**, one per template, that a cluster admin can hide on Settings
  (Kubernetes), with **Home** and **Work** shortcuts that tick a set. Hiding declutters
  the gallery; it isn't access control (deployed apps stay; roles are their own future
  review). The setting keeps the *hidden* ones, so a category a release adds shows.
- **Community images are fine** (Minecraft's, from itzg), **labelled** "Community image"
  with who maintains it; templates with the project's own images say "Official image".
- **A licence the software asks you to accept** (Minecraft's EULA) is shown to the user
  with its link and must be ticked (`agree` questions), never accepted silently; the
  audit records who accepted it.
- **What's been tried** is on every card: tested end to end, deployed, or not yet tried.
  Many templates, honestly labelled, rather than few.
- Minecraft Bedrock first, with a guide to bringing an existing world and config.
- Car mileage: LubeLogger in the first batch; Traccar and TeslaMate later.

## Categories

| id | Name | Home | Work | Templates (2026-12-22) |
|---|---|---|---|---|
| `building-blocks` | Building blocks | ✓ | ✓ | MariaDB, MongoDB, NATS, PostgreSQL, RabbitMQ, Valkey |
| `websites` | Websites |  | ✓ | Ghost, Static website, Umami, WordPress |
| `productivity` | Files and productivity | ✓ | ✓ | BookStack, FreshRSS, Karakeep, Nextcloud, Paperless-ngx, Stirling-PDF, Syncthing, Vikunja |
| `home-life` | Home life | ✓ |  | Actual Budget, Grocy, LubeLogger, Mealie, TeslaMate, Traccar |
| `media` | Media | ✓ |  | Audiobookshelf, Calibre-Web, Immich, Jellyfin, Navidrome, Plex |
| `developer` | Developer tools |  | ✓ | code-server, Container registry, Forgejo, JupyterLab, n8n |
| `monitoring` | Monitoring | ✓ | ✓ | Gatus, Grafana, Healthchecks, ntfy, Prometheus, Uptime Kuma |
| `security` | Security and sign-in | ✓ | ✓ | Authentik, Keycloak, Pocket ID, Vaultwarden |
| `communication` | Communication |  | ✓ | Matrix (Synapse and Element), Mattermost |
| `network` | Network | ✓ |  | AdGuard Home, Pi-hole, Unbound |
| `home-automation` | Home automation | ✓ |  | ESPHome, evcc, Mosquitto, Node-RED, Zigbee2MQTT |
| `games` | Games | ✓ |  | Factorio, Minecraft Bedrock, Minecraft Java |

## Steps

**T1, categories and labels:** the template format's `category`, `tested`, `community`
and the `agree` question kind (with `link`); the gallery grouped by category, with a
search box and the labels; Settings → Features → Kubernetes: the categories to show, and
Home / Work; the guide grouped by category; GLOSSARY; screenshots.

**T2, seeding a volume plus Minecraft Bedrock:** a template can start a new volume from a
share's files (copied once, on the first start, only into an empty volume); Minecraft
Bedrock (`itzg/minecraft-bedrock-server`; NetherNet since 1.26.50: TCP 19132 to join,
UDP 19140-19149 to play, on a MicroCloud address; EULA `agree`), and a guide to moving an existing server's world and config; live in
`mcui-test` (seeding from a test share; a real Bedrock client is the owner's LIVE-TESTS).

**T3, more templates in batches of about ten**, each at least deployed by a script in
`mcui-test` where the images allow (the OSD guard on; image-heavy ones need the owner's
say-so):

| Batch | Templates |
|---|---|
| Home (built 2026-12-21) | Minecraft Java, AdGuard Home, Mosquitto, Mealie, LubeLogger, Audiobookshelf, Navidrome, Grafana, ntfy. Node-RED built later (2026-12-21, with `files` and a hashed password). **Held back:** Luanti (the image ships no game since Minetest Game was unbundled: a game to install first) |
| Work (built 2026-12-21) | Ghost, Umami, code-server, Keycloak, Mattermost, BookStack, n8n, Vikunja. **Held back:** Woodpecker CI (its agent needs the Docker socket or rights to make pods), a container registry built later (2026-12-21) |
| The rest (part 1 and 2 built 2026-12-21/22) | Built: Node-RED, a registry, Stirling-PDF, FreshRSS, Actual Budget, Traccar, Gatus, Prometheus, Pocket ID; MongoDB, RabbitMQ, NATS, Pi-hole, Unbound, Zigbee2MQTT, ESPHome, evcc (Home automation, not Home life), Factorio. **Held back:** Kavita (no pinned stable tag), Terraria (needs an interactive console), Valheim (no version tags; more memory than a Small node). Part 3 (2026-12-22): a static site, Syncthing, Karakeep, Grocy, Calibre-Web, JupyterLab, Healthchecks; held back: Garage (a hex RPC secret, and no shell in its image to make one), Collabora Online (needs Nextcloud and capabilities the form doesn't give). Part 4 (2026-12-22): Authentik, Matrix (Synapse and Element), TeslaMate, built and checked against the deploy form; not run live (two need HTTPS, TeslaMate two addresses): K41. The plan's list is done. |

**Left out:** apps needing privileges the deploy form doesn't give (WireGuard's
`NET_ADMIN`, a Forgejo Actions runner's Docker-in-Docker), a GPU (Frigate; GPUs parked),
or host networking to work (Home Assistant: an LXD VM instead, and the guide says so);
Jitsi and GitLab (too big or fiddly for a template); download managers.
