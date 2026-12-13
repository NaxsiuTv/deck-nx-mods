"""Game profiles: built-in (data/games.json) merged with the user's ~/.config/DeckNxMods/games.json."""
from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field

from . import config, engine, steam

INSTALL_MODES = ("subfolder", "root")
LOAD_ORDER_MODES = ("", "pak_prefix", "witcher3")


@dataclass
class GameProfile:
    id: str
    name: str
    nexus_domain: str
    mod_path: str
    steam_appid: str = ""
    install_mode: str = "subfolder"          # subfolder: <mod_path>/<mod>/..., root: archive layout as-is
    game_root_markers: list = field(default_factory=list)  # top dirs meaning "relative to game root"
    strip_prefixes: list = field(default_factory=list)     # dirs to strip (path continues after them)
    wrap_markers: list = field(default_factory=list)       # e.g. "content": needs a mod folder around it
    steam_dir_names: list = field(default_factory=list)
    load_order: str = ""                     # "" | "pak_prefix" (UE paks) | "witcher3" (mods.settings priorities)
    game_path: str = ""                      # manual override of the detected game folder
    shared_mod_dir: bool = False             # mods folder also holds base-game files (e.g. Skyrim "Data"): never scan/wipe it
    prefix_root: str = ""                    # mods live in the Proton prefix (relative to drive_c), e.g. Baldur's Gate 3
    builtin: bool = False
    catalog: bool = False                    # from the built-in catalog (shown only when installed)
    engine: str = ""                         # detected from the install folder (runtime only, never saved)
    logic_mods: str = ""                     # Unreal: LogicMods folder found next to ~mods (runtime only)
    discovered: bool = False                 # found automatically in a Steam library (runtime only)
    layout_guess: bool = False               # mod folder is a generic guess (no engine / profile): never adopt its files

    @classmethod
    def from_dict(cls, d: dict, builtin: bool = False) -> "GameProfile":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        known.setdefault("id", slugify(d.get("name") or d.get("nexus_domain") or "game"))
        known.setdefault("name", known["id"])
        known.setdefault("nexus_domain", known["id"])
        known.setdefault("mod_path", "mods")
        known["steam_appid"] = str(known.get("steam_appid") or "")
        if known.get("install_mode") not in INSTALL_MODES:
            known["install_mode"] = "subfolder"
        if known.get("load_order") not in LOAD_ORDER_MODES:
            known["load_order"] = ""
        g = cls(**known)
        g.builtin = builtin
        return g

    @property
    def managed(self) -> bool:
        """True when a mod layout is known (full mod management); otherwise the game only gets an info view."""
        return bool((self.mod_path or "").strip())

    @property
    def nexus_url(self) -> str:
        return f"https://www.nexusmods.com/{self.nexus_domain}" if self.nexus_domain else ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("discovered", None)
        if not d.get("layout_guess"):
            d.pop("layout_guess", None)
        d.pop("builtin", None)
        d.pop("catalog", None)
        d.pop("engine", None)
        d.pop("logic_mods", None)
        for k in ("shared_mod_dir", "prefix_root"):      # keep user files tidy: only write non-defaults
            if not d.get(k):
                d.pop(k, None)
        return d

    def install_dir(self, extra_paths: list | None = None) -> str | None:
        """The game's own folder (what Steam reports as installed)."""
        if self.game_path:
            p = os.path.expanduser(self.game_path)
            return p if os.path.isdir(p) else None
        return steam.find_game_dir(self.steam_appid, self.steam_dir_names, extra_paths)

    def game_dir(self, extra_paths: list | None = None) -> str | None:
        """Folder that mod paths are relative to (the game folder, or the Proton-prefix folder for prefix_root games)."""
        root = self.install_dir(extra_paths)
        if root and self.prefix_root and self.steam_appid:
            lib = os.path.dirname(os.path.dirname(root))
            p = os.path.join(lib, "compatdata", str(self.steam_appid), "pfx", "drive_c", *self.prefix_root.split("/"))
            return p if os.path.isdir(p) else None
        return root

    def mods_dir(self, extra_paths: list | None = None) -> str | None:
        root = self.game_dir(extra_paths)
        return os.path.join(root, *self.mod_path.strip("/").split("/")) if root else None


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "game"


