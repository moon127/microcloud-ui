# Developing microcloud-ui

How to set up a development copy, run it against a MicroCloud, and test it. For running
it for real, see [DEPLOY.md](../DEPLOY.md). The project's rules for contributors (and
for Claude Code sessions) are in [`CLAUDE.md`](../../CLAUDE.md) and
[`agents.md`](../../agents.md).

The backend is FastAPI (Python 3.12 or newer); the frontend is React 19, TypeScript, Vite
and uPlot.

## Setup

Requires **Python 3.12+**, **Node 20+** (22 recommended) and `make`.
On macOS: `brew install python@3.12 node` (the bundled `python3` may be too old).

```bash
git clone <repo> microcloud-ui && cd microcloud-ui

# Python backend in a virtual environment (created at ./.venv)
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e "backend[dev]"          # editable install + test/lint tools

# Frontend
cd frontend && npm ci && cd ..

# or do both in one go:  make install

make hooks                             # optional: lint + tests run before every commit
```

**After pulling changes that add dependencies** (for example `webauthn` and `cryptography`
for security keys, 0.5.0), run `make install` again: it reinstalls the backend into
`.venv` from `backend/pyproject.toml` and the frontend from `package-lock.json`. Check with
`.venv/bin/pip show webauthn cryptography`; a missing one shows as "No module named …"
when `make serve` starts.

`make help` lists every target. The common ones:

| Command | What it does |
|---|---|
| `make test` | backend `pytest --cov` + frontend `vitest --coverage`; fails below 90% |
| `make lint` | ruff, ruff format check, mypy (strict), eslint, tsc, shellcheck |
| `make dev-backend` | API with auto-reload on http://127.0.0.1:8000 |
| `make dev-frontend` | Vite dev server on http://localhost:5173, proxying `/api` to :8000 |
| `make serve` | build the SPA and serve everything from the backend on :8000 |
| `make bundle` | offline Ubuntu install bundle in `dist/` ([DEPLOY.md](../DEPLOY.md)) |
| `make image` / `make image-save` | container image with podman or docker; saved as a tarball in `dist/` |
| `make screenshots` | rebuild `docs/screenshots/` from the demo cluster (headless Google Chrome) |

Use a different venv location with `make test VENV=~/venvs/mcui`.

Leave the venv with `deactivate`.

## Running it

For prototyping only; production uses the systemd unit or container image ([DEPLOY.md](../DEPLOY.md)).

```bash
source .venv/bin/activate

# Terminal 1: backend with auto-reload
mcui serve --reload                    # or: make dev-backend
curl http://127.0.0.1:8000/api/health  # {"status":"ok","version":"..."}

# Terminal 2: frontend with hot reload
cd frontend && npm run dev             # open http://localhost:5173

# Or a single process serving the built SPA:
make serve                             # open http://127.0.0.1:8000
```

