"""Experimental features (D101): switched on in the config file, mounted only then, their
tables kept apart, and each removable whole."""

import ast
import importlib.util
import sqlite3
import sys
import types
from pathlib import Path

import httpx
import pytest
from fastapi import APIRouter

from mcui import experimental
from mcui.config import ConfigError, Settings, load_settings
from mcui.main import create_app
from mcui.services import build_services
from tests.conftest import fast_store

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("exp_script", ROOT / "scripts/experimental.py")
assert _spec and _spec.loader
script = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(script)


@pytest.fixture
def trial(monkeypatch):
    """A feature "trial", as if it were listed, with a page and tables."""
    feature = experimental.Feature("trial", "A trial")
    monkeypatch.setitem(experimental.FEATURES, "trial", feature)
    module = types.ModuleType("mcui.experimental.trial")
    router = APIRouter(prefix="/api/experimental/trial")

    @router.get("")
    async def hello() -> dict[str, str]:
        return {"hello": "trial"}

    def setup(services):
        experimental.tables(services.store.db, "trial", ["CREATE TABLE exp_trial_things (x)"])

    module.router = router
    module.setup = setup
    monkeypatch.setitem(sys.modules, "mcui.experimental.trial", module)
    return feature


def client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def test_switched_on_by_name(trial, tmp_path):
    assert Settings().experimental.features == []
    s = Settings(experimental={"features": ["trial", "trial"]})
    assert s.experimental.features == ["trial"]
    cfg = tmp_path / "c.toml"
    cfg.write_text('[experimental]\nfeatures = ["nope"]\n')
    with pytest.raises(ConfigError, match="unknown experimental features: nope"):
        load_settings(cfg)


async def test_mounted_only_when_on(trial, tmp_path):
    off = build_services(Settings(server={"data_dir": str(tmp_path)}), store=fast_store())
    async with client(create_app(services=off, static_dir=None)) as c:
        assert (await c.get("/api/health")).json()["experimental"] == []
        assert (await c.get("/api/experimental/trial")).status_code == 404
    on = build_services(
        Settings(server={"data_dir": str(tmp_path)}, experimental={"features": ["trial"]}),
        store=fast_store(),
    )
    async with client(create_app(services=on, static_dir=None)) as c:
        assert (await c.get("/api/health")).json()["experimental"] == ["trial"]
        assert (await c.get("/api/experimental/trial")).json() == {"hello": "trial"}
    assert on.store.db.execute("SELECT COUNT(*) FROM exp_trial_things").fetchone()[0] == 0


def test_tables_versioned_apart_and_dropped_when_withdrawn():
    db = sqlite3.connect(":memory:", isolation_level=None)
    steps = ["CREATE TABLE exp_trial_a (x)", "ALTER TABLE exp_trial_a ADD COLUMN y"]
    assert experimental.tables(db, "trial", steps[:1]) == 1
    assert experimental.tables(db, "trial", steps) == 2
    assert experimental.tables(db, "trial", steps) == 2  # each step once
    db.execute("CREATE TABLE exp_trial_b (x)")
    db.execute("CREATE TABLE exp_trialx_c (x)")  # another feature's: not touched
    db.execute("CREATE TABLE users (x)")
    assert sorted(experimental.drop_withdrawn(db, ["trial"])) == ["exp_trial_a", "exp_trial_b"]
    left = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert left == {"exp_trialx_c", "users", "experimental_versions"}
    assert db.execute("SELECT * FROM experimental_versions").fetchall() == []
    assert experimental.drop_withdrawn(db, ["Bad-Name", "a_b"]) == []  # not names
    assert experimental.drop_withdrawn(sqlite3.connect(":memory:"), ["xy"]) == []
    # exactly its own: case counts, and "_" is no wildcard (D101 review)
    db.execute('CREATE TABLE "EXP_TRIAL_X" (x)')
    db.execute("CREATE TABLE expxtrialxq (x)")
    assert experimental.drop_withdrawn(db, ["trial"]) == []
    with pytest.raises(ValueError):
        experimental.tables(db, "Bad Name", [])
    with pytest.raises(ValueError):
        experimental.tables(db, "foo_bar", [])  # "_" would blur whose tables are whose
    # a step that fails part way leaves nothing behind, and isn't counted done
    bad = ["CREATE TABLE exp_half_a (x); CREATE TABLE exp_half_a (x)"]
    with pytest.raises(sqlite3.Error):
        experimental.tables(db, "half", bad)
    assert not db.in_transaction
    assert db.execute("SELECT name FROM sqlite_master WHERE name = 'exp_half_a'").fetchone() is None
    assert experimental.tables(db, "half", ["CREATE TABLE exp_half_a (x)"]) == 1


def test_listed_features_are_well_formed():
    for name, f in experimental.FEATURES.items():
        assert name == f.name and experimental.NAME.fullmatch(name)
        assert (ROOT / f"backend/mcui/experimental/{name}").is_dir()
    assert script.features() == list(experimental.FEATURES)
    # a name listed and withdrawn would lose its tables at every start (D101 review)
    listed, gone, adopted = (
        set(experimental.FEATURES),
        set(experimental.WITHDRAWN),
        set(experimental.ADOPTED),
    )
    assert not (listed & gone) and not (listed & adopted) and not (gone & adopted)