def _load_file(path: str, builtin: bool, catalog: bool = False) -> list[GameProfile]:
    raw = config.read_json(path, {})
    items = raw.get("games", []) if isinstance(raw, dict) else raw if isinstance(raw, list) else []
    out = []
    for item in items:
        if isinstance(item, dict) and (item.get("id") or item.get("name")):
            try:
                g = GameProfile.from_dict(item, builtin=builtin)
                g.catalog = catalog
                out.append(g)
            except TypeError:
                continue
    return out


def catalog_games() -> list[GameProfile]:
    """Every game in the built-in catalog (data/catalog.json), installed or not."""
    return _load_file(config.data_path("catalog.json"), builtin=True, catalog=True)


def load_games(extra_paths: list | None = None, show_all: bool = False, discover: bool = True) -> list[GameProfile]:
    """Always-on built-ins + the user's games + catalog games that are installed in a Steam library.

    `show_all` lists the whole catalog even for games that are not installed.
    """
    games = {g.id: g for g in _load_file(config.data_path("games.json"), builtin=True)}
    for g in catalog_games():
        if g.id in games:
            continue
        if show_all or g.install_dir(extra_paths):
            games[g.id] = g
    for g in _load_file(config.USER_GAMES_FILE, builtin=False):
        if g.id in games:
            g.builtin = True  # user override of a built-in profile
        games[g.id] = g
    if discover:
        _add_discovered(games, extra_paths)
    _detect_engines(games, extra_paths)
    return list(games.values())


def profile_from_folder(path: str, nexus_games: list | None = None, extra_paths: list | None = None,
                        steam_games: list | None = None) -> GameProfile:
    """Profile for a game folder: name / AppID from the folder, layout from the engine, Nexus page from the cache.

    A game with a Nexus page always gets a mod layout (the detected engine's, else a default ``mods`` folder in the
    game root); one without any Nexus match has an empty mod_path (info view only, see GameProfile.managed).
    """
    from . import discovery
    info = discovery.identify_folder(path, extra_paths, steam_games)
    nx = discovery.resolve_nexus(info["name"], nexus_games if nexus_games is not None
                                 else discovery.load_nexus_cache())
    layout = info["layout"] or (engine.default_layout() if nx else {})
    guessed = bool(nx) and not info["layout"]
    d = {"id": slugify(info["name"]), "name": info["name"], "steam_appid": info["steam_appid"],
         "nexus_domain": (nx or {}).get("domain_name", ""), "game_path": info["path"],
         "mod_path": layout.get("mod_path", ""), "install_mode": layout.get("install_mode", "subfolder"),
         "load_order": layout.get("load_order", ""), "game_root_markers": layout.get("game_root_markers", []),
         "strip_prefixes": layout.get("strip_prefixes", [])}
    g = GameProfile.from_dict(d)
    g.engine = layout.get("engine", "")
    g.layout_guess = guessed
    return g


def _add_discovered(games: dict, extra_paths) -> None:
    """Every installed Steam game that has no profile yet (tooling like Proton filtered out).

    A game that belongs to a known profile - by AppID, Nexus domain or title - is bound to it instead of getting a
    second tile (e.g. the Witcher 3 GOTY edition has its own AppID).
    """
    from . import discovery
    have_paths = {os.path.abspath(os.path.expanduser(g.game_path)) for g in games.values() if g.game_path}
    nexus = discovery.load_nexus_cache()
    found = discovery.scan_steam(extra_paths)
    catalog = {g.id: g for g in catalog_games() if g.id not in games}
    for e in found:
        if os.path.abspath(e["path"]) in have_paths:
            continue
        m = discovery.match_profile(e, list(games.values()) + list(catalog.values()), nexus)
        if m is not None:
            if m.id not in games:                              # catalog game installed under another AppID
                m = GameProfile.from_dict(m.to_dict(), builtin=m.builtin)
                m.discovered = True
                games[m.id] = m
            if not m.install_dir(extra_paths):
                m.game_path = e["path"]                        # point the profile at this install
            continue
        g = profile_from_folder(e["path"], nexus, extra_paths, found)
        g.name, g.steam_appid, g.discovered = e["name"], e["appid"], True
        g.id = slugify(e["name"])
        if g.id in games:
            g.id = f"{g.id}-{e['appid']}"
        games[g.id] = g


