"""Folder layout normalisation for games whose archives are laid out relative to the game root (Witcher 3: bin/, dlc/, mods/).

Three jobs, all pure file-system work (no UI, no Nexus):

* ``norm_rel`` / ``candidates`` - the canonical form of a tracked relative path (``Mods/x`` -> ``mods/x``,
  ``mods/mods/x`` -> ``mods/x``, ``Name-123-1-0/bin/x`` -> ``bin/x``), used while installing and to reconcile paths.
* ``normalize_layout`` - move wrapper folders (``<Name>-<ID>-<Version>/``), wrong-case folders and nested ``mods/mods``
  into place on disk, without clobbering anything.
* ``reconcile_tracked`` - after such a move, point the tracked mod files at the new location (and move their staging
  copies along) so nothing is reported "missing from the game" and nothing is re-created in the nested place.
"""
from __future__ import annotations

import os
import re
import shutil

# "SomeMod-1234-1-0-2", "Better_Hud-8-2-1": a name followed by the Nexus mod id and the version parts
WRAPPER_RE = re.compile(r"^.+-\d+(?:-[0-9A-Za-z._]+)*$")
_MOD_CONTENT = {"content", "scripts", "bundles", "patch", "packed", "audio"}


def is_wrapper(name: str) -> bool:
    return bool(WRAPPER_RE.match(name))


def _markers(game) -> dict[str, str]:
    return {m.lower(): m for m in (game.game_root_markers or [])}


def _first_seg(game) -> str:
    return (game.mod_path or "").strip("/").split("/")[0]


def applies(game) -> bool:
    """Root-relative layouts only (Witcher 3 style); subfolder / Unreal games have no wrapper problem."""
    return game.install_mode == "root" and bool(game.game_root_markers) and bool(_first_seg(game))


def candidates(game, rel: str) -> list[str]:
    """Canonical spellings of a tracked path, most normalised last. Never contains `rel` itself."""
    mk, first = _markers(game), _first_seg(game)
    parts = rel.split("/")
    out: list[str] = []

    def emit() -> None:
        s = "/".join(parts)
        if s != rel and s not in out:
            out.append(s)

    if len(parts) > 2 and is_wrapper(parts[0]) and parts[1].lower() in mk:           # Name-1-0/bin/x -> bin/x
        parts = parts[1:]
        emit()
    if parts and parts[0].lower() in mk and parts[0] != mk[parts[0].lower()]:         # Mods/x -> mods/x
        parts = [mk[parts[0].lower()]] + parts[1:]
        emit()
    while len(parts) > 2 and parts[0] == first and parts[1].lower() == first.lower():   # mods/mods/x, mods/Mods/x
        parts = parts[:1] + parts[2:]
        emit()
    if len(parts) > 3 and parts[0] == first and is_wrapper(parts[1]):                   # mods/<Archive>/modX/..
        parts = parts[:1] + parts[2:]
        emit()
    deep = _deep_payload_index(first, parts)                                            # mods/modX/Sub/content/..
    if deep:
        parent = parts[deep - 1]
        keep = parent if parent.lower().startswith("mod") else parts[1]                  # modbar/.. or stay in modX
        parts = [first, keep] + parts[deep:]
        emit()
    return out


PAYLOAD_DIRS = ("content", "scripts")                  # what REDengine's mod verification looks for in mods/<mod*>/
JUNK_EXT = (".txt", ".md", ".url", ".nfo", ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".html", ".htm", ".rtf", ".doc",
            ".docx", ".webp", ".ini.bak")


def _deep_payload_index(first: str, parts: list[str]) -> int:
    """Index of the first content/scripts segment when it is nested deeper than mods/<mod>/ (else 0)."""
    if len(parts) < 5 or parts[0] != first or not parts[1].lower().startswith("mod"):
        return 0
    if parts[2].lower() in _MOD_CONTENT:                      # content/ scripts/ bundles/ ... already at the root
        return 0
    for i in range(3, len(parts) - 1):
        if parts[i].lower() in PAYLOAD_DIRS:
            return i
    return 0


def norm_rel(game, rel: str) -> str:
    c = candidates(game, rel)
    return c[-1] if c else rel


# ----------------------------------------------------------------------------- on disk
def _ls(path: str) -> list[str]:
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def _isdir(path: str) -> bool:
    return os.path.isdir(path) and not os.path.islink(path)


def _count_files(path: str) -> int:
    return sum(len(f) for _, _, f in os.walk(path))


