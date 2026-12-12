"""Steam's native on-screen keyboard (Steam Deck Gaming Mode).

The keyboard is opened with the `steam://open/keyboard` URL. Steam then feeds the typed characters
to the focused game window as ordinary SDL text / key events (`TEXTINPUT`, `KEYDOWN`), so the
app only has to listen for those - the same code path that a physical keyboard uses in Desktop Mode.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time

from . import config, log

OPEN_URL = "steam://open/keyboard"
CLOSE_URL = "steam://close/keyboard"
_last_call = 0.0


def gaming_mode() -> bool:
    """True when running under Steam's Gaming Mode (gamescope session)."""
    env = os.environ
    if env.get("SteamGamepadUI") == "1" or env.get("GAMESCOPE_WAYLAND_DISPLAY"):
        return True
    return "gamescope" in env.get("XDG_CURRENT_DESKTOP", "").lower()


def available() -> bool:
    return bool(shutil.which("steam") or shutil.which("xdg-open"))


def command(url: str) -> list[str]:
    """Command line that asks the running Steam client to handle `url`."""
    if shutil.which("steam"):
        return ["steam", "-ifrunning", url]
    return ["xdg-open", url]


def _run(url: str) -> bool:
    global _last_call
    now = time.monotonic()
    if now - _last_call < 0.6:                 # debounce double taps
        return True
    _last_call = now
    try:
        subprocess.Popen(command(url), env=config.clean_env(), stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError as e:
        log.warning("Could not open the Steam keyboard: %s", e)
        return False


def open_keyboard() -> bool:
    return _run(OPEN_URL)


def close_keyboard() -> bool:
    global _last_call
    _last_call = 0.0
    return _run(CLOSE_URL)
