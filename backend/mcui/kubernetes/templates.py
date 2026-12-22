"""App templates (D102, K5c): a ready-made stack of apps, with a few questions, written as a
YAML file in ``templates/`` beside this module (adding one is writing a file; the guide
says how). A template renders into ordinary deploy requests, which go through the same
checks as the deploy form; afterwards its apps are ordinary apps.

A file::

    id: wordpress               # its name in URLs: lower-case, digits, -
    name: WordPress
    version: 1                  # bumped when it changes; kept on the apps it made
    summary: One line, on its card.
    category: websites          # one of CATEGORIES (D116)
    tested: deployed            # end-to-end, deployed or untried: said on its card
    community: ""               # who maintains its images, if not the project itself
    notes: |                    # optional: shown before deploying
      ...
    questions:                  # what to ask; answers fill "{{id}}" in the apps
      - {id: host, kind: host, label: Host name}
    secrets: [db-password]      # stack secrets generated when missing, never shown
    apps:                       # deployed in this order: what's needed first
      - name: wordpress-db
        image: mariadb:11.8
        env:
          - {name: MARIADB_USER, value: wordpress}
          - {name: MARIADB_PASSWORD, secret: db-password}    # a stack secret above
          - {name: ADMIN_PASSWORD, answer: admin_password}   # a password answer
        ...

Question kinds:

- ``text``: a line of text (``default``, ``required``);
- ``password``: kept as the app's secret value, never shown again;
- ``host``: a host name for its web ports (optional; HTTPS is chosen in the form);
- ``size``: GiB for a new volume (``default``);
- ``share``: a network share of the cluster's (added to the stack on deploy if it hasn't
  it yet), or a claim of the stack; optional unless ``required``; a volume
  ``claim: "{{id}}"`` uses it instead of a new volume;
- ``bool``: a tick; apps, env entries and mounts can be ``when: id`` or ``unless: id``;
- ``address``: a MicroCloud address for public ports ("" for the next free);
- ``agree``: a licence the software asks you to accept (``link`` to it): a tick the user
  must give, never given for them (no ``default``), and listed in the audit. Always
  asked and always ticked, so it's no condition: set the variable that accepts the
  licence unconditionally (review).

Apps may carry ``files``: ``{path, content}`` config files, ``when``/``unless`` too, with
``{{slots}}`` in the content but never a password's: a ConfigMap is readable by anyone
who can see the project. A password an app wants as a hash is an env entry with
``answer:`` and ``hash: bcrypt``: the hash goes into the app's write-only secret values
(Node-RED's admin, a registry's htpasswd; review, D116).

The form adds ``_class`` (new volumes' storage class) and ``_tls`` (HTTPS for host names).
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

import bcrypt
import yaml

DIR = Path(__file__).with_name("templates")
KINDS = ("text", "password", "host", "size", "share", "bool", "address", "agree")
# the gallery's groups, in its order (D116); an admin hides some on Settings
CATEGORIES = {
    "building-blocks": "Building blocks",
    "websites": "Websites",
    "productivity": "Files and productivity",
    "home-life": "Home life",
    "media": "Media",
    "developer": "Developer tools",
    "monitoring": "Monitoring",
    "security": "Security and sign-in",
    "communication": "Communication",
    "network": "Network",
    "home-automation": "Home automation",
    "games": "Games",
}
TESTED = ("end-to-end", "deployed", "untried")  # what's been tried, on its card
TOP_KEYS = {"id", "name", "version", "summary", "category", "tested", "community", "notes",
            "questions", "secrets", "https", "apps", "icon"}  # fmt: skip
# its card's icon: a file the app serves from /template-icons/, fetched from
# dashboard-icons by scripts/template_icons.py (none: the name's first letter)
ICON = re.compile(r"[a-z0-9][a-z0-9-]{0,62}\.(svg|png)")  # whole name: fullmatch
ID = re.compile(r"^[a-z][a-z0-9-]{0,30}[a-z0-9]$")
SLOT = re.compile(r"\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}")
BCRYPT_ROUNDS = 10
SECRET_LENGTH = 32  # generated stack secrets: letters and digits (never a leading -; review)
ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
CLASSES = ("ceph", "local")  # a template's new volumes: one writer each
TLS = ("", "cluster", "letsencrypt", "default")  # "upload" needs a PEM: the deploy form's
# what each part of a file may have, and where {{slots}} are filled (review: a slot
# anywhere else, or an unknown key, is a mistake in the file, said when it's loaded)
APP_KEYS = {"name", "image", "when", "unless", "env", "ports", "address", "volume", "mounts",
            "check", "command", "args", "cpu", "memory", "replicas", "files"}  # fmt: skip
# hash: "bcrypt" on an answer: its bcrypt hash, not the password, in the app's secret values
ENV_KEYS = {"name", "value", "secret", "answer", "hash", "when", "unless"}
PORT_KEYS = {"port", "protocol", "name", "public", "host", "when", "unless"}
VOLUME_KEYS = {"path", "size", "claim", "class", "seed", "owner"}
MOUNT_KEYS = {"claim", "path", "read_only", "when", "unless"}
FILE_KEYS = {"path", "content", "when", "unless"}  # a config file, from the app's ConfigMap
CHECK_KEYS = {"tcp", "port", "path"}
VOLUME_CLASSES = ("ceph", "cephfs", "local")


class TemplateError(ValueError):
    """A template file that isn't right (a bug in the file, said plainly)."""


