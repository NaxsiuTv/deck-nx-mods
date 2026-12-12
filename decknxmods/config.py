"""Paths and persistent settings (XDG layout, ~/.config and ~/.local/share)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import asdict, dataclass, field

from . import APP_NAME


def _xdg(var: str, fallback: str) -> str:
    value = os.environ.get(var)
    if value and os.path.isabs(value):
        return value
    return os.path.expanduser(fallback)


CONFIG_DIR = os.path.join(_xdg("XDG_CONFIG_HOME", "~/.config"), APP_NAME)
DATA_DIR = os.path.join(_xdg("XDG_DATA_HOME", "~/.local/share"), APP_NAME)
CACHE_DIR = os.path.join(_xdg("XDG_CACHE_HOME", "~/.cache"), APP_NAME)

SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")
USER_GAMES_FILE = os.path.join(CONFIG_DIR, "games.json")
DEFAULT_DOWNLOADS_DIR = os.path.join(DATA_DIR, "downloads")
STAGING_DIR = os.path.join(DATA_DIR, "staging")
BACKUP_DIR = os.path.join(DATA_DIR, "backups")
INSTALLED_DIR = os.path.join(DATA_DIR, "installed")
NXM_QUEUE_DIR = os.path.join(DATA_DIR, "nxm_queue")
THUMB_CACHE_DIR = os.path.join(CACHE_DIR, "images")


def package_dir() -> str:
    return os.path.dirname(os.path.abspath(__file__))


def data_path(*parts: str) -> str:
    return os.path.join(package_dir(), "data", *parts)


def app_root() -> str:
    """Directory containing the executable (frozen) or the repository root."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(package_dir())


def clean_env() -> dict:
    """Environment for child processes: undo PyInstaller's LD_LIBRARY_PATH override."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if orig is not None:
            env["LD_LIBRARY_PATH"] = orig
        else:
            env.pop("LD_LIBRARY_PATH", None)
    return env


def ensure_dirs() -> None:
    for d in (CONFIG_DIR, DATA_DIR, CACHE_DIR, STAGING_DIR, BACKUP_DIR,
              INSTALLED_DIR, NXM_QUEUE_DIR, THUMB_CACHE_DIR):
        os.makedirs(d, exist_ok=True)


def atomic_write_json(path: str, data, private: bool = False) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
        if private:
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: str, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


@dataclass
class Settings:
    api_key: str = ""
    show_adult: bool = False
    keep_archives: bool = True
    downloads_dir: str = ""
    nexus_user: str = ""
    nexus_premium: bool = False
    extra_library_paths: list = field(default_factory=list)

    @property
    def downloads(self) -> str:
        return self.downloads_dir or DEFAULT_DOWNLOADS_DIR

    @classmethod
    def load(cls) -> "Settings":
        raw = read_json(SETTINGS_FILE, {})
        s = cls()
        if isinstance(raw, dict):
            for k, v in raw.items():
                if hasattr(s, k):
                    setattr(s, k, v)
        return s

    def save(self) -> None:
        # Contains the personal API key -> keep it readable only by the user.
        atomic_write_json(SETTINGS_FILE, asdict(self), private=True)
