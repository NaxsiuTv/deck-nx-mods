"""Paths and persistent settings (XDG layout, ~/.config and ~/.local/share)."""
from __future__ import annotations

import json
import os
import shutil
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
LOG_DIR = os.path.join(DATA_DIR, "logs")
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
              INSTALLED_DIR, NXM_QUEUE_DIR, THUMB_CACHE_DIR, LOG_DIR):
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


def backup_settings() -> None:
    """Copy settings.json to settings.json.bak (only when the current file is valid JSON)."""
    if isinstance(read_json(SETTINGS_FILE, None), dict):
        try:
            shutil.copy2(SETTINGS_FILE, SETTINGS_FILE + ".bak")
        except OSError:
            pass


LANGUAGES = ["", "English", "Polish", "German", "French", "Spanish", "Russian", "Italian",
             "Portuguese", "Chinese", "Japanese", "Korean"]
BANDWIDTH_STEPS_KB = [0, 512, 1024, 2048, 5120, 10240, 20480]
DISK_SAFETY_STEPS_GB = [0, 1, 2, 5, 10, 20]
DOWNLOAD_AHEAD_STEPS = [1, 2, 3, 5]
TOUCH_SPEEDS = [0.75, 1.0, 1.5, 2.0]
ADULT_MODES = ["hide", "profile", "show"]
AFTER_BROWSER_MODES = ["close", "focus", "stay"]      # what happens to the windows once a browser download is caught
DEFAULT_REPO = "NaxsiuTv/deck-nx-mods"
DEFAULT_HIDDEN_APPIDS = ("230410", "1085660", "1172470", "578080", "730", "570", "359550", "2073850", "2767030")


@dataclass
class Settings:
    api_key: str = ""
    adult_mode: str = "hide"                 # hide | profile (follow Nexus account) | show
    after_browser: str = "close"             # close (browser) | focus (switch to the app) | stay (in the browser)
    nexus_adult: bool | None = None          # "Adult content" preference fetched from the Nexus profile
    keep_archives: bool = True
    downloads_dir: str = ""
    nexus_user: str = ""
    nexus_premium: bool = False
    extra_library_paths: list = field(default_factory=list)
    parallel_downloads: int = 2
    unpack_ahead: bool = True
    download_ahead: int = 2                  # archives that may wait for unpacking before new downloads start
    touch_speed: float = 1.0                 # touch-scroll multiplier
    show_hints: bool = True                  # button hints in the footer
    show_all_games: bool = False             # list the whole built-in catalog, not only installed games
    mod_language: str = ""                   # "" = any
    bandwidth_kb: int = 0                    # 0 = unlimited (KiB/s)
    min_free_gb: int = 2                     # Disk Safety
    github_token: str = ""                   # optional, needed only for private release repos
    hidden_games: list = field(default_factory=lambda: [f"steam:{a}" for a in DEFAULT_HIDDEN_APPIDS])
    show_unlisted_apps: bool = False         # list Steam apps that have no Nexus Mods page
    update_repo: str = DEFAULT_REPO

    @property
    def show_adult(self) -> bool:
        if self.adult_mode == "show":
            return True
        if self.adult_mode == "profile":
            return bool(self.nexus_adult)
        return False

    @property
    def downloads(self) -> str:
        return self.downloads_dir or DEFAULT_DOWNLOADS_DIR

    @classmethod
    def load(cls) -> "Settings":
        raw = read_json(SETTINGS_FILE, None)
        if not isinstance(raw, dict):                       # missing/corrupt -> fall back to the last backup
            raw = read_json(SETTINGS_FILE + ".bak", {})
        s = cls()
        if isinstance(raw, dict):
            if raw.get("show_adult") is True and "adult_mode" not in raw:   # v0.1 migration
                raw["adult_mode"] = "show"
            for k, v in raw.items():
                if k in cls.__dataclass_fields__:
                    setattr(s, k, v)
        s.parallel_downloads = max(1, min(4, int(s.parallel_downloads or 1)))
        if s.download_ahead not in DOWNLOAD_AHEAD_STEPS:
            s.download_ahead = 2
        if s.touch_speed not in TOUCH_SPEEDS:
            s.touch_speed = 1.0
        if s.adult_mode not in ADULT_MODES:
            s.adult_mode = "hide"
        if s.after_browser not in AFTER_BROWSER_MODES:
            s.after_browser = "close"
        return s

    def save(self) -> None:
        # Contains the personal API key / token -> keep it readable only by the user.
        backup_settings()
        atomic_write_json(SETTINGS_FILE, asdict(self), private=True)
