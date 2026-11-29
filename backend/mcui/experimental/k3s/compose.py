"""Docker Compose files as deploy forms (D102, K3c). Pure functions.

Each service becomes the deploy form of one app in a stack (a Compose project), filled
in for the user to check, in an order its ``depends_on`` allows. The common subset is
taken; what isn't is said, per service: a build (an image is needed), the host's
directories, devices or network, privileges (Pod Security refuses them), env files and
secrets files (their contents aren't here), health checks (left to the user: a liveness
probe that restarts a busy app does harm, owner 2026-11-29). Nothing is deployed here.
"""

from __future__ import annotations

import math
import re
import shlex
from typing import Any

import yaml

from mcui.experimental.k3s.apps import MAX_APP_NAME, STACK_SECRET

MAX_BYTES = 256 * 1024
MAX_SERVICES = 30
MAX_NODES = 100_000  # values in the file once its aliases are followed (an alias bomb)
DEFAULT_VOLUME_GIB = 5
REFUSED_KEYS = {
    "build": "it builds its image: build and push it first, then give the image",
    "privileged": "it runs privileged: Pod Security (baseline) refuses that",
    "network_mode": "it uses the host's or another container's network",
    "pid": "it shares the host's processes",
    "ipc": "it shares the host's IPC",
    "devices": "it uses the host's devices",
    "cap_add": "it adds Linux capabilities: Pod Security (baseline) refuses most",
}
NOTED_KEYS = {
    "env_file": "its env_file isn't here: add those variables (secret ones as secret values)",
    "secrets": "its secrets' files aren't here: add them as secret values or stack secrets",
    "configs": "its configs' files aren't here: add them as config files",
    "healthcheck": "its health check isn't taken: add one in the form if you want one",
    "extends": "extends isn't followed: only what's in this service is taken",
    "profiles": "profiles are ignored: every service is offered",
    "tmpfs": "its tmpfs mounts aren't taken",
    "labels": "its labels aren't taken",
    "networks": "networks are ignored: a stack's apps reach each other by name",
    "links": "links are ignored: a stack's apps reach each other by name",
}
INTERPOLATION = re.compile(
    r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:?[-?])([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)"
)
SECRET_LIKE = re.compile(r"PASS|SECRET|TOKEN|KEY|CREDENTIAL", re.I)
APP_NAME = re.compile(r"^[a-z]([a-z0-9-]*[a-z0-9])?$")


class ComposeError(ValueError):
    """The file as a whole can't be read."""


def read(text: str) -> list[dict[str, Any]]:
    """The services as proposals: {service, name, form, notes, refused, after}, in an order
    to deploy them (a service after those it depends on)."""
    if len(text.encode()) > MAX_BYTES:
        raise ComposeError(f"a Compose file here is at most {MAX_BYTES // 1024} KiB")
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ComposeError(f"not YAML: {e}") from e
    except RecursionError as e:  # nested thousands deep (review)
        raise ComposeError("nested too deeply") from e
    _bounded(doc)
    services = doc.get("services") if isinstance(doc, dict) else None
    if not isinstance(services, dict) or not services:
        raise ComposeError("no services: a Compose file has a services: section")
    if len(services) > MAX_SERVICES:
        raise ComposeError(f"at most {MAX_SERVICES} services")
    named: dict[str, str] = {}
    for s in services:  # two services mapping to one name: the later one numbered (review)
        name, n = _app_name(str(s)), 2
        while name in named.values():
            name = f"{_app_name(str(s))[: MAX_APP_NAME - 3]}-{n}"
            n += 1
        named[str(s)] = name
    out = []
    for service, spec in services.items():
        try:
            one = _service(str(service), spec if isinstance(spec, dict) else {}, named)
        except (TypeError, AttributeError, ValueError, OverflowError) as e:  # not Compose's
            one = _unread(str(service), named[str(service)], e)
        if one["name"] != _app_name(str(service)) and not one["refused"]:
            one["notes"].append(f"named {one['name']}: another service has the name it'd get")
        one["notes"] = list(dict.fromkeys(one["notes"]))  # each said once
        out.append(one)
    return _ordered(out)


