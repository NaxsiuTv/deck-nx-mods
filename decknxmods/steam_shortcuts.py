"""Read/write Steam's binary shortcuts.vdf to register DeckNxMods as a Non-Steam Game."""
from __future__ import annotations

import os
import shutil
import struct
import time
import zlib

from . import APP_NAME
from .steam import userdata_config_dirs

T_MAP, T_STR, T_INT, T_END = 0x00, 0x01, 0x02, 0x08


def _read_cstr(buf: bytes, pos: int) -> tuple[str, int]:
    end = buf.index(b"\x00", pos)
    return buf[pos:end].decode("utf-8", errors="replace"), end + 1


def loads(buf: bytes) -> dict:
    def read_map(pos: int) -> tuple[dict, int]:
        out: dict = {}
        while pos < len(buf):
            t = buf[pos]
            pos += 1
            if t == T_END:
                return out, pos
            key, pos = _read_cstr(buf, pos)
            if t == T_MAP:
                out[key], pos = read_map(pos)
            elif t == T_STR:
                out[key], pos = _read_cstr(buf, pos)
            elif t == T_INT:
                out[key] = struct.unpack_from("<i", buf, pos)[0]
                pos += 4
            else:
                raise ValueError(f"unsupported vdf type {t:#x} at {pos}")
        return out, pos

    if not buf:
        return {}
    data, _ = read_map(0)
    return data


def dumps(data: dict) -> bytes:
    out = bytearray()

    def write_map(d: dict) -> None:
        for key, value in d.items():
            k = str(key).encode("utf-8") + b"\x00"
            if isinstance(value, dict):
                out.append(T_MAP); out.extend(k); write_map(value)
            elif isinstance(value, bool) or isinstance(value, int):
                out.append(T_INT); out.extend(k); out.extend(struct.pack("<i", _to_i32(int(value))))
            else:
                out.append(T_STR); out.extend(k); out.extend(str(value).encode("utf-8") + b"\x00")
        out.append(T_END)

    write_map(data)
    return bytes(out)


def _to_i32(v: int) -> int:
    v &= 0xFFFFFFFF
    return v - 0x100000000 if v >= 0x80000000 else v


def shortcut_id(exe: str, name: str) -> int:
    """Unsigned 32-bit id Steam uses for Non-Steam games (also the grid artwork file name)."""
    return zlib.crc32((exe + name).encode("utf-8")) | 0x80000000


# Steam launch options for the shortcut: render at the Deck's native 1280x800.
DEFAULT_LAUNCH_OPTIONS = "DECKNXMODS_SIZE=1280x800 %command%"


GRID_NAMES = {"cover.png": "{sid}p", "header.png": "{sid}", "hero.png": "{sid}_hero", "logo.png": "{sid}_logo",
              "icon.png": "{sid}_icon"}
_STALE_EXT = (".png", ".jpg", ".jpeg", ".webp")


def install_grid_art(cfg: str, sid: int, art_dir: str) -> int:
    """Copy the brand artwork into <userdata>/config/grid, REPLACING what is there - including an older image of
    the same slot saved with another extension (Steam would otherwise keep showing that one). Returns files written."""
    grid = os.path.join(cfg, "grid")
    os.makedirs(grid, exist_ok=True)
    n = 0
    for src, stem in GRID_NAMES.items():
        s = os.path.join(art_dir, src)
        if not os.path.isfile(s):
            continue
        stem = stem.format(sid=sid)
        for ext in _STALE_EXT:
            old = os.path.join(grid, stem + ext)
            if ext != ".png" and os.path.isfile(old):
                os.unlink(old)
        dst = os.path.join(grid, stem + ".png")
        shutil.copyfile(s, dst + ".tmp")
        os.replace(dst + ".tmp", dst)
        n += 1
    return n


