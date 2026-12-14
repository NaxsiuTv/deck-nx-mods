"""nxm:// link handling and single-instance hand-off.

When Nexus' "Mod Manager Download" button opens ``nxm://domain/mods/ID/files/FID?key=..&expires=..``
a second DeckNxMods process starts; it drops the link into a queue folder and exits,
and the running instance picks it up.
"""
from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

from . import config


@dataclass
class NxmLink:
    domain: str
    mod_id: int
    file_id: int
    key: str | None = None
    expires: str | None = None
    user_id: str | None = None


def parse(url: str) -> NxmLink:
    u = urlparse(url.strip())
    if u.scheme.lower() != "nxm":
        raise ValueError("Not an nxm:// link")
    parts = [p for p in u.path.split("/") if p]
    # nxm://domain/mods/<id>/files/<fid>
    if len(parts) < 4 or parts[0] != "mods" or parts[2] != "files":
        raise ValueError(f"Unsupported nxm link: {url}")
    q = parse_qs(u.query)
    return NxmLink(domain=u.netloc.lower(), mod_id=int(parts[1]), file_id=int(parts[3]),
                   key=(q.get("key") or [None])[0], expires=(q.get("expires") or [None])[0],
                   user_id=(q.get("user_id") or [None])[0])


def link_from_argv(argv) -> str | None:
    """The nxm:// link among command-line arguments (``--nxm URL``, a bare URL, any capitalisation)."""
    for a in argv or ():
        if isinstance(a, str) and a.lower().startswith("nxm://"):
            return a
    return None


def instance_running() -> bool:
    """True when another DeckNxMods holds the instance lock (probe only: the lock is released again)."""
    try:
        import fcntl
    except ImportError:
        return False
    path = os.path.join(config.DATA_DIR, "instance.lock")
    if not os.path.exists(path):
        return False
    try:
        fh = open(path, "a+")
    except OSError:
        return False
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True
    else:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return False
    finally:
        fh.close()


def handoff_if_running(argv) -> bool:
    """Fast path for the second process started by the browser's "Mod Manager Download": when DeckNxMods is already
    running, drop the link into its queue and return True (the caller exits at once, before importing pygame)."""
    link = link_from_argv(argv)
    if not link or not instance_running():
        return False
    enqueue(link)
    return True


_lock_handle = None


def acquire_instance_lock() -> bool:
    """True if we are the only running instance."""
    global _lock_handle
    os.makedirs(config.DATA_DIR, exist_ok=True)
    path = os.path.join(config.DATA_DIR, "instance.lock")
    try:
        import fcntl
    except ImportError:  # non-POSIX dev machine: best effort
        return True
    fh = open(path, "a+")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return False
    fh.seek(0); fh.truncate(); fh.write(str(os.getpid())); fh.flush()
    _lock_handle = fh
    return True


def enqueue(url: str) -> None:
    os.makedirs(config.NXM_QUEUE_DIR, exist_ok=True)
    name = f"{time.time():.3f}-{uuid.uuid4().hex[:8]}.nxm"
    tmp = os.path.join(config.NXM_QUEUE_DIR, "." + name)
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(url.strip())
    os.replace(tmp, os.path.join(config.NXM_QUEUE_DIR, name))


def drain() -> list[str]:
    out = []
    try:
        names = sorted(n for n in os.listdir(config.NXM_QUEUE_DIR) if n.endswith(".nxm"))
    except OSError:
        return out
    for n in names:
        p = os.path.join(config.NXM_QUEUE_DIR, n)
        try:
            with open(p, "r", encoding="utf-8") as fh:
                out.append(fh.read().strip())
            os.unlink(p)
        except OSError:
            continue
    return out
