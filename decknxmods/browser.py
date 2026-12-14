"""Open a web page in a real, full browser window.

Inside Gaming Mode ``steam://openurl`` only gives Steam's cut-down overlay browser, which cannot do the Nexus Mods
"Mod Manager Download" hand-off. A normal browser (Flatpak or system) opens as its own Gamescope window instead.
Order: Firefox, Chrome, Brave, Edge (Flatpak first, then the system binary), and ``xdg-open`` as the last resort.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time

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


FIREFOX = {"org.mozilla.firefox", "firefox"}
CHROMIUM_IDS = {"com.google.Chrome", "com.brave.Browser", "com.microsoft.Edge"}
CHROMIUM_BINS = {"google-chrome-stable", "google-chrome", "brave-browser", "brave", "microsoft-edge-stable",
                 "microsoft-edge", "chromium", "chromium-browser"}
# X11 WM_CLASS names to look for when bringing the window to the front
WINDOW_CLASSES = {
    "org.mozilla.firefox": ("firefox", "Navigator"), "firefox": ("firefox", "Navigator"),
    "com.google.Chrome": ("Google-chrome", "google-chrome"), "google-chrome-stable": ("Google-chrome", "google-chrome"),
    "google-chrome": ("Google-chrome", "google-chrome"),
    "com.brave.Browser": ("Brave-browser", "brave-browser"), "brave-browser": ("Brave-browser", "brave-browser"),
    "brave": ("Brave-browser", "brave-browser"),
    "com.microsoft.Edge": ("Microsoft-edge", "microsoft-edge"), "microsoft-edge-stable": ("Microsoft-edge", "microsoft-edge"),
    "microsoft-edge": ("Microsoft-edge", "microsoft-edge"),
    "chromium": ("Chromium", "chromium"), "chromium-browser": ("Chromium", "chromium-browser"),
}
TOUCH_FLAG = "--touch-events=enabled"          # Chromium: a finger scrolls the page instead of acting as a mouse
FIREFOX_TOUCH_ENV = "MOZ_USE_XINPUT2"          # Firefox: native touch scrolling / pinch zoom


def is_firefox(name: str) -> bool:
    return name in FIREFOX


def is_chromium(name: str) -> bool:
    return name in CHROMIUM_IDS or name in CHROMIUM_BINS


def browser_command(url: str) -> tuple[list[str], str]:
    """(argv, name) of the best browser to open ``url`` with, including the flags that make touch scroll the page."""
    for app_id, binaries in BROWSERS:
        if flatpak_installed(app_id):
            argv = ["flatpak", "run"]
            if is_firefox(app_id):
                argv.append(f"--env={FIREFOX_TOUCH_ENV}=1")
            argv.append(app_id)
            if is_chromium(app_id):
                argv.append(TOUCH_FLAG)
            return argv + [url], app_id
    for _app_id, binaries in BROWSERS:
        for b in binaries:
            if shutil.which(b):
                return [b] + ([TOUCH_FLAG] if is_chromium(b) else []) + [url], b
    for b in EXTRA_SYSTEM:
        if shutil.which(b):
            return [b, TOUCH_FLAG, url], b
    return ["xdg-open", url], "xdg-open"


def _env(name: str = "") -> dict:
    env = config.clean_env()
    for var in ("LD_PRELOAD", "SteamAppId", "SteamGameId", "SteamOverlayGameId", "STEAM_COMPAT_APP_ID"):
        env.pop(var, None)           # a browser started from a Steam game must not load the overlay into itself
    if is_firefox(name):
        env[FIREFOX_TOUCH_ENV] = "1"
    return env


# ------------------------------------------------------------ bring the window to the front
def _x11_op(op: str, classes=(), window: int | None = None) -> bool:
    """X11 request through ctypes + libX11 (no helper tools needed). ``op``: "activate" (_NET_ACTIVE_WINDOW + raise),
    "close" (_NET_CLOSE_WINDOW, polite) or "exists". The target is ``window`` or the newest top-level window whose
    WM_CLASS matches ``classes``."""
    import ctypes
    import ctypes.util
    lib = ctypes.util.find_library("X11")
    if not lib:
        return False
    x = ctypes.CDLL(lib)
    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x.XDefaultRootWindow.restype = ctypes.c_ulong
    x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x.XInternAtom.restype = ctypes.c_ulong
    x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x.XQueryTree.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                             ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
                             ctypes.POINTER(ctypes.c_uint)]
    x.XFree.argtypes = [ctypes.c_void_p]
    x.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.c_void_p]
    x.XFlush.argtypes = [ctypes.c_void_p]
    x.XRaiseWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    x.XCloseDisplay.argtypes = [ctypes.c_void_p]

    class ClassHint(ctypes.Structure):
        _fields_ = [("res_name", ctypes.c_char_p), ("res_class", ctypes.c_char_p)]

    class ClientMessage(ctypes.Structure):
        _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                    ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("message_type", ctypes.c_ulong),
                    ("format", ctypes.c_int), ("data", ctypes.c_long * 5)]

    x.XGetClassHint.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ClassHint)]
    wanted = {c.lower() for c in classes}
    dpy = x.XOpenDisplay(None)
    if not dpy:
        return False
    try:
        root = x.XDefaultRootWindow(dpy)

        def find(win: int, depth: int):
            r, p, kids, n = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.POINTER(ctypes.c_ulong)(), ctypes.c_uint()
            if not x.XQueryTree(dpy, win, ctypes.byref(r), ctypes.byref(p), ctypes.byref(kids), ctypes.byref(n)):
                return None
            try:
                children = [kids[i] for i in range(n.value)]
            finally:
                if kids:
                    x.XFree(kids)
            for w in reversed(children):                      # newest windows last in the list
                hint = ClassHint()
                if x.XGetClassHint(dpy, w, ctypes.byref(hint)):
                    names = {(hint.res_name or b"").decode("latin-1").lower(),
                             (hint.res_class or b"").decode("latin-1").lower()}
                    if names & wanted:
                        return w
                if depth > 0:
                    found = find(w, depth - 1)
                    if found:
                        return found
            return None

        target = window or find(root, 1)
        if not target:
            return False
        if op == "exists":
            return True
        ev = ClientMessage()
        ev.type, ev.send_event, ev.display, ev.window = 33, 1, dpy, target              # 33 = ClientMessage
        ev.format = 32
        if op == "close":
            ev.message_type = x.XInternAtom(dpy, b"_NET_CLOSE_WINDOW", 0)
            ev.data[0], ev.data[1] = 0, 2                                               # CurrentTime, source: pager
        else:
            ev.message_type = x.XInternAtom(dpy, b"_NET_ACTIVE_WINDOW", 0)
            ev.data[0] = 2                                                              # source: pager
        x.XSendEvent(dpy, root, 0, (1 << 20) | (1 << 19), ctypes.byref(ev))             # SubstructureRedirect|Notify
        if op == "activate":
            x.XRaiseWindow(dpy, target)
        x.XFlush(dpy)
        return True
    finally:
        x.XCloseDisplay(dpy)


def _x11_activate(classes, window: int | None = None) -> bool:
    return _x11_op("activate", classes, window)


def activate_window(name: str, tries: int = 12, delay: float = 0.7, sleep=time.sleep, run=subprocess.run,
                    which=shutil.which, x11=_x11_activate) -> bool:
    """Bring the browser's window to the foreground (Gamescope keeps focus on DeckNxMods when the browser was already
    running). Retries while a freshly started browser is still opening its window. Tools tried per attempt:
    xdotool, wmctrl, then a raw X11 _NET_ACTIVE_WINDOW message."""
    classes = WINDOW_CLASSES.get(name)
    if not classes:
        return False
    env = _env()
    for attempt in range(max(1, tries)):
        for cls in classes:
            for cmd in (["xdotool", "search", "--onlyvisible", "--class", cls, "windowactivate"],
                        ["wmctrl", "-xa", cls]):
                if not which(cmd[0]):
                    continue
                try:
                    if run(cmd, env=env, timeout=5, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL).returncode == 0:
                        log.info("Browser window activated (%s)", cmd[0])
                        return True
                except (OSError, subprocess.SubprocessError):
                    continue
        try:
            if x11(classes):
                log.info("Browser window activated (X11)")
                return True
        except Exception as e:  # noqa: BLE001 - no X server, odd libX11...: best effort only
            log.info("X11 activation unavailable: %s", e)
        if attempt + 1 < tries:
            sleep(delay)
    log.info("Could not bring the browser window to the front")
    return False


def _activate_async(name: str) -> None:
    threading.Thread(target=activate_window, args=(name,), daemon=True).start()


class Launch:
    """The browser DeckNxMods opened last. ``we_started``: no window of that browser existed before, so closing it
    later cannot take the user's own tabs with it."""

    def __init__(self, name: str, we_started: bool, proc=None):
        self.name, self.we_started, self.proc = name, we_started, proc
        self.at = time.time()


