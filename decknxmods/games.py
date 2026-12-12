"""Game profiles: built-in (data/games.json) merged with the user's ~/.config/DeckNxMods/games.json."""
from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field

from . import config, steam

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
    builtin: bool = False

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

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("builtin", None)
        return d

    def game_dir(self, extra_paths: list | None = None) -> str | None:
        if self.game_path:
            p = os.path.expanduser(self.game_path)
            return p if os.path.isdir(p) else None
        return steam.find_game_dir(self.steam_appid, self.steam_dir_names, extra_paths)

    def mods_dir(self, extra_paths: list | None = None) -> str | None:
        root = self.game_dir(extra_paths)
        return os.path.join(root, *self.mod_path.strip("/").split("/")) if root else None


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "game"


def _load_file(path: str, builtin: bool) -> list[GameProfile]:
    raw = config.read_json(path, {})
    items = raw.get("games", []) if isinstance(raw, dict) else raw if isinstance(raw, list) else []
    out = []
    for item in items:
        if isinstance(item, dict) and (item.get("id") or item.get("name")):
            try:
                out.append(GameProfile.from_dict(item, builtin=builtin))
            except TypeError:
                continue
    return out


def load_games() -> list[GameProfile]:
    games = {g.id: g for g in _load_file(config.data_path("games.json"), builtin=True)}
    for g in _load_file(config.USER_GAMES_FILE, builtin=False):
        if g.id in games:
            g.builtin = True  # user override of a built-in profile
        games[g.id] = g
    return list(games.values())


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
