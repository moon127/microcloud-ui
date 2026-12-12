"""The production files in deploy/ agree with the code and with each other (D63)."""

import os
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

from mcui.config import Settings

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def read(name: str) -> str:
    return (DEPLOY / name).read_text()


def test_example_config_is_valid(tmp_path):
    data = tomllib.loads(read("config.example.toml"))
    server = data["server"]
    assert server["data_dir"] == "/var/lib/mcui" and server["port"] == 8843
    assert server["secure_cookies"] is True
    # the TLS files only exist on the host; everything else must validate as written
    cert, key = tmp_path / "ui.crt", tmp_path / "ui.key"
    cert.write_text("x")
    key.write_text("x")
    key.chmod(0o600)
    Settings(**{**data, "server": {**server, "tls_cert": cert, "tls_key": key}})


def test_commented_sections_use_real_keys():
    """Uncommenting the [server] proxy keys and the [lxd]/[metrics]/[node_exporter] examples
    gives known keys only."""
    lines = [
        line[2:]
        for line in read("config.example.toml").splitlines()
        if re.match(r"# (\[\w+\]|\w+ *=)", line)
    ]
    data = tomllib.loads("[server]\n" + "\n".join(lines))  # the first ones are [server]'s
    assert set(data) == {"server", "lxd", "metrics", "node_exporter"}
    assert set(data["server"]) == {"public_url", "forwarded_allow_ips"}
    for section, keys in data.items():
        model = Settings.model_fields[section].annotation
        if not hasattr(model, "model_fields"):  # "X | None": the model in the union
            (model,) = [a for a in model.__args__ if a is not type(None)]
        allowed = set(model.model_fields)
        assert set(keys) <= allowed, (section, set(keys) - allowed)


def test_paths_agree():
    unit, cli, install = read("mcui.service"), read("mcui-cli"), read("install.sh")
    run = "/opt/mcui/current/bin/mcui -c /etc/mcui/config.toml"
    assert f"ExecStart={run} serve" in unit
    assert f"runuser -u mcui -- {run}" in cli
    assert "PREFIX=/opt/mcui" in install and "ETC=/etc/mcui" in install
    assert "DATA=/var/lib/mcui" in install
    assert "groupadd --system --gid 8843 mcui" in install  # same ids as the image
    assert "ReadWritePaths=/var/lib/mcui" in unit and "User=mcui" in unit
    assert 'tls_cert = "/var/lib/mcui/tls/ui.crt"' in read("config.example.toml")
    assert 'tls="$DATA/tls"' in install and "-keyout ui.key -out ui.crt" in install
    # made as mcui, not root: root would follow symlinks planted in $DATA (D88)
    assert "runuser -u mcui -- sh -c" in install  # what the block does: test_install_tls_block
    assert 'missing "$tls/ui.key" || missing "$tls/ui.crt"' in install
    assert 'chown mcui:mcui "$tls' not in install


def test_container_files_agree():
    image = read("container/Containerfile")
    quadlet, compose = read("container/mcui.container"), read("container/compose.yaml")
    entry = read("container/entrypoint.sh")
    # one config for both: the image ships the example as /etc/mcui/config.toml
    assert "COPY --chmod=0640 deploy/config.example.toml /etc/mcui/config.toml" in image
    assert "MCUI_CONFIG=/etc/mcui/config.toml" in image
    assert "--uid 8843" in image and "USER mcui" in image and "VOLUME /var/lib/mcui" in image
    assert "EXPOSE 8843" in image and 'CMD ["serve"]' in image
    # Ceph care's `ceph` command line, checked at build time (owner, 2026-12-09)
    assert "ceph-common" in image and "&& ceph --version" in image
    # the entrypoint makes the self-signed pair where the example config looks for it
    assert "tls=/var/lib/mcui/tls" in entry
    # an interrupted first start mustn't loop on a key without its certificate (D90)
    assert '[ -s "$tls/ui.key" ] && [ -s "$tls/ui.crt" ] && return 0' in entry
    for f in (quadlet, compose):
        assert "/etc/mcui:ro" in f and "mcui-data:/var/lib/mcui" in f
    for setting in ("Network=host", "ReadOnly=true", "DropCapability=ALL", "NoNewPrivileges=true"):
        assert setting in quadlet
    assert "RestartPreventExitStatus=2" in quadlet
    assert "read_only: true" in compose and "- ALL" in compose and "network: host" in compose
    # everything the image build copies is in the build context
    ignore = (DEPLOY.parent / ".dockerignore").read_text()
    for path in ("deploy/config.example.toml", "deploy/container/entrypoint.sh", "LICENSE"):
        assert f"!{path}" in ignore


