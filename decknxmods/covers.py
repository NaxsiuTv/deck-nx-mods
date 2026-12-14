"""Game cover fallback: new releases (e.g. Resident Evil Requiem) often have no cached library art in Steam and no
header under the classic CDN path. When that happens the cover is looked up through the public Steam Store search
and saved in the app cache (``<cache>/covers/<game id>.jpg``)."""
from __future__ import annotations

import os
import re
import threading
import time

import requests

from . import APP_NAME, __version__, config, log, steam

SEARCH_URL = "https://store.steampowered.com/api/storesearch/"
DETAILS_URL = "https://store.steampowered.com/api/appdetails"
CDN = "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/{name}"
# The home screen card is landscape, so the wide header comes first; the 600x900 poster and capsule are fallbacks.
IMAGE_NAMES = ("header.jpg", "library_600x900.jpg", "capsule_616x353.jpg")
RETRY_AFTER = 6 * 3600                       # a game without any cover is searched again after this long
MAX_IMAGE_BYTES = 8 * 1024 * 1024
NOT_THE_GAME = {"soundtrack", "ost", "dlc", "demo", "artbook", "bundle", "pack", "upgrade", "pass", "expansion",
                "wallpaper", "beta", "playtest", "dedicated", "server", "sdk", "tool", "tools"}


def covers_dir() -> str:
    return os.path.join(config.CACHE_DIR, "covers")


def cover_path(game_id: str) -> str:
    return os.path.join(covers_dir(), re.sub(r"[^A-Za-z0-9_.-]", "_", game_id) + ".jpg")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower().replace("&", " and ")).strip()


def pick_result(name: str, items: list[dict]) -> dict | None:
    """The store search result that is the game itself: exact title first, then one title containing the other
    (editions, subtitles). Unrelated results are never taken."""
    key = _norm(name)
    if not key:
        return None
    apps = [i for i in items if isinstance(i, dict) and i.get("id") and (i.get("type") in (None, "app"))]
    for i in apps:
        if _norm(i.get("name", "")) == key:
            return i
    squashed = key.replace(" ", "")
    for i in apps:
        n = _norm(i.get("name", ""))
        if n.replace(" ", "") == squashed:
            return i
    best, best_len = None, 0
    for i in apps:                                          # our title is the store title plus an edition / subtitle
        n = _norm(i.get("name", ""))
        if len(n) >= 4 and key.startswith(n + " ") and len(n) > best_len:
            best, best_len = i, len(n)
    if best:
        return best
    reverse = [(len(_norm(i.get("name", ""))), i) for i in apps
               if _norm(i.get("name", "")).startswith(key + " ") and not (set(_norm(i.get("name", "")).split()) & NOT_THE_GAME)]
    return min(reverse, key=lambda t: t[0])[1] if reverse else None


def _is_image(data: bytes) -> bool:
    return data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"


def _download(url: str, get=requests.get, timeout: float = 15) -> bytes | None:
    try:
        r = get(url, timeout=timeout, headers={"User-Agent": f"{APP_NAME}/{__version__}"})
    except requests.RequestException:
        return None
    if getattr(r, "status_code", 0) != 200:
        return None
    data = getattr(r, "content", b"") or b""
    return data if 0 < len(data) <= MAX_IMAGE_BYTES and _is_image(data) else None


def find_cover(name: str, appid: str = "", get=requests.get) -> tuple[str, bytes] | None:
    """(source url, image bytes) of the official cover of a game, or None. Uses the appid when known, otherwise
    the public Steam Store search for the game name."""
    item = None
    if not appid:
        try:
            r = get(SEARCH_URL, params={"term": name, "l": "english", "cc": "US"}, timeout=15,
                    headers={"User-Agent": f"{APP_NAME}/{__version__}"})
            items = (r.json() or {}).get("items", []) if getattr(r, "status_code", 0) == 200 else []
        except (requests.RequestException, ValueError):
            return None
        item = pick_result(name, items)
        if not item:
            return None
        appid = str(item["id"])
    urls = [CDN.format(appid=appid, name=n) for n in IMAGE_NAMES]
    try:                                     # new apps use hashed asset paths: the store API knows the real one
        r = get(DETAILS_URL, params={"appids": appid, "l": "english", "cc": "US"}, timeout=15,
                headers={"User-Agent": f"{APP_NAME}/{__version__}"})
        details = ((r.json() or {}).get(str(appid)) or {}).get("data") or {} if getattr(r, "status_code", 0) == 200 else {}
        if details.get("header_image"):
            urls.insert(0, details["header_image"])
    except (requests.RequestException, ValueError, AttributeError):
        pass
    if item and item.get("tiny_image"):
        urls.append(item["tiny_image"])
    for url in urls:
        data = _download(url, get)
        if data:
            return url, data
    return None


class CoverResolver:
    """Where the home screen takes a game's picture from. ``source`` never blocks: the lookup runs on a thread and
    the card shows the placeholder until the file exists."""

    def __init__(self, getter=requests.get, spawn=None):
        self._get = getter
        self._spawn = spawn or (lambda fn: threading.Thread(target=fn, daemon=True).start())
        self._busy: set[str] = set()
        self._failed_at: dict[str, float] = {}
        self._bad: set[str] = set()          # games whose CDN header did not load

    def source(self, game) -> str | None:
        appid = str(getattr(game, "steam_appid", "") or "")
        local = steam.local_header_image(appid) if appid else None
        if local:
            return local
        path = cover_path(game.id)
        if os.path.isfile(path):
            return path
        if appid and game.id not in self._bad:
            return steam.header_image_url(appid)
        self.lookup(game)
        return None

    def mark_failed(self, game) -> None:
        """The picture from ``source`` could not be loaded (404 on a new release): find another one."""
        if game.id not in self._bad:
            self._bad.add(game.id)
            self.lookup(game)

    def lookup(self, game) -> bool:
        gid = game.id
        if gid in self._busy or time.time() - self._failed_at.get(gid, 0) < RETRY_AFTER:
            return False
        self._busy.add(gid)
        self._spawn(lambda: self._work(game))
        return True

    def _work(self, game) -> None:
        gid = game.id
        try:
            # the header URL of the appid failed (or there is no appid): ask the store about the game by name
            found = find_cover(game.name, str(getattr(game, "steam_appid", "") or ""), self._get)
            if not found and getattr(game, "steam_appid", ""):
                found = find_cover(game.name, "", self._get)
            if found:
                os.makedirs(covers_dir(), exist_ok=True)
                path = cover_path(gid)
                with open(path + ".tmp", "wb") as fh:
                    fh.write(found[1])
                os.replace(path + ".tmp", path)
                log.info("Cover for %s saved from %s", gid, found[0].split("?")[0])
            else:
                self._failed_at[gid] = time.time()
                log.info("No cover found for %s", gid)
        except Exception as e:  # noqa: BLE001 - a missing picture must never disturb the app
            self._failed_at[gid] = time.time()
            log.info("Cover lookup for %s failed: %s", gid, e)
        finally:
            self._busy.discard(gid)
