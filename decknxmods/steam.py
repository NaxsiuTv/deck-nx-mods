"""Steam installation / library detection for SteamOS (Steam Deck) and desktop Linux."""
from __future__ import annotations

import glob
import os
import re
from functools import lru_cache

_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])|(//[^\n]*)')


def parse_text_vdf(text: str) -> dict:
    """Parse Valve's text KeyValues format (libraryfolders.vdf, *.acf)."""
    root: dict = {}
    stack = [root]
    pending_key = None
    for m in _TOKEN.finditer(text):
        string, brace, comment = m.groups()
        if comment is not None:
            continue
        if brace == "{":
            new: dict = {}
            if pending_key is not None:
                stack[-1][pending_key] = new
            stack.append(new)
            pending_key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            pending_key = None
        else:
            value = string.replace('\\\\', '\\').replace('\\"', '"')
            if pending_key is None:
                pending_key = value
            else:
                stack[-1][pending_key] = value
                pending_key = None
    return root


def _read(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def steam_roots() -> list[str]:
    home = os.path.expanduser("~")
    candidates = [
        os.path.join(home, ".local/share/Steam"),
        os.path.join(home, ".steam/steam"),
        os.path.join(home, ".steam/root"),
        os.path.join(home, ".var/app/com.valvesoftware.Steam/.local/share/Steam"),
    ]
    seen, out = set(), []
    for c in candidates:
        if os.path.isdir(os.path.join(c, "steamapps")) or os.path.isdir(os.path.join(c, "userdata")):
            real = os.path.realpath(c)
            if real not in seen:
                seen.add(real)
                out.append(real)
    return out


def library_steamapps(extra_paths: list[str] | None = None) -> list[str]:
    """All `steamapps` directories: internal storage, libraryfolders.vdf entries, SD cards."""
    found: list[str] = []

    def add(steamapps: str) -> None:
        if os.path.isdir(steamapps):
            real = os.path.realpath(steamapps)
            if real not in found:
                found.append(real)

    for root in steam_roots():
        add(os.path.join(root, "steamapps"))
        for vdf_path in (os.path.join(root, "steamapps", "libraryfolders.vdf"),
                         os.path.join(root, "config", "libraryfolders.vdf")):
            data = parse_text_vdf(_read(vdf_path))
            folders = data.get("libraryfolders") or data.get("LibraryFolders") or {}
            for entry in folders.values():
                path = entry.get("path") if isinstance(entry, dict) else entry
                if isinstance(path, str) and path:
                    add(os.path.join(path, "steamapps"))

    # SD cards / external drives on SteamOS are mounted under /run/media.
    patterns = [
        "/run/media/*/steamapps",
        "/run/media/*/*/steamapps",
        "/run/media/*/*/SteamLibrary/steamapps",
        "/run/media/*/SteamLibrary/steamapps",
        "/media/*/*/SteamLibrary/steamapps",
        "/mnt/*/SteamLibrary/steamapps",
    ]
    for pat in patterns:
        for p in sorted(glob.glob(pat)):
            add(p)
    for p in extra_paths or []:
        p = os.path.expanduser(p)
        add(p if os.path.basename(p.rstrip("/")) == "steamapps" else os.path.join(p, "steamapps"))
    return found


def find_game_dir(appid: str | int | None, dir_names: list[str] | None = None,
                  extra_paths: list[str] | None = None) -> str | None:
    """Locate an installed game by its appmanifest, falling back to folder names."""
    libs = library_steamapps(extra_paths)
    if appid:
        for lib in libs:
            acf = parse_text_vdf(_read(os.path.join(lib, f"appmanifest_{appid}.acf")))
            state = acf.get("AppState") or {}
            installdir = state.get("installdir")
            if installdir:
                path = os.path.join(lib, "common", installdir)
                if os.path.isdir(path):
                    return path
    for lib in libs:
        for name in dir_names or []:
            path = os.path.join(lib, "common", name)
            if os.path.isdir(path):
                return path
    return None


@lru_cache(maxsize=64)
def local_header_image(appid: str) -> str | None:
    """Steam's cached library artwork for an app, if present locally."""
    for root in steam_roots():
        cache = os.path.join(root, "appcache", "librarycache")
        for cand in (os.path.join(cache, f"{appid}_header.jpg"),
                     os.path.join(cache, str(appid), "header.jpg"),
                     os.path.join(cache, f"{appid}_library_hero.jpg")):
            if os.path.isfile(cand):
                return cand
    return None


def header_image_url(appid: str) -> str:
    return f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg"


def userdata_config_dirs() -> list[str]:
    out = []
    for root in steam_roots():
        for d in sorted(glob.glob(os.path.join(root, "userdata", "*", "config"))):
            uid = os.path.basename(os.path.dirname(d))
            if uid.isdigit() and uid != "0":
                out.append(d)
    return out
