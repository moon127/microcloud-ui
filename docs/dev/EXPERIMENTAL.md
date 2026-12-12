# Experimental features

How to build something we may not keep (D101). An experimental feature is developed on
`main` and pushed to edge like anything else, but it ships **switched off**. It's either
**adopted** into the app once it's proven and we choose to release it, or **removed**
whole, in one commit, by a script.

What makes the removal easy is keeping the feature apart. It lives in its own folders.
The rest of the app reaches it only through two lists, and it never changes the app's
own database tables. Lint, a test and a CI job check all three, so nothing comes to
depend on it by accident.

## Switching one on

In the config file (off unless named). An unknown name stops the app at start. A
feature that has since been removed or adopted is skipped with a warning, so an upgrade
never stops a server that had it on:

```toml
[experimental]
features = ["name"]
```

Or `MCUI_EXPERIMENTAL__FEATURES='["name"]'`. Restart the app. The log says which ones are
on, `/api/health` lists them, and the feature's links appear in the menu with an
**experimental** badge. Switched off, its routes aren't mounted at all: a build carries
its code but none of its API.

## Where a feature lives

| What | Where |
|---|---|
| Backend code | `backend/mcui/experimental/<name>/` (a package: `router`, optional `setup(services)`) |
| Backend tests | `backend/tests/experimental/<name>/` |
| Pages | `frontend/src/experimental/<name>/` (its `index.ts` exports an `ExperimentalFeature`; pages and their tests beside it) |
| Guide | `docs/experimental/<name>.md` |
| Screenshots | `docs/screenshots/<name>-*.png`, from the demo with `experimental: ["<name>"]` on the shot in `frontend/screenshots/shoot.ts` (the feature on for that shot only); its demo data in its own folder |
| Its tables | `exp_<name>_*`, created by `experimental.tables(db, "<name>", steps)` in `setup` |

`<name>` is lower-case letters and digits, with no `_`: it's the package name, the table
prefix and the config switch, and with `_` in it, one feature's `exp_<name>_*` tables
could take in another's.

**Alerts:** what `setup` puts in `services.experimental["<name>"]` may have an async
`alerts(ctx)` returning `Alert`s (`mcui.alerts.store`) with `rule="experimental"`. The
core rule *Experimental features* asks every feature switched on that has one, so the
rule's name, its switch and channels' rule filters stay the same as features come and go
(D103). Give each alert a `subject` starting `<name>:`.

The two lists, one line per feature, each line ending in a marker comment:

- `backend/mcui/experimental/__init__.py`: `Feature("<name>", "<Title>"),  # experimental: <name>`
- `frontend/src/experimental/index.ts`: an import and an entry, each `// experimental: <name>`

