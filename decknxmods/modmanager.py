"""Installing, enabling/disabling and removing mods.

Every installed mod lives in a *staging* folder laid out relative to the game root
(e.g. ``SB/Content/Paks/~mods/MyMod/x.pak``). Enabling copies those files into the game,
disabling removes exactly the files we deployed (restoring any original file we
overwrote), deleting also removes the staging copy.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field

from . import archives, config
from .games import GameProfile

JUNK_EXT = (".txt", ".md", ".url", ".html", ".htm", ".pdf", ".jpg", ".jpeg", ".png", ".webp",
            ".gif", ".bmp", ".nfo", ".rtf", ".doc", ".docx")
JUNK_NAMES = ("__macosx", ".ds_store", "thumbs.db", "desktop.ini")


class InstallError(Exception):
    pass


@dataclass
class InstalledMod:
    key: str
    name: str
    mod_id: int = 0
    file_id: int = 0
    file_name: str = ""
    version: str = ""
    archive: str = ""
    thumbnail: str = ""
    enabled: bool = True
    files: list = field(default_factory=list)          # posix paths relative to game root
    backups: list = field(default_factory=list)        # files we overwrote (relative paths)
    installed_at: float = 0.0

    @classmethod
    def from_dict(cls, d: dict) -> "InstalledMod":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


def slug(text: str, limit: int = 48) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("._-")
    return (s or "mod")[:limit]


def _ci_index(parts: list[str], names: list[str], max_depth: int = 4) -> int:
    low = {n.lower() for n in names}
    for i, p in enumerate(parts[:max_depth]):
        if p.lower() in low:
            return i
    return -1


def _is_junk(rel: str) -> bool:
    parts = rel.lower().split("/")
    if any(p in JUNK_NAMES for p in parts):
        return True
    return False


def plan_layout(files: list[str], game: GameProfile, mod_folder: str) -> dict[str, str]:
    """Map extracted archive paths -> destination paths relative to the game root."""
    files = [f for f in files if not _is_junk(f)]
    if not files:
        raise InstallError("Archiwum jest puste.")
    mod_path = game.mod_path.strip("/")
    mapping: dict[str, str] = {}

    # 1) Archive laid out relative to the game root (e.g. "SB/Content/..." or "mods/modX/...").
    if game.game_root_markers:
        hits = {f: _ci_index(f.split("/"), game.game_root_markers) for f in files}
        payload = [f for f, i in hits.items() if i >= 0]
        if payload and len(payload) >= len([f for f in files if not f.lower().endswith(JUNK_EXT)]):
            for f in payload:
                parts = f.split("/")
                mapping[f] = "/".join(parts[hits[f]:])
            return mapping

    # 2) Strip known prefixes (e.g. "~mods/") wherever they appear near the top.
    stripped: dict[str, list[str]] = {}
    for f in files:
        parts = f.split("/")
        i = _ci_index(parts, game.strip_prefixes) if game.strip_prefixes else -1
        stripped[f] = parts[i + 1:] if i >= 0 and len(parts) > i + 1 else parts

    if game.install_mode == "root":
        # Witcher-style: "<modFolder>/content/..." goes straight into mod_path.
        for f, parts in stripped.items():
            i = _ci_index(parts, game.wrap_markers) if game.wrap_markers else -1
            if i > 0:
                rel = parts[i - 1:]
            elif i == 0:
                rel = [mod_folder] + parts
            else:
                if f.lower().endswith(JUNK_EXT) and len(parts) == 1:
                    continue
                rel = parts
            mapping[f] = "/".join([mod_path] + rel)
        if not mapping:
            raise InstallError("Nie znaleziono plików do zainstalowania.")
        return mapping

    # subfolder mode: everything into <mod_path>/<mod_folder>/, dropping a shared wrapper dir.
    parts_list = list(stripped.values())
    while (all(len(p) > 1 for p in parts_list)
           and len({p[0].lower() for p in parts_list}) == 1):
        parts_list = [p[1:] for p in parts_list]
    for f, parts in zip(stripped.keys(), parts_list):
        if f.lower().endswith(JUNK_EXT) and len(parts) == 1:
            continue
        mapping[f] = "/".join([mod_path, mod_folder] + parts)
    if not mapping:
        raise InstallError("Nie znaleziono plików do zainstalowania.")
    return mapping


class ModManager:
    """Per-game registry of installed mods (thread-safe)."""

    def __init__(self, settings: config.Settings):
        self.settings = settings
        self.lock = threading.RLock()
        self._cache: dict[str, tuple[int, dict]] = {}

    # -------------------------------------------------------------- registry
    def _registry_path(self, game: GameProfile) -> str:
        return os.path.join(config.INSTALLED_DIR, f"{game.id}.json")

    def list(self, game: GameProfile) -> list[InstalledMod]:
        path = self._registry_path(game)
        try:
            mtime = os.stat(path).st_mtime_ns
        except OSError:
            return []
        cached = self._cache.get(path)
        if cached and cached[0] == mtime:
            raw = cached[1]
        else:
            raw = config.read_json(path, {"mods": []})
            self._cache[path] = (mtime, raw)
        return [InstalledMod.from_dict(dict(m)) for m in raw.get("mods", []) if isinstance(m, dict)]

    def _save(self, game: GameProfile, mods: list[InstalledMod]) -> None:
        path = self._registry_path(game)
        self._cache.pop(path, None)
        config.atomic_write_json(path, {"mods": [asdict(m) for m in mods]})

    def find(self, game: GameProfile, mod_id: int) -> list[InstalledMod]:
        return [m for m in self.list(game) if mod_id and m.mod_id == mod_id]

    def staging_dir(self, game: GameProfile, key: str) -> str:
        return os.path.join(config.STAGING_DIR, game.id, key)

    def _backup_dir(self, game: GameProfile, key: str) -> str:
        return os.path.join(config.BACKUP_DIR, game.id, key)

    def _game_root(self, game: GameProfile) -> str:
        root = game.game_dir(self.settings.extra_library_paths)
        if not root:
            raise InstallError(f"Nie znaleziono folderu gry „{game.name}”. Zainstaluj grę w Steam "
                               "lub ustaw ścieżkę ręcznie w edycji gry.")
        return root

    # --------------------------------------------------------------- install
    def install_archive(self, game: GameProfile, archive_path: str, name: str, mod_id: int = 0,
                        file_id: int = 0, file_name: str = "", version: str = "",
                        thumbnail: str = "", progress=None) -> InstalledMod:
        root = self._game_root(game)
        base = slug(name)
        key = f"{mod_id}-{file_id}" if mod_id else f"local-{slug(os.path.basename(archive_path), 40)}"
        with self.lock:
            existing = [m for m in self.list(game) if m.key == key]
        if existing:  # reinstall / update of the same file
            self.uninstall(game, existing[0].key)

        tmp = tempfile.mkdtemp(prefix="extract-", dir=config.DATA_DIR)
        try:
            if progress:
                progress("Rozpakowywanie…")
            files = archives.extract(archive_path, tmp)
            mapping = plan_layout(files, game, base)
            stage = self.staging_dir(game, key)
            if os.path.isdir(stage):
                shutil.rmtree(stage)
            for src_rel, dst_rel in mapping.items():
                src = os.path.join(tmp, *src_rel.split("/"))
                dst = os.path.join(stage, *dst_rel.split("/"))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.move(src, dst)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

        mod = InstalledMod(key=key, name=name, mod_id=mod_id, file_id=file_id,
                           file_name=file_name, version=version,
                           archive=archive_path, thumbnail=thumbnail, enabled=False,
                           files=sorted(mapping.values()), installed_at=time.time())
        with self.lock:
            mods = [m for m in self.list(game) if m.key != key]
            mods.append(mod)
            self._save(game, mods)
        if progress:
            progress("Kopiowanie do gry…")
        self.enable(game, key, root=root)
        if not self.settings.keep_archives and archive_path.startswith(self.settings.downloads):
            try:
                os.unlink(archive_path)
            except OSError:
                pass
        return next(m for m in self.list(game) if m.key == key)

    # --------------------------------------------------------- enable/disable
    def _owners(self, game: GameProfile, exclude: str) -> dict[str, str]:
        owners = {}
        for m in self.list(game):
            if m.enabled and m.key != exclude:
                for f in m.files:
                    owners[f] = m.key
        return owners

    def enable(self, game: GameProfile, key: str, root: str | None = None) -> None:
        with self.lock:
            root = root or self._game_root(game)
            mods = self.list(game)
            mod = next((m for m in mods if m.key == key), None)
            if not mod:
                raise InstallError("Mod nie jest zainstalowany.")
            if mod.enabled and all(os.path.isfile(os.path.join(root, *r.split("/"))) for r in mod.files):
                return
            stage = self.staging_dir(game, key)
            if not os.path.isdir(stage):
                raise InstallError("Brak plików moda w magazynie – zainstaluj ponownie.")
            owners = self._owners(game, key)
            backups = []
            for rel in mod.files:
                src = os.path.join(stage, *rel.split("/"))
                dst = os.path.join(root, *rel.split("/"))
                if not os.path.isfile(src):
                    continue
                if os.path.exists(dst) and rel not in owners:
                    # Original game file (not from another mod) -> back it up once.
                    bak = os.path.join(self._backup_dir(game, key), *rel.split("/"))
                    if not os.path.exists(bak):
                        os.makedirs(os.path.dirname(bak), exist_ok=True)
                        shutil.copy2(dst, bak)
                    backups.append(rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
            mod.enabled = True
            mod.backups = sorted(set(mod.backups) | set(backups))
            self._save(game, mods)

    def disable(self, game: GameProfile, key: str) -> None:
        with self.lock:
            root = self._game_root(game)
            mods = self.list(game)
            mod = next((m for m in mods if m.key == key), None)
            if not mod:
                return
            owners = self._owners(game, key)
            mods_root = os.path.join(root, *game.mod_path.strip("/").split("/"))
            for rel in mod.files:
                dst = os.path.join(root, *rel.split("/"))
                if rel in owners:
                    # Another enabled mod also ships this file -> redeploy its copy.
                    other = os.path.join(self.staging_dir(game, owners[rel]), *rel.split("/"))
                    if os.path.isfile(other):
                        shutil.copy2(other, dst)
                    continue
                bak = os.path.join(self._backup_dir(game, key), *rel.split("/"))
                if rel in mod.backups and os.path.isfile(bak):
                    shutil.copy2(bak, dst)
                    continue
                try:
                    os.unlink(dst)
                except FileNotFoundError:
                    pass
                _prune_empty_dirs(os.path.dirname(dst), stop_at={os.path.realpath(mods_root),
                                                                 os.path.realpath(root)})
            mod.enabled = False
            self._save(game, mods)

    def set_enabled(self, game: GameProfile, key: str, enabled: bool) -> None:
        (self.enable if enabled else self.disable)(game, key)

    def uninstall(self, game: GameProfile, key: str) -> None:
        with self.lock:
            mod = next((m for m in self.list(game) if m.key == key), None)
            if not mod:
                return
            if mod.enabled:
                self.disable(game, key)
            shutil.rmtree(self.staging_dir(game, key), ignore_errors=True)
            shutil.rmtree(self._backup_dir(game, key), ignore_errors=True)
            self._save(game, [m for m in self.list(game) if m.key != key])


def _prune_empty_dirs(path: str, stop_at: set[str]) -> None:
    path = os.path.realpath(path)
    while path and path not in stop_at and os.path.dirname(path) != path:
        try:
            os.rmdir(path)  # only succeeds when empty
        except OSError:
            return
        path = os.path.dirname(path)
