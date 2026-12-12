"""Nexus Collections: manifest download, FOMOD choices and the install queue."""
from __future__ import annotations

import json
import os
import shutil
import tempfile

from . import archives, config
from .downloads import Task, ensure_space
from .games import GameProfile
from .nexus import NexusClient, NexusError, human_size


def load_manifest(client: NexusClient, download_link: str, progress=None) -> dict:
    """Download the revision archive and return its parsed collection.json."""
    link = client.collection_manifest(download_link)
    tmp = tempfile.mkdtemp(prefix="collection-", dir=config.DATA_DIR)
    try:
        arch = os.path.join(tmp, "revision.7z")
        client.download(link["uri"], arch, progress)
        files = archives.extract(arch, os.path.join(tmp, "x"))
        rel = next((f for f in files if f.lower().endswith("collection.json")), None)
        if not rel:
            raise NexusError("The collection archive has no collection.json.")
        with open(os.path.join(tmp, "x", *rel.split("/")), "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, ValueError, archives.ArchiveError) as e:
        raise NexusError(f"Could not read the collection manifest: {e}") from e
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def merge_manifest(col: dict, manifest: dict) -> int:
    """Attach the saved FOMOD options of collection.json to the mods listed by the API. Returns how many matched."""
    index = {}
    for m in manifest.get("mods", []) if isinstance(manifest, dict) else []:
        src = m.get("source") or {}
        if src.get("modId") is not None and src.get("fileId") is not None:
            index[(int(src["modId"]), int(src["fileId"]))] = m
    n = 0
    for mod in col.get("mods", []):
        m = index.get((mod["mod_id"], mod["file_id"]))
        if not m:
            continue
        ch = m.get("choices")
        if isinstance(ch, dict) and ch.get("type") == "fomod":
            mod["choices"] = ch.get("options") or []
            n += 1
        if m.get("optional") is not None:
            mod["optional"] = bool(m.get("optional"))
    return n


def selected_mods(col: dict, include_optional: bool) -> list[dict]:
    return [m for m in col.get("mods", []) if include_optional or not m.get("optional")]


def total_size(mods: list[dict]) -> int:
    return sum(m.get("size") or 0 for m in mods)


def preflight(settings, mods: list[dict]) -> None:
    """Disk Safety for the whole collection before anything is queued."""
    need = total_size(mods) if settings.keep_archives else 0
    ensure_space(settings.downloads, need, settings.min_free_gb, "collection")


def status(manager, game: GameProfile, col: dict) -> dict[tuple[int, int], str]:
    """(mod_id, file_id) -> 'installed' | 'other' (another version of the mod is installed) | 'missing'."""
    have = {}
    for m in manager.list(game):
        have[(m.mod_id, m.file_id)] = "installed"
    by_mod = {m.mod_id for m in manager.list(game) if m.mod_id}
    out = {}
    for mod in col.get("mods", []):
        k = (mod["mod_id"], mod["file_id"])
        out[k] = have.get(k) or ("other" if mod["mod_id"] in by_mod else "missing")
    return out


def register(manager, game: GameProfile, col: dict, mods: list[dict]) -> int:
    """Remember the collection and tag mods that are already installed. Returns how many were tagged."""
    manager.set_collection(game, col["slug"], {
        "name": col["name"], "author": col.get("author", ""), "revision": col.get("revision", 0),
        "total": len(mods), "domain": col.get("domain", ""),
    })
    want = {(m["mod_id"], m["file_id"]) for m in mods}
    tagged = 0
    with manager.lock:
        installed = manager.list(game)
        changed = False
        for m in installed:
            if (m.mod_id, m.file_id) in want and m.collection != col["slug"]:
                m.collection = col["slug"]
                changed = True
                tagged += 1
        if changed:
            manager._save(game, installed)
    return tagged


def build_tasks(manager, game: GameProfile, col: dict, mods: list[dict]) -> list[Task]:
    """Tasks for every collection file that is not installed yet."""
    done = {(m.mod_id, m.file_id) for m in manager.list(game)}
    tasks = []
    for m in mods:
        if (m["mod_id"], m["file_id"]) in done:
            continue
        tasks.append(Task(game=game, name=m["name"], mod_id=m["mod_id"], file_id=m["file_id"],
                          file_name=m.get("file_name", ""), version=m.get("version", ""),
                          thumbnail=m.get("thumbnail", ""), size=m.get("size", 0),
                          collection=col["slug"], unattended=True, fomod_choices=m.get("choices")))
    return tasks


def mod_page_url(domain: str, mod: dict) -> str:
    """Nexus page of a file; `nmm=1` makes the site hand the download to a mod manager (nxm:// link)."""
    return (f"https://www.nexusmods.com/{domain}/mods/{mod['mod_id']}"
            f"?tab=files&file_id={mod['file_id']}&nmm=1")


def summary_line(col: dict) -> str:
    return f"{col.get('mod_count') or len(col.get('mods', []))} mods | {human_size(col.get('size', 0))}"
