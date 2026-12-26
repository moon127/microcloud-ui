"""Our build of VinylFlow's image (D117): the script, the workflow and the Containerfile."""

import importlib.util
from pathlib import Path

import pytest

from mcui.kubernetes import templates
from tests.test_release import workflow

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "vinylflow_image", ROOT / "scripts/vinylflow_image.py"
)
assert _spec and _spec.loader
vi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vi)


A = "a" * 40
B = "b" * 40


@pytest.mark.parametrize(
    ("tag", "existing", "rebuild", "built", "expected"),
    [
        ("v0.2.0-beta19", set(), False, "", "0.2.0-beta19"),  # the first build
        ("v0.2.0-beta19", {"0.2.0-beta18"}, False, "", "0.2.0-beta19"),  # a new release
        ("v0.2.0-beta19", {"0.2.0-beta19"}, False, A, ""),  # built: nothing to do
        ("v0.2.0-beta19", {"0.2.0-beta19"}, False, "", ""),  # built, commit unknown: nothing
        ("v0.2.0-beta19", {"0.2.0-beta19"}, True, A, "0.2.0-beta19-r2"),  # Monday's rebuild
        (
            "v0.2.0-beta19",
            {"0.2.0-beta19", "0.2.0-beta19-r2", "0.2.0-beta19-r10"},
            True,
            A,
            "0.2.0-beta19-r11",
        ),
        ("v0.3.0", {"0.2.0-beta19-r4"}, True, "", "0.3.0"),  # a new release is built first
        ("1.0.0", set(), False, "", "1.0.0"),  # a tag without the v
        ("v0.3.0-rc1", set(), False, "", "0.3.0-rc1"),  # -rc isn't our -rN
    ],
)
def test_plan(tag, existing, rebuild, built, expected):
    assert vi.plan(tag, A, existing, rebuild, built) == expected


@pytest.mark.parametrize(
    "tag",
    [
        "latest",
        "v1.0",
        "v1.0.0;rm -rf /",
        "v1.0.0\nx",
        "v1.0.0\n",
        " v1.0.0",
        "../v1.0.0",
        "v1.0.0-" + "a" * 30,
        "",
        "v1.0.0-r2",  # would be our second rebuild of 1.0.0 (review)
        "v\u0661.\u0660.\u0660",  # Arabic-Indic digits match \\d (review)
    ],
)
def test_plan_refuses_a_strange_tag(tag):
    """The tag comes from someone else's repository: only a plain version goes further."""
    with pytest.raises(ValueError):
        vi.plan(tag, A, set())


def test_a_rebuild_must_come_from_the_commit_that_was_built():
    """Upstream moving (or re-releasing) its tag is new code, never a rebuild (review)."""
    with pytest.raises(ValueError, match="moved"):
        vi.plan("v0.2.0-beta19", B, {"0.2.0-beta19"}, True, A)
    with pytest.raises(ValueError, match="moved"):  # on any day, not only Mondays
        vi.plan("v0.2.0-beta19", B, {"0.2.0-beta19"}, False, A)
    with pytest.raises(ValueError, match="isn't known"):  # never rebuild blind
        vi.plan("v0.2.0-beta19", A, {"0.2.0-beta19"}, True, "")
    for sha, built in (("abc", ""), (A, "HEAD"), (A.upper(), "")):
        with pytest.raises(ValueError, match="not a commit"):
            vi.plan("v0.2.0-beta19", sha, set(), False, built)


def _files(tmp_path, image="ghcr.io/moon127/vinylflow:0.2.0-beta19"):
    t = tmp_path / "vinylflow.yaml"
    t.write_text(f"id: vinylflow\nversion: 3\napps:\n  - name: vinylflow\n    image: {image}\n")
    g = tmp_path / "templates.md"
    g.write_text(f"| VinylFlow | `{image}` | community |\n")
    return t, g


def test_pin_moves_the_template_and_the_guide(tmp_path):
    t, g = _files(tmp_path)
    assert vi.pin("0.2.0-beta20", t, g)
    assert "image: ghcr.io/moon127/vinylflow:0.2.0-beta20\n" in t.read_text()
    assert "version: 4\n" in t.read_text()
    assert g.read_text() == "| VinylFlow | `ghcr.io/moon127/vinylflow:0.2.0-beta20` | community |\n"
    assert not vi.pin("0.2.0-beta20", t, g)  # already there: unchanged, version kept
    assert "version: 4\n" in t.read_text()
    assert vi.pin("0.2.0-beta20-r2", t, g)


def test_pin_refuses_what_it_cant_do_cleanly(tmp_path):
    t, g = _files(tmp_path)
    with pytest.raises(ValueError, match="not an image tag"):
        vi.pin("v0.2.0", t, g)
    g.write_text("nothing listed")
    with pytest.raises(ValueError, match="expected"):
        vi.pin("0.2.1", t, g)
    assert "0.2.0-beta19" in t.read_text()  # nothing half-done
    t2, g2 = _files(tmp_path, image="docker.io/someone/vinylflow:1")
    with pytest.raises(ValueError, match="found 0"):
        vi.pin("0.2.1", t2, g2)