def _bounded(doc: Any) -> None:
    """Refuse a file whose aliases expand to more than ``MAX_NODES`` values: PyYAML keeps
    an alias as a shared reference, so a short file can stand for an enormous one (an
    alias bomb), which reading it here would expand (review). Ordinary anchors pass."""
    count = 0
    stack = [doc]
    while stack:
        x = stack.pop()
        count += 1
        if count > MAX_NODES:
            raise ComposeError("too big once its aliases are followed")
        if isinstance(x, dict):
            stack.extend(x.keys())
            stack.extend(x.values())
        elif isinstance(x, list):
            stack.extend(x)


def _unread(service: str, name: str, e: Exception) -> dict[str, Any]:
    return {
        "service": service,
        "name": name,
        "form": {},
        "notes": [],
        "refused": f"parts of it can't be read ({type(e).__name__}): check its fields",
        "after": [],
        "secret_like": [],
        "unset": [],
    }


def _app_name(service: str) -> str:
    """A service's name as an app's: lower-case, - for _ and ., at most 40."""
    name = re.sub(r"[^a-z0-9-]+", "-", service.lower()).strip("-")
    if name and not name[0].isalpha():
        name = f"app-{name}"
    name = name[:MAX_APP_NAME].rstrip("-") or "app"
    return "app-stack-secrets" if name == STACK_SECRET else name  # the stack's own Secret


def _service(service: str, spec: dict[str, Any], named: dict[str, str]) -> dict[str, Any]:
    notes: list[str] = []
    refused = next((why for key, why in REFUSED_KEYS.items() if spec.get(key)), "")
    notes += [why for key, why in NOTED_KEYS.items() if key in spec]
    raw_image = spec.get("image")
    if raw_image is not None and not isinstance(raw_image, str):
        raw_image, refused = "", refused or "its image isn't a name"
    image = _interpolate(raw_image or "", notes)  # before deciding it has none (review)
    if not image and not refused:
        refused = "it has no image"
    env, env_notes = _environment(spec.get("environment"))
    notes += env_notes
    # named for the page: secret-looking ones start as secret values; unset ones need one
    secret_like = [e["name"] for e in env if SECRET_LIKE.search(e["name"])]
    unset = [e["name"] for e in env if e["value"] == ""]
    if secret_like:
        verb = "looks" if len(secret_like) == 1 else "look"
        notes.append(f"{', '.join(secret_like)} {verb} secret: made secret values (write-only)")
    ports, published = _ports(spec.get("ports"), spec.get("expose"), notes)
    if published:
        shown = ", ".join(f"{p}/{q}" for p, q, public in ports if public)
        notes.append(
            f"published ({', '.join(published)}): starts on a MicroCloud address at the "
            f"container's port ({shown}), from the cluster's services pool; untick it to keep "
            "it inside"
        )
    refuse: list[str] = []
    volume, files = _volumes(spec.get("volumes"), notes, refuse)
    if refuse and not refused:
        refused = refuse[0]
    raw_deploy = spec.get("deploy")
    deploy: dict[str, Any] = raw_deploy if isinstance(raw_deploy, dict) else {}
    raw_replicas = deploy.get("replicas", 1)
    ok = isinstance(raw_replicas, int) and not isinstance(raw_replicas, bool)
    replicas = raw_replicas if ok and 0 <= raw_replicas <= 20 else 1
    resources = deploy.get("resources")
    limits = resources.get("limits") if isinstance(resources, dict) else None
    limits = limits if isinstance(limits, dict) else {}
    form = {
        "name": named[service],
        "image": image,
        "replicas": replicas,
        "env": env,
        "secret_env": {},
        "ports": [
            {"port": p, "protocol": proto, "name": "", "public": public}
            for p, proto, public in ports
        ],
        "volume": volume,
        "files": files,
        "cpu": _cpu(limits.get("cpus") or spec.get("cpus"), notes),
        "memory": _memory(limits.get("memory") or spec.get("mem_limit"), notes),
        "command": _words(spec.get("entrypoint")),
        "args": _words(spec.get("command")),
        "check": None,
        "pull": "always" if spec.get("pull_policy") == "always" else "",
        "registry": "",
    }
    if volume and volume["storage_class"] == "ceph" and replicas > 1:
        notes.append("its volume takes one writer: one replica (use cephfs to share it)")
        form["replicas"] = 1
    if named[service] != service:
        notes.append(f"named {named[service]} here (an app's name: lower-case letters, digits, -)")
    deps = spec.get("depends_on")
    deps = list(deps) if isinstance(deps, dict) else _list(deps)
    after = [named[str(d)] for d in deps if str(d) in named]
    return {
        "service": service,
        "name": named[service],
        "form": form,
        "notes": notes,
        "refused": refused,
        "after": after,
        "secret_like": secret_like,
        "unset": unset,
    }