def _prune(path: str, stop: str) -> int:
    """Remove `path` and its parents while empty (never `stop` or above). Returns how many folders went."""
    n, stop = 0, os.path.realpath(stop)
    while path and os.path.realpath(path) != stop and os.path.realpath(path).startswith(stop):
        try:
            os.rmdir(path)
        except OSError:
            break
        n += 1
        path = os.path.dirname(path)
    return n


def _remove_empty_tree(path: str) -> int:
    """Delete `path` if it contains only empty folders. Returns the number of folders removed."""
    n = 0
    for r, dirs, files in sorted(os.walk(path), key=lambda t: -len(t[0])):
        if not os.listdir(r):
            try:
                os.rmdir(r)
                n += 1
            except OSError:
                pass
    return n


def merge(src: str, dst: str, rep: dict) -> None:
    """Move everything from folder `src` into folder `dst`. Existing identical files are deduplicated, different
    files at the same path are left where they are (counted as ``kept``); `src` is removed once empty."""
    if os.path.lexists(dst) and os.path.exists(src) and os.path.samefile(src, dst):
        tmp = src + ".case-tmp"                                     # case-only rename on a case-insensitive disk
        os.rename(src, tmp)
        os.rename(tmp, dst)
        rep["moved"] += _count_files(dst)
        return
    if not os.path.lexists(dst):
        n = _count_files(src)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)
        rep["moved"] += n
        return
    for r, dirs, files in os.walk(src, topdown=False):
        rel = os.path.relpath(r, src)
        target_dir = dst if rel == "." else os.path.join(dst, rel)
        for fn in files:
            s, d = os.path.join(r, fn), os.path.join(target_dir, fn)
            if os.path.lexists(d):
                try:
                    same = os.path.getsize(s) == os.path.getsize(d)
                except OSError:
                    same = False
                if same:
                    os.unlink(s)
                    rep["dupes"] += 1
                else:
                    seen = rep.setdefault("_kept", set())       # the same file is met again on later passes
                    seen.add(d)
                    rep["kept"] = len(seen)
                continue
            os.makedirs(target_dir, exist_ok=True)
            os.replace(s, d)
            rep["moved"] += 1
    rep["cleaned"] += _remove_empty_tree(src)


def _looks_like_mod(path: str) -> bool:
    name = os.path.basename(path)
    return name.lower().startswith("mod") or any(k.lower() in _MOD_CONTENT for k in _ls(path))


def find_problems(game, root: str) -> list[str]:
    """Human-readable layout problems below the game root (empty list = nothing to flatten)."""
    out: list[str] = []
    if not applies(game):
        return out
    mk, first = _markers(game), _first_seg(game)
    md = os.path.join(root, first)
    for name in _ls(root):
        p = os.path.join(root, name)
        if not _isdir(p):
            continue
        if name.lower() in mk and name != mk[name.lower()]:
            out.append(f"{p}: wrong letter case, the game only reads \"{mk[name.lower()]}\"")
        elif is_wrapper(name) and any(k.lower() in mk for k in _ls(p) if _isdir(os.path.join(p, k))):
            out.append(f"{p}: archive folder with bin / dlc / mods inside")
    for name in _ls(md) if _isdir(md) else []:
        p = os.path.join(md, name)
        if not _isdir(p):
            continue
        if name.lower() == first.lower():
            out.append(f"{p}: nested \"{first}\" folder")
        elif is_wrapper(name) and _is_hoistable(p, mk):
            out.append(f"{p}: archive folder inside \"{first}\"")
    return out


def _is_hoistable(p: str, mk: dict) -> bool:
    kids = [k for k in _ls(p) if _isdir(os.path.join(p, k))]
    if any(k.lower() in _MOD_CONTENT for k in kids):          # that is a mod folder, not a wrapper
        return False
    return any(k.lower() in mk or _looks_like_mod(os.path.join(p, k)) for k in kids)