def recover_installed(games: list[GameProfile], extra_paths: list | None = None) -> tuple[list[GameProfile], list[str]]:
    """Re-register games that have an ``installed/<id>.json`` registry but are missing or undetected.

    Uses the ``game_path`` stored in the registry. A listed game whose folder cannot be found gets its `game_path`
    set in place; a game absent from `games` is returned as a new profile. Returns (recovered profiles,
    library folders to remember). Nothing is written here; the caller persists the library folders.
    """
    by_id = {g.id: g for g in games}
    known = {g.id: g for g in catalog_games()}
    known.update({g.id: g for g in _load_file(config.data_path("games.json"), builtin=True)})
    recovered, libs = [], []
    try:
        names = sorted(os.listdir(config.INSTALLED_DIR))
    except OSError:
        return recovered, libs
    have_libs = [os.path.abspath(os.path.expanduser(p)) for p in extra_paths or []]
    for fn in names:
        if not fn.endswith(".json"):
            continue
        gid = fn[:-5]
        existing = by_id.get(gid)
        if existing is not None and existing.install_dir(extra_paths):
            continue
        raw = config.read_json(os.path.join(config.INSTALLED_DIR, fn), {})
        path = raw.get("game_path") if isinstance(raw, dict) else ""
        if not path or not os.path.isdir(os.path.expanduser(path)) or (existing is None and gid not in known):
            continue
        if existing is not None:
            existing.game_path = path
            g = existing
        else:
            g = GameProfile.from_dict(known[gid].to_dict(), builtin=known[gid].builtin)
            g.catalog = False
            g.game_path = path
        recovered.append(g)
        parent = os.path.dirname(os.path.abspath(path))
        if os.path.basename(parent) == "common":
            lib = os.path.dirname(parent)
            if lib not in have_libs and lib not in libs:
                libs.append(lib)
    return recovered, libs


def game_token(g: GameProfile) -> str:
    """Stable identity used by the hide list: the Steam AppID when there is one, else the profile id."""
    return f"steam:{g.steam_appid}" if g.steam_appid else f"id:{g.id}"


def visible_games(games: list[GameProfile], hidden: list | None, show_unlisted: bool = False,
                  nexus_loaded: bool | None = None) -> list[GameProfile]:
    """Home-screen list: drops hidden games and auto-detected Steam apps that are not on Nexus Mods.

    The "not on Nexus" rule only applies once the Nexus game list is known (otherwise every app would vanish).
    """
    from . import discovery
    if nexus_loaded is None:
        nexus_loaded = bool(discovery.load_nexus_cache())
    hide = set(hidden or [])
    out = []
    for g in games:
        if game_token(g) in hide:
            continue
        if g.discovered and not g.nexus_domain and nexus_loaded and not show_unlisted:
            continue
        out.append(g)
    return out


def _detect_engines(games: dict, extra_paths) -> None:
    """Look inside installed games: recognise the engine and fix guessed mod folders (see engine.py)."""
    from . import engine
    cat = {g.id: g.mod_path for g in catalog_games()}
    for g in games.values():
        guessed = g.catalog or g.mod_path == "mods" or cat.get(g.id) == g.mod_path
        root = g.install_dir(extra_paths)
        if not root:
            continue
        if guessed:
            engine.refine(g, root)
        else:
            found = engine.detect(root)
            g.engine = found["engine"] if found else ""
            g.logic_mods = (found or {}).get("logic_mods", "")


def _user_entries() -> list[dict]:
    raw = config.read_json(config.USER_GAMES_FILE, {})
    items = raw.get("games", []) if isinstance(raw, dict) else raw if isinstance(raw, list) else []
    return [i for i in items if isinstance(i, dict)]


def save_user_game(game: GameProfile) -> None:
    items = [i for i in _user_entries() if i.get("id") != game.id]
    items.append(game.to_dict())
    config.atomic_write_json(config.USER_GAMES_FILE, {"games": items})


def delete_user_game(game_id: str) -> bool:
    items = _user_entries()
    kept = [i for i in items if i.get("id") != game_id]
    if len(kept) == len(items):
        return False
    config.atomic_write_json(config.USER_GAMES_FILE, {"games": kept})
    return True