@dataclass
class Question:
    id: str
    kind: str
    label: str
    default: Any = None
    required: bool = False
    help: str = ""
    when: str = ""  # asked only when this bool question is ticked
    link: str = ""  # an agree question's licence


@dataclass
class Template:
    id: str
    name: str
    version: int
    summary: str
    notes: str
    questions: list[Question]
    secrets: list[str]
    apps: list[dict[str, Any]]
    category: str = ""
    tested: str = "untried"
    community: str = ""  # who maintains its images, when it isn't the project itself
    icon: str = ""  # its card's icon file under /template-icons/ ("": a letter)
    https: bool = False  # a host name needs HTTPS (Vaultwarden's web vault)
    images: list[str] = field(default_factory=list)
    hashed: list[str] = field(default_factory=list)  # passwords given as a bcrypt hash

    def card(self) -> dict[str, Any]:
        """What the page shows before one is chosen."""
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "summary": self.summary,
            "category": self.category,
            "category_name": CATEGORIES[self.category],
            "tested": self.tested,
            "community": self.community,
            "icon": self.icon,
            "notes": self.notes,
            "https": self.https,
            "apps": [
                {"name": a["name"], "image": a["image"], "when": a.get("when", "")}
                for a in self.apps
            ],
            "questions": [q.__dict__ for q in self.questions],
        }


def _load(path: Path) -> Template:
    try:
        doc = yaml.safe_load(path.read_text())
    except yaml.YAMLError as e:
        raise TemplateError(f"{path.name}: {e}") from e
    if not isinstance(doc, dict):
        raise TemplateError(f"{path.name}: not a mapping")
    if extra := sorted(set(doc) - TOP_KEYS):
        raise TemplateError(f"{path.name}: unknown {extra}")
    try:
        qs = [Question(**q) for q in doc.get("questions") or []]
        t = Template(
            id=str(doc["id"]),
            name=str(doc["name"]),
            version=int(doc["version"]),
            summary=str(doc["summary"]),
            notes=str(doc.get("notes") or ""),
            questions=qs,
            secrets=[str(s) for s in doc.get("secrets") or []],
            apps=list(doc["apps"]),
            category=str(doc["category"]),
            tested=str(doc.get("tested") or "untried"),
            community=str(doc.get("community") or ""),
            icon=str(doc.get("icon") or ""),
            https=bool(doc.get("https", False)),
        )
    except (KeyError, TypeError, ValueError) as e:
        raise TemplateError(f"{path.name}: {e}") from e
    if not ID.match(t.id) or path.stem != t.id:
        raise TemplateError(f"{path.name}: its id must be its file's name")
    if t.category not in CATEGORIES:
        raise TemplateError(f"{path.name}: category {t.category}? ({', '.join(CATEGORIES)})")
    if t.icon and not ICON.fullmatch(t.icon):
        raise TemplateError(f"{path.name}: icon {t.icon}? (a file name, .svg or .png)")
    if t.tested not in TESTED:
        raise TemplateError(f"{path.name}: tested {t.tested}? ({', '.join(TESTED)})")
    ids = {q.id for q in qs}
    for q in qs:
        if q.kind not in KINDS or q.id.startswith("_"):
            raise TemplateError(f"{path.name}: question {q.id}: kind {q.kind}?")
        if q.kind == "agree" and q.default is not None:  # never accepted for them (review)
            raise TemplateError(f"{path.name}: question {q.id}: an agree question has no default")
        if q.kind == "agree" and q.when:  # always asked: it can't be needed otherwise
            raise TemplateError(f"{path.name}: question {q.id}: an agree question is always asked")
        if (q.kind == "agree") != bool(q.link) or (q.link and not q.link.startswith("https://")):
            raise TemplateError(
                f"{path.name}: question {q.id}: an agree question, with an https link"
            )
    if len(ids) != len(qs):
        raise TemplateError(f"{path.name}: a question twice")
    names = [a.get("name") for a in t.apps]
    if not names or len(set(names)) != len(names):
        raise TemplateError(f"{path.name}: its apps need names, each once")
    _check_apps(path.name, t, {q.id: q for q in qs})
    t.images = sorted({str(a["image"]) for a in t.apps})
    t.hashed = sorted(
        {e["answer"] for a in t.apps for e in a.get("env") or [] if e.get("hash") == "bcrypt"}
    )
    for q in qs:  # a hash of nothing would be no password at all (review)
        if q.id in t.hashed and not q.required:
            raise TemplateError(f"{path.name}: question {q.id}: a hash needs a required password")
    return t