def test_no_backports():
    """pip download judges markers by the running Python, not the bundle's target, so a
    dependency limited to older Pythons would be missing from the bundle. None are needed
    since 3.12 became the minimum (D77); adding one means naming it in bundle.sh."""
    project = tomllib.loads((DEPLOY.parent / "backend/pyproject.toml").read_text())["project"]
    assert project["requires-python"].startswith(">=3.12")
    assert not [d for d in project["dependencies"] if "python_version" in d]


def _tls_block() -> str:
    """install.sh's TLS block, from ``tls=`` to its ``fi``."""
    install = (DEPLOY / "install.sh").read_text()
    start = install.index('tls="$DATA/tls"')
    return install[start : install.index("\nfi\n", start) + 4]


def _openssl_has_addext() -> bool:
    cmd = ["openssl", "req", "-help"]
    out = subprocess.run(cmd, capture_output=True, text=True)  # noqa: S603, S607
    return "-addext" in out.stderr + out.stdout


@pytest.mark.skipif(not _openssl_has_addext(), reason="this openssl has no -addext")
@pytest.mark.parametrize(
    "case", ["fresh", "both", "key-only", "crt-only", "empty-crt", "dangling-crt"]
)
def test_install_tls_block(tmp_path, case):
    """The installer's TLS block, run for real with runuser and hostname stubbed (D90): a
    healthy pair is kept, an incomplete one remade with the old key kept, links not
    followed (D89)."""
    data, bin_ = tmp_path / "data", tmp_path / "bin"
    tls, bin_ = data / "tls", bin_
    bin_.mkdir()
    (bin_ / "runuser").write_text(
        '#!/bin/sh\nwhile [ "$1" != "--" ]; do shift; done; shift; exec "$@"\n'
    )
    (bin_ / "hostname").write_text('#!/bin/sh\n[ "$1" = "-I" ] && echo 192.0.2.7 || echo node-1\n')
    for f in bin_.iterdir():
        f.chmod(0o755)
    tls.mkdir(parents=True)
    victim = tmp_path / "victim"
    if case == "both":
        (tls / "ui.key").write_text("K")
        (tls / "ui.crt").write_text("C")
    elif case == "key-only":
        (tls / "ui.key").write_text("K")
    elif case == "crt-only":
        (tls / "ui.crt").write_text("C")
    elif case == "empty-crt":
        (tls / "ui.key").write_text("K")
        (tls / "ui.crt").write_text("")
    elif case == "dangling-crt":
        (tls / "ui.crt").symlink_to(victim)  # with no key: remade, the link not followed
    script = (
        f'set -euo pipefail\nDATA="{data}"\n'
        'say() { echo "$*"; }\ndie() { echo "DIE $*" >&2; exit 1; }\n' + _tls_block()
    )
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"}
    r = subprocess.run(  # noqa: S603 - our own script
        ["/bin/bash", "-c", script], env=env, capture_output=True, text=True
    )
    assert r.returncode == 0, r.stderr
    key, crt = (tls / "ui.key"), (tls / "ui.crt")
    if case == "both":
        assert key.read_text() == "K" and crt.read_text() == "C" and r.stdout == ""
        return
    assert "BEGIN CERTIFICATE" in crt.read_text() and "PRIVATE KEY" in key.read_text()
    assert oct(key.stat().st_mode & 0o777) == "0o600"
    assert not crt.is_symlink() and not victim.exists()
    if case in ("key-only", "empty-crt"):
        assert (tls / "ui.key.old").read_text() == "K"  # an operator's key isn't lost


