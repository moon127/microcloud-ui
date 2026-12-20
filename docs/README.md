# microcloud-ui documentation

New here? Start with [getting started](GETTING-STARTED.md). Words you don't know are in the
[glossary](GLOSSARY.md).

**Want to run home apps such as Plex or Nextcloud?** [Getting started](GETTING-STARTED.md)
→ [Kubernetes: try it](KUBERNETES.md#try-it) → the [Plex](kubernetes/templates.md#example-plex-with-your-nass-films)
and [Nextcloud](kubernetes/networking.md#example-nextcloud-at-a-name-with-a-padlock)
examples.

## Using it

| Guide | What's in it |
|---|---|
| [Getting started](GETTING-STARTED.md) | Install, let it into LXD, sign in: the short version |
| [Using the UI](USING-THE-UI.md) | Notifications of your changes, phones and tablets, the keyboard |
| [Running it in production](DEPLOY.md) | Where to run it, the Ubuntu bundle and the container image, HTTPS, reverse proxies, backups, upgrades, troubleshooting |
| [Configuration](CONFIGURATION.md) | Every setting in the config file, and those kept on the Settings page |
| [LXD certificates](LXD-CREDENTIALS.md) | Making microcloud-ui's certificates and trusting them in LXD, a read-only start, a separate metrics port, revoking |
| [Users and project access](USERS.md) | Roles, limiting people to projects, two-factor sign-in, single sign-on, the break-glass account, managing users |
| [Workflows](WORKFLOWS.md) | Back up and restore, install from an ISO, move instances and volumes, peer networks, attach host folders and USB devices, restrict a project |
| [Alerts](ALERTS.md) | What's checked, thresholds, and sending alerts to chat, email, ntfy or webhooks |
| [Host metrics](HOST-METRICS.md) | node_exporter on each host, for disks, memory and network |
| [Ceph metrics](CEPH-METRICS.md) | Turning on Ceph's metrics, and reading the Ceph page (balance and capacity) |
| [Ceph maintenance (beta)](CEPH-MAINTENANCE.md) | Ceph's warnings explained, why one disk fills first, what to do, and (if you allow it) doing it for you |
| [Disaster recovery (beta)](DISASTER-RECOVERY.md) | Copies of your projects on a second MicroCloud: how fresh they are, whether it could take over, failing over and back |
| [Kubernetes (beta)](KUBERNETES.md) | Clusters, apps, templates, networking, storage, monitoring, access and troubleshooting |
| [Glossary](GLOSSARY.md) | MicroCloud, LXD, Ceph, OVN, Kubernetes and certificate terms, in a line each |

Security issues: [SECURITY.md](../SECURITY.md).

---

## For contributors

For people working on microcloud-ui itself, not for using it.


| Doc | What's in it |
|---|---|
| [Development](dev/DEVELOPMENT.md) | Setting up a development copy, running it, tests, moving to a new machine |
| [Requirements](dev/REQUIREMENTS.md) | What the app must do, by ID |
| [Plan](dev/PLAN.md) | The phases, done and to come |
| [Code review](dev/REVIEW.md) | The two-agent review every change gets |
| [Releasing](dev/RELEASING.md) | Releases, edge builds, security updates, repository protection |
| [Live tests](dev/LIVE-TESTS.md) | Checks run by hand on a real cluster |
| [Experimental features](dev/EXPERIMENTAL.md) | How features are flagged, adopted or removed |
| [Writing an app template](dev/TEMPLATES.md) | The Kubernetes template format |
| [Kubernetes design](dev/KUBERNETES-DESIGN.md) | The decisions, findings and phases behind the Kubernetes support |
| [Disaster recovery design](dev/DR-DESIGN.md) | DR between two MicroClouds on LXD's cluster links and replicators (built, beta in 0.8.0) |
| [UX review](dev/UX-REVIEW.md) | The 2026-12 UX review's findings and plan (U1–U4), towards 0.9.0 |
| [LXD API surface](dev/LXD-API-SURFACE.md) | LXD's REST API endpoints, for reference |

The design-decision log and the project's status are in [`agents.md`](../agents.md);
the working rules for contributors in [`CLAUDE.md`](../CLAUDE.md).