def _check_apps(file: str, t: Template, qs: dict[str, Question]) -> None:
    """Every key known, slots only where they're filled (never a password's: its value
    would be in plain sight), conditions and public naming questions, secrets listed."""
    pw = {q for q, x in qs.items() if x.kind == "password"}
    ticks = {q for q, x in qs.items() if x.kind == "bool"}
    agree = {q for q, x in qs.items() if x.kind == "agree"}  # always true: no condition

    def slots(where: str, value: Any, allowed: bool) -> None:
        for slot in SLOT.findall(
            str(value) if not isinstance(value, (dict, list)) else yaml.safe_dump(value)
        ):
            if not allowed:
                raise TemplateError(f"{file}: {where}: no {{{{slots}}}} here")
            if slot in pw:
                raise TemplateError(
                    f"{file}: {where}: a password goes in as answer:, not {{{{{slot}}}}}"
                )
            if slot not in qs and slot not in ("_class", "_tls"):
                raise TemplateError(f"{file}: {where}: {{{{{slot}}}}} isn't a question")

    def keys(where: str, item: Any, allowed: set[str]) -> dict[str, Any]:
        if not isinstance(item, dict) or set(item) - allowed:
            extra = sorted(set(item) - allowed) if isinstance(item, dict) else item
            raise TemplateError(f"{file}: {where}: unknown {extra}")
        for key in ("when", "unless"):
            if key in item and item[key] not in (set(qs) - agree) | {"_tls"}:
                raise TemplateError(f"{file}: {where}: {key} {item[key]} isn't a question")
        return item

    for a in t.apps:
        app = keys(f"app {a.get('name')}", a, APP_KEYS)
        where = f"app {app.get('name')}"
        for k in ("name", "image", "cpu", "memory", "replicas", "check"):
            slots(f"{where} {k}", app.get(k, ""), False)
        for k in ("address", "command", "args"):
            slots(f"{where} {k}", app.get(k, ""), True)
        if "check" in app:
            keys(f"{where} check", app["check"], CHECK_KEYS)
        for env in app.get("env") or []:
            keys(f"{where} env", env, ENV_KEYS)
            slots(f"{where} env {env.get('name')}", env.get("value", ""), True)
            if "secret" in env and env["secret"] not in t.secrets:
                raise TemplateError(f"{file}: secret {env['secret']} isn't in its secrets")
            if "hash" in env and (env["hash"] != "bcrypt" or "answer" not in env):
                raise TemplateError(
                    f"{file}: {where} env {env.get('name')}: hash: bcrypt, of an answer"
                )
            if "answer" in env and env["answer"] not in pw:
                raise TemplateError(f"{file}: answer {env['answer']} isn't a password question")
        for p in app.get("ports") or []:
            if isinstance(p, dict):
                keys(f"{where} port", p, PORT_KEYS)
                slots(f"{where} port host", p.get("host", ""), True)
                pub = p.get("public", False)
                if isinstance(pub, str) and pub not in ticks:
                    raise TemplateError(f"{file}: {where}: public {pub} isn't a tick question")
        if v := app.get("volume"):
            keys(f"{where} volume", v, VOLUME_KEYS)
            slots(f"{where} volume path", v.get("path", ""), False)
            slots(
                f"{where} volume",
                {"s": v.get("size", ""), "c": v.get("claim", ""), "f": v.get("seed", "")},
                True,
            )
            if v.get("class", "ceph") not in VOLUME_CLASSES:
                raise TemplateError(f"{file}: {where}: class {v.get('class')}?")
        for f in app.get("files") or []:  # plain text in a ConfigMap: never a password
            keys(f"{where} file", f, FILE_KEYS)
            slots(f"{where} file path", f.get("path", ""), False)
            slots(f"{where} file {f.get('path')}", f.get("content", ""), True)
        for m in app.get("mounts") or []:
            keys(f"{where} mount", m, MOUNT_KEYS)
            slots(f"{where} mount path", m.get("path", ""), False)
            slots(f"{where} mount claim", m.get("claim", ""), True)
    for q in qs.values():
        if q.when and q.when not in ticks:
            raise TemplateError(f"{file}: question {q.id}: when {q.when} isn't a tick question")


