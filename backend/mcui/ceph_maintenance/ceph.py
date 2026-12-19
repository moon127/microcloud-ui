"""Running ``ceph`` for Ceph maintenance (D110): the command line from ``ceph-common`` on the
server that runs the app, with a key of its own.

The key never leaves this server and is never shown in the UI: it's a keyring file
beside the config, ``<config dir>/ceph/mcui.keyring`` (``/etc/mcui/ceph/`` installed),
refused unless only its owner can read it, like the app's other keys. Its client name
(``client.mcui`` by default) is read from the file. The monitors' addresses come from the
Ceph mgr's metrics the app already scrapes, so no ``ceph.conf`` is needed (``-c
/dev/null``: a member's own config, if any, is never read).

``MCUI_CEPH_COMMAND`` replaces ``ceph`` for development on a machine without it (a Mac:
``limactl shell --workdir / ceph ceph``). It's an environment variable, never a setting:
a command line editable in the UI would run anything on the server.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shlex
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcui.config import check_key_file, config_path

COMMAND_ENV = "MCUI_CEPH_COMMAND"
KEYRING = Path("ceph") / "mcui.keyring"
ACT_KEYRING = Path("ceph") / "mcui-act.keyring"  # the actions' key (C4): optional
TIMEOUT = 15  # seconds to reach the monitors; the command gets a little more
# The manager commands the read-only key may run, named one by one: `mgr 'allow r'` also
# lets a key run `balancer optimize` and `balancer execute`, which change where data is
# (seen in the lab, 2026-12-08). Every manager read Ceph maintenance makes must be listed here
# (a test runs the pages and checks); `pg stat` is for C4's checks before an action.
MGR_READS = ("osd df", "pg stat", "pg ls-by-pool", "balancer status", "osd pool autoscale-status")
# The actions' key (C4) may read like the read-only one, and change only this: moves of
# placement groups, the balancer on, off and its mode, its tolerance, and noout on one
# host's disks (checked in the lab: everything else is refused, pool, OSD, other flag and
# key changes included).
ACT_MON = (
    'allow command "osd pg-upmap-items"',
    'allow command "osd rm-pg-upmap-items"',
    'allow command "config set" with who=mgr name=mgr/balancer/upmap_max_deviation',
    'allow command "config rm" with who=mgr name=mgr/balancer/upmap_max_deviation',
    # a member's maintenance (D115, U1.1): noout on one host's disks, no other flag (lab)
    'allow command "osd set-group" with flags=noout',
    'allow command "osd unset-group" with flags=noout',
)
ACT_MGR = ("balancer on", "balancer off", "balancer mode")
ACT_CAPS = (
    "mon '"
    + ", ".join(("allow r", *ACT_MON))
    + "' mgr '"
    + ", ".join(f'allow command "{c}"' for c in (*MGR_READS, *ACT_MGR))
    + "'"
)
# what `mon 'allow r'` covers: the rest of what Ceph maintenance reads
MON_READS = (
    "status",
    "versions",
    "health detail",
    "df",
    "osd dump",
    "osd tree",
    "osd crush rule dump",
    "config get",
)
CAPS = "mon 'allow r' mgr '" + ", ".join(f'allow command "{c}"' for c in MGR_READS) + "'"
CLIENT = re.compile(r"^\s*\[(client\.[A-Za-z0-9_.-]{1,64})\]\s*$", re.M)
# a monitor's address as the mgr reports it: an IPv4 or IPv6 address, maybe with a port,
# or Ceph's "[v2:…,v1:…]" form; anything else (a hostname, a "-") is dropped rather than
# passed to ceph (review: the mgr is scraped over plain http)
ADDRESS = re.compile(r"[0-9a-fA-Fv.:\[\],/]{3,200}")
MAX_KEYRING = 64 * 1024
# at most this many ceph processes at once, however many requests (review)
PARALLEL = 2
# what ceph's environment keeps of the app's: not CEPH_ARGS or CEPH_CONF, which would
# change what runs, nor the app's MCUI_* settings and their secrets (review)
ENV_KEPT = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "USER", "LIMA_HOME")
ERRNO = re.compile(r"Error (E[A-Z]+)")


class CephError(Exception):
    """``ceph`` failed. ``code`` is Ceph's errno name when it gave one (EACCES: the key
    isn't allowed to; ENOENT: no such thing)."""

    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = code


class NotSetUp(CephError):
    """Something the server needs is missing: the command, the key, the monitors."""


def command() -> list[str]:
    try:
        cmd = shlex.split(os.environ.get(COMMAND_ENV) or "ceph")
    except ValueError as e:
        raise NotSetUp(f"{COMMAND_ENV} doesn't parse: {e}") from e
    if not cmd:
        raise NotSetUp(f"{COMMAND_ENV} is empty")
    return cmd


def custom_command() -> bool:
    """Whether a developer replaced ``ceph`` (the command itself isn't shown to users)."""
    return bool(os.environ.get(COMMAND_ENV))


def keyring_path() -> Path | None:
    """``<config dir>/ceph/mcui.keyring``, or None when the app runs without a config
    file (built-in defaults)."""
    cfg = config_path()
    return cfg.parent / KEYRING if cfg is not None else None


def act_keyring_path() -> Path | None:
    """``<config dir>/ceph/mcui-act.keyring``: there only when an admin allows actions."""
    cfg = config_path()
    return cfg.parent / ACT_KEYRING if cfg is not None else None


def client_name(text: str) -> str:
    m = CLIENT.search(text)
    if m is None:
        raise NotSetUp("the keyring has no [client.<name>] section")
    return m.group(1)


