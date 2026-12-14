"""Update checks: installed mods (Nexus API) and new DeckNxMods releases (GitHub)."""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from urllib.parse import quote, unquote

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


def parse_version(v: str) -> tuple[tuple[int, ...], bool]:
    """'v0.5.12' -> ((0, 5, 12), False); '0.6.0-rc1' -> ((0, 6, 0), True) (a pre-release). Garbage -> ((), False)."""
    m = re.match(r"^\s*[vV]?(\d+(?:\.\d+)*)(.*)$", v or "")
    if not m:
        return (), False
    nums = tuple(int(p) for p in m.group(1).split("."))
    return nums, bool(re.match(r"^[-+_.]?(?:a|b|rc|alpha|beta|pre|dev|preview)", m.group(2), re.I))


def is_newer_release(remote: str, installed: str) -> bool:
    """Semantic comparison for DeckNxMods releases: 0.5.12 > 0.5.9 and 0.10.0 > 0.9.0; equal / older / unparseable /
    pre-release of the same number are NOT newer."""
    (a, a_pre), (b, b_pre) = parse_version(remote), parse_version(installed)
    if not a or not b:
        return False
    n = max(len(a), len(b))
    a, b = a + (0,) * (n - len(a)), b + (0,) * (n - len(b))
    if a != b:
        return a > b
    return b_pre and not a_pre                                   # 1.0.0 is newer than an installed 1.0.0-rc1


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


class NetworkDown(RuntimeError):
    """The release page could not be reached at all (no point in trying the API as well)."""


_TAG_IN_URL = re.compile(r"/releases/tag/([^/?#]+)")
_REDIRECTS = (301, 302, 303, 307, 308)


def _web_latest(repo: str, timeout: float = 15) -> str | None:
    """Latest release tag from the redirect of https://github.com/<repo>/releases/latest - a plain web request that
    does not count against the 60 requests / hour API limit. Returns the tag, "" when the repository has no release,
    None when the answer was inconclusive (so the caller may try the API)."""
    url = f"https://github.com/{repo}/releases/latest"
    headers = {"User-Agent": f"{APP_NAME}/{__version__}"}
    last_error: Exception | None = None
    for method in ("head", "get"):
        try:
            r = getattr(requests, method)(url, headers=headers, timeout=timeout, allow_redirects=False)
        except requests.RequestException as e:
            last_error = e
            continue
        try:
            if r.status_code in _REDIRECTS:
                m = _TAG_IN_URL.search(r.headers.get("Location", "") or "")
                return unquote(m.group(1)) if m else ""        # redirected to /releases: nothing published yet
            if r.status_code == 404:
                return None                                    # private / unknown: let the API (with a token) decide
        finally:
            close = getattr(r, "close", None)
            if close:
                close()
    if last_error is not None:
        raise NetworkDown(f"Network error: {last_error}") from last_error
    return None


def _release_from_tag(repo: str, tag: str) -> dict:
    ver = tag.lstrip("vV")
    base = f"https://github.com/{repo}/releases/download/{quote(tag)}"
    name = f"{APP_NAME}-{ver}-steamos-x86_64.tar.gz"
    return {"latest": ver, "newer": is_newer_release(ver, __version__),
            "url": f"https://github.com/{repo}/releases/tag/{quote(tag)}",
            "asset": {"name": name, "url": f"{base}/{name}", "size": 0, "web": True},
            "sha_asset": {"name": name + ".sha256", "url": f"{base}/{name}.sha256", "size": 0, "web": True},
            "notes": ""}


def _etag_cache_path() -> str:
    return os.path.join(config.CACHE_DIR, "release-etag.json")


def _api_latest(repo: str, token: str = "", timeout: float = 15) -> dict:
    """api.github.com fallback. Sends If-None-Match with the stored ETag: a 304 answer is free of rate limit."""
    headers = _headers(token)
    cache: dict = {}
    try:
        with open(_etag_cache_path(), encoding="utf-8") as fh:
            cache = json.load(fh)
    except (OSError, ValueError):
        cache = {}
    if cache.get("repo") == repo and cache.get("etag") and cache.get("data"):
        headers["If-None-Match"] = cache["etag"]
    else:
        cache = {}
    try:
        r = requests.get(f"https://api.github.com/repos/{repo}/releases/latest", headers=headers, timeout=timeout)
    except requests.RequestException as e:
        raise RuntimeError(f"Network error: {e}") from e
    if r.status_code == 304 and cache:
        return cache["data"]
    if r.status_code == 404:
        raise RuntimeError("No releases found (the repository may be private - update checks need access).")
    if r.status_code in (401, 403):
        raise RuntimeError("GitHub rejected the request (rate limit or missing access).")
    r.raise_for_status()
    data = r.json()
    etag = (getattr(r, "headers", None) or {}).get("ETag")
    if etag:
        try:
            os.makedirs(config.CACHE_DIR, exist_ok=True)
            with open(_etag_cache_path(), "w", encoding="utf-8") as fh:
                json.dump({"repo": repo, "etag": etag, "data": data}, fh)
        except OSError:
            pass
    return data


def check_app_update(repo: str, token: str = "", timeout: float = 15) -> dict:
    """Returns {"latest": "0.3.0", "newer": bool, "url": ..., "asset": {...}|None, "notes": str}.

    The tag comes from the redirect of github.com/<repo>/releases/latest (no API rate limit) and the package URLs are
    built from it; the GitHub API (with ETag caching) is only the fallback."""
    tag = _web_latest(repo, timeout)
    if tag:
        return _release_from_tag(repo, tag)
    if tag == "":
        raise RuntimeError("No releases found.")
    data = _api_latest(repo, token, timeout)
    tag = (data.get("tag_name") or "").lstrip("vV")
    asset = next((a for a in data.get("assets", []) if a.get("name", "").endswith(".tar.gz")), None)
    sha = next((a for a in data.get("assets", []) if asset and a.get("name") == asset["name"] + ".sha256"), None)
    return {"latest": tag, "newer": is_newer_release(tag, __version__), "url": data.get("html_url", ""),
            "asset": asset, "sha_asset": sha, "notes": (data.get("body") or "").strip()[:600]}


def download_app_asset(asset: dict, token: str = "", directory: str | None = None, progress=None) -> str:
    directory = directory or os.path.expanduser("~/Downloads")
    os.makedirs(directory, exist_ok=True)
    dest = os.path.join(directory, asset["name"])
    h = {"User-Agent": f"{APP_NAME}/{__version__}"} if asset.get("web") else _headers(token)
    if not asset.get("web"):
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