def existing_shortcut_ids(cfg: str, exe_path: str, name: str = APP_NAME) -> set[int]:
    """Grid ids of the DeckNxMods shortcut(s) really stored in this user's shortcuts.vdf.

    Steam names the artwork after the shortcut's own ``appid``, which is NOT always the id we would compute: a shortcut
    added by hand, by an older version or from another path has a different one. So read it back instead of guessing:
    an entry counts when its name matches or its Exe is this very executable.
    """
    path = os.path.join(cfg, "shortcuts.vdf")
    try:
        with open(path, "rb") as fh:
            entries = (loads(fh.read()).get("shortcuts") or {}).values()
    except (OSError, ValueError, IndexError, struct.error):
        return set()
    here = os.path.normcase(os.path.abspath(exe_path))
    ids: set[int] = set()
    for v in entries:
        if not isinstance(v, dict):
            continue
        ename = v.get("AppName") or v.get("appname") or ""
        exe = (v.get("Exe") or v.get("exe") or "").strip()
        if ename != name and os.path.normcase(os.path.abspath(exe.strip('"'))) != here:
            continue
        raw = v.get("appid")
        if isinstance(raw, int) and raw:
            ids.add(raw & 0xFFFFFFFF)
        elif exe:
            ids.add(shortcut_id(exe, ename))
    return ids


def refresh_art(exe_path: str, art_dir: str, name: str = APP_NAME) -> int:
    """Re-install the artwork for an EXISTING shortcut (no shortcuts.vdf change, safe while Steam runs)."""
    n = 0
    for cfg in userdata_config_dirs():
        if not os.path.isfile(os.path.join(cfg, "shortcuts.vdf")):
            continue
        ids = existing_shortcut_ids(cfg, exe_path, name) or {shortcut_id(f'"{exe_path}"', name)}
        for sid in sorted(ids):
            n += install_grid_art(cfg, sid, art_dir)
    return n


def add_shortcut(exe_path: str, art_dir: str | None = None, name: str = APP_NAME,
                 launch_options: str = "") -> list[str]:
    """Add or update the shortcut for every Steam user. Returns the files written.

    Steam must not be running, otherwise it overwrites shortcuts.vdf on exit.
    """
    exe_q = f'"{exe_path}"'
    start_dir = f'"{os.path.dirname(exe_path)}"'
    sid = shortcut_id(exe_q, name)
    icon = os.path.join(art_dir, "icon.png") if art_dir else ""
    written = []
    for cfg in userdata_config_dirs():
        path = os.path.join(cfg, "shortcuts.vdf")
        data: dict = {}
        if os.path.isfile(path):
            with open(path, "rb") as fh:
                raw = fh.read()
            try:
                data = loads(raw)
            except (ValueError, IndexError, struct.error):
                shutil.copy2(path, path + f".broken-{int(time.time())}")
                data = {}
            shutil.copy2(path, path + ".decknxmods.bak")
        shortcuts = data.setdefault("shortcuts", {})
        entry_key = None
        for k, v in shortcuts.items():
            if isinstance(v, dict) and (v.get("AppName") or v.get("appname")) == name:
                entry_key = k
                break
        if entry_key is None:
            idx = 0
            while str(idx) in shortcuts:
                idx += 1
            entry_key = str(idx)
        shortcuts[entry_key] = {
            "appid": _to_i32(sid),
            "AppName": name,
            "Exe": exe_q,
            "StartDir": start_dir,
            "icon": icon,
            "ShortcutPath": "",
            "LaunchOptions": launch_options,
            "IsHidden": 0,
            "AllowDesktopConfig": 1,
            "AllowOverlay": 1,
            "OpenVR": 0,
            "Devkit": 0,
            "DevkitGameID": "",
            "DevkitOverrideAppID": 0,
            "LastPlayTime": 0,
            "FlatpakAppID": "",
            "tags": {"0": "Utilities"},
        }
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(dumps(data))
        os.replace(tmp, path)
        written.append(path)

        if art_dir and os.path.isdir(art_dir):
            install_grid_art(cfg, sid, art_dir)
    return written