@cache
def catalogue() -> dict[str, Template]:
    """Every template shipped, by id (a bad file is an error: CI loads them all)."""
    return {t.id: t for t in (_load(p) for p in sorted(DIR.glob("*.yaml")))}


def _on(item: dict[str, Any], answers: dict[str, Any]) -> bool:
    if "when" in item and not answers.get(item["when"]):
        return False
    return not ("unless" in item and answers.get(item["unless"]))


def _fill(value: Any, answers: dict[str, Any]) -> str:
    return SLOT.sub(lambda m: str(answers.get(m.group(1)) or ""), str(value))


def answers_of(t: Template, given: dict[str, Any]) -> dict[str, Any]:
    """The answers checked, defaults filled in; ValueError for one that's missing or wrong."""
    out: dict[str, Any] = {}
    for q in t.questions:
        v = given.get(q.id, q.default)
        if q.when and not given.get(q.when):  # not asked: its default
            v = q.default
        if q.kind == "agree":  # given by the user, never for them (D116)
            if given.get(q.id) is not True:
                raise ValueError(f"{q.label}: needed")
            out[q.id] = True
            continue
        if q.kind == "bool":
            if v is not None and not isinstance(v, bool):  # never "false" as ticked (review)
                raise ValueError(f"{q.label}: true or false")
            out[q.id] = bool(v)
            continue
        if q.kind == "size":
            try:
                n = int(v if v not in (None, "") else 0)
            except (TypeError, ValueError):
                raise ValueError(f"{q.label}: a number of GiB") from None
            if not 1 <= n <= 4096:
                raise ValueError(f"{q.label}: 1 to 4096 GiB")
            out[q.id] = n
            continue
        s = "" if v is None else str(v).strip()
        if q.required and not s:
            raise ValueError(f"{q.label}: needed")
        if q.id in t.hashed and len(s.encode()) > 72:  # bcrypt's limit (review)
            raise ValueError(f"{q.label}: at most 72 bytes")
        if q.kind != "password" and ("{{" in s or "\n" in s or len(s) > 253):
            raise ValueError(f"{q.label}: not that")
        out[q.id] = s if q.kind != "host" else s.lower()
    cls = str(given.get("_class") or "ceph")
    if cls not in CLASSES:
        raise ValueError(f"new volumes: {' or '.join(CLASSES)}")
    out["_class"] = cls
    hosted = any(out.get(q.id) for q in t.questions if q.kind == "host")
    tls = str(given.get("_tls") or "") if hosted else ""  # no host name: no HTTPS (review)
    if tls not in TLS:
        raise ValueError("HTTPS: the cluster's CA, Let's Encrypt or its wildcard")
    if t.https and hosted and not tls:
        raise ValueError(f"{t.name} needs HTTPS for its host name")
    out["_tls"] = tls
    return out


