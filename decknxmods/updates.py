"""Update checks: installed mods (Nexus API) and new DeckNxMods releases (GitHub)."""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass

import requests

from . import APP_NAME, __version__, config, log
from .games import GameProfile
from .modmanager import InstalledMod

NEXUS_ARCHIVE = re.compile(
    r"^(?P<name>.+?)-(?P<mod>\d{1,8})-(?P<ver>\d+(?:-\d+)*?)-(?P<ts>\d{9,11})\.(?:zip|7z|rar)$", re.I)


@dataclass
class UpdateInfo:
    mod: InstalledMod
    latest_file: dict
    latest_version: str
    reason: str = ""


def parse_archive_name(filename: str) -> dict | None:
    """Nexus names downloads `<Mod Name>-<modId>-<version>-<timestamp>.zip`."""
    m = NEXUS_ARCHIVE.match(filename)
    if not m:
        return None
    return {"name": m.group("name").replace("_", " ").strip(), "mod_id": int(m.group("mod")),
            "version": m.group("ver").replace("-", "."), "timestamp": int(m.group("ts"))}


def _vkey(v: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in re.findall(r"\d+|[A-Za-z]+", v or "")[:6])


def newer_version(a: str, b: str) -> bool:
    """True if version a is newer than b."""
    ka, kb = _vkey(a), _vkey(b)
    n = max(len(ka), len(kb))
    return ka + (0,) * (n - len(ka)) > kb + (0,) * (n - len(kb))


def find_update(mod: InstalledMod, files: list[dict]) -> UpdateInfo | None:
    """Compare an installed mod with the file list of its Nexus page."""
    cands = [f for f in files if f["category"] in ("MAIN", "UPDATE")] or \
            [f for f in files if f["category"] not in ("OLD_VERSION", "ARCHIVED", "DELETED")]
    if not cands or not mod.mod_id:
        return None
    latest = max(cands, key=lambda f: (f["primary"] and f["category"] == "MAIN", f["date"]))
    installed = next((f for f in files if f["file_id"] == mod.file_id), None) if mod.file_id else None
    if installed is None and mod.version:   # installed from a local archive: match by version string
        installed = next((f for f in files if f["version"] == mod.version), None)
    if installed and installed["file_id"] == latest["file_id"]:
        return None
    if installed:
        if installed["category"] == "OLD_VERSION" or latest["date"] > installed["date"]:
            if latest["date"] > installed["date"] or newer_version(latest["version"], installed["version"]):
                return UpdateInfo(mod, latest, latest["version"], "newer file version")
        return None
    if mod.version and latest["version"] and newer_version(latest["version"], mod.version):
        return UpdateInfo(mod, latest, latest["version"], "newer version")
    return None


# ---------------------------------------------------------------- application
def _headers(token: str = "") -> dict:
    h = {"Accept": "application/vnd.github+json", "User-Agent": f"{APP_NAME}/{__version__}"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def check_app_update(repo: str, token: str = "") -> dict:
    """Returns {"latest": "0.3.0", "newer": bool, "url": ..., "asset": {...}|None, "notes": str}."""
    try:
        r = requests.get(f"https://api.github.com/repos/{repo}/releases/latest", headers=_headers(token), timeout=15)
    except requests.RequestException as e:
        raise RuntimeError(f"Network error: {e}") from e
    if r.status_code == 404:
        raise RuntimeError("No releases found (the repository may be private - update checks need access).")
    if r.status_code in (401, 403):
        raise RuntimeError("GitHub rejected the request (rate limit or missing access).")
    r.raise_for_status()
    data = r.json()
    tag = (data.get("tag_name") or "").lstrip("vV")
    asset = next((a for a in data.get("assets", []) if a.get("name", "").endswith(".tar.gz")), None)
    sha = next((a for a in data.get("assets", []) if asset and a.get("name") == asset["name"] + ".sha256"), None)
    return {"latest": tag, "newer": newer_version(tag, __version__), "url": data.get("html_url", ""),
            "asset": asset, "sha_asset": sha, "notes": (data.get("body") or "").strip()[:600]}


def download_app_asset(asset: dict, token: str = "", directory: str | None = None, progress=None) -> str:
    directory = directory or os.path.expanduser("~/Downloads")
    os.makedirs(directory, exist_ok=True)
    dest = os.path.join(directory, asset["name"])
    h = _headers(token)
    h["Accept"] = "application/octet-stream"
    with requests.get(asset["url"], headers=h, stream=True, timeout=30) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or asset.get("size") or 0)
        done = 0
        with open(dest + ".part", "wb") as fh:
            for chunk in r.iter_content(256 * 1024):
                fh.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    os.replace(dest + ".part", dest)
    log.info("Downloaded app update %s", dest)
    return dest


def launch_game(game: GameProfile) -> str:
    """Start the game through Steam (`steam://rungameid/<AppID>`)."""
    if not game.steam_appid:
        raise RuntimeError("This game profile has no Steam AppID.")
    url = f"steam://rungameid/{game.steam_appid}"
    for cmd in (["steam", url], ["xdg-open", url]):
        try:
            subprocess.Popen(cmd, env=config.clean_env(), stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            log.info("Launching %s via %s", game.name, cmd[0])
            return url
        except OSError:
            continue
    raise RuntimeError("Could not start Steam (no steam / xdg-open command found).")
