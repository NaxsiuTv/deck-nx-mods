"""Persistent download / install history, one JSON log per game (keyed by the Nexus game domain).

Lives in the config folder (``~/.config/DeckNxMods/history``) so updates and backups keep it.
"""
from __future__ import annotations

import json
import os
import threading
import time

from . import config, log

MAX_ENTRIES = 500
_lock = threading.Lock()


def _file(game) -> str:
    key = getattr(game, "nexus_domain", "") or getattr(game, "id", "") or "game"
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in key)
    return os.path.join(config.CONFIG_DIR, "history", safe + ".json")


def _read(game) -> dict:
    try:
        with open(_file(game), encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("entries"), list):
            return d
    except (OSError, ValueError):
        pass
    return {"seeded": False, "entries": []}


def _write(game, data: dict) -> None:
    path = _file(game)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data["entries"] = sorted(data["entries"], key=lambda e: -e.get("ts", 0))[:MAX_ENTRIES]
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)
    except OSError as e:
        log.warning("Could not save the download history: %s", e)


def load(game) -> list[dict]:
    """Newest first."""
    with _lock:
        return sorted(_read(game)["entries"], key=lambda e: -e.get("ts", 0))


def record(game, name: str, mod_id: int = 0, file_id: int = 0, version: str = "", status: str = "Installed",
           file_name: str = "", ts: float | None = None, thumbnail: str = "") -> None:
    entry = {"ts": ts or time.time(), "name": name, "mod_id": int(mod_id or 0), "file_id": int(file_id or 0),
             "version": version or "", "status": status, "file_name": file_name or "",
             "domain": getattr(game, "nexus_domain", ""), "thumbnail": thumbnail or ""}
    with _lock:
        d = _read(game)
        d["entries"].append(entry)
        _write(game, d)


def clear(game) -> None:
    with _lock:
        d = _read(game)
        d["entries"] = []
        d["seeded"] = True                      # do not re-import the old mods right after clearing
        _write(game, d)


def seed(game, mods, archives) -> int:
    """First run per game: fill the log from the installed-mod registry and the archives already on disk."""
    with _lock:
        d = _read(game)
        if d.get("seeded"):
            return 0
        have = {(e["mod_id"], e["file_id"], e["version"]) for e in d["entries"] if e["mod_id"]}
        added = 0
        for m in mods:
            if getattr(m, "external", False) or getattr(m, "collection", ""):
                continue
            k = (m.mod_id, m.file_id, m.version)
            if m.mod_id and k in have:
                continue
            have.add(k)
            d["entries"].append({"ts": m.installed_at or time.time(), "name": m.name, "mod_id": m.mod_id,
                                 "file_id": m.file_id, "version": m.version, "status": "Installed",
                                 "file_name": m.file_name, "domain": getattr(game, "nexus_domain", ""),
                                 "thumbnail": m.thumbnail})
            added += 1
        for a in archives:
            meta = a.get("meta")
            if not meta or a.get("installed"):
                continue
            k = (meta["mod_id"], 0, meta["version"])
            if any(e["mod_id"] == meta["mod_id"] and e["version"] == meta["version"] for e in d["entries"]):
                continue
            d["entries"].append({"ts": a.get("mtime") or time.time(), "name": meta["name"], "mod_id": meta["mod_id"],
                                 "file_id": 0, "version": meta["version"], "status": "Downloaded",
                                 "file_name": os.path.basename(a["path"]),
                                 "domain": getattr(game, "nexus_domain", ""), "thumbnail": ""})
            added += 1
        d["seeded"] = True
        _write(game, d)
        return added
