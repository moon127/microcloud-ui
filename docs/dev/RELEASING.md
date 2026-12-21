# Releasing

There are two channels, both built by `.github/workflows/release.yml`:

| Channel | Built from | Image tags | Bundles | Version |
|---|---|---|---|---|
| **release** | a tag `vX.Y.Z` (D67) | `X.Y.Z`, `X.Y`, `latest` | GitHub Release `vX.Y.Z` | `X.Y.Z` |
| **edge** | every push to `main` once CI passes (D68) | `edge`, `edge-<sha>` | pre-release `edge` | `X.Y.Z.devN` |

`latest` is only ever a release. Images are `ghcr.io/moon127/microcloud-ui`, for amd64
and arm64.

## A release

Pushing a tag `vX.Y.Z` runs:

1. **CI** in full (`ci.yml`), and `scripts/build_version.py release` checks that the tag
   is exactly `v` + `mcui.__version__`. A version still ending `.devN` is refused.
2. **The image** is built from `deploy/container/Containerfile` on two native runners,
   `ubuntu-24.04` (amd64) and `ubuntu-24.04-arm` (arm64; free for public repositories),
   each pushed by digest. A merge job then tags both as one image,
   **`ghcr.io/moon127/microcloud-ui`**, with `X.Y.Z`, `X.Y` and `latest`.
3. **The offline bundles** are built for Ubuntu 26.04 (py3.14) and 24.04 (py3.12), x86_64
   and aarch64: four in all (22.04 dropped in 0.1.9, D77).
4. **The GitHub Release** is created with the bundles attached, and a `SHA256SUMS` of
   them (D108). Its notes list the
   commits since the previous release (`scripts/build_version.py changes`), leaving out
   the version bumps ("Release X.Y.Z", "Back to development"), then a compare link.
   Commit subjects are the release notes, so write them for a reader.

The build runs on GitHub's runners, never on a cluster member.

## Steps

```bash
# 1. set the version (backend/mcui/__init__.py) and commit it
sed -i '' 's/^__version__ = .*/__version__ = "0.1.0"/' backend/mcui/__init__.py
make lint test
git commit -am "Release 0.1.0"

# 2. tag and push; anything after the tag message's first line heads the release notes
git tag -a v0.1.0 -m "microcloud-ui 0.1.0" -m "Why this release matters, if it isn't obvious."
git push origin main v0.1.0

# 3. afterwards, move main on to the next development version
sed -i '' 's/^__version__ = .*/__version__ = "0.1.1.dev0"/' backend/mcui/__init__.py
git commit -am "Back to development: 0.1.1.dev0"
```

Pushing the release commit to `main` also makes an edge build of it, as `X.Y.Z`.

Follow the run under **Actions → Release** (or `gh run watch`). If it fails before the release job, nothing
has been published: fix the problem, delete the tag (`git tag -d v0.1.0`,
`git push origin :v0.1.0`) and tag again. If the image was pushed but a later job failed,
re-run the failed jobs rather than re-tagging.

## Edge: the tip of main

After CI passes on a push to `main`, the same workflow builds that commit:

- **Version:** the source says e.g. `0.1.1.dev0`; the build is stamped
  `0.1.1.devN`, N = commits since the last release tag (`scripts/build_version.py dev`).
  `mcui --version`, `/api/health` and the bundle names show it. Only the build is
  stamped, never a commit.
- **Image:** `:edge` (moves with each build) and `:edge-<sha>` (kept, to go back to a
  build). The image's `org.opencontainers.image.revision` label is the commit.
- **Bundles:** the pre-release **edge** on the Releases page, its tag moved to the commit
  and its bundles (and `SHA256SUMS`) replaced. Being a pre-release it never shows as "Latest". Its notes
  list the commits since the latest release.

A newer push cancels an edge build still running. CI runs from pull requests, and from
forks, never make edge builds. Old `edge-<sha>` images stay in the registry; delete them
from the package settings when they pile up (GHCR storage is free for public packages).

To follow edge on a host, see docs/DEPLOY.md §9.1.

## Security updates

Six things watch for known vulnerabilities (D76, D97):