def mon_addresses(samples: list[dict[str, str]]) -> list[str]:
    """The monitors' addresses from ``ceph_mon_metadata`` labels, in rank order."""
    ranked = sorted(samples, key=lambda s: int(s["rank"]) if s.get("rank", "").isdigit() else 99)
    return [a for s in ranked if ADDRESS.fullmatch(a := s.get("public_addr", ""))]


@dataclass
class Key:
    path: Path
    client: str


def read_key(path: Path | None) -> Key:
    """The keyring, checked: there, private, with a client name. Its secret is never
    read into the app beyond this check."""
    if path is None:
        raise NotSetUp("the app runs without a config file, so there's no place for a key")
    try:
        st = path.lstat()
    except FileNotFoundError as e:
        raise NotSetUp(f"no key at {path}") from e
    except OSError as e:  # a folder the app can't read: say so, not "no key" (review)
        raise NotSetUp(f"cannot read key file {path}: {e.strerror}") from e
    # the file itself, not a link to some other key the app's user can read (review)
    if not stat.S_ISREG(st.st_mode):
        raise NotSetUp(f"{path} isn't a plain file (a link or a folder): put the key itself there")
    if st.st_size > MAX_KEYRING:
        raise NotSetUp(f"{path} is too big for a keyring")
    try:
        check_key_file(path)
        text = path.read_text()
    except (ValueError, OSError) as e:
        raise NotSetUp(str(e)) from e
    return Key(path, client_name(text))


class Ceph:
    """Runs ``ceph`` with the app's key. ``mons`` gives the monitors' addresses (from the
    last mgr scrape); ``keyring`` the key file's path."""

    def __init__(
        self,
        mons: Callable[[], list[str]],
        keyring: Callable[[], Path | None] = keyring_path,
        cmd: Callable[[], list[str]] = command,
        timeout: int = TIMEOUT,
    ) -> None:
        self._mons = mons
        self._keyring = keyring
        self._cmd = cmd
        self.timeout = timeout
        self._slots = asyncio.Semaphore(PARALLEL)

    async def _exec(self, argv: list[str]) -> tuple[int, bytes, bytes]:
        async with self._slots:
            return await self._exec_one(argv)

    async def _exec_one(self, argv: list[str]) -> tuple[int, bytes, bytes]:
        env = {k: v for k in ENV_KEPT if (v := os.environ.get(k)) is not None}
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
        except FileNotFoundError as e:
            raise NotSetUp(
                f"no `{argv[0]}` command on this server: install ceph-common "
                "(sudo apt install ceph-common; the container image has it)"
            ) from e
        try:
            out, err = await asyncio.wait_for(proc.communicate(), self.timeout + 10)
        except BaseException as e:
            # timed out, or the request was cancelled: never leave ceph running (review)
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
            if isinstance(e, TimeoutError):
                raise CephError(f"ceph didn't answer within {self.timeout + 10} s") from e
            raise
        return proc.returncode or 0, out, err

    async def version(self) -> str:
        """The client's version, e.g. "20.2.0 tentacle"; needs no key."""
        rc, out, err = await self._exec([*self._cmd(), "--version"])
        if rc:
            raise CephError(_last(err) or f"ceph --version failed ({rc})")
        m = re.search(r"ceph version (\S+) \(\w+\) (\w+)", out.decode(errors="replace"))
        return f"{m.group(1)} {m.group(2)}" if m else out.decode(errors="replace").strip()

    async def run(self, *args: str) -> Any:
        """``ceph <args> --format json``, parsed; None when it printed nothing."""
        text = await self._call(args, json_out=True)
        if not text:
            return None
        try:
            return json.loads(text)
        except ValueError as e:
            raise CephError(f"ceph {' '.join(args)}: not JSON") from e

    async def do(self, *args: str) -> str:
        """``ceph <args>`` for a change (C4): Ceph's own words back ("set 5.42
        pg_upmap_items mapping to [4->1]"), or "" when it says nothing."""
        return await self._call(args, json_out=False)

    async def _call(self, args: tuple[str, ...], json_out: bool) -> str:
        key = read_key(self._keyring())
        cmd = self._cmd()
        mons = self._mons()
        if not mons:
            raise NotSetUp(
                "the monitors' addresses aren't known yet: they come from the Ceph mgr's "
                "metrics (is [ceph] on, and the mgr scraped?)"
            )
        argv = [
            *cmd,
            "-c",
            "/dev/null",
            "-n",
            key.client,
            "-k",
            str(key.path),
            "-m",
            ",".join(mons),
            "--connect-timeout",
            str(self.timeout),
            *args,
            *(["--format", "json"] if json_out else []),
        ]
        rc, out, err = await self._exec(argv)
        if rc:
            msg = _last(err) or f"ceph {' '.join(args)} failed ({rc})"
            if "timed out" in msg.lower():
                # all ceph says when no monitor answers (seen with Tentacle's client)
                raise CephError(
                    f"couldn't reach the Ceph monitors within {self.timeout} s ({msg}): "
                    "check ports 3300 and 6789 from this server",
                    "ETIMEDOUT",
                )
            m = ERRNO.search(msg)
            raise CephError(msg, m.group(1) if m else "")
        text = out.decode(errors="replace").strip()
        if json_out:
            return text
        return text or _last(err)  # changes answer on stderr ("set … mapping to …")


def _last(err: bytes) -> str:
    lines = [ln.strip() for ln in err.decode(errors="replace").splitlines() if ln.strip()]
    return lines[-1] if lines else ""
