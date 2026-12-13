"""Installing, enabling/disabling, ordering and removing mods.

Every installed mod keeps a *staging* copy laid out relative to the game root
(e.g. ``SB/Content/Paks/~mods/MyMod/x.pak``). Enabling copies those files into the game,
disabling removes exactly the files we deployed (restoring any original file we
overwrote); deleting also removes the staging copy.  Mods found in the game folder that
were put there by hand are adopted as *external* mods and are managed the same way.
"""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import tempfile
import threading
import time
import xml.etree.ElementTree as _ET
from dataclasses import asdict, dataclass, field

from . import archives, config, fomod, layout, log
from .games import GameProfile

JUNK_EXT = (".txt", ".md", ".url", ".html", ".htm", ".pdf", ".jpg", ".jpeg", ".png", ".webp",
            ".gif", ".bmp", ".nfo", ".rtf", ".doc", ".docx")
JUNK_NAMES = ("__macosx", ".ds_store", "thumbs.db", "desktop.ini")
ORDER_PREFIX = re.compile(r"^\d{3}_")
WITCHER_VANILLA_DLC = re.compile(r"^(dlc\d+|bob|ep1)$", re.I)
FOMOD_ERRORS = (_ET.ParseError, ValueError, OSError, KeyError, IndexError)


class InstallError(Exception):
    pass


class InstallCancelled(InstallError):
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
    external: bool = False                             # found in the game folder, not installed by us
    options: list = field(default_factory=list)        # chosen FOMOD options / variants
    size: int = 0
    collection: str = ""                               # slug of the Nexus Collection this mod came from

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
    return any(p in JUNK_NAMES for p in rel.lower().split("/"))


def plan_layout(files: list[str], game: GameProfile, mod_folder: str) -> dict[str, str]:
    """Map extracted archive paths -> destination paths relative to the game root."""
    files = [f for f in files if not _is_junk(f)]
    if not files:
        raise InstallError("The archive is empty.")
    mod_path = game.mod_path.strip("/")
    pre = [mod_path] if mod_path else []
    mapping: dict[str, str] = {}

    # 1) Archive laid out relative to the game root (e.g. "SB/Content/..." or "mods/modX/...").
    if game.game_root_markers:
        hits = {f: _ci_index(f.split("/"), game.game_root_markers) for f in files}
        payload = [f for f, i in hits.items() if i >= 0]
        if payload and len(payload) >= len([f for f in files if not f.lower().endswith(JUNK_EXT)]):
            for f in payload:
                parts = f.split("/")
                mapping[f] = layout.norm_rel(game, "/".join(parts[hits[f]:]))   # Mods/x, mods/mods/x -> mods/x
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
            mapping[f] = "/".join(pre + rel)
        if not mapping:
            raise InstallError("No installable files were found in the archive.")
        return mapping

    # subfolder mode: everything into <mod_path>/<mod_folder>/, dropping a shared wrapper dir.
    parts_list = list(stripped.values())
    while (all(len(p) > 1 for p in parts_list)
           and len({p[0].lower() for p in parts_list}) == 1):
        parts_list = [p[1:] for p in parts_list]
    for f, parts in zip(stripped.keys(), parts_list):
        if f.lower().endswith(JUNK_EXT) and len(parts) == 1:
            continue
        mapping[f] = "/".join(pre + [mod_folder] + parts)
    if not mapping:
        raise InstallError("No installable files were found in the archive.")
    return mapping


@dataclass
class Prepared:
    """An extracted archive waiting for (optional) variant selection."""
    tmp: str
    files: list
    kind: str = "plain"                 # plain | fomod | variants
    wizard: "fomod.FomodWizard | None" = None
    variants: "fomod.VariantSet | None" = None
    title: str = ""
    _extra: list = field(default_factory=list)

    def default_selection(self):
        if self.kind == "fomod":
            return self.wizard.auto()
        if self.kind == "variants":
            return fomod.VariantSelection(self.tmp, self.variants)
        return None

    def materialize(self, selection) -> tuple[str, list[str], list[str]]:
        if self.kind == "plain" or selection is None:
            return self.tmp, self.files, []
        out = tempfile.mkdtemp(prefix="resolved-", dir=config.DATA_DIR)
        self._extra.append(out)
        options = selection.apply(out)
        return out, archives.list_files(out), options

    def cleanup(self) -> None:
        for d in [self.tmp] + self._extra:
            shutil.rmtree(d, ignore_errors=True)