def test_a_retired_feature_in_the_config_still_starts(monkeypatch, caplog):
    """Removed or adopted since: an upgrade mustn't stop a server that had it on."""
    monkeypatch.setattr(experimental, "WITHDRAWN", ["oldone"])
    monkeypatch.setattr(experimental, "ADOPTED", ["grownup"])
    s = Settings(experimental={"features": ["oldone", "grownup"]})
    # an adopted one's name kept, for the app to carry its switch over once (D105)
    assert s.experimental.features == ["grownup"]
    assert experimental.enabled(s.experimental.features) == []  # never mounted as one
    assert "oldone no longer experimental" in caplog.text
    assert "grownup now part of the app, switched on or off on the Settings page" in caplog.text
    with pytest.raises(ValueError, match="unknown experimental features: neverwas"):
        Settings(experimental={"features": ["oldone", "neverwas"]})


def test_nothing_outside_a_feature_imports_it():
    """The app reaches a feature only through the registry, so removing it is deleting
    its folders and marked lines (D101)."""
    pkg = ROOT / "backend/mcui"
    for path in pkg.rglob("*.py"):
        rel = path.relative_to(pkg).parts
        here = ["mcui", *rel[:-1]]  # the package a relative import starts from
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:  # relative (D101 review)
                    up = here[: len(here) - (node.level - 1)]
                    base = ".".join([*up, *([base] if base else [])])
                names = [base] + [f"{base}.{a.name}" for a in node.names]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                names = [node.value]  # importlib.import_module("mcui.experimental.x")
            else:
                continue
            for n in names:
                parts = n.split(".")
                if parts[:2] != ["mcui", "experimental"] or len(parts) < 3:
                    continue
                if parts[2] not in experimental.FEATURES and parts[2] != "Feature":
                    continue
                owner = rel[1] if rel[:1] == ("experimental",) and len(rel) > 2 else None
                assert owner == parts[2], f"{path} imports {n}"


def test_remove_takes_it_out_whole(tmp_path):
    root = tmp_path
    for folder in (
        "backend/mcui/experimental/zzfixture",
        "backend/tests/experimental/zzfixture",
        "frontend/src/experimental/zzfixture",
        "docs/experimental",
    ):
        (root / folder).mkdir(parents=True)
    (root / "backend/mcui/experimental/zzfixture/__init__.py").write_text("router = None\n")
    (root / "docs/experimental/zzfixture.md").write_text("# Zz\n")
    (root / "docs/screenshots").mkdir()
    (root / "docs/screenshots/zzfixture-page.png").write_bytes(b"png")
    (root / "docs/screenshots/zzfixturex-page.png").write_bytes(b"png")
    (root / "backend/mcui/experimental/__init__.py").write_text(
        "_LISTED = [\n"
        '    Feature("zzfixture", "Fixture"),  # experimental: zzfixture\n'
        '    Feature("zzfixturex", "Other"),  # experimental: zzfixturex\n'
        "]\n"
        "WITHDRAWN = [\n"
        "    # withdrawn features go here\n"
        "]\n"
    )
    (root / "frontend/src/experimental/index.ts").write_text(
        'import zzfixture from "./zzfixture";  // experimental: zzfixture\n'
        "export const FEATURES = [\n"
        "  zzfixture, // experimental: zzfixture\n];\n"
    )
    (root / "docs/CONFIGURATION.md").write_text("a\n<!-- experimental: zzfixture --> b\nc\n")
    assert script.features(root) == ["zzfixture", "zzfixturex"]
    changed = script.remove("zzfixture", root)
    assert (
        "backend/mcui/experimental/zzfixture/" in changed
        and "docs/experimental/zzfixture.md" in changed
    )
    assert not (root / "frontend/src/experimental/zzfixture").exists()
    assert not (root / "docs/screenshots/zzfixture-page.png").exists()
    assert (root / "docs/screenshots/zzfixturex-page.png").exists()  # another feature's
    reg = (root / "backend/mcui/experimental/__init__.py").read_text()
    assert '"zzfixturex"' in reg and 'Feature("zzfixture"' not in reg
    assert '# withdrawn features go here\n    "zzfixture",' in reg
    assert (root / "frontend/src/experimental/index.ts").read_text() == (
        "export const FEATURES = [\n];\n"
    )
    assert (root / "docs/CONFIGURATION.md").read_text() == "a\nc\n"
    assert script.features(root) == ["zzfixturex"]
    script.remove("zzfixture", root)  # again: nothing left, named once
    # one adopted into the app is never withdrawn (its tables would be dropped: review)
    registry = root / "backend/mcui/experimental/__init__.py"
    registry.write_text(registry.read_text() + 'ADOPTED: list[str] = ["zzkept"]  # x\n')
    assert script.adopted(root) == ["zzkept"]
    with pytest.raises(ValueError, match="part of the app"):
        script.remove("zzkept", root)
    assert script.adopted() == ["k3s", "cephcare"]
    assert (root / "backend/mcui/experimental/__init__.py").read_text().count('"zzfixture",') == 1
    with pytest.raises(ValueError):
        script.remove("../x", root)


def test_script_commands(capsys):
    assert script.main(["list"]) == 0
    assert capsys.readouterr().out.split() == (list(experimental.FEATURES) or ["(none)"])
    # (not "remove" here: it would act on this checkout; test_remove_takes_it_out_whole
    # runs it on a copy)
    assert script.main(["what"]) == 2