def normalize_layout(game, root: str) -> dict:
    """Flatten wrapper folders, fix folder letter case and collapse nested ``mods/mods``.

    Returns {"moved", "dupes", "kept", "cleaned", "steps"}: files moved, duplicate files removed, differing files left
    in place, empty folders deleted and a list of what was done."""
    rep = {"moved": 0, "dupes": 0, "kept": 0, "cleaned": 0, "hoisted": 0, "stubs": 0, "steps": []}
    if not applies(game) or not root or not os.path.isdir(root):
        return rep
    mk, first = _markers(game), _first_seg(game)
    md = os.path.join(root, first)

    def step(msg: str, before: tuple) -> None:
        if snap() != before:
            rep["steps"].append(msg)

    def snap() -> tuple:
        return tuple(rep[k] for k in ("moved", "dupes", "kept", "cleaned", "hoisted", "stubs"))

    for _ in range(4):                                       # a wrapper may hide another one; stop when stable
        before_all = snap()
        for name in _ls(root):                               # 1) <Name>-<ID>-<Ver>/ in the game root
            p = os.path.join(root, name)
            if _isdir(p) and is_wrapper(name) and name.lower() not in mk:
                kids = [k for k in _ls(p) if _isdir(os.path.join(p, k)) and k.lower() in mk]
                if kids:
                    b = snap()
                    for k in kids:
                        merge(os.path.join(p, k), os.path.join(root, mk[k.lower()]), rep)
                    rep["cleaned"] += _remove_empty_tree(p)
                    step(f"flattened {name}", b)
        for name in _ls(root):                               # 2) Mods / DLC / Bin -> mods / dlc / bin
            p = os.path.join(root, name)
            if _isdir(p) and name.lower() in mk and name != mk[name.lower()]:
                b = snap()
                merge(p, os.path.join(root, mk[name.lower()]), rep)
                step(f"moved {name} into {mk[name.lower()]}", b)
        if _isdir(md):
            for name in _ls(md):                             # 3) mods/Name-1-0/modX -> mods/modX
                p = os.path.join(md, name)
                if _isdir(p) and is_wrapper(name) and _is_hoistable(p, mk):
                    b = snap()
                    for k in _ls(p):
                        merge(os.path.join(p, k), os.path.join(md, k), rep)
                    rep["cleaned"] += _remove_empty_tree(p)
                    step(f"flattened {first}/{name}", b)
            for name in _ls(md):                             # 4) mods/mods, mods/Mods -> mods
                p = os.path.join(md, name)
                if _isdir(p) and name.lower() == first.lower():
                    b = snap()
                    for k in _ls(p):
                        merge(os.path.join(p, k), os.path.join(md, k), rep)
                    rep["cleaned"] += _remove_empty_tree(p)
                    step(f"merged the nested {first}/{name}", b)
        if snap() == before_all:
            break
    b = snap()
    fix_mod_dirs(game, root, rep)                            # 5) mods/modX/Mods/modX/content -> mods/modX/content; stubs
    step("repaired mod folders", b)
    return rep


def _has_files(path: str) -> bool:
    return any(files for _, _, files in os.walk(path))


def _payload_dirs(d: str) -> list[str]:
    return [k for k in _ls(d) if k.lower() in PAYLOAD_DIRS and _isdir(os.path.join(d, k))]


def _is_junk(name: str) -> bool:
    n = name.lower()
    return n.startswith("readme") or n.endswith(JUNK_EXT)


def inspect_mod_dir(path: str) -> str:
    """'ok' | 'stub' | 'nested'  for one mods/mod* folder.

    ok     - has content/ or scripts/ directly at its root and at least one file inside
    stub   - nothing REDengine can load: empty, or only readme / txt / images (or empty content/ scripts/)
    nested - the real content/ or scripts/ is buried deeper (mods/modfoo/Mods/modfoo/content, modfoo/<archive>/content)
    """
    if any(_has_files(os.path.join(path, k)) for k in _payload_dirs(path)):
        return "ok"
    for r, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for d in dirs:
            if d.lower() in PAYLOAD_DIRS and _has_files(os.path.join(r, d)):
                return "nested"
    return "stub"


def mod_dir_problems(game, root: str) -> list[tuple[str, str]]:
    """[(path, kind)] for every malformed mods/mod* folder (kind: 'stub' | 'nested'). Witcher 3 style layouts only."""
    out: list[tuple[str, str]] = []
    if not applies(game) or not root:
        return out
    md = os.path.join(root, _first_seg(game))
    for name in _ls(md) if _isdir(md) else []:
        p = os.path.join(md, name)
        if name.startswith(".") or not name.lower().startswith("mod") or not _isdir(p):
            continue
        kind = inspect_mod_dir(p)
        if kind != "ok":
            out.append((p, kind))
    return out


