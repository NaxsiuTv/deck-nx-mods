"""Safe extraction of .zip / .7z / .rar archives.

Order of tools:
  zip  -> zipfile (stdlib)
  7z   -> py7zr, then external 7-Zip
  rar  -> bundled 7zz (shipped in the SteamOS package), system 7z/7zz, bsdtar, unrar, rarfile
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import zipfile

from . import config

ARCHIVE_EXTS = (".zip", ".7z", ".rar")


class ArchiveError(Exception):
    pass


def detect_format(path: str) -> str:
    with open(path, "rb") as fh:
        head = fh.read(8)
    if head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06"):
        return "zip"
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if head.startswith(b"Rar!\x1a\x07"):
        return "rar"
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if ext in ("zip", "7z", "rar"):
        return ext
    raise ArchiveError(f"Nieobsługiwany format archiwum: {os.path.basename(path)}")


def _bundled_7zz() -> str | None:
    for cand in (os.path.join(config.app_root(), "bin", "7zz"),
                 os.path.join(config.app_root(), "7zz")):
        if os.path.isfile(cand):
            if not os.access(cand, os.X_OK):
                try:
                    os.chmod(cand, os.stat(cand).st_mode | stat.S_IXUSR)
                except OSError:
                    pass
            return cand
    return None


def external_tools() -> dict[str, str]:
    tools = {}
    b = _bundled_7zz()
    if b:
        tools["7zz"] = b
    for name in ("7zz", "7z", "7za", "bsdtar", "unrar", "unar"):
        p = shutil.which(name)
        if p and name not in tools:
            tools[name] = p
    return tools


def _is_within(base: str, target: str) -> bool:
    base = os.path.realpath(base)
    target = os.path.realpath(target)
    return target == base or target.startswith(base + os.sep)


def _safe_member(name: str) -> str | None:
    name = name.replace("\\", "/")
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts) or ":" in parts[0]:
        return None
    return "/".join(parts)


def _extract_zip(path: str, dest: str) -> None:
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            rel = _safe_member(info.filename)
            if rel is None:
                continue
            # Zip symlinks are stored with S_IFLNK in the high attr bits – skip them.
            if stat.S_ISLNK(info.external_attr >> 16):
                continue
            out = os.path.join(dest, *rel.split("/"))
            if not _is_within(dest, out):
                continue
            if info.is_dir() or info.filename.endswith(("/", "\\")):
                os.makedirs(out, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with zf.open(info) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)


def _extract_py7zr(path: str, dest: str) -> bool:
    try:
        import py7zr
    except ImportError:
        return False
    try:
        with py7zr.SevenZipFile(path, "r") as z:
            if any(_safe_member(n) is None for n in z.getnames() if n.strip("/\\")):
                raise ArchiveError("Archiwum zawiera niebezpieczne ścieżki.")
            z.extractall(path=dest)
        return True
    except ArchiveError:
        raise
    except Exception as e:  # unsupported filters (BCJ2, etc.) -> try external tools
        if external_tools():
            return False
        raise ArchiveError(f"Nie udało się rozpakować 7z: {e}") from e


def _run(cmd: list[str]) -> None:
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=1800,
                           env=config.clean_env())
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ArchiveError(str(e)) from e
    if r.returncode not in (0, 1):  # 7-Zip: 1 = warnings
        raise ArchiveError((r.stderr or r.stdout).decode("utf-8", "replace").strip()[-400:]
                           or f"kod wyjścia {r.returncode}")


def _extract_external(path: str, dest: str, fmt: str) -> None:
    tools = external_tools()
    errors = []
    attempts = []
    for name in ("7zz", "7z", "7za"):
        if name in tools:
            attempts.append([tools[name], "x", "-y", f"-o{dest}", path])
    if "bsdtar" in tools:
        attempts.append([tools["bsdtar"], "-x", "-f", path, "-C", dest])
    if fmt == "rar" and "unrar" in tools:
        attempts.append([tools["unrar"], "x", "-o+", "-y", path, dest + os.sep])
    if "unar" in tools:
        attempts.append([tools["unar"], "-f", "-q", "-o", dest, path])
    for cmd in attempts:
        try:
            _run(cmd)
            return
        except ArchiveError as e:
            errors.append(f"{os.path.basename(cmd[0])}: {e}")
    if fmt == "rar":
        try:
            import rarfile  # needs unrar/unar/bsdtar anyway, last resort
            with rarfile.RarFile(path) as rf:
                for info in rf.infolist():
                    rel = _safe_member(info.filename)
                    if rel and not info.is_dir():
                        out = os.path.join(dest, *rel.split("/"))
                        os.makedirs(os.path.dirname(out), exist_ok=True)
                        with rf.open(info) as src, open(out, "wb") as dst:
                            shutil.copyfileobj(src, dst)
            return
        except Exception as e:  # noqa: BLE001
            errors.append(f"rarfile: {e}")
    if not attempts:
        raise ArchiveError(f"Brak narzędzia do rozpakowania {fmt.upper()} (7zz/bsdtar/unrar).")
    raise ArchiveError("; ".join(errors))


def _sanitize_tree(dest: str) -> None:
    """Remove symlinks and anything that escaped the destination (defence in depth)."""
    for root, dirs, files in os.walk(dest, topdown=True, followlinks=False):
        for name in list(dirs) + files:
            p = os.path.join(root, name)
            if os.path.islink(p) or not _is_within(dest, p):
                try:
                    if os.path.isdir(p) and not os.path.islink(p):
                        shutil.rmtree(p)
                    else:
                        os.unlink(p)
                except OSError:
                    pass
                if name in dirs:
                    dirs.remove(name)


def extract(path: str, dest: str) -> list[str]:
    """Extract `path` into `dest`. Returns sorted posix-style relative file paths."""
    os.makedirs(dest, exist_ok=True)
    fmt = detect_format(path)
    try:
        if fmt == "zip":
            _extract_zip(path, dest)
        elif fmt == "7z":
            if not _extract_py7zr(path, dest):
                _extract_external(path, dest, fmt)
        else:
            _extract_external(path, dest, fmt)
    except (zipfile.BadZipFile, OSError) as e:
        raise ArchiveError(f"Uszkodzone archiwum: {e}") from e
    _sanitize_tree(dest)
    return list_files(dest)


def list_files(root: str) -> list[str]:
    out = []
    for r, _dirs, files in os.walk(root):
        for f in files:
            out.append(os.path.relpath(os.path.join(r, f), root).replace(os.sep, "/"))
    return sorted(out)