def _interpolate(value: str, notes: list[str]) -> str:
    """Compose's ${VAR:-default}: the default where there is one; a variable with none is
    left empty, and said (there's no .env here)."""

    def one(m: re.Match[str]) -> str:
        var = m.group(1) or m.group(4)
        op, default = m.group(2), m.group(3)
        if op in (":-", "-"):
            return default or ""
        notes.append(f"${{{var}}} isn't set here: give its value")
        return ""

    return INTERPOLATION.sub(one, value.replace("$$", "\0")).replace("\0", "$")


def _environment(raw: Any) -> tuple[list[dict[str, str]], list[str]]:
    notes: list[str] = []
    pairs: list[tuple[str, str]] = []
    if isinstance(raw, dict):
        pairs = [(str(k), "" if v is None else str(v)) for k, v in raw.items()]
    elif isinstance(raw, list):
        for item in raw:
            k, _, v = str(item).partition("=")
            pairs.append((k, v))
    env: dict[str, dict[str, str]] = {}
    for k, v in pairs:
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_.-]{0,127}$", k):
            notes.append(f"{k!r} isn't an environment variable name: left out")
            continue
        if k in env:
            notes.append(f"{k} is set twice: the last is taken")
        env[k] = {"name": k, "value": _interpolate(v, notes), "from_secret": ""}
    return list(env.values()), notes


def _ports(
    raw: Any, expose: Any, notes: list[str]
) -> tuple[list[tuple[int, str, bool]], list[str]]:
    """The container's ports (what others in the stack reach), each published or not, and
    the published ports as the file gives them (the host's side)."""
    ports: list[tuple[int, str, bool]] = []
    published: list[str] = []
    for item in _list(raw) + [str(e) for e in _list(expose)]:
        pub = ""
        if isinstance(item, dict):
            target, proto = item.get("target"), str(item.get("protocol") or "tcp")
            pub = str(item.get("published") or "")
        else:
            text = str(item)
            spec, _, proto = text.partition("/")
            parts = spec.split(":")
            target = parts[-1]
            pub = parts[-2] if len(parts) > 1 else ""
        if pub:
            published.append(pub)
        proto = (proto or "tcp").upper()
        try:
            port = int(str(target).split("-")[0])
        except ValueError:
            notes.append(f"port {item!r} isn't read: add it in the form")
            continue
        if proto not in ("TCP", "UDP") or not 1 <= port <= 65535:
            notes.append(f"port {item!r} isn't taken")
            continue
        if "-" in str(target):
            notes.append(f"port range {target}: only {port} is taken")
        known = {(p, q): i for i, (p, q, _) in enumerate(ports)}
        if (port, proto) in known:  # published once is published
            i = known[(port, proto)]
            ports[i] = (port, proto, ports[i][2] or bool(pub))
        else:
            ports.append((port, proto, bool(pub)))
    return ports, published


