"""Register DeckNxMods as the handler of nxm:// links (Nexus "Mod Manager Download")."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

from . import config

DESKTOP_NAME = "decknxmods.desktop"
MIME = "x-scheme-handler/nxm"


def apps_dir() -> str:
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "applications")


def exec_path() -> str:
    return os.path.abspath(sys.executable) if getattr(sys, "frozen", False) else os.path.abspath(sys.argv[0])


def desktop_entry(exe: str) -> str:
    return "\n".join([
        "[Desktop Entry]", "Type=Application", "Name=DeckNxMods", "GenericName=Nexus Mods Manager",
        "Comment=Nexus Mods manager for Steam Deck", f'Exec="{exe}" --nxm %u', f"Path={os.path.dirname(exe)}",
        "Icon=decknxmods", "Terminal=false", "Categories=Game;Utility;",
        "MimeType=x-scheme-handler/nxm;x-scheme-handler/nxm-protocol;", "StartupNotify=false", ""])


def register(exe: str | None = None) -> str:
    """Write the .desktop file and make it the default nxm:// handler. Returns the .desktop path."""
    exe = exe or exec_path()
    os.makedirs(apps_dir(), exist_ok=True)
    path = os.path.join(apps_dir(), DESKTOP_NAME)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(desktop_entry(exe))
    env = config.clean_env()
    for cmd in (["update-desktop-database", apps_dir()],
                ["xdg-mime", "default", DESKTOP_NAME, MIME],
                ["xdg-mime", "default", DESKTOP_NAME, "x-scheme-handler/nxm-protocol"]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, env=env, timeout=15, capture_output=True)
            except (OSError, subprocess.SubprocessError):
                pass
    return path


def desktop_matches(exe: str) -> bool:
    """The installed .desktop file exists and starts THIS executable."""
    try:
        with open(os.path.join(apps_dir(), DESKTOP_NAME), encoding="utf-8") as fh:
            return f'Exec="{exe}" --nxm %u' in fh.read()
    except OSError:
        return False


def ensure_registered(exe: str | None = None) -> bool:
    """Startup check (also in Gaming Mode): (re)register unless the .desktop file points at this executable and
    xdg-mime already maps nxm:// to it. Returns True when it had to register."""
    exe = exe or exec_path()
    if desktop_matches(exe) and is_registered():
        return False
    register(exe)
    return True


def is_registered() -> bool:
    if not shutil.which("xdg-mime"):
        return os.path.isfile(os.path.join(apps_dir(), DESKTOP_NAME))
    try:
        out = subprocess.run(["xdg-mime", "query", "default", MIME], env=config.clean_env(), timeout=10,
                             capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return False
    return out == DESKTOP_NAME
