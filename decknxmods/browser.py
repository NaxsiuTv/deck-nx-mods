"""Open a web page in a real, full browser window.

Inside Gaming Mode ``steam://openurl`` only gives Steam's cut-down overlay browser, which cannot do the Nexus Mods
"Mod Manager Download" hand-off. A normal browser (Flatpak or system) opens as its own Gamescope window instead.
Order: Firefox, Chrome, Brave, Edge (Flatpak first, then the system binary), and ``xdg-open`` as the last resort.
"""
from __future__ import annotations

import os
import shutil
import subprocess

from . import config, log

# (Flatpak application id, system executables to try)
BROWSERS = (
    ("org.mozilla.firefox", ("firefox",)),
    ("com.google.Chrome", ("google-chrome-stable", "google-chrome")),
    ("com.brave.Browser", ("brave-browser", "brave")),
    ("com.microsoft.Edge", ("microsoft-edge-stable", "microsoft-edge")),
)
EXTRA_SYSTEM = ("chromium", "chromium-browser")


def flatpak_installed(app_id: str) -> bool:
    if not shutil.which("flatpak"):
        return False
    home = os.path.expanduser("~")
    return any(os.path.isdir(os.path.join(base, "app", app_id))
               for base in ("/var/lib/flatpak", os.path.join(home, ".local/share/flatpak")))


def browser_command(url: str) -> tuple[list[str], str]:
    """(argv, human name) of the best browser to open ``url`` with."""
    for app_id, binaries in BROWSERS:
        if flatpak_installed(app_id):
            return ["flatpak", "run", app_id, url], app_id
    for _app_id, binaries in BROWSERS:
        for b in binaries:
            if shutil.which(b):
                return [b, url], b
    for b in EXTRA_SYSTEM:
        if shutil.which(b):
            return [b, url], b
    return ["xdg-open", url], "xdg-open"


def _env() -> dict:
    env = config.clean_env()
    for var in ("LD_PRELOAD", "SteamAppId", "SteamGameId", "SteamOverlayGameId", "STEAM_COMPAT_APP_ID"):
        env.pop(var, None)           # a browser started from a Steam game must not load the overlay into itself
    return env


def open_external(url: str) -> str:
    """Start the browser (detached) and return its name. Raises ValueError for non-web URLs, OSError when nothing
    could be started."""
    if not url.lower().startswith(("https://", "http://")):
        raise ValueError("Only http(s) links can be opened")
    argv, name = browser_command(url)
    try:
        subprocess.Popen(argv, env=_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        if argv[0] == "xdg-open":
            raise
        log.warning("Browser %s failed (%s), falling back to xdg-open", name, e)
        subprocess.Popen(["xdg-open", url], env=_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        name = "xdg-open"
    log.info("Opened %s with %s", url.split("?")[0], name)
    return name
