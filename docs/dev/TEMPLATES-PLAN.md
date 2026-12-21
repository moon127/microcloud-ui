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

| id | Name | Home | Work | Templates (2026-12-21) |
|---|---|---|---|---|
| `building-blocks` | Building blocks | ✓ | ✓ | PostgreSQL, MariaDB, Valkey |
| `websites` | Websites | | ✓ | WordPress, Ghost, Umami |
| `productivity` | Files and productivity | ✓ | ✓ | Nextcloud, Paperless-ngx, BookStack, Vikunja |
| `home-life` | Home life | ✓ | | Mealie, LubeLogger |
| `media` | Media | ✓ | | Plex, Jellyfin, Immich, Audiobookshelf, Navidrome |
| `developer` | Developer tools | | ✓ | Forgejo, code-server, n8n |
| `monitoring` | Monitoring | ✓ | ✓ | Uptime Kuma, Grafana, ntfy |
| `security` | Security and sign-in | ✓ | ✓ | Vaultwarden, Keycloak |
| `communication` | Communication | | ✓ | Mattermost |
| `network` | Network | ✓ | | AdGuard Home |
| `home-automation` | Home automation | ✓ | | Mosquitto |
| `games` | Games | ✓ | | Minecraft Bedrock, Minecraft Java |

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
| Home (built 2026-12-21) | Minecraft Java, AdGuard Home, Mosquitto, Mealie, LubeLogger, Audiobookshelf, Navidrome, Grafana, ntfy. **Held back:** Node-RED (its editor runs code and has no password without a settings file, which templates can't carry yet: a `files` key first), Luanti (the image ships no game since Minetest Game was unbundled: a game to install first) |
| Work (built 2026-12-21) | Ghost, Umami, code-server, Keycloak, Mattermost, BookStack, n8n, Vikunja. **Held back:** Woodpecker CI (its agent needs the Docker socket or rights to make pods), a container registry (open to anyone pushing without a password file: a `files` key first) |
| The rest | MongoDB, RabbitMQ, NATS, Garage; a static site; Stirling-PDF, Syncthing, FreshRSS, Karakeep, Collabora Online; Actual Budget, Grocy; Kavita, Calibre-Web; JupyterLab; Prometheus, Gatus, Healthchecks; Authentik, Pocket ID; Matrix; Pi-hole, Unbound; Zigbee2MQTT, ESPHome; Terraria, Valheim, Factorio; Traccar, TeslaMate, evcc |

**Left out:** apps needing privileges the deploy form doesn't give (WireGuard's
`NET_ADMIN`, a Forgejo Actions runner's Docker-in-Docker), a GPU (Frigate; GPUs parked),
or host networking to work (Home Assistant: an LXD VM instead, and the guide says so);
Jitsi and GitLab (too big or fiddly for a template); download managers.
