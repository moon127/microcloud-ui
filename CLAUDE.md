# CLAUDE.md

microcloud-ui: a web UI with built-in metrics for Canonical MicroCloud (LXD, MicroCeph,
MicroOVN). Backend FastAPI (Python ≥3.12), frontend React 19 + TS + Vite + uPlot.

## Read first

1. [`agents.md`](agents.md): the ground rules, the **design-decision log (D1–D114)** and
   **Status** (what's built and what's next), plus working conventions and test-cloud facts.
   Read Status and the latest decisions before changing anything.
2. `docs/dev/REQUIREMENTS.md` (requirement IDs), `docs/dev/PLAN.md` (phases).
3. Before touching an area, read its doc:

   | Area | Doc |
   |---|---|
   | Config (incl. `[host_devices]`, the Settings page) | `docs/CONFIGURATION.md` |
   | Users, roles and project access | `docs/USERS.md` |
   | Backups, ISOs, moves, volume copies, peers, host devices (how-tos) | `docs/WORKFLOWS.md` |
   | LXD certificates | `docs/LXD-CREDENTIALS.md` |
   | Alerts (rules, thresholds, the bell) | `docs/ALERTS.md` |
   | Host metrics | `docs/HOST-METRICS.md` |
   | Ceph metrics | `docs/CEPH-METRICS.md` |
   | Production (bundle, systemd, container) | `docs/DEPLOY.md` |
   | Releases and edge builds (GHCR image + GitHub Release) | `docs/dev/RELEASING.md` |
   | Checks only the owner can run | `docs/dev/LIVE-TESTS.md` |
   | Code review by two agents (every change) | `docs/dev/REVIEW.md` |
   | Experimental features (flags, layout, removal) | `docs/dev/EXPERIMENTAL.md` |
   | Kubernetes (beta): the user guide (front page, then a page per task) | `docs/KUBERNETES.md`, `docs/kubernetes/*.md` |
   | Kubernetes: design notes, the spike, phases K1–K5m | `docs/dev/KUBERNETES-DESIGN.md` |
   | Ceph maintenance (beta, D110, D111) | `docs/CEPH-MAINTENANCE.md` |
   | Development setup, live tests and fixtures, a new machine | `docs/dev/DEVELOPMENT.md` |

   `docs/README.md` indexes everything: **user docs in `docs/`, developer docs in
   `docs/dev/`**.

## Rules that must hold

- **Repository rulesets (D80):** no force-push or deletion of `main`; release tags (`v*`)
  can't be deleted or moved (the owner can bypass). A rejected push means rewritten
  history: stop and ask, don't look for a way round.
- **Commits:** author *and* committer `Gareth Woolridge <gareth@woolridge.org.uk>`:
  `git -c user.email=gareth@woolridge.org.uk -c user.name="Gareth Woolridge" commit …`.
  Commit on `main` when a piece of work is done and green; don't push unless asked.
  Messages end with the `Co-Authored-By` line only: **no `Claude-Session:` trailer or
  claude.ai session URL** (D66; `make hooks` installs a commit-msg hook that rejects them).
- **Tests in the same commit** as every change. Coverage must stay **≥90%** for backend and
  frontend (currently about 99.7% and 98%).