def render(t: Template, stack: str, answers: dict[str, Any]) -> list[dict[str, Any]]:
    """Deploy requests (the deploy form's JSON), in order, for the apps answered for."""
    out = []
    for a in t.apps:
        if not _on(a, answers):
            continue
        env, secret_env = [], {}
        for e in a.get("env") or []:
            if not _on(e, answers):
                continue
            if "secret" in e:
                env.append({"name": e["name"], "value": "", "from_secret": e["secret"]})
            elif "answer" in e:
                if got := answers.get(e["answer"]):
                    if e.get("hash") == "bcrypt":  # the hash only: the password never kept
                        got = bcrypt.hashpw(str(got).encode(), bcrypt.gensalt(BCRYPT_ROUNDS))
                        got = got.decode()
                    secret_env[e["name"]] = str(got)
            else:
                env.append(
                    {
                        "name": e["name"],
                        "value": _fill(e.get("value", ""), answers),
                        "from_secret": "",
                    }
                )
        host = ""
        ports = []
        for p in a.get("ports") or []:
            p = p if isinstance(p, dict) else {"port": p}
            if not _on(p, answers):
                continue
            h = _fill(p.get("host", ""), answers)
            host = host or h
            ports.append(
                {
                    "port": int(p["port"]),
                    "protocol": p.get("protocol", "TCP"),
                    "name": p.get("name", ""),
                    # true, or a bool question's id (on a MicroCloud address if ticked)
                    # true, or a bool question's id; never with a host name (a web
                    # address reaches it through the cluster's web address instead)
                    "public": not h
                    and (
                        bool(answers.get(pub))
                        if isinstance(pub := p.get("public"), str)
                        else bool(pub)
                    ),
                    "host": h,
                }
            )
        volume = None
        if v := a.get("volume"):
            claim = _fill(v.get("claim", ""), answers)
            volume = {
                "size_gib": int(_fill(v.get("size", 1), answers) or 1),
                "mount_path": v["path"],
                "storage_class": v.get("class", answers["_class"]),
                "claim": claim,
                "seed": _fill(v.get("seed", ""), answers),  # its first files (D116)
                "owner": str(v.get("owner", "")),  # its app's user (D116)
            }
        mounts = [
            {
                "claim": _fill(m["claim"], answers),
                "mount_path": m["path"],
                "read_only": bool(m.get("read_only")),
            }
            for m in a.get("mounts") or []
            if _on(m, answers) and _fill(m["claim"], answers)
        ]
        chk = a.get("check")
        check = None
        if chk:
            check = (
                {"kind": "tcp", "port": int(chk["tcp"]), "path": "/", "restart": False}
                if "tcp" in chk
                else {
                    "kind": "http",
                    "port": int(chk["port"]),
                    "path": chk.get("path", "/"),
                    # Ready only: no liveness probe (owner, 2026-12-21)
                    "restart": False,
                }
            )
        out.append(
            {
                "stack": stack,
                "name": a["name"],
                "image": a["image"],
                "replicas": int(a.get("replicas", 1)),
                "env": env,
                "secret_env": secret_env,
                "ports": ports,
                "address": _fill(a.get("address", ""), answers)
                if any(p["public"] for p in ports)
                else "",
                "tls": answers["_tls"] if host else "",
                "volume": volume,
                "mounts": mounts,
                "command": [_fill(c, answers) for c in a.get("command") or []],
                "args": [_fill(c, answers) for c in a.get("args") or []],
                "cpu": str(a.get("cpu", "")),
                "memory": str(a.get("memory", "")),
                "check": check,
                "files": [
                    {"path": f["path"], "content": _fill(f.get("content", ""), answers)}
                    for f in a.get("files") or []
                    if _on(f, answers)
                ],
                "template": f"{t.id}@{t.version}",
            }
        )
    return out


def generated(keys: list[str], have: list[str]) -> dict[str, str]:
    """New values for the stack secrets it needs that the stack hasn't got (an existing
    one is never replaced: an app may already use it)."""
    return {
        k: "".join(secrets.choice(ALPHABET) for _ in range(SECRET_LENGTH))
        for k in keys
        if k not in have
    }