def _volumes(
    raw: Any, notes: list[str], refuse: list[str]
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """A named volume becomes the app's volume (one: Ceph); a file bind-mounted from the
    host, a config file to fill in; a host directory can't be taken."""
    volume: dict[str, Any] | None = None
    files: list[dict[str, str]] = []
    for item in _list(raw):
        if isinstance(item, dict):
            source, target = str(item.get("source", "")), str(item.get("target", ""))
            kind = item.get("type") or ("bind" if source.startswith((".", "/", "~")) else "volume")
        else:
            parts = str(item).split(":")
            if len(parts) == 1:  # an anonymous volume
                source, target, kind = "", parts[0], "volume"
            else:
                source, target = parts[0], parts[1]
                kind = "bind" if source.startswith((".", "/", "~", "$")) else "volume"
        if not str(target).startswith("/"):
            notes.append(f"volume {item!r} isn't read")
            continue
        if kind == "volume":
            if volume:
                notes.append(f"another volume, {source or target}: one per app here; left out")
                continue
            volume = {
                "size_gib": DEFAULT_VOLUME_GIB,
                "mount_path": str(target),
                "storage_class": "ceph",
                "claim": "",
            }
            gib = DEFAULT_VOLUME_GIB
            notes.append(f"volume {source or 'anonymous'} becomes {gib} GiB on Ceph: set its size")
        elif (
            kind == "bind"
            and _project(str(source))  # the project's own file, not the host's
            and "." in str(source).rsplit("/", 1)[-1]
        ):
            files.append({"path": str(target), "content": ""})
            notes.append(
                f"{source} is a file of the project: paste its content as the config file {target}"
            )
        elif kind == "bind" and _project(str(source)) and not volume:
            # a directory of the project: its data starts empty on a volume (review)
            volume = {
                "size_gib": DEFAULT_VOLUME_GIB,
                "mount_path": str(target),
                "storage_class": "ceph",
                "claim": "",
            }
            notes.append(
                f"{source} is a directory of the project: a {DEFAULT_VOLUME_GIB} GiB volume at "
                f"{target} instead, empty to start (copy its files in, or bake them into the image)"
            )
        elif kind == "bind" and _project(str(source)):
            notes.append(f"{source}: one volume per app here; left out")
        elif kind == "bind":
            refuse.append(f"it mounts the host's {source}: Pod Security refuses host paths")
        else:
            notes.append(f"a {kind} mount at {target} isn't taken")
    taken = {volume["mount_path"]} if volume else set()
    unique = []
    for f in files:
        if f["path"] in taken:
            notes.append(f"{f['path']} is mounted twice: once is taken")
            continue
        taken.add(f["path"])
        unique.append(f)
    return volume, unique


def _project(source: str) -> bool:
    """A path of the Compose project (relative), not of the host."""
    return source.startswith(("./", "../", ".env")) or source == "."


def _list(raw: Any) -> list[Any]:
    """A field Compose takes as a list; one value given alone is a list of it."""
    if raw is None or raw == "":
        return []
    return raw if isinstance(raw, list) else [raw]


def _words(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(w) for w in raw]
    if isinstance(raw, str) and raw.strip():
        try:
            return shlex.split(raw)
        except ValueError:
            return [raw]
    return []


def _cpu(raw: Any, notes: list[str]) -> str:
    if raw in (None, ""):
        return ""
    try:
        cores = float(str(raw))
    except ValueError:
        notes.append(f"cpus {raw!r} isn't read")
        return ""
    if not math.isfinite(cores) or cores <= 0:
        notes.append(f"cpus {raw!r} isn't taken")
        return ""
    if cores < 1 or cores % 1:
        return f"{max(1, round(cores * 1000))}m"
    return str(int(cores))


def _memory(raw: Any, notes: list[str]) -> str:
    """Compose's 512m, 1g, 1.5G, 512MiB, bytes (binary units) as Kubernetes' Gi when
    whole, else Mi; 0 is no limit, as in Compose (review)."""
    if raw in (None, ""):
        return ""
    m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*([kmgt])?i?b?", str(raw).strip().lower())
    if not m:
        notes.append(f"memory {raw!r} isn't read")
        return ""
    power = {"": 0, "k": 1, "m": 2, "g": 3, "t": 4}[m.group(2) or ""]
    size = float(m.group(1)) * 1024**power
    if size == 0:
        return ""
    mib = math.ceil(size / 1024**2)
    if mib < 4:
        notes.append(f"memory {raw!r} is under 4 MiB: 4Mi taken")
        mib = 4
    return f"{mib // 1024}Gi" if mib % 1024 == 0 else f"{mib}Mi"


def _ordered(services: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Those a service depends on first; a loop is left in file order."""
    by_name = {s["name"]: s for s in services}
    done: list[dict[str, Any]] = []
    seen: set[str] = set()

    def visit(s: dict[str, Any], path: tuple[str, ...]) -> None:
        if s["name"] in seen or s["name"] in path:
            return
        for dep in s["after"]:
            if dep in by_name:
                visit(by_name[dep], (*path, s["name"]))
        seen.add(s["name"])
        done.append(s)

    for s in services:
        visit(s, ())
    return done