def test_pin_writes_both_or_neither(tmp_path, monkeypatch):
    """The guide and the template are written aside, then swapped in (review)."""
    t, g = _files(tmp_path)
    real = vi._replace

    def failing(path, text):
        if path == t:
            raise OSError("disk full")
        return real(path, text)

    monkeypatch.setattr(vi, "_replace", failing)
    with pytest.raises(OSError):
        vi.pin("0.2.1", t, g)
    assert "0.2.0-beta19" in t.read_text() and "0.2.0-beta19" in g.read_text()
    assert sorted(f.name for f in tmp_path.iterdir()) == ["templates.md", "vinylflow.yaml"]


def test_main(tmp_path, monkeypatch, capsys):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("0.2.0-beta19\n\n"))
    assert vi.main(["plan", "v0.2.0-beta19", A, "--rebuild", "--built", A]) == 0
    assert vi.main(["version", "v0.2.0-beta19"]) == 0
    assert capsys.readouterr().out == "0.2.0-beta19-r2\n0.2.0-beta19\n"
    t, g = _files(tmp_path)
    monkeypatch.setattr(vi, "TEMPLATE", t)
    monkeypatch.setattr(vi, "GUIDE", g)
    monkeypatch.setattr(vi.pin, "__defaults__", (t, g))
    assert vi.main(["pin", "0.2.0-beta20"]) == 0
    assert vi.main(["pin", "0.2.0-beta20"]) == 0
    assert capsys.readouterr().out == "pinned\nunchanged\n"
    assert vi.main(["plan"]) == 2
    assert vi.main(["plan", "v1.0.0", A, "--force"]) == 2
    assert vi.main(["plan", "v1.0.0", A, "--built"]) == 2


def test_the_template_runs_our_image_as_the_script_expects():
    """The real files: one image of ours in the template, listed once in the guide, so the
    workflow's pin step works on them."""
    t = templates.catalogue()["vinylflow"]
    assert [i for i in t.images if i.startswith(vi.IMAGE + ":")] == t.images
    tag = t.images[0].split(":", 1)[1]
    assert vi.IMAGE_TAG.fullmatch(tag)
    assert vi.GUIDE.read_text().count(f"`{vi.IMAGE}:{tag}`") == 1
    assert t.community  # labelled: not VinylFlow's own image


def test_the_workflow_checks_before_it_tags_and_never_merges():
    wf = workflow("vinylflow.yml")
    assert wf["permissions"] == {"contents": "read"}
    jobs = wf["jobs"]
    for name in ("image", "check"):  # native, never emulated
        runners = {r["runner"] for r in jobs[name]["strategy"]["matrix"]["include"]}
        assert runners == {"ubuntu-24.04", "ubuntu-24.04-arm"}
    # upstream's code runs only where the registry can't be written (review)
    assert jobs["check"]["permissions"] == {"contents": "read", "packages": "read"}
    assert not any("docker run" in s.get("run", "") for s in jobs["image"]["steps"])
    assert jobs["merge"]["needs"] == ["plan", "check"]
    assert jobs["propose"]["needs"] == ["plan", "merge"]
    assert jobs["propose"]["permissions"]["packages"] == "read"
    for name, job in jobs.items():
        assert job["timeout-minutes"] <= 30, name  # a hung job holds the group (review)
        for step in job["steps"]:
            uses = step.get("uses", "")
            if uses:  # every action pinned to a commit
                assert len(uses.split("@")[1].split()[0]) == 40, uses
    # a registry error is never read as "nothing published" (review)
    plan = next(s["run"] for s in jobs["plan"]["steps"] if s.get("id") == "plan")
    assert "set -euo pipefail" in plan and "2>/dev/null | jq" not in plan
    merge = jobs["merge"]["steps"][-1]["run"]
    assert merge.index("imagetools inspect") < merge.index("imagetools create")
    assert "exists already: not replacing it" in merge
    run = jobs["propose"]["steps"][-1]["run"]
    assert 'out=$(python3 scripts/vinylflow_image.py pin "$TAG")' in run  # its failure fails
    assert "gh pr list --head" in run and "gh issue list" in run  # proposed once, after re-runs
    assert "gh pr create" in run and "gh issue create" in run
    assert "frozen-requirements.txt" in run  # the Python packages shown (review)
    assert "skopeo inspect --no-creds" in run  # a private package flagged (review)
    assert "gh pr merge" not in run and "--auto" not in run
    crons = [c["cron"] for c in wf["on"]["schedule"]]
    assert crons == ["41 5 * * 0,2-6", "41 5 * * 1"]  # one run on Mondays (review)


def test_the_image_runs_as_an_ordinary_user_behind_an_ingress():
    cf = (ROOT / "deploy/images/vinylflow/Containerfile").read_text()
    assert "\nUSER 1000:1000\n" in cf
    assert cf.count("FROM docker.io/library/ubuntu:") == 2
    assert '"--proxy-headers"' in cf  # else every save over HTTPS is refused (403)
    assert "CHECK_UPDATES=false" in cf  # updates come through the workflow, not its banner
    assert "pip uninstall -q -y pip" in cf  # no pip shipped (D76, review)
    assert "-perm /6000 -type f -exec chmod a-s" in cf  # no setuid or setgid (review)
