"""Recognise a game's engine from its install folder and derive the mod layout from what is really on disk."""
from __future__ import annotations

import os

ENGINE_NAMES = {"unreal": "Unreal Engine", "unity": "Unity", "re_engine": "RE Engine"}


def _ls(path: str) -> list[str]:
    try:
        return os.listdir(path)
    except OSError:
        return []


def _find_unreal(root: str) -> dict | None:
    """<root>/<Project>/Content/Paks (UE4 / UE5). The project folder is usually 2-4 letters (SB, Phoenix, Pal...)."""
    best = None
    for proj in _ls(root):
        paks = os.path.join(root, proj, "Content", "Paks")
        if not os.path.isdir(paks):
            continue
        n = sum(1 for f in _ls(paks) if f.lower().endswith(".pak"))
        if best is None or n > best[0]:
            best = (n, proj, paks)
    if not best:
        return None
    _, proj, paks = best
    out = {"engine": "unreal", "mod_path": f"{proj}/Content/Paks/~mods", "install_mode": "subfolder",
           "load_order": "pak_prefix", "game_root_markers": [proj], "strip_prefixes": ["~mods"]}
    if os.path.isdir(os.path.join(paks, "LogicMods")):
        out["logic_mods"] = f"{proj}/Content/Paks/LogicMods"
    return out


def _find_unity(root: str) -> dict | None:
    for name in _ls(root):
        d = os.path.join(root, name)
        if name.endswith("_Data") and os.path.isdir(d) and (
                os.path.isdir(os.path.join(d, "Managed")) or os.path.isdir(os.path.join(d, "il2cpp_data"))
                or os.path.isfile(os.path.join(d, "globalgamemanagers"))):
            return {"engine": "unity", "mod_path": "BepInEx/plugins", "install_mode": "subfolder", "load_order": "",
                    "game_root_markers": ["BepInEx"], "strip_prefixes": ["plugins"]}
    if os.path.isfile(os.path.join(root, "UnityPlayer.dll")):
        return {"engine": "unity", "mod_path": "BepInEx/plugins", "install_mode": "subfolder", "load_order": "",
                "game_root_markers": ["BepInEx"], "strip_prefixes": ["plugins"]}
    return None


def _find_re_engine(root: str) -> dict | None:
    names = [n.lower() for n in _ls(root)]
    if any(n.startswith("re_chunk_000.pak") for n in names) or ("natives" in names and "reframework" in names):
        return {"engine": "re_engine", "mod_path": "natives/STM", "install_mode": "root", "load_order": "",
                "game_root_markers": ["natives", "reframework"], "strip_prefixes": []}
    return None


def detect(root: str | None) -> dict | None:
    """Layout fields (mod_path, install_mode, ...) + 'engine' for the game folder, or None if unknown."""
    if not root or not os.path.isdir(root):
        return None
    for probe in (_find_re_engine, _find_unreal, _find_unity):
        found = probe(root)
        if found:
            return found
    return None


def refine(game, root: str | None) -> bool:
    """Adopt the detected layout when the configured mods folder does not exist yet. Returns True if changed."""
    found = detect(root)
    if not found:
        return False
    game.engine = found["engine"]
    game.logic_mods = found.get("logic_mods", "")
    if os.path.isdir(os.path.join(root, *game.mod_path.strip("/").split("/"))):
        return False                                    # a working setup is never touched
    for k in ("mod_path", "install_mode", "load_order", "game_root_markers", "strip_prefixes"):
        setattr(game, k, found[k])
    return True
