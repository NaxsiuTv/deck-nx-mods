"""Automatic game discovery: Steam libraries (appmanifest_*.acf), arbitrary folders and the Nexus Mods game list.

Nothing here draws UI. Steam parsing lives in steam.py; this module turns what is on disk into game profiles.
"""
from __future__ import annotations

import os
import re
import time

from . import config, engine, steam

NEXUS_GAMES_URL = "https://api.nexusmods.com/v1/games.json"
NEXUS_SITE = "https://www.nexusmods.com/"
NEXUS_TTL = 7 * 24 * 3600

# Steam "apps" that are tooling, not games.
SKIP_APPIDS = {"228980", "1493710", "1628350", "1391110", "1070560", "1113280", "1245040", "2180100", "250820"}
# Live-service titles that have a Nexus page but nothing to mod offline: hidden from the home screen by default.
DEFAULT_HIDDEN_APPIDS = config.DEFAULT_HIDDEN_APPIDS
SKIP_NAME_PREFIXES = ("proton", "steam linux runtime", "steamworks common redistributables", "steamvr",
                      "steam controller configs", "steam client", "steamworks shared")


def is_tooling(name: str, appid: str = "") -> bool:
    n = (name or "").strip().lower()
    return str(appid) in SKIP_APPIDS or any(n.startswith(p) for p in SKIP_NAME_PREFIXES)


def nexus_cache_file() -> str:
    return os.path.join(config.DATA_DIR, "nexus_games_cache.json")


# --------------------------------------------------------------------------- steam
def scan_steam(extra_paths: list | None = None) -> list[dict]:
    """Every installed Steam game across all libraries (internal SSD, microSD, ...), tooling filtered out.

    Returns [{appid, name, installdir, path, library}] sorted by name.
    """
    out, seen = [], set()
    for lib in steam.library_steamapps(extra_paths):
        try:
            names = os.listdir(lib)
        except OSError:
            continue
        for fn in names:
            m = re.fullmatch(r"appmanifest_(\d+)\.acf", fn)
            if not m:
                continue
            acf = steam.parse_text_vdf(steam._read(os.path.join(lib, fn)))
            state = acf.get("AppState") or {}
            appid = state.get("appid") or m.group(1)
            name, installdir = state.get("name") or "", state.get("installdir") or ""
            if not installdir or appid in seen or is_tooling(name or installdir, appid):
                continue
            path = os.path.join(lib, "common", installdir)
            if not os.path.isdir(path):
                continue
            seen.add(appid)
            out.append({"appid": appid, "name": name or prettify(installdir), "installdir": installdir,
                        "path": path, "library": lib})
    out.sort(key=lambda g: g["name"].lower())
    return out


# ------------------------------------------------------------------------- folders
_EXE_SKIP = ("unins", "crash", "redist", "setup", "vc_redist", "dxsetup", "dotnet", "launcher_helper",
             "unitycrashhandler", "installer", "easyanticheat", "benchmark")


def prettify(text: str) -> str:
    """'StellarBlade' / 'the_witcher-3' -> 'Stellar Blade' / 'the witcher 3' (title-cased when all lower)."""
    s = re.sub(r"[_\-.]+", " ", text)
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.title() if s.islower() else s


def main_exe(path: str, max_depth: int = 2) -> str:
    """The most likely game executable (largest .exe near the top, ignoring installers / crash handlers)."""
    best, best_size = "", -1
    base = path.rstrip(os.sep).count(os.sep)
    for root, dirs, files in os.walk(path):
        if root.count(os.sep) - base >= max_depth:
            dirs[:] = []
        for f in files:
            low = f.lower()
            if not low.endswith(".exe") or any(s in low for s in _EXE_SKIP):
                continue
            try:
                size = os.path.getsize(os.path.join(root, f))
            except OSError:
                continue
            if size > best_size:
                best, best_size = os.path.join(root, f), size
    return best