class ModManager:
    """Per-game registry of installed mods (thread-safe)."""

    def __init__(self, settings: config.Settings):
        self.settings = settings
        self.lock = threading.RLock()
        self._cache: dict[str, tuple[int, dict]] = {}

    # -------------------------------------------------------------- registry
    def _registry_path(self, game: GameProfile) -> str:
        return os.path.join(config.INSTALLED_DIR, f"{game.id}.json")

    def _raw(self, game: GameProfile) -> dict:
        path = self._registry_path(game)
        try:
            mtime = os.stat(path).st_mtime_ns
        except OSError:
            return {"mods": []}
        cached = self._cache.get(path)
        if cached and cached[0] == mtime:
            return cached[1]
        raw = config.read_json(path, {"mods": []})
        if not isinstance(raw, dict):
            raw = {"mods": []}
        self._cache[path] = (mtime, raw)
        return raw

    def list(self, game: GameProfile) -> list[InstalledMod]:
        raw = self._raw(game)
        mods = [InstalledMod.from_dict(dict(m)) for m in raw.get("mods", []) if isinstance(m, dict)]
        order = {k: i for i, k in enumerate(raw.get("order", []))}
        mods.sort(key=lambda m: (order.get(m.key, 10 ** 6), m.installed_at))
        return mods

    def _save(self, game: GameProfile, mods: list[InstalledMod], vanilla=None) -> None:
        path = self._registry_path(game)
        raw = self._raw(game)
        data = {"mods": [asdict(m) for m in mods], "order": [m.key for m in mods],
                "vanilla": raw.get("vanilla", []) if vanilla is None else vanilla,
                "collections": raw.get("collections", {}), "profiles": raw.get("profiles", {}),
                "rules": raw.get("rules", [])}
        try:                                    # remembered so the game can be re-registered if the library is lost
            gp = game.install_dir(self.settings.extra_library_paths) or raw.get("game_path", "")
        except Exception:  # noqa: BLE001
            gp = raw.get("game_path", "")
        if gp:
            data["game_path"] = gp
        self._cache.pop(path, None)
        config.atomic_write_json(path, data)

    # --------------------------------------------------------------- profiles
    def profiles(self, game: GameProfile) -> dict:
        """{name: {"enabled": [keys], "order": [keys]}} - saved enabled/disabled states and load orders."""
        p = self._raw(game).get("profiles", {})
        return dict(p) if isinstance(p, dict) else {}

    def _save_profiles(self, game: GameProfile, profiles: dict) -> None:
        path = self._registry_path(game)
        data = dict(self._raw(game))
        data["profiles"] = profiles
        self._cache.pop(path, None)
        config.atomic_write_json(path, data)

    def save_profile(self, game: GameProfile, name: str) -> None:
        name = name.strip()[:40]
        if not name:
            raise ValueError("Give the profile a name.")
        with self.lock:
            mods = self.list(game)
            profiles = self.profiles(game)
            profiles[name] = {"enabled": [m.key for m in mods if m.enabled], "order": [m.key for m in mods]}
            self._save_profiles(game, profiles)

    def delete_profile(self, game: GameProfile, name: str) -> None:
        with self.lock:
            profiles = self.profiles(game)
            if profiles.pop(name, None) is not None:
                self._save_profiles(game, profiles)

    def apply_profile(self, game: GameProfile, name: str) -> tuple[int, int]:
        """Switch to a saved profile. Returns (enabled, disabled) counts of the mods that changed."""
        with self.lock:
            prof = self.profiles(game).get(name)
            if prof is None:
                raise KeyError(name)
            want = set(prof.get("enabled", []))
            on = off = 0
            for m in self.list(game):
                if m.key in want and not m.enabled:
                    self.enable(game, m.key)
                    on += 1
                elif m.key not in want and m.enabled:
                    self.disable(game, m.key)
                    off += 1
            mods = self.list(game)
            rank = {k: i for i, k in enumerate(prof.get("order", []))}
            mods.sort(key=lambda m: rank.get(m.key, len(rank) + 1))     # stable: unknown mods keep their place at the end
            self._save(game, mods)
            self.apply_order(game)
        log.info("Applied profile %s for %s (+%d / -%d)", name, game.id, on, off)
        return on, off

    def export_list(self, game: GameProfile, dest_dir: str | None = None, engine: str = "") -> str:
        """Write a readable list of every installed mod to <dest_dir>/<game>_modlist.txt and return its path."""
        mods = self.list(game)
        dest = dest_dir or os.path.expanduser("~/Downloads")
        os.makedirs(dest, exist_ok=True)
        path = os.path.join(dest, f"{game.id}_modlist.txt")
        on = sum(1 for m in mods if m.enabled)
        lines = [f"DeckNxMods mod list - {game.name}", time.strftime("Exported %Y-%m-%d %H:%M"),
                 f"Mods: {len(mods)} ({on} enabled, {len(mods) - on} disabled)",
                 f"Load order: {game.load_order or 'none'}" + (f"  |  Engine: {engine}" if engine else ""), "",
                 "Order is the load order, top first."
                 + (" The mod lower in the list wins conflicts." if game.load_order == "pak_prefix" else ""), ""]
        for i, m in enumerate(mods, 1):
            bits = [f"{i:>3}. [{'Enabled ' if m.enabled else 'Disabled'}] {m.name}"]
            if m.version:
                bits.append(f"v{m.version.lstrip('vV')}")
            if m.mod_id:
                bits.append(f"Nexus ID {m.mod_id} (https://www.nexusmods.com/{game.nexus_domain}/mods/{m.mod_id})")
            else:
                bits.append("not from Nexus" + (" (added by hand)" if m.external else ""))
            if m.collection:
                bits.append(f"collection {m.collection}")
            lines.append("  -  ".join(bits))
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")
        return path

    # ------------------------------------------------------------ collections
    def collections(self, game: GameProfile) -> dict:
        """{slug: {name, revision, author, total, domain}} of Nexus Collections installed for this game."""
        c = self._raw(game).get("collections", {})
        return dict(c) if isinstance(c, dict) else {}

    def set_collection(self, game: GameProfile, slug_: str, info: dict) -> None:
        with self.lock:
            raw = self._raw(game)
            cols = dict(raw.get("collections", {}))
            cols[slug_] = info
            path = self._registry_path(game)
            data = dict(raw)
            data["collections"] = cols
            data.setdefault("mods", [])
            self._cache.pop(path, None)
            config.atomic_write_json(path, data)

    def collection_mods(self, game: GameProfile, slug_: str) -> list[InstalledMod]:
        return [m for m in self.list(game) if m.collection == slug_]

    def set_collection_enabled(self, game: GameProfile, slug_: str, enabled: bool) -> int:
        """Switch every mod of a collection on or off at once (nothing is downloaded or deleted)."""
        n = 0
        with self.lock:
            for m in self.collection_mods(game, slug_):
                if m.enabled != enabled:
                    self.set_enabled(game, m.key, enabled)
                    n += 1
            self.apply_order(game)
        log.info("Collection %s %s: %d mods switched", slug_, "enabled" if enabled else "disabled", n)
        return n

    def uninstall_collection(self, game: GameProfile, slug_: str) -> int:
        with self.lock:
            mods = self.collection_mods(game, slug_)
            for m in mods:
                self.uninstall(game, m.key)
            raw = self._raw(game)
            cols = dict(raw.get("collections", {}))
            if slug_ in cols:
                cols.pop(slug_)
                data = dict(raw)
                data["collections"] = cols
                self._cache.pop(self._registry_path(game), None)
                config.atomic_write_json(self._registry_path(game), data)
            self.apply_order(game)
        log.info("Collection %s uninstalled (%d mods)", slug_, len(mods))
        return len(mods)

    def find(self, game: GameProfile, mod_id: int) -> list[InstalledMod]:
        return [m for m in self.list(game) if mod_id and m.mod_id == mod_id]

    def get(self, game: GameProfile, key: str) -> InstalledMod | None:
        return next((m for m in self.list(game) if m.key == key), None)

    def staging_dir(self, game: GameProfile, key: str) -> str:
        return os.path.join(config.STAGING_DIR, game.id, key)

    def _backup_dir(self, game: GameProfile, key: str) -> str:
        return os.path.join(config.BACKUP_DIR, game.id, key)

    def _game_root(self, game: GameProfile) -> str:
        root = game.game_dir(self.settings.extra_library_paths)
        if not root:
            raise InstallError(f"The folder of \"{game.name}\" was not found. Install the game in Steam "
                               "or set its path manually in the game profile.")
        return root

    def mod_size(self, game: GameProfile, mod: InstalledMod) -> int:
        if mod.size:
            return mod.size
        total = 0
        stage = self.staging_dir(game, mod.key)
        root = game.game_dir(self.settings.extra_library_paths)
        for rel in mod.files:
            for base in (stage, root):
                if not base:
                    continue
                try:
                    total += os.path.getsize(os.path.join(base, *rel.split("/")))
                    break
                except OSError:
                    continue
        return total

    # --------------------------------------------------------------- install
    def prepare(self, game: GameProfile, archive_path: str, progress=None) -> Prepared:
        os.makedirs(config.DATA_DIR, exist_ok=True)
        tmp = tempfile.mkdtemp(prefix="extract-", dir=config.DATA_DIR)
        try:
            if progress:
                progress("Unpacking...")
            files = archives.extract(archive_path, tmp)
            files = [f for f in files if not _is_junk(f)]
            cfg_rel = fomod.find_fomod_config(files)
            if cfg_rel:
                try:
                    cfg = fomod.parse_fomod(tmp, cfg_rel)
                    parent = os.path.dirname(os.path.dirname(cfg_rel))
                    base = os.path.join(tmp, *parent.split("/")) if parent else tmp
                    root = game.game_dir(self.settings.extra_library_paths)
                    wiz = fomod.FomodWizard(cfg, base, root)
                    if not cfg.steps:                      # only required/conditional files
                        wiz.auto()
                    return Prepared(tmp, files, "fomod", wizard=wiz, title=cfg.name)
                except FOMOD_ERRORS as e:
                    log.warning("FOMOD config unreadable (%s) - falling back to plain install", e)
            sizes = {}
            for f in files:
                try:
                    sizes[f] = os.path.getsize(os.path.join(tmp, *f.split("/")))
                except OSError:
                    pass
            vs = fomod.detect_variants(files, game, sizes)
            if vs:
                return Prepared(tmp, files, "variants", variants=vs)
            return Prepared(tmp, files, "plain")
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise

    def install_archive(self, game: GameProfile, archive_path: str, name: str, mod_id: int = 0,
                        file_id: int = 0, file_name: str = "", version: str = "",
                        thumbnail: str = "", progress=None, chooser=None,
                        replace_keys: tuple = (), collection: str = "") -> InstalledMod:
        root = self._game_root(game)
        base = slug(name)
        key = f"{mod_id}-{file_id}" if mod_id else f"local-{slug(os.path.basename(archive_path), 40)}"
        existing = self.get(game, key)
        was_enabled = existing.enabled if existing else True
        prepared = self.prepare(game, archive_path, progress)
        try:
            selection = None
            if prepared.kind != "plain":
                if progress:
                    progress("Choosing variant...")
                selection = chooser(prepared) if chooser else prepared.default_selection()
                if selection is None:
                    raise InstallCancelled("Variant selection cancelled.")
                if progress:
                    progress("Preparing files...")
            src_dir, files, options = prepared.materialize(selection)
            if existing:
                self.uninstall(game, key)
            mapping = plan_layout(files, game, base)
            stage = self.staging_dir(game, key)
            if os.path.isdir(stage):
                shutil.rmtree(stage)
            size = 0
            for src_rel, dst_rel in mapping.items():
                src = os.path.join(src_dir, *src_rel.split("/"))
                dst = os.path.join(stage, *dst_rel.split("/"))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                size += os.path.getsize(src)
                shutil.move(src, dst)
        finally:
            prepared.cleanup()

        mod = InstalledMod(key=key, name=name, mod_id=mod_id, file_id=file_id,
                           file_name=file_name, version=version,
                           archive=archive_path, thumbnail=thumbnail, enabled=False,
                           files=sorted(mapping.values()), installed_at=time.time(),
                           options=options, size=size, collection=collection)
        with self.lock:
            mods = [m for m in self.list(game) if m.key != key]
            mods.append(mod)
            self._save(game, mods)
        if progress:
            progress("Copying to the game...")
        if was_enabled and not self.is_vanilla(game):
            self.enable(game, key, root=root)
        for old in replace_keys:
            if old != key:
                self.uninstall(game, old)
        self.apply_order(game)
        log.info("Installed %s (%s) for %s: %d files, options=%s", name, key, game.id, len(mod.files), options)
        if not self.settings.keep_archives and archive_path.startswith(self.settings.downloads):
            try:
                os.unlink(archive_path)
            except OSError:
                pass
        return self.get(game, key)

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
                raise InstallError("The mod is not installed.")
            if mod.enabled and all(os.path.isfile(os.path.join(root, *r.split("/"))) for r in mod.files):
                return
            stage = self.staging_dir(game, key)
            if not os.path.isdir(stage):
                raise InstallError("The mod files are missing from storage - install it again.")
            owners = self._owners(game, key)
            backups = []
            for rel in mod.files:
                src = os.path.join(stage, *rel.split("/"))
                dst = os.path.join(root, *rel.split("/"))
                if not os.path.isfile(src):
                    continue
                if os.path.exists(dst) and rel not in owners:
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
            stage = self.staging_dir(game, key)
            mods_root = os.path.join(root, *game.mod_path.strip("/").split("/"))
            for rel in mod.files:
                dst = os.path.join(root, *rel.split("/"))
                st = os.path.join(stage, *rel.split("/"))
                # adopted (external) mods have no staging copy yet - save the file before removing it
                if not os.path.isfile(st) and os.path.isfile(dst):
                    os.makedirs(os.path.dirname(st), exist_ok=True)
                    shutil.copy2(dst, st)
                if rel in owners:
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
        self.apply_order(game)

    def _unmount(self, game: GameProfile, mod: InstalledMod, root: str | None, owners: dict[str, str]) -> None:
        """Take a mod's files out of the game folder for good. Lenient: files that are already gone, a game folder
        that is not there (SD card removed) and read-only files never stop the removal (PermissionError does, after
        one chmod retry, so a mod is never dropped from the registry while its files are still in the game)."""
        if not root or not os.path.isdir(root):
            return                                           # nothing mounted anywhere we can reach
        mods_root = os.path.join(root, *game.mod_path.strip("/").split("/"))
        stop = {os.path.realpath(mods_root), os.path.realpath(root)}
        for rel in mod.files:
            dst = os.path.join(root, *rel.split("/"))
            if rel in owners:                                # another enabled mod owns this path: give it back
                other = os.path.join(self.staging_dir(game, owners[rel]), *rel.split("/"))
                if os.path.isfile(other):
                    shutil.copy2(other, dst)
                continue
            bak = os.path.join(self._backup_dir(game, mod.key), *rel.split("/"))
            if rel in mod.backups and os.path.isfile(bak):   # a game file this mod had overwritten
                shutil.copy2(bak, dst)
                continue
            try:
                os.unlink(dst)
            except FileNotFoundError:
                pass
            except PermissionError:
                os.chmod(dst, 0o666)
                os.unlink(dst)
            _prune_empty_dirs(os.path.dirname(dst), stop_at=stop)

    def uninstall(self, game: GameProfile, key: str) -> None:
        """Remove one mod, enabled or not (an enabled mod is unmounted first)."""
        done, failed = self.remove_mods(game, [key])
        if failed:
            raise InstallError(failed[0][1])

    def remove_mods(self, game: GameProfile, keys: list[str] | None = None) -> tuple[list[str], list[tuple[str, str]]]:
        """Bulk removal: unmount enabled mods, delete files / staging / backups and registry entries - all in one go.

        Missing files are fine; a mod that cannot be unmounted (permission error) is kept and reported.
        Returns (removed names, [(name, error)]). One broken mod never stops the others.
        """
        removed, failed = [], []
        with self.lock:
            mods = self.list(game)
            if keys is not None:
                mods = [m for m in mods if m.key in set(keys)]
            if not mods:
                return removed, failed
            try:
                root = game.game_dir(self.settings.extra_library_paths)
            except Exception:  # noqa: BLE001
                root = None
            failed_keys: set[str] = set()
            owners = {}                                      # paths still owned by enabled mods that stay
            for m in self.list(game):
                if m.enabled and m.key not in {x.key for x in mods}:
                    for f in m.files:
                        owners[f] = m.key
            for m in mods:
                try:
                    if m.enabled:                            # a disabled mod has nothing in the game folder to undo
                        self._unmount(game, m, root, owners)
                except Exception as e:  # noqa: BLE001
                    log.error("Could not unmount %s: %s", m.key, e)
                    failed.append((m.name, str(e)))
                    failed_keys.add(m.key)
                    continue
                shutil.rmtree(self.staging_dir(game, m.key), ignore_errors=True)
                shutil.rmtree(self._backup_dir(game, m.key), ignore_errors=True)
                removed.append(m.name)
            gone_keys = {m.key for m in mods} - failed_keys
            keep = [m for m in self.list(game) if m.key not in gone_keys]
            vanilla = [k for k in self._raw(game).get("vanilla", []) if k not in gone_keys]
            self._save(game, keep, vanilla)
            try:
                self.apply_order(game)
            except Exception as e:  # noqa: BLE001 - the mods are removed; a stale order file is not worth an error
                log.warning("Could not re-apply the load order after removal: %s", e)
        log.info("Removed %d mod(s) from %s (%d failed)", len(removed), game.id, len(failed))
        return removed, failed

    # ----------------------------------------------------- vanilla / reset
    def is_vanilla(self, game: GameProfile) -> bool:
        return bool(self._raw(game).get("vanilla"))

    def play_vanilla(self, game: GameProfile) -> int:
        """Temporarily disable every enabled mod (nothing is deleted)."""
        with self.lock:
            keys = [m.key for m in self.list(game) if m.enabled]
            for k in keys:
                self.disable(game, k)
            self._save(game, self.list(game), keys or ["-"])
        log.info("Vanilla mode on for %s (%d mods disabled)", game.id, len(keys))
        return len(keys)

    def restore_mods(self, game: GameProfile) -> int:
        with self.lock:
            keys = [k for k in self._raw(game).get("vanilla", []) if k != "-"]
            self._save(game, self.list(game), [])
            n = 0
            for k in keys:
                if self.get(game, k):
                    self.enable(game, k)
                    n += 1
            self.apply_order(game)
        log.info("Vanilla mode off for %s (%d mods restored)", game.id, n)
        return n

    def reset_modding(self, game: GameProfile) -> int:
        """Remove every mod (managed and hand-installed) and wipe the mods folder."""
        with self.lock:
            self.scan_unmanaged(game)
            mods = self.list(game)
            self.remove_mods(game, [m.key for m in mods])
            md = game.mods_dir(self.settings.extra_library_paths)
            if md and os.path.isdir(md) and not game.shared_mod_dir:   # never wipe a folder with base-game files
                for n in os.listdir(md):
                    p = os.path.join(md, n)
                    if os.path.isdir(p) and not os.path.islink(p):
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        try:
                            os.unlink(p)
                        except OSError:
                            pass
            shutil.rmtree(os.path.join(config.STAGING_DIR, game.id), ignore_errors=True)
            shutil.rmtree(os.path.join(config.BACKUP_DIR, game.id), ignore_errors=True)
            self._save(game, [], [])
        log.warning("Reset modding for %s (%d mods removed)", game.id, len(mods))
        return len(mods)

    # ------------------------------------------------- hand-installed mods
    def _unmanaged_units(self, game: GameProfile, mods: list[InstalledMod]) -> tuple[str, dict[str, list[str]]]:
        """(game root, {unit name: files}) found in the game's mods folder that no registry entry owns."""
        root = game.game_dir(self.settings.extra_library_paths)
        if not root or game.shared_mod_dir or game.layout_guess or not game.managed:
            return root or "", {}                  # shared / guessed folders may hold base-game files
        md = os.path.join(root, *game.mod_path.strip("/").split("/"))
        if not os.path.isdir(md):
            return root, {}
        managed = {f for m in mods for f in m.files}
        units: dict[str, list[str]] = {}
        for dirpath, dirs, files in os.walk(md):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for fn in files:
                if fn.startswith(".") or fn.lower() in JUNK_NAMES or fn.endswith(".part"):
                    continue
                full = os.path.join(dirpath, fn)
                if os.path.islink(full):
                    continue
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                if rel in managed:
                    continue
                parts = os.path.relpath(full, md).replace(os.sep, "/").split("/")
                unit = parts[0] if len(parts) > 1 else os.path.splitext(parts[0])[0]
                units.setdefault(unit, []).append(rel)
        return root, units

    def installed_count(self, game: GameProfile) -> int:
        """Mods really present for the game: registry entries plus hand-dropped ones in its mod folders.

        Never a Nexus total, never base-game content (vanilla ``dlc/`` packs, files of a guessed mods folder).
        """
        mods = self.list(game)
        if game.layout_guess:                      # an auto-adopted "mods" folder of a guessed layout is not trusted
            mods = [m for m in mods if not m.external]
        n = len(mods)
        with self.lock:
            n += len(self._unmanaged_units(game, mods)[1])
            if game.load_order == "witcher3":      # Witcher 3 mods live in mods/ and dlc/ (skip the vanilla packs)
                root = game.game_dir(self.settings.extra_library_paths)
                owned = {f.split("/")[1].lower() for m in mods for f in m.files if f.lower().startswith("dlc/")
                         and f.count("/") >= 2}
                try:
                    names = os.listdir(os.path.join(root, "dlc")) if root else []
                except OSError:
                    names = []
                n += sum(1 for d in names if not d.startswith(".") and not WITCHER_VANILLA_DLC.match(d)
                         and d.lower() not in owned and os.path.isdir(os.path.join(root, "dlc", d)))
        return n

    def scan_unmanaged(self, game: GameProfile) -> list[InstalledMod]:
        """Adopt mods that were dropped into the game's mods folder by hand / other tools."""
        with self.lock:
            mods = self.list(game)
            root, units = self._unmanaged_units(game, mods)
            if not units:
                return []
            taken = {m.key for m in mods}
            new = []
            for unit, rels in sorted(units.items()):
                key = f"ext-{slug(unit, 40)}"
                n = 2
                while key in taken:
                    key = f"ext-{slug(unit, 40)}-{n}"
                    n += 1
                taken.add(key)
                size, mtime = 0, 0.0
                for r in rels:
                    try:
                        st = os.stat(os.path.join(root, *r.split("/")))
                        size += st.st_size
                        mtime = max(mtime, st.st_mtime)
                    except OSError:
                        pass
                new.append(InstalledMod(key=key, name=ORDER_PREFIX.sub("", unit), file_name="added manually",
                                        enabled=True, files=sorted(rels), external=True,
                                        installed_at=mtime or time.time(), size=size))
            if new:
                self._save(game, mods + new)
                log.info("Adopted %d hand-installed mods for %s", len(new), game.id)
            return new

    # --------------------------------------------------------------- order
    @staticmethod
    def orderable(game: GameProfile) -> bool:
        return game.load_order in ("witcher3", "pak_prefix")

    def move(self, game: GameProfile, key: str, delta: int) -> int:
        with self.lock:
            mods = self.list(game)
            i = next((k for k, m in enumerate(mods) if m.key == key), None)
            if i is None:
                return -1
            j = max(0, min(len(mods) - 1, i + delta))
            if i != j:
                mods.insert(j, mods.pop(i))
                with self.transaction(game):
                    self._save(game, mods)
                    self.apply_order(game)
            return j

    def make_winner(self, game: GameProfile, winner: str, others: list[str]) -> int:
        """Move `winner` so it beats every mod in `others` (later wins for .pak order, earlier for Witcher 3).

        Returns how many places it moved (0 = it already won)."""
        with self.lock:
            idx = {m.key: i for i, m in enumerate(self.list(game))}
            rivals = [idx[k] for k in others if k in idx and k != winner]
            if winner not in idx or not rivals:
                return 0
            if game.load_order == "witcher3":
                target = min(rivals)
                if idx[winner] < target:
                    return 0
            else:
                target = max(rivals)
                if idx[winner] > target:
                    return 0
            self.move(game, winner, target - idx[winner])
            return abs(target - idx[winner])

    def apply_order(self, game: GameProfile) -> str:
        """Make the on-disk state reflect the registry order. Returns a short status string."""
        if game.load_order == "pak_prefix":
            return self._apply_pak_order(game)
        if game.load_order == "witcher3":
            return self._apply_w3_priorities(game)
        return ""

    # ---- transactions (a failed re-sort must never leave registry and disk disagreeing)
    def snapshot(self, game: GameProfile):
        try:
            with open(self._registry_path(game), "rb") as fh:
                return fh.read()
        except OSError:
            return None

    def restore(self, game: GameProfile, snap) -> None:
        """Put the registry back as it was and make the disk follow it again (best effort, never raises)."""
        path = self._registry_path(game)
        with self.lock:
            try:
                if snap is None:
                    if os.path.exists(path):
                        os.unlink(path)
                else:
                    tmp = path + ".restore"
                    with open(tmp, "wb") as fh:
                        fh.write(snap)
                    os.replace(tmp, path)
            except OSError as e:
                log.error("Could not restore the registry of %s: %s", game.id, e)
            self._cache.pop(path, None)
            try:
                self.apply_order(game)
            except Exception as e:  # noqa: BLE001
                log.error("Could not re-apply the old order of %s: %s", game.id, e)

    @contextlib.contextmanager
    def transaction(self, game: GameProfile):
        """`with manager.transaction(game):` - if the body raises, the registry (and the order on disk) is rolled back."""
        snap = self.snapshot(game)
        try:
            yield
        except BaseException:
            self.restore(game, snap)
            raise

    # ---- pak order: two-phase renames with a journal, rollback on failure and recovery after a crash
    def _journal_path(self, game: GameProfile) -> str:
        return os.path.join(config.DATA_DIR, "journals", f"{game.id}.reorder.json")

    def _apply_pak_order(self, game: GameProfile) -> str:
        root = game.game_dir(self.settings.extra_library_paths)
        if not root:
            return "game not found"
        mp = game.mod_path.strip("/")
        n = len(mp.split("/"))
        with self.lock:
            self.recover_order(game)
            mods = self.list(game)
            ops, updates = [], {}                           # ops: [base, old, new, tmp]
            idx = 0
            for m in mods:
                if not m.files or not all(f.startswith(mp + "/") and len(f.split("/")) > n for f in m.files):
                    continue
                idx += 1
                stage = self.staging_dir(game, m.key)
                new_files, changed = [], False
                for f in m.files:
                    parts = f.split("/")
                    new = f"{idx:03d}_{ORDER_PREFIX.sub('', parts[n])}"
                    if new != parts[n]:
                        parts[n] = new
                        changed = True
                    new_files.append("/".join(parts))
                if not changed:
                    continue
                updates[m.key] = new_files
                for old, new in zip(m.files, new_files):
                    if old == new:
                        continue
                    for base in (stage, root if m.enabled else None):
                        if base and os.path.exists(os.path.join(base, *old.split("/"))):
                            tp = old.split("/")
                            tp[n] = f".reorder{len(ops)}-{tp[n]}"
                            ops.append([base, old, new, "/".join(tp)])
            if not updates:
                return "order applied"
            jp = self._journal_path(game)
            config.atomic_write_json(jp, {"ops": ops, "files": updates, "mp": mp})
            done = []
            try:
                for base, old, new, tmp in ops:             # phase 1: everything to unique temporary names
                    self._mv(base, old, tmp)
                    done.append((base, old, tmp))
                for base, old, new, tmp in ops:             # phase 2: temporary -> final names (no collisions)
                    self._mv(base, tmp, new)
                    done.append((base, tmp, new))
            except Exception:
                for base, src, dst in reversed(done):       # undo what was done, newest first
                    try:
                        self._mv(base, dst, src)
                    except OSError as e:
                        log.error("Rollback of %s -> %s failed: %s", src, dst, e)
                self._finish_order(game, ops, mp, n, {})
                raise
            self._finish_order(game, ops, mp, n, updates)
        return "order applied"

    @staticmethod
    def _mv(base: str, src_rel: str, dst_rel: str) -> None:
        src, dst = os.path.join(base, *src_rel.split("/")), os.path.join(base, *dst_rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)

    def _finish_order(self, game: GameProfile, ops: list, mp: str, n: int, updates: dict) -> None:
        """Prune the folders the renames emptied, store the new file names (if any) and drop the journal."""
        root = game.game_dir(self.settings.extra_library_paths) or ""
        for base, old, _new, tmp in ops:
            for rel in (old, tmp):
                d = os.path.dirname(os.path.join(base, *rel.split("/")))
                _prune_empty_dirs(d, stop_at={os.path.realpath(os.path.join(base, *mp.split("/"))),
                                              os.path.realpath(base)})
        if updates:
            mods = self.list(game)
            for m in mods:
                if m.key in updates:
                    m.files = updates[m.key]
            self._save(game, mods)
        try:
            os.unlink(self._journal_path(game))
        except OSError:
            pass

    def recover_order(self, game: GameProfile) -> bool:
        """Finish (or clean up after) a re-sort that was interrupted by a crash / power loss. True if it did work."""
        jp = self._journal_path(game)
        if not os.path.isfile(jp):
            return False
        j = config.read_json(jp, None)
        with self.lock:
            if isinstance(j, dict):
                ops = j.get("ops") or []
                for phase in (1, 2):                        # same two phases as the original run: never overwrite
                    for base, old, new, tmp in ops:
                        try:
                            tmp_p = os.path.join(base, *tmp.split("/"))
                            if phase == 1:
                                if not os.path.exists(tmp_p) and os.path.exists(os.path.join(base, *old.split("/"))):
                                    self._mv(base, old, tmp)
                            elif os.path.exists(tmp_p):
                                self._mv(base, tmp, new)
                        except OSError as e:
                            log.error("Order recovery step failed (%s): %s", new, e)
                mp = j.get("mp", "")
                self._finish_order(game, ops, mp, len(mp.split("/")), j.get("files") or {})
            else:
                os.unlink(jp)
        log.warning("Recovered an interrupted load order change for %s", game.id)
        return True

    def heal(self, game: GameProfile) -> list[str]:
        """Repair what a half-applied re-sort left behind: finish the journal, then re-point registry paths whose
        numeric prefix on disk differs. Returns a note per repair (empty = nothing to do)."""
        notes = []
        try:
            if self.recover_order(game):
                notes.append("finished an interrupted load order change")
            if game.load_order != "pak_prefix":
                return notes
            root = game.game_dir(self.settings.extra_library_paths)
            if not root:
                return notes
            mp = game.mod_path.strip("/")
            n = len(mp.split("/"))
            with self.lock:
                mods = self.list(game)
                changed = 0
                for m in mods:
                    stage = self.staging_dir(game, m.key)
                    fixed = []
                    for f in m.files:
                        parts = f.split("/")
                        found = f
                        if f.startswith(mp + "/") and len(parts) > n and not self._exists_any(f, stage, root, m.enabled):
                            d = os.path.join(root if m.enabled else stage, *parts[:n])
                            base_name = ORDER_PREFIX.sub("", parts[n])
                            try:
                                cands = [x for x in os.listdir(d) if ORDER_PREFIX.sub("", x) == base_name
                                         and not x.startswith(".")]
                            except OSError:
                                cands = []
                            if len(cands) == 1:
                                found = "/".join(parts[:n] + [cands[0]] + parts[n + 1:])
                                if not os.path.exists(os.path.join(root if m.enabled else stage, *found.split("/"))):
                                    found = f
                        fixed.append(found)
                    if fixed != m.files:
                        m.files = fixed
                        changed += 1
                if changed:
                    self._save(game, mods)
                    notes.append(f"re-linked {changed} mod(s) whose files had been renamed")
        except Exception as e:  # noqa: BLE001 - healing must never stop the app
            log.error("Self-heal of %s failed: %s", game.id, e)
        return notes

    @staticmethod
    def _exists_any(f: str, stage: str, root: str, enabled: bool) -> bool:
        rel = f.split("/")
        return os.path.exists(os.path.join(stage, *rel)) or (enabled and os.path.exists(os.path.join(root, *rel)))

    def _w3_settings_path(self, game: GameProfile) -> str | None:
        root = game.game_dir(self.settings.extra_library_paths)
        if not root or not game.steam_appid:
            return None
        lib = os.path.dirname(os.path.dirname(root))
        docs = os.path.join(lib, "compatdata", str(game.steam_appid), "pfx", "drive_c", "users",
                            "steamuser", "Documents", "The Witcher 3")
        return os.path.join(docs, "mods.settings") if os.path.isdir(docs) else None

    def _apply_w3_priorities(self, game: GameProfile) -> str:
        path = self._w3_settings_path(game)
        if not path:
            return "launch the game once (no Documents/The Witcher 3 folder in Proton)"
        mp = game.mod_path.strip("/")
        n = len(mp.split("/"))
        sections: dict[str, dict] = {}
        cur = None
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if line.startswith("[") and line.endswith("]"):
                        cur = line[1:-1]
                        sections.setdefault(cur, {})
                    elif "=" in line and cur is not None:
                        k, v = line.split("=", 1)
                        sections[cur][k.strip()] = v.strip()
        prio = 0
        for m in self.list(game):
            folders = []
            for f in m.files:
                parts = f.split("/")
                if f.startswith(mp + "/") and len(parts) > n + 1 and parts[n] not in folders:
                    folders.append(parts[n])
            if not folders:
                continue
            prio += 1
            for fld in folders:
                sec = sections.setdefault(fld, {})
                sec["Enabled"] = "1" if m.enabled else "0"
                sec["Priority"] = str(prio)
        with self.lock:
            tmp = path + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                    for sec, kv in sections.items():
                        fh.write(f"[{sec}]\n")
                        for k, v in kv.items():
                            fh.write(f"{k}={v}\n")
                        fh.write("\n")
                os.replace(tmp, path)
            except OSError:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        return "zapisano mods.settings"


def _prune_empty_dirs(path: str, stop_at: set[str]) -> None:
    path = os.path.realpath(path)
    while path and path not in stop_at and os.path.dirname(path) != path:
        try:
            os.rmdir(path)  # only succeeds when empty
        except OSError:
            return
        path = os.path.dirname(path)
