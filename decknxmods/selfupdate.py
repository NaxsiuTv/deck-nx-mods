"""In-app self-updater: download the latest release, verify its SHA-256, swap the app folder, restart.

Only the application folder (``~/.local/share/DeckNxMods/app``) is ever replaced. User data lives elsewhere
(``~/.config/DeckNxMods`` and ``~/.local/share/DeckNxMods/installed``) and is never touched.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

import requests

from . import config, log

USER_FILES = {"settings.json", "games.json", "queue.json"}      # never copied over, even if a package held them
EXE = "DeckNxMods"


class UpdateError(Exception):
    pass


def app_dir() -> str | None:
    """The installed (PyInstaller) app folder, or None when running from source."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return None


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_sha_text(text: str, filename: str | None = None) -> str:
    """First 64-hex digest of a `sha256sum` style file (the line for `filename` if several)."""
    found = ""
    for line in text.splitlines():
        m = re.match(r"^\s*([0-9a-fA-F]{64})\b\s*\*?(.*)$", line)
        if not m:
            continue
        if filename and m.group(2).strip() and os.path.basename(m.group(2).strip()) == filename:
            return m.group(1).lower()
        found = found or m.group(1).lower()
    if not found:
        raise UpdateError("The checksum file is empty or malformed.")
    return found


def verify(path: str, expected: str) -> None:
    got = sha256_of(path)
    if got != expected.lower():
        raise UpdateError("The download is corrupted (SHA-256 does not match). Nothing was installed.")


def _safe_extract(tar_path: str, dest: str) -> None:
    with tarfile.open(tar_path, "r:*") as t:
        root = os.path.abspath(dest)
        for m in t.getmembers():
            target = os.path.abspath(os.path.join(dest, m.name))
            if os.path.commonpath([root, target]) != root:
                raise UpdateError(f"Unsafe path in the package: {m.name}")
            if m.islnk() or (m.issym() and os.path.isabs(m.linkname)):
                raise UpdateError(f"Unsafe link in the package: {m.name}")
        try:
            t.extractall(dest, filter="data")
        except TypeError:                                   # Python without extraction filters
            t.extractall(dest)


def find_payload(extracted: str) -> str:
    """The folder holding the DeckNxMods executable and its ``_internal/``.

    Release tarballs nest it two levels deep (``DeckNxMods-<ver>-steamos-x86_64/DeckNxMods/``); both wrapper
    levels are stripped. The shallowest folder containing the executable wins, preferring one with ``_internal``.
    """
    best = None                                     # (score, depth, path)
    for root, dirs, files in os.walk(extracted):
        if EXE not in files:
            continue
        depth = os.path.relpath(root, extracted).count(os.sep)
        key = (0 if "_internal" in dirs else 1, depth)
        if best is None or key < best[0]:
            best = (key, root)
    if best:
        return best[1]
    raise UpdateError("The package does not contain the DeckNxMods application folder.")


def install_payload(payload: str, target: str) -> None:
    """Replace `target` with `payload` atomically (rename dance with rollback). User files are skipped."""
    target = os.path.abspath(target)
    forbidden = [config.CONFIG_DIR, config.INSTALLED_DIR, os.path.expanduser("~")]
    if any(os.path.abspath(f) == target or os.path.abspath(f).startswith(target + os.sep) for f in forbidden):
        raise UpdateError("Refusing to update: the app folder overlaps your data folders.")
    new, old = target + ".new", target + ".old"
    shutil.rmtree(new, ignore_errors=True)
    shutil.rmtree(old, ignore_errors=True)
    shutil.copytree(payload, new, ignore=lambda d, names: [n for n in names if n in USER_FILES],
                    symlinks=True)
    exe = os.path.join(new, EXE)
    if not os.path.isfile(exe):
        shutil.rmtree(new, ignore_errors=True)
        raise UpdateError("The new package is incomplete.")
    os.chmod(exe, 0o755)
    seven = os.path.join(new, "bin", "7zz")
    if os.path.isfile(seven):
        os.chmod(seven, 0o755)
    carried = [n for n in USER_FILES if os.path.exists(os.path.join(target, n))]
    for n in carried:                                       # anything user-made that lived in the app folder
        shutil.copy2(os.path.join(target, n), os.path.join(new, n))
    os.rename(target, old)
    try:
        os.rename(new, target)
    except OSError:
        os.rename(old, target)                              # roll back
        raise
    shutil.rmtree(old, ignore_errors=True)


def download(asset: dict, dest: str, token: str = "", progress=None) -> str:
    h = {"Accept": "application/octet-stream", "User-Agent": "DeckNxMods"}
    if asset.get("web"):                                    # public github.com/.../releases/download/... URL
        h = {"User-Agent": "DeckNxMods"}
    elif token:
        h["Authorization"] = f"Bearer {token}"
    with requests.get(asset["url"], headers=h, stream=True, timeout=30) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or asset.get("size") or 0)
        done = 0
        with open(dest, "wb") as fh:
            for chunk in r.iter_content(256 * 1024):
                fh.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    return dest


def refresh_branding(target: str, timeout: float = 45) -> bool:
    """Run the NEW app once (`--refresh-steam-art`) so the Steam library artwork and the menu icon match the new
    version - the running process still holds the old files, the new executable has the new artwork and logic.

    Best effort by design: no Steam, no shortcut yet, a missing executable, a crash or a timeout are logged and
    swallowed; an update must never fail or hang because of artwork."""
    exe = os.path.join(target, EXE)
    try:
        env = dict(config.clean_env(), SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
        r = subprocess.run([exe, "--refresh-steam-art"], env=env, cwd=target, timeout=timeout,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        if r.returncode != 0:
            log.warning("Artwork refresh exited with %s: %s", r.returncode, (r.stdout or "").strip()[-300:])
            return False
        log.info("Artwork refresh: %s", (r.stdout or "").strip()[-200:])
        return True
    except Exception as e:  # noqa: BLE001 - includes OSError, TimeoutExpired
        log.warning("Artwork refresh skipped: %s", e)
        return False


def perform(info: dict, token: str = "", target: str | None = None, progress=None) -> str:
    """Download + verify + install the release described by updates.check_app_update(). Returns the app folder."""
    target = target or app_dir()
    if not target:
        raise UpdateError("Self-update only works in the installed SteamOS build.")
    asset, sha_asset = info.get("asset"), info.get("sha_asset")
    if not asset or not sha_asset:
        raise UpdateError("This release has no package with a .sha256 file - it cannot be verified.")
    config.backup_settings()                                # settings.json.bak before anything is replaced
    work = tempfile.mkdtemp(prefix="update-", dir=config.DATA_DIR if os.path.isdir(config.DATA_DIR) else None)
    try:
        tar_path = download(asset, os.path.join(work, asset["name"]), token, progress)
        sha_path = download(sha_asset, os.path.join(work, "pkg.sha256"), token)
        expected = parse_sha_text(open(sha_path, encoding="utf-8", errors="replace").read(), asset["name"])
        verify(tar_path, expected)
        ex = os.path.join(work, "x")
        os.makedirs(ex)
        _safe_extract(tar_path, ex)
        install_payload(find_payload(ex), target)
        log.info("Updated the app folder %s to %s", target, info.get("latest"))
        refresh_branding(target)                            # Steam grid artwork + menu icon, never blocks the update
        return target
    finally:
        shutil.rmtree(work, ignore_errors=True)


def restart_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [os.path.abspath(sys.executable)] + sys.argv[1:]
    return [sys.executable] + sys.argv