_last: Launch | None = None


def last_launch() -> Launch | None:
    return _last


def window_exists(name: str, run=subprocess.run, which=shutil.which, x11=_x11_op) -> bool | None:
    """Is a window of this browser open? None when it cannot be told (no tools and no X server)."""
    classes = WINDOW_CLASSES.get(name)
    if not classes:
        return None
    known = False
    for cls in classes:
        for cmd in (["xdotool", "search", "--class", cls], ["wmctrl", "-lx"]):
            if not which(cmd[0]):
                continue
            try:
                r = run(cmd, env=_env(), timeout=5, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL, text=True)
            except (OSError, subprocess.SubprocessError):
                continue
            known = True
            if cmd[0] == "xdotool" and r.returncode == 0 and (r.stdout or "").strip():
                return True
            if cmd[0] == "wmctrl" and any(cls.lower() in ln.lower() for ln in (r.stdout or "").splitlines()):
                return True
    try:
        if x11("exists", classes):
            return True
        known = known or bool(os.environ.get("DISPLAY"))
    except Exception:  # noqa: BLE001
        pass
    return False if known else None


def close_launched(run=subprocess.run, which=shutil.which, x11=_x11_op) -> bool:
    """Close the browser DeckNxMods started (never one that was already running): a polite window close first
    (xdotool, wmctrl, X11 _NET_CLOSE_WINDOW), then ending the process. Returns True when something was closed."""
    global _last
    launch = _last
    if launch is None or not launch.we_started:
        return False
    _last = None
    classes = WINDOW_CLASSES.get(launch.name, ())
    done = False
    for cls in classes:
        for cmd in (["xdotool", "search", "--onlyvisible", "--class", cls, "windowquit"], ["wmctrl", "-x", "-c", cls]):
            if not which(cmd[0]):
                continue
            try:
                if run(cmd, env=_env(), timeout=5, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL).returncode == 0:
                    done = True
                    break
            except (OSError, subprocess.SubprocessError):
                continue
        if done:
            break
    if not done:
        try:
            done = bool(x11("close", classes))
        except Exception as e:  # noqa: BLE001
            log.info("X11 close unavailable: %s", e)
    if not done:                                         # last resort: end the browser process
        try:
            if "." in launch.name and which("flatpak"):
                done = run(["flatpak", "kill", launch.name], env=_env(), timeout=10, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
            elif launch.proc is not None and launch.proc.poll() is None:
                launch.proc.terminate()
                done = True
        except (OSError, subprocess.SubprocessError) as e:
            log.info("Could not end the browser: %s", e)
    log.info("Browser closed after the download: %s", done)
    return done


def raise_window(window: int | None, tries: int = 3, delay: float = 0.5, sleep=time.sleep, run=subprocess.run,
                 which=shutil.which, x11=_x11_op) -> bool:
    """Bring the DeckNxMods window (X11 id from SDL) back to the front."""
    if not window:
        return False
    for attempt in range(max(1, tries)):
        for cmd in (["xdotool", "windowactivate", str(window)], ["wmctrl", "-i", "-a", hex(window)]):
            if not which(cmd[0]):
                continue
            try:
                if run(cmd, env=_env(), timeout=5, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL).returncode == 0:
                    return True
            except (OSError, subprocess.SubprocessError):
                continue
        try:
            if x11("activate", (), window):
                return True
        except Exception as e:  # noqa: BLE001
            log.info("X11 raise unavailable: %s", e)
        if attempt + 1 < tries:
            sleep(delay)
    return False


AFTER_MODES = ("close", "focus", "stay")
LAUNCH_VALID_SECONDS = 1800          # a download caught much later is not "the one we opened the browser for"


def after_download(mode: str, own_window: int | None) -> list[str]:
    """What to do with the windows once a download was caught: ``close`` the browser DeckNxMods started and return
    to the app, ``focus`` the app only, ``stay`` in the browser. Returns the actions performed. Only acts when a
    browser was opened by DeckNxMods (``last_launch()``)."""
    mode = mode if mode in AFTER_MODES else "close"
    if mode == "stay" or _last is None or time.time() - _last.at > LAUNCH_VALID_SECONDS:
        return []
    done: list[str] = []
    if mode == "close" and close_launched():
        done.append("close")
        time.sleep(0.6)                                  # let the window go away before taking the focus back
    if raise_window(own_window):
        done.append("focus")
    return done


def open_external(url: str) -> str:
    """Start the browser (detached) and return its name. Raises ValueError for non-web URLs, OSError when nothing
    could be started."""
    if not url.lower().startswith(("https://", "http://")):
        raise ValueError("Only http(s) links can be opened")
    global _last
    argv, name = browser_command(url)
    prev = _last
    running = window_exists(name)               # True / False / None (cannot tell)
    ours = (running is False) or bool(prev and prev.we_started and prev.name == name and running)
    proc = None
    try:
        proc = subprocess.Popen(argv, env=_env(name), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        if argv[0] == "xdg-open":
            raise
        log.warning("Browser %s failed (%s), falling back to xdg-open", name, e)
        proc = subprocess.Popen(["xdg-open", url], env=_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        name = "xdg-open"
        ours = False
    _last = Launch(name, ours and name in WINDOW_CLASSES, proc)
    log.info("Opened %s with %s (started by DeckNxMods: %s)", url.split("?")[0], name, _last.we_started)
    _activate_async(name)                       # an already running browser only adds a tab: raise its window
    return name