| What | Where | When | What happens |
|---|---|---|---|
| **Dependabot alerts** | repository settings | as advisories appear | listed on the Security tab; GitHub emails the owner |
| **Dependabot security updates** | repository settings | as advisories appear | a pull request with the fix (npm lockfile; pip where a fixed version exists) |
| **Dependabot version updates** | `.github/dependabot.yml` | weekly | one grouped pull request each for npm, pip and GitHub Actions; minor and patch versions only (a major upgrade is planned work) |
| **`make audit`** in CI | `ci.yml` job `audit` | every push, and before every release | fails on any known vulnerability in the backend's runtime dependencies (`pip-audit`), or a high or critical one in the frontend packages that ship (`npm audit`) |
| **Weekly scan** | `security.yml` | Mondays, or **Actions → Security → Run workflow** | the same audits, plus build tools (high and up). Trivy scans the published `:latest` image for fixable high or critical CVEs, reports them on the Security tab, and opens one issue labelled `rebuild-needed` |
| **Folder browser helper image** | `security.yml` job `helper-image` | Mondays, with the scan | downloads today's amd64 build of `browse_image`'s default from images.lxd.canonical.com (an integrity check against the index's sha256: the same trust LXD places in that server), scans it with Trivy, and checks Alpine's releases; opens one issue labelled `helper-image` for fixable high or critical CVEs, a newer Alpine release, the default's end of support within 90 days, or the server's builds stalled for a week. It fails, rather than reporting all clear, if Trivy finds no Alpine packages |

`pip-audit` has no severity data, so any known vulnerability in a runtime dependency fails
CI. If one has no fix yet and doesn't affect us, add `--ignore-vuln <ID>` to the
Makefile's `pip-audit` line with a comment saying why, and remove it once a fix lands.

**When the `rebuild-needed` issue appears**, cut a patch release (Steps above). The
bundles and the image install current versions of the Python packages (the backend
pins only minimums), and the image starts from a fresh `ubuntu:26.04` and runs
`apt-get upgrade` in its final stage, never from the build cache (the base image can lag
Ubuntu's security fixes by weeks), so a rebuild picks up the fixes. That holds only for files a package owns: `ubuntu:26.04` also carries pebble, a bare Go binary no upgrade patches, so the image deletes it (issue #17). If Trivy flags another file no package owns, a rebuild won't fix it: remove it in the Containerfile, or wait for a new base image. To see a fix before
releasing, run **Actions → Security** by hand with the edge build's tag (`edge-<sha>`):
its findings go to the run's summary, and the issue is left to `latest`. The next weekly scan closes the issue once `:latest` is clean; run the
workflow by hand to close it sooner. A fix in an npm package arrives as a Dependabot pull
request first: merge it, then release.

**When the `helper-image` issue appears:** for a newer Alpine release or an end of
support, move `browse_image`'s default in `backend/mcui/config.py` (and the docs) to the
new release in the next release; installations made from another image are rebuilt on
their next use. For CVEs in today's build, nothing is needed in the app: helpers are
made again from the current build within `browse_refresh_days`, or at once with
**Rebuild helpers**; if the build itself lags Alpine's fix, wait a day for the image
server's next build, or move to a newer release.

Hosts running the bundle take Ubuntu's own security updates through `apt` as usual. Only
the app's virtualenv comes from the bundle.

## Repository protection

Only the owner can push to the repository; anyone can fork it and open a pull request
(D80). On top of that:

| Setting | What it does |
|---|---|
| Ruleset **"main: no force-push or deletion"** | No force-push to `main` and no deleting it, for anyone, the owner included |
| Ruleset **"release tags: no deletion or moving"** (`v*`) | A published release tag can't be deleted or moved. The owner (admin role) can bypass, to remove a stray tag deliberately. `edge` isn't covered: it moves with every build |
| Fork pull requests | Their workflows wait for approval, from every outside contributor, and run with a read-only token and no secrets. The release workflow ignores CI runs that didn't come from a push to this repository's `main` |
| Private vulnerability reporting | Reports arrive on the Security tab, not as public issues (`SECURITY.md`) |

Rewriting `main`'s history (as on 2026-11-12) needs the main ruleset switched off first:
**Settings → Rules → Rulesets**, set its enforcement to *Disabled*, push, then set it back
to *Active*. Don't turn on GitHub's "immutable releases": the edge pre-release is updated
in place on every build.

## Dry run

**Actions → Release → Run workflow** on `main` runs CI and builds the image (both
architectures, natively) and the bundles, stamped as a dev version, but logs in to
nothing, pushes nothing and creates no release. The bundles are kept as a downloadable
artifact of the run.

## Package visibility

The package `ghcr.io/moon127/microcloud-ui` was created by the first release (0.1.0) and is
**public**, like the repository it is linked to through the image's
`org.opencontainers.image.source` annotation: hosts pull it without logging in. Its
settings are under GitHub → your profile → Packages → `microcloud-ui`.