- **Two-agent code review before every commit of code (owner, 2026-11-27; D90):** run the
  two review agents of `docs/dev/REVIEW.md` in parallel on the change, check every finding
  yourself (code, a reproducing test, live in the sandbox or LXD's source), fix what's
  confirmed with a test, and say in the commit message that it was reviewed and what
  changed. Docs-only and version-bump commits are exempt.
- **`make lint test` before every commit:** ruff, mypy strict, eslint, tsc, shellcheck,
  pytest and vitest.
- **The design log:** add or amend a `D<n>` row in `agents.md` for any design decision, and
  update its Status section, in the same commit. Keep the docs in sync with the code.
- **User docs for every feature (owner, 2026-11-13):** anything a user can see or do gets
  written up for users before the step or phase counts as done, not only in `agents.md`,
  `docs/dev/PLAN.md` or LIVE-TESTS:
  - how to use it, in `docs/WORKFLOWS.md` (or the area's doc, e.g. `docs/USERS.md`, or
    the right page of `docs/kubernetes/`), with its limits and LXD's own quirks;
  - a demo screenshot of its page or dialog (`make screenshots`; add the shot to
    `frontend/screenshots/shoot.ts` and the data to `demo.ts`);
  - a line in the README's feature list and links to the guide.
- **How user docs are written (owner, 2026-12-07: "keep documentation style like this
  going forward"):** for someone who found the project and wants to use it, not for us:
  - task-first headings ("Deploy an app"), second person, a short intro saying what the
    page covers; limits and troubleshooting at the end or on their own page;
  - **no phase or decision IDs** (K5m, D99, Phase 6) and no release tags on headings
    ("(0.5.0)"): design history goes in `agents.md` or `docs/dev/` (a note under
    "Upgrading" when a version matters to the reader);
  - nothing about the owner's Mac, the test cloud or "the session": that's
    `docs/dev/`;
  - the README sells and points onward: a short feature list, the Kubernetes section,
    get started, links. No status or phase lists there;
  - say what's needed first, with real commands ("Before you start"), what success looks
    like, and the usual failures; give a default for the unsure ("Not sure? Use `ceph`")
    and put the deep parts under an **Advanced** heading;
  - installed paths and ports (`/etc/mcui`, `/var/lib/mcui`, 8843, `sudo mcui …`), both for
    the bundle and the container; dev paths (`~/.config/mcui`, port 8000) only in
    `docs/dev/DEVELOPMENT.md`;
  - new terms go in `docs/GLOSSARY.md`; every page ends with a footer back to the docs
    index (Kubernetes pages: Next and back to the guide);
  - notes about older releases go in DEPLOY.md's "Upgrading from older releases", not in
    the guides;
  - home-network examples may use `192.168.1.0/24` (a generic home LAN, never the owner's);
    everything else keeps to the documentation ranges below.
- **Docs review (owner, 2026-12-07):** a docs change gets two review agents in parallel,
  like code: **an IT engineer** who knows Linux and Kubernetes but not MicroCloud, and
  **a newcomer** to all of it who found the project and is trying to get started. Put
  their findings to the owner as a proposal and wait for a +1 before applying them.
- **No real IPs, hostnames or screenshots of the real cluster** in new docs, fixtures or
  screenshots. Use 192.0.2.x, 198.51.100.x and 2001:db8::. Screenshots come only from the
  invented demo cluster (`make screenshots`, D59). Recorded fixtures are scrubbed (D26).
- **Live cluster limits (D41):**
  - Anything that changes the real cluster happens only in LXD project **`mcui-test`**,
    or in **`mcui-test-2`** (created 2026-11-13 with the owner's consent, for moves between
    projects; restricted, same limits). Restore either's config after changing it.
  - (2026-11-13, D84) temporary OVN networks named `mcui-test-*` on the uplink, for peer
    and ACL-log tests; delete them after the run.
  - (2026-11-27, D87) the folder browser's project **`mcui-server`** and its helper
    containers, created by the app (or by hand) for tests; switch the browser off or delete
    them afterwards.
  - Outside it, the agreed exceptions are `mcui-test-*` ACLs, network forwards and a bridge
    network, and (2026-11-13) OVN load balancers and pools for tests on one of the owner's
    OVN networks, e.g. `legacy-infra`; delete them after the run.
  - Never touch OVN uplinks or Ceph pools.
  - Cluster-wide actions (evacuate, restore, warnings, project create or delete) are
    fixture-tested only; the owner runs them (`docs/dev/LIVE-TESTS.md`).
- **Throwaway VMs are allowed in `mcui-test`** for our work (owner, 2026-11-12):
  - Its limits are normally 0 VMs, 1 GiB, 6 GiB disk, 2 CPU. Raise only what the run needs,
    record the originals, and restore them afterwards.
  - Delete the VM **and** any image it pulled into the project.
  - Never copy LXD keys into a VM unless the owner asks.
  - The snap store works inside such VMs, but the owner said **no rockcraft/chisel for now**.
- **Kubernetes live runs** (owner, 2026-11-28 and 2026-12-06): small one-node k3s clusters
  in `mcui-test` are fine (raise its limits for the run and restore them); the agreed
  uplink addresses, the CSI identity and the rest are in the session memory, never in the
  repo. **Ceph:** the test cloud's OSDs run near-full; every live run checks OSD use first
  and has a guard that cancels it above 87.5% (ceiling 88%). Image-heavy and three-node
  runs need the owner's say-so.
- **The live suite is in the repo, `scripts/live/` (owner, 2026-12-13):** live checks the
  session runs itself (against the test projects, the `cephlab` sandbox or throwaway Lima
  VMs), kept so they survive and get reviewed like code; CI never runs them. They widen
  nothing: the test-cloud limits above (D41) and the owner's say-so rules still hold, and
  cluster-wide actions stay the owner's. Every script cleans up after itself, pass or fail;
  one that writes to the test cloud checks OSD use first and stops above 87.5%. **No real addresses,
  hostnames, keys or identities in them:** they read those from the dev config or take
  them as arguments. One-off spikes can still start in the scratchpad; a script that runs
  on import is never imported by another. Results go in LIVE-TESTS "Already verified",
  dated. `scripts/live/README.md` lists them. A run doesn't start with an OSD over 80%.
- **Approved by the owner (2026-12-13, D113), standing:** a three-node nested MicroCloud
  in `mcui-test` (`scripts/live/nested_cloud.py`; limits raised only while it's up, the
  OSD guard on), and a two-cloud DR rig there after it. **Cluster-wide actions (evacuate,
  restore, member failures, projects, warnings, upgrades) run inside the nested clouds
  only; on the real cloud they stay the owner's.** Prototyping LXD's cluster links in the
  rig is a spike; turning it into an app feature needs its own D row and the owner.
- **Phase 5 (MicroCloud 3.4 LTS support, `docs/dev/PLAN.md`)** is done (2026-11-13); the test
  cloud runs 3.4 (MicroOVN 26.03 `flow-restore-wait` gotcha: `docs/DEPLOY.md`). **Phase 6**
  (users and project access, D81) is done and released (0.2.0). **Phase 7** (backups,
  project moves, ISO upload, restriction keys; D83) is done, towards release 0.3.0.
  **Phase 8a** (alerts in the UI, D91) is the owner's go-ahead for alerts (2026-11-27);
  **Phase 8b** (sending alerts out, D94) is the owner's go-ahead (2026-11-28): chat,
  Telegram, ntfy, webhooks, SMTP (D95) and its OAuth2 (D96) done; testing is rolled up
  before the stable release (owner, 2026-11-28). **Phase 11** (11a break-glass account and
  two-factor with authenticator apps and security keys, D99; 11b OIDC sign-in, D98) is
  built (owner's go-ahead 2026-11-28); real providers and keys are on LIVE-TESTS. 0.5.0 is
  released (Phase 11 and the instance's name, D100). **Kubernetes (k3s, Phase 12, D102)**
  is released as a **beta in 0.6.0** (2026-12-07, D105): part of the app, switched on by
  an admin on Settings, off by default; the MicroCloud features are called stable.
  **0.10.2** is the latest release (2026-12-26: the VinylFlow template, on this project's own build of its image, tracked daily by `.github/workflows/vinylflow.yml`, D117; not yet tried with a real record); 0.10.1 (2026-12-22) explained Ceph's slow-disk warning; 0.10.0 (2026-12-22): **app templates (D116)**, 58 in twelve categories an admin can hide, with logos, labels for how tried and whose images, licences to accept, seeding a volume from a share (Minecraft with your world), hashed passwords, and health checks Ready-only by default; 0.9.x brought the UX review (D115) and 0.8.0 **disaster recovery (beta, D114)**. New work goes into 0.10.3.dev. **Development is parked by the owner (2026-12-07)**:
  read `agents.md` Status ("Where things stand") before picking anything up. Waiting on
  the owner: LIVE-TESTS (Kubernetes K0–K33, several needing Ceph headroom; alerts and
  sign-in rounds), the rest of Phase 8 (metric-store evaluation, export, quota history),
  D104 (where a stable UI runs, HA), GPUs for Kubernetes (parked).
  Don't start any of them unprompted. **Ceph maintenance** (beta, D110, D111) was released in 0.7.0
  (2026-12-12); the owner's LIVE-TESTS CM1–CM8 are outstanding: read D110, D111 and the guide first.

## Environment (owner's Mac)

- Python venv at `.venv` (Python 3.14; there's no `uv`). Node 22. `make install` sets
  everything up. Run backend tools as `.venv/bin/…`, or through `make`. `npx vitest` and
  `npx tsc` run from `frontend/`.
- **There's no `lxc`, Docker or Podman on the Mac.** Live work on the test cloud goes
  through the LXD API with the dev certificates:
  - `.venv/bin/python scripts/lxd_api.py GET "/1.0/instances?project=mcui-test"`
  - in Python: `req`, `wait`, `exec_`, `push`
  
  For Linux-only checks (installers, systemd, containers), use a throwaway VM as above, or
  a throwaway **Lima** VM on the Mac (arm64; `ceph` and `cephlab` are long-lived ones).
  **Lima VMs get no mounts from the Mac** (`--mount-none`): Lima's templates share the
  home folder, and with it `~/.config/mcui`'s keys (D113 review). The one exception is the
  `ceph` VM's read-only `~/.config/mcui/ceph` (the Ceph key only, D110).
- **GitHub:** `origin` is `github.com/moon127/microcloud-ui` (public). `gh` is installed
  and logged in as the owner; use it for Actions runs and logs. Unauthenticated API calls
  are limited to 60 an hour, so don't poll with `curl`.
- Dev config and certs: `~/.config/mcui/config.toml` and `~/.config/mcui/certs/`, outside
  the repo. The owner puts them there; they're never pasted into the chat. On a new
  machine, follow README "Moving development to a new machine" (copy, `chmod`,
  `mcui check`). If they're missing, ask the owner rather than making new certificates. Run against the cluster with `make serve` (`mcui` falls back to
  `~/.config/mcui/config.toml`, D71; its first log line names the config)
  (http://127.0.0.1:8000; the dev config has `secure_cookies = false`). node_exporter runs
  over plain http on the three hosts (`[node_exporter] scheme = "http"` in the dev config).
- The shell is zsh: an unquoted `$VAR` holding several words is **not** split into
  arguments. Use arrays or write the arguments out.

## Gotchas learned the hard way

- **Ruff on `scripts/` uses the backend's settings:** run it from `backend/`
  (`cd backend && ../.venv/bin/ruff format ../scripts/x.py`); `make format` doesn't cover
  `scripts/`, and ruff run from the repo root reformats every script with defaults.
- **FastAPI router dependencies** are copied into each route when it's defined: one
  added to a router afterwards reaches none. Pass it to `app.include_router(...,
  dependencies=…)` instead (Kubernetes' on/off check, D105).
- **`tsc -b` type-checks test files** (stricter than `tsc -p .`): a loop over
  `vi.spyOn(api, name)` with mixed return types fails; write the spies out.
- **The Mac's filesystem ignores case:** `usage.ts` beside `Usage.tsx` collide on import.
- **Moving code means moving every path that names it:** the Containerfile's build-time
  check and CI's scripts name source files (a test now checks both, D105).

- **Check before creating a test file:** `backend/tests/test_<name>.py` may already exist.
  Overwriting `test_files.py` once silently removed the files-API tests. A sudden drop in
  coverage or test count is the warning sign.
- **Don't run Prettier:** the frontend isn't Prettier-formatted, so it rewrites unrelated
  lines. Format the backend with `make format`, which runs ruff.
- **Ruff line length is 100.** `make lint` also checks `scripts/*.py` using the backend's
  ruff settings.
- **Vitest runs with `frontend/` as the working directory.** Tests that read files use
  paths relative to it.
- **One frontend test was timing-dependent** (YAML editor, then Save). The fix pattern is
  `await waitFor(() => expect(button).toBeEnabled())`.
- **Inside LXD instances on OVN (MTU 1442), container bridges default to 1500 and HTTPS
  stalls.** Build with `--network=host` (D64).
- **Images from the `default` project can't be used to create instances in `mcui-test`.**
  Pull from `https://cloud-images.ubuntu.com/releases` (simplestreams, alias `24.04`). Give
  the VM a NIC on OVN network `legacy-infra` (as the owner's other VMs; MTU 1442); apt
  and Docker Hub work through it.
- **Podman 4.9 (Ubuntu 24.04) ignores `--platform`** for cross-builds: it reuses amd64
  layers and base images and labels the result arm64. Check `file` on a binary. Emulated
  arm64 is also very slow (45+ min); release images build on native runners (D67).
- **Tarballs made on macOS** need `COPYFILE_DISABLE=1 tar --no-xattrs --no-mac-metadata
  --no-fflags`. Otherwise GNU tar prints a warning for every file.
- **After a backend change, the owner's running server needs a restart** before they see it.
- **npm 10 (Node 22) fails to add or change Vitest 5** ("Cannot read properties of null
  (reading 'edgesOut')", an npm bug with its optional peer dependencies). Do that one
  install with `--legacy-peer-deps`, then check `rm -rf node_modules && npm ci` works
  without it, as CI does.

## Owner preferences

- Plain, concise reports: what changed, what was verified (live or fixtures), and what's
  left. Say plainly when something wasn't tested.
- Ask before anything outward-facing or outside the agreed scope. Within the agreed scope,
  just proceed.
- Wants a Canonical/Ubuntu feel:
  - Ubuntu orange; README screenshots in **dark**, with one light example.
  - Ubuntu base images.
  - Podman (Quadlet) on cluster members; **never Docker on a member**.
- Wants production paths documented and tested for real: the bundle and the container,
  both verified in VMs (D63, D64).
- Pushing to `main` and edge builds are fine during development; **stable releases are
  the owner's call** (cut them only when asked; RELEASING.md). Release notes come from the
  tag message and commit subjects, so write both for a reader.
- Kubernetes: **VMs only** (no container nodes: the owner prefers VM isolation); off by
  default, an admin switches it on; don't add liveness probes unprompted (the owner is
  wary of them killing pods under load); GPU support is parked until a member has one.
- Dependabot pull requests: check the lockfile changes (new packages, install scripts,
  sources), bring them in on `main` together and let them close, rather than merging
  each.