def test_build_checks_name_files_that_exist():
    """The image's build-time check and CI's k3s script name source files: a move (the
    Kubernetes package out of experimental, D105) must take them along (review)."""
    root = DEPLOY.parent
    mcui = root / "backend" / "mcui"
    text = (DEPLOY / "container" / "Containerfile").read_text()
    named = re.findall(r"r\.files\('mcui'\) / '([^']+)'", text)
    assert named
    for path in named:
        if not path.startswith("static/"):  # the frontend's build, made at build time
            assert (mcui / path).is_file(), path
    script = (root / "backend" / "tests" / "kubernetes" / "ci_k3s.sh").read_text()
    for path in re.findall(r"backend/mcui/[\w/.]+\.py", script):
        assert (root / path).is_file(), path


def _bundle_readme():
    import importlib.util

    path = DEPLOY.parent / "scripts" / "bundle_readme.py"
    spec = importlib.util.spec_from_file_location("bundle_readme", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_bundle_readme_links_work_outside_the_repo(tmp_path):
    """The bundle's README is docs/DEPLOY.md: its links to the other docs point at GitHub,
    at the release's tag (main for a development build), as they aren't in the tarball
    (D108). In-page and absolute links stay; bundle.sh uses it."""
    br = _bundle_readme()
    text = "See [users](USERS.md#roles), [dev](dev/DEVELOPMENT.md), [here](#5-https), [k3s](https://k3s.io)."
    out = br.rewrite(text, "0.6.3")
    base = "https://github.com/moon127/microcloud-ui/blob/v0.6.3/docs/"
    assert f"[users]({base}USERS.md#roles)" in out and f"[dev]({base}dev/DEVELOPMENT.md)" in out
    assert "[here](#5-https)" in out and "[k3s](https://k3s.io)" in out
    assert (
        out.startswith("> This is microcloud-ui 0.6.3's production guide")
        and f"<{base}README.md>" in out
    )
    assert "/blob/main/docs/" in br.rewrite(text, "0.6.3.dev4")
    # left alone: code (fenced or inline) and upper-case schemes; rewritten: references,
    # titles, root-relative links; images point at the raw file (review)
    tricky = (
        "```\n[y](z.md)\n```\n"
        'Run `see [y](z.md)` or [t](USERS.md "title") or [r](/deploy/x) or [u](HTTPS://X)\n'
        "![shot](screenshots/overview.png)\n"
        "[ref]: ALERTS.md#rules\n"
        "> [`docs/USERS.md`](USERS.md#roles)\n"
    )
    done = br.rewrite(tricky, "0.6.3")
    assert "```\n[y](z.md)\n```" in done and "`see [y](z.md)`" in done
    assert f'[t]({base}USERS.md "title")' in done
    assert "[r](https://github.com/moon127/microcloud-ui/blob/v0.6.3/deploy/x)" in done
    assert "[u](HTTPS://X)" in done
    assert (
        "![shot](https://github.com/moon127/microcloud-ui/raw/v0.6.3/docs/screenshots/overview.png)"
        in done
    )
    assert f"[ref]: {base}ALERTS.md#rules" in done
    assert f"> [`docs/USERS.md`]({base}USERS.md#roles)" in done  # a link whose text is code
    with pytest.raises(br.Unresolvable):
        br.rewrite("see [b](<a b.md>)", "0.6.3")
    # the real guide: no relative link left, and every one names a file that exists
    src, dest = DEPLOY.parent / "docs" / "DEPLOY.md", tmp_path / "README.md"
    br.main(["0.6.3", str(src), str(dest)])
    done = dest.read_text()
    for target in re.findall(r"\]\(([^)\s]+)\)", done):
        assert target.startswith(("#", "https://", "http://")), target
        if target.startswith(base):
            assert (DEPLOY.parent / "docs" / target[len(base) :].split("#")[0]).exists(), target
    assert (
        'scripts/bundle_readme.py "$version" docs/DEPLOY.md'
        in (DEPLOY.parent / "scripts" / "bundle.sh").read_text()
    )