A feature can also touch other shared files (a screenshot in `frontend/screenshots/`, a line in
`docs/CONFIGURATION.md`). Keep that to the minimum, and mark every such line the same
way. The removal script deletes marked lines, **one line each**, so write a shared change
as single lines (a multi-line block can't be marked):

- `# experimental: <name>` (Python, TOML, YAML, Makefile)
- `// experimental: <name>` (TypeScript, JavaScript)
- `{/* experimental: <name> */}` (inside JSX)
- `<!-- experimental: <name> -->` (Markdown: at the **end** of the line, so a list item
  stays one. A table row carries it inside its last cell, with no closing `|`: the row
  renders as before and goes with the feature. Keep a feature's own big tables, such as
  its live tests, in its own guide)

It looks in `backend/mcui`, `backend/tests`, `backend/pyproject.toml`, `frontend/src`,
`frontend/screenshots`, `frontend/eslint.config.js`, `frontend/vite.config.ts`, `docs`,
`.github/workflows`, `Makefile` and `README.md`. JSON files (`package.json`) can't carry a
marker: take a dependency only the feature used out by hand.

## The rules

- **Nothing outside a feature's folder imports from it,** except the two lists.
  `tests/test_experimental.py` checks the backend (absolute and relative imports, and
  module names in strings). Eslint's `no-restricted-imports` checks the frontend's
  static imports; a dynamic `import()` gets past it, but not the CI job below.
- **Every route declares its policy,** like the rest of the API: the policy test builds
  the app with every feature on, so a route with no policy fails.
- **Its own tables only:** named `exp_<name>_*`, created and changed through
  `experimental.tables(db, name, steps)`. Each step runs once, and the tables have their
  own version number. **Never** raise the app's schema version, and never add a column to
  the app's tables (`users`, `sessions`…). Use a table of its own that refers to them.
  That way switching it off, or removing it, never leaves a database that an older or
  newer app can't open.
- **Settings:** if it has any, keep them in the settings table under
  `experimental.<name>.*`.
- **Dependencies** may be added to `backend/pyproject.toml` or `package.json` like any
  other (owner, 2026-11-28). Import them only inside the feature, and load its pages with
  `React.lazy`, so its code isn't downloaded unless the feature is on.
- **Reviewed, tested and documented** like any other change (CLAUDE.md), with its own
  D-row marked **Experimental**. The D-row says what it's for, what would decide its fate,
  and which shared lines it marks.
- **CI's `without-experimental` job** takes every feature out
  (`scripts/experimental.py remove --all`) and runs `make install lint test build`. If it
  fails, something outside a feature depends on it: fix that the day it happens.

## Adding one

1. Pick the name. Add its D-row (Experimental) and its guide stub.
2. Make `backend/mcui/experimental/<name>/__init__.py` with a `router`
   (`prefix="/api/experimental/<name>"`, every route with its policy dependency like the
   rest of the API) and, if it has tables, a `setup(services)` calling
   `experimental.tables`.
3. List it in `backend/mcui/experimental/__init__.py`, with the marker.
4. Make `frontend/src/experimental/<name>/index.ts` exporting its `ExperimentalFeature`
   (`nav`, and `routes` with `React.lazy` pages), and list it in
   `frontend/src/experimental/index.ts`, with the marker on each line.
5. Tests in `backend/tests/experimental/<name>/` and beside its pages. Coverage counts them
   as usual.
6. Switch it on in your dev config and try it. Push to edge.

## Removing one

```bash
git tag exp/<name>-final          # its last state, should we want it back (v* tags only are protected)
python scripts/experimental.py remove <name>
make lint test
```

The script deletes its folders and guide and every line marked `experimental: <name>`. It
also adds the name to `WITHDRAWN`, so its `exp_<name>_*` tables are dropped at the next
start (the name stays there for good, which costs nothing). A config that still names it
starts with a warning. Then:
- mark its D-row **Withdrawn**;
- take out any dependency that only it used;
- take it out of your own config, to quiet the warning.

Commit as "Remove experimental <name>". Push the tag too if you want it on GitHub.

## Adopting one

Adopted so far: `k3s`, as **Kubernetes (beta)** in 0.6.0 (D105; `docs/KUBERNETES.md`), and
`cephcare`, as **Ceph maintenance (beta)** towards 0.7.0 (D111).

When it's proven and we choose to release it:

1. Move its code into the app proper (`backend/mcui/...`, `frontend/src/pages/...`), and
   its routes out of `/api/experimental/`.
2. Take its marked lines out of the two lists, add its name to `ADOPTED` in
   `backend/mcui/experimental/__init__.py` (so a config still naming it starts, with a
   warning), and take its `[experimental]` switch out of the docs.
3. Move its tables into the app's schema with a normal schema step (`ALTER TABLE
   exp_<name>_x RENAME TO …`, a new schema version), and delete its
   `experimental_versions` row.
4. Turn its guide into a section of the right user doc, with a screenshot and a README
   line.
5. Mark the D-row **Adopted**.

## Releases

A stable release may include experimental features, switched off. The release notes say
which, and that they're experimental. Their routes aren't mounted unless someone switches
them on in the config file.