Without a config file these run on built-in defaults: no cluster, no users (so the login
page can't be passed) and data in `./data`. `mcui serve` says which it's using on its
first line. To use the UI, connect it to your MicroCloud as below.

## Connecting to your MicroCloud

1. Create the certificates and trust them in LXD: [`docs/LXD-CREDENTIALS.md`](../LXD-CREDENTIALS.md).
2. Write a `config.toml` (git-ignored), e.g. `~/.config/mcui/config.toml`; see
   [`docs/CONFIGURATION.md`](../CONFIGURATION.md). For plain-http local dev set
   `secure_cookies = false` under `[server]`.
3. Check it, create a login, and run. Every `mcui` command (so `make serve` and
   `make dev-backend` too) reads `-c <file>`, else `$MCUI_CONFIG`, else
   `~/.config/mcui/config.toml` if it exists. With the config there, nothing needs
   naming:

```bash
mcui check                             # endpoints, trust, members, metrics, features
mcui user add admin --role admin       # prompts for a password
make serve                             # or: make dev-backend (+ npm run dev for Vite)
```

Sign in at http://127.0.0.1:8000 (`make serve`) or http://localhost:5173 (Vite).
Pages:
- **Overview:** hosts, members, top instances and a live table.
- **Instances:** filters, bulk actions and the create wizard.
- **An instance page:** graphs, configuration, console and terminal, files, snapshots,
  backups, host devices and logs.
- **Profiles, Images and Projects.**
- **Member pages:** hardware, graphs, and evacuate/restore.
- **Storage:** pools with per-member capacity, and custom volumes with snapshots and
  attach/detach.
- **Ceph:** health, monitors (and which one is low on disk), OSDs with their balance and
  use by host, pools, latency and the busiest disks; balancing notes in
  [`docs/CEPH-METRICS.md`](../CEPH-METRICS.md#balance-and-capacity).
- **Networks:** create and edit per member, ACLs, forwards, load balancers, leases and the
  OVN overview.
- **Operations and Alerts** (with LXD's warnings).
- **Settings** (cluster admins): folders hidden from project admins, and the folder
  browser.

On LXD 6 (MicroCloud 3.4) there's more:
- a Placement groups page, and a placement group choice in the create wizard
- image registries on the Images page and in the image picker
- load-balancer pools with health checks
- multi-volume snapshots on the Snapshots tab
- child operations on the Operations page
- a forced evacuation when LXD refuses one for quorum (it doesn't always: see [LIVE-TESTS.md](LIVE-TESTS.md) C2a)
- a DHCP ranges field for new OVN networks

**Who may do what:** cluster admins change anything and manage **Users**; cluster viewers
read everything. **Project users** see only the LXD projects granted to them, as viewer,
operator (lifecycle, consoles, files, snapshots) or admin of each. Operator and admin need
a restricted project, so LXD itself keeps them off the host. See
[`docs/USERS.md`](../USERS.md).

> **Security model:** microcloud-ui reaches LXD with one admin certificate for every user,
> so it enforces its users' rights itself rather than LXD doing it. Its host, config and
> certificate are as sensitive as LXD admin access, and LXD's own logs credit every change
> to microcloud-ui (who did it is in its **Audit** log). Read
> [Read this before deploying](../USERS.md#read-this-before-deploying-one-admin-connection-to-lxd)
> first.

Pick the time range (15 min to 1 year) above the graphs. History is collected in the background into `<data_dir>/metrics.db`.

Other user commands: `mcui user list`, `mcui user passwd <name>` (also signs the user
out), `mcui user delete <name>`, and for project users `mcui user add <name> --role
project`, `mcui user grant <name> <project> viewer|operator|admin` and `mcui user revoke
<name> <project>`. Cluster admins can do the same on the **Users** page or through the
`/api/users` endpoints ([`docs/USERS.md`](../USERS.md)). Users live in the config's `data_dir`, so a server started with another
config (or none) doesn't know them.

**Ceph care (experimental) on a Mac.** It runs `ceph` locally; on a machine without it, point <!-- experimental: cephcare -->
the app at a small Ubuntu VM that has it, with [Lima](https://lima-vm.io), sharing only the <!-- experimental: cephcare -->
key's folder: <!-- experimental: cephcare -->
 <!-- experimental: cephcare -->
- `brew install lima` <!-- experimental: cephcare -->
- `limactl start --name=ceph --set '.mounts=[{"location":"~/.config/mcui/ceph"}]' template://ubuntu-lts` <!-- experimental: cephcare -->
- `limactl shell ceph sudo apt-get install -y ceph-common` <!-- experimental: cephcare -->
- put the key at `~/.config/mcui/ceph/mcui.keyring` (`chmod 600`), made as in [the guide](../experimental/cephcare.md#give-it-a-key) <!-- experimental: cephcare -->
- `MCUI_CEPH_COMMAND="limactl shell --workdir / ceph ceph" make serve` <!-- experimental: cephcare -->
 <!-- experimental: cephcare -->
`MCUI_CEPH_COMMAND` is an environment variable on purpose, never a setting: a command line <!-- experimental: cephcare -->
editable in the UI would run anything on the server. <!-- experimental: cephcare -->

## Live tests and fixtures (run on a machine that reaches the cluster)

```bash
cd backend
MCUI_IT_CONFIG=~/.config/mcui/config.toml ../.venv/bin/pytest tests/integration -q --no-cov
../.venv/bin/mcui -c ~/.config/mcui/config.toml record-fixtures --out tests/fixtures/recorded
```

`record-fixtures` replaces IPs, MACs, fingerprints and certificates with
placeholders; review the files before committing them.

> If you copy `frontend/node_modules` between machines (e.g. from a Linux VM),
> delete it and run `npm ci` again: it contains platform-specific binaries.

## Moving development to a new machine

The repository holds no secrets. Everything reads one config file, kept outside the
repo at `~/.config/mcui/config.toml`:

- `mcui` (the server, `check`, `user`, `record-fixtures`, and so `make serve` and
  `make dev-backend`): `-c <file>`, else `$MCUI_CONFIG`, else
  `~/.config/mcui/config.toml` if it exists.
- `scripts/lxd_api.py`: `$MCUI_CONFIG`, else `~/.config/mcui/config.toml`.
- the integration tests: `$MCUI_IT_CONFIG`.

A new machine, or a new Claude Code session on it, picks everything up once those files
exist.

1. **Clone and install:** `git clone …`, then `make install`. This sets up `.venv` and
   `frontend/node_modules`; don't copy either between machines. Run `make hooks` if you
   want the pre-commit check.
2. **Copy from the old machine** (for example with `scp -r`):

   | What | Where |
   |---|---|
   | Config | `~/.config/mcui/config.toml` |
   | Cluster certificate (pinned) | `~/.config/mcui/certs/lxd-cluster.crt` |
   | Management certificate and key | `~/.config/mcui/certs/client.crt`, `client.key` |
   | Metrics certificate and key, if the config uses them | `~/.config/mcui/certs/metrics.crt`, `metrics.key` |
   | node_exporter password file and CA, if `[node_exporter]` uses HTTPS and auth | the paths named there |
   | Metric history and local users (optional) | `~/.local/share/mcui/` (the config's `data_dir`) |

3. **Fix the permissions**, because the app refuses keys that others can read:
   `chmod 700 ~/.config/mcui/certs && chmod 600 ~/.config/mcui/certs/*.key`.
4. **Check the paths** in the config. Paths written with `~/` carry over.
5. **Check the network:** the machine must reach every member on 8443, plus 9100
   (node_exporter) and 9283 (Ceph mgr) if you use them.
6. **Test it:**
   - `.venv/bin/mcui check` should be all OK.
   - `.venv/bin/python scripts/lxd_api.py GET "/1.0/instances?project=mcui-test"` should
     answer.
   - If you didn't copy `data_dir`, there are no users yet:
     `.venv/bin/mcui user add <name> --role admin`.
   - Then run `make serve`; its first line should name your config.

**Same certificates or new ones?** Copying the existing ones is simplest: LXD already
trusts them, so nothing changes on the cluster. If you'd rather keep keys on one machine,
make new ones on the new machine instead. Trust them in LXD
([`docs/LXD-CREDENTIALS.md`](../LXD-CREDENTIALS.md) §1–4), then revoke the old machine's
(§ Revoking).

A Claude Code session never needs a secret pasted into the chat. It uses these files
through the app and `scripts/lxd_api.py`. [`CLAUDE.md`](../../CLAUDE.md) briefs a new session on
the rules, the test cluster and the gotchas.