def identify_folder(path: str, extra_paths: list | None = None, steam_games: list | None = None) -> dict:
    """Work out what a game folder is: {name, steam_appid, exe, layout(dict|None), path}.

    Name priority: Steam manifest (the folder lives in steamapps/common or has steam_appid.txt) > main .exe > folder.
    """
    path = os.path.abspath(os.path.expanduser(path))
    appid, name = "", ""
    try:
        with open(os.path.join(path, "steam_appid.txt"), encoding="utf-8", errors="replace") as fh:
            digits = re.sub(r"\D", "", fh.read())
            appid = digits
    except OSError:
        pass
    for g in (steam_games if steam_games is not None else scan_steam(extra_paths)):   # known Steam install (by folder or by appid)
        if os.path.abspath(g["path"]) == path or (appid and g["appid"] == appid):
            appid, name = g["appid"], g["name"]
            break
    exe = main_exe(path)
    if not name and exe:
        stem = os.path.splitext(os.path.basename(exe))[0]
        if len(stem) > 2 and not re.search(r"(?i)shipping|win64|x64|launcher", stem):
            name = prettify(stem)
    if not name:
        name = prettify(os.path.basename(path.rstrip(os.sep)) or "Game")
    return {"name": name, "steam_appid": appid, "exe": exe, "layout": engine.detect(path), "path": path}


# --------------------------------------------------------------------------- nexus
def _norm(text: str) -> str:
    s = re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower().replace("&", " and "))
    s = re.sub(r"\b(the|a|an|of|edition|game of the year|goty|remastered|definitive|complete)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def load_nexus_cache(max_age: float | None = None) -> list[dict]:
    """Cached Nexus games ([{id, name, domain_name, ...}]); [] when missing or older than `max_age` seconds."""
    raw = config.read_json(nexus_cache_file(), {})
    if not isinstance(raw, dict) or not isinstance(raw.get("games"), list):
        return []
    if max_age is not None and time.time() - float(raw.get("fetched") or 0) > max_age:
        return []
    return [g for g in raw["games"] if isinstance(g, dict) and g.get("domain_name")]


def nexus_cache_stale() -> bool:
    return not load_nexus_cache(NEXUS_TTL)


def save_nexus_cache(games: list[dict]) -> None:
    slim = [{"id": g.get("id"), "name": g.get("name", ""), "domain_name": g.get("domain_name", ""),
             "nexusmods_url": g.get("nexusmods_url", "")} for g in games if g.get("domain_name")]
    config.atomic_write_json(nexus_cache_file(), {"fetched": time.time(), "games": slim})


def refresh_nexus_games(client, force: bool = False) -> list[dict]:
    """Download /v1/games.json (needs an API key) unless the cache is younger than 7 days."""
    if not force and not nexus_cache_stale():
        return load_nexus_cache()
    games = client._v1("/games.json")
    if not isinstance(games, list):
        return load_nexus_cache()
    save_nexus_cache(games)
    return load_nexus_cache()


def resolve_nexus(name: str, nexus_games: list[dict], hint_domain: str = "") -> dict | None:
    """Best Nexus game for a title: exact domain/name match first, then name containment."""
    if not nexus_games:
        return None
    if hint_domain:
        for g in nexus_games:
            if g.get("domain_name") == hint_domain:
                return g
    key = _norm(name)
    if not key:
        return None
    squashed = key.replace(" ", "")
    for g in nexus_games:
        if _norm(g.get("name", "")) == key or g.get("domain_name") == squashed:
            return g
    best, best_len = None, 0
    for g in nexus_games:                                  # "The Witcher 3: Wild Hunt" -> "The Witcher 3"
        gn = _norm(g.get("name", ""))
        if len(gn) >= 4 and (key.startswith(gn + " ") or gn.startswith(key + " ")) and len(gn) > best_len:
            best, best_len = g, len(gn)
    return best


def match_profile(entry: dict, profiles, nexus_games: list[dict], domain: str = "") -> object | None:
    """The known game profile an installed Steam app belongs to.

    Order: Steam AppID, resolved Nexus ``domain_name`` (so editions with another AppID - e.g. the Witcher 3 GOTY -
    bind to the same profile), exact normalised title, then title prefix either way.
    """
    profiles = list(profiles)
    appid = str(entry.get("appid") or "")
    for p in profiles:
        if appid and str(getattr(p, "steam_appid", "")) == appid:
            return p
    if not domain:
        nx = resolve_nexus(entry.get("name", ""), nexus_games)
        domain = (nx or {}).get("domain_name", "")
    if domain:
        for p in profiles:
            if getattr(p, "nexus_domain", "") == domain:
                return p
    key = _norm(entry.get("name", ""))
    if key:
        for p in profiles:
            if _norm(p.name) == key:
                return p
        for p in profiles:
            pn = _norm(p.name)
            if len(pn) >= 6 and (key.startswith(pn + " ") or pn.startswith(key + " ")):
                return p
    return None


def nexus_url(domain: str) -> str:
    return f"{NEXUS_SITE}{domain}" if domain else ""