def fix_mod_dirs(game, root: str, rep: dict) -> None:
    """Hoist buried content/scripts to mods/<mod*>/ and delete stub mod folders."""
    first = _first_seg(game)
    md = os.path.join(root, first)
    for _ in range(4):
        problems = mod_dir_problems(game, root)
        if not problems:
            return
        changed = False
        for path, kind in problems:
            if not os.path.isdir(path):
                continue
            if kind == "nested":
                top = None
                for r, dirs, _files in os.walk(path):             # topmost content/scripts below the mod folder
                    dirs.sort()
                    if any(d.lower() in PAYLOAD_DIRS and _has_files(os.path.join(r, d)) for d in dirs):
                        top = r
                        break
                if top and os.path.realpath(top) != os.path.realpath(path):
                    pname = os.path.basename(top)
                    if pname.lower().startswith("mod"):
                        merge(top, os.path.join(md, pname), rep)          # a real mod* folder inside: hoist it whole
                    else:
                        for d in _payload_dirs(top):                      # anonymous <archive> folder: hoist the dirs
                            merge(os.path.join(top, d), os.path.join(path, d.lower()), rep)
                    rep["hoisted"] += 1
                    changed = True
                if os.path.isdir(path):                                   # drop the emptied husks, keep the mod folder
                    for r, dirs, files in sorted(os.walk(path), key=lambda t: -len(t[0])):
                        if r != path and not os.listdir(r):
                            os.rmdir(r)
                            rep["cleaned"] += 1
            if os.path.isdir(path) and inspect_mod_dir(path) == "stub":
                leftovers = [f for _r, _d, fs in os.walk(path) for f in fs if not _is_junk(f)]
                if not leftovers:                                              # nothing but readmes / empty folders
                    shutil.rmtree(path, ignore_errors=True)
                    rep["stubs"] += 1
                    changed = True
                else:
                    rep.setdefault("untouched", set()).add(path)             # real files we do not understand: keep
        if not changed:
            return


def describe(rep: dict) -> str:
    """One honest sentence for the Fix message - including the 'nothing to move' cases."""
    bits = []
    if rep["moved"]:
        bits.append(f"moved {rep['moved']} file(s) into place")
    if rep["dupes"]:
        bits.append(f"removed {rep['dupes']} duplicate file(s)")
    if rep["cleaned"]:
        bits.append(f"cleaned up {rep['cleaned']} empty folder(s)")
    if rep.get("hoisted"):
        bits.append(f"hoisted content out of {rep['hoisted']} buried mod folder(s)")
    if rep.get("stubs"):
        bits.append(f"removed {rep['stubs']} empty mod folder(s) with no content/ or scripts/")
    if rep["kept"]:
        bits.append(f"left {rep['kept']} differing file(s) where they were (a copy already exists in the right place)")
    if rep.get("untouched"):
        bits.append(f"{len(rep['untouched'])} mod folder(s) hold files that are not mod content and were left alone")
    if not bits:
        return "Nothing needed moving - the folders were already in place"
    if not rep["moved"] and not rep["dupes"] and rep["cleaned"] and not rep["kept"] and not rep.get("hoisted") \
            and not rep.get("stubs"):
        return f"Moved 0 items: only an empty nested folder was in the way - cleaned up {rep['cleaned']} folder(s)"
    if not rep["moved"] and rep["dupes"]:
        return "Moved 0 items: the nested folder only held copies that already exist - " + "; ".join(bits)
    return "Flattened: " + "; ".join(bits)


# ------------------------------------------------------------------------- reconcile
def reconcile_tracked(manager, game, root: str) -> int:
    """Re-point tracked files whose old (nested / wrong-case / wrapped) path is gone but whose normalised path exists.

    The staging copy is moved to the new path too. Returns how many files were re-pointed. Idempotent."""
    if not root or not os.path.isdir(root):
        return 0
    changed = 0
    with manager.lock:
        mods = manager.list(game)
        owner = {}
        for m in mods:
            for f in m.files:
                owner.setdefault(f, m.key)
        for m in mods:
            stage = manager.staging_dir(game, m.key)
            new_files, touched = [], False
            for f in m.files:
                target = f
                if not os.path.isfile(os.path.join(root, *f.split("/"))):
                    for cand in candidates(game, f):
                        if owner.get(cand, m.key) != m.key:          # that path belongs to another mod
                            continue
                        if os.path.isfile(os.path.join(root, *cand.split("/"))):
                            target = cand
                            break
                if target != f:
                    touched = True
                    changed += 1
                    old_s, new_s = os.path.join(stage, *f.split("/")), os.path.join(stage, *target.split("/"))
                    if os.path.isfile(old_s) and not os.path.exists(new_s):
                        os.makedirs(os.path.dirname(new_s), exist_ok=True)
                        os.replace(old_s, new_s)
                        _prune(os.path.dirname(old_s), stage)
                new_files.append(target)
            if touched:
                m.files = list(dict.fromkeys(new_files))
        if changed:
            manager._save(game, mods)
    return changed
