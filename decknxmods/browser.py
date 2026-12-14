"""Open a web page in a real, full browser window.

Inside Gaming Mode ``steam://openurl`` only gives Steam's cut-down overlay browser, which cannot do the Nexus Mods
"Mod Manager Download" hand-off. A normal browser (Flatpak or system) opens as its own Gamescope window instead.
Order: Firefox, Chrome, Brave, Edge (Flatpak first, then the system binary), and ``xdg-open`` as the last resort.
"""
from __future__ import annotations

import json
import os
import re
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


FIREFOX_WAYLAND_ENV = "MOZ_ENABLE_WAYLAND"
WAYLAND_FLAGS = ("--ozone-platform=wayland", "--enable-features=UseOzonePlatform")   # Chromium family
NEW_WINDOW = "--new-window"                    # Firefox: open the mod page in its own window, not as an extra tab


def _gamescope_running() -> bool:
    try:
        for pid in os.listdir("/proc"):
            if pid.isdigit():
                try:
                    with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as fh:
                        if fh.read().strip().startswith("gamescope"):
                            return True
                except OSError:
                    continue
    except OSError:
        pass
    return False


def is_wayland(environ=None, gamescope=None) -> bool:
    """Gaming Mode (Gamescope) turns touch into emulated mouse clicks for X11 / XWayland windows; only native Wayland
    windows get real touch gestures. True for a Wayland session (``WAYLAND_DISPLAY`` / ``XDG_SESSION_TYPE``) or a
    running ``gamescope``."""
    env = os.environ if environ is None else environ
    if env.get("WAYLAND_DISPLAY") or (env.get("XDG_SESSION_TYPE") or "").lower() == "wayland":
        return True
    return bool(_gamescope_running() if gamescope is None else gamescope())


def _flags(name: str, wayland: bool) -> tuple[list[str], list[str]]:
    """(flatpak --env options, flags after the program name) that make touch scroll the page in ``name``."""
    env_opts: list[str] = []
    flags: list[str] = []
    if is_firefox(name):
        env_opts.append(f"--env={FIREFOX_TOUCH_ENV}=1")
        if wayland:
            env_opts.append(f"--env={FIREFOX_WAYLAND_ENV}=1")
            flags.append(NEW_WINDOW)
    elif is_chromium(name):
        if wayland:
            flags.extend(WAYLAND_FLAGS)
        flags.append(TOUCH_FLAG)
    return env_opts, flags


def browser_command(url: str, wayland: bool | None = None) -> tuple[list[str], str]:
    """(argv, name) of the best browser to open ``url`` with, including the flags that make touch scroll the page
    (native Wayland mode inside Gaming Mode)."""
    wl = is_wayland() if wayland is None else wayland
    for app_id, binaries in BROWSERS:
        if flatpak_installed(app_id):
            env_opts, flags = _flags(app_id, wl)
            return ["flatpak", "run", *env_opts, app_id, *flags, url], app_id
    for _app_id, binaries in BROWSERS:
        for b in binaries:
            if shutil.which(b):
                return [b, *_flags(b, wl)[1], url], b
    for b in EXTRA_SYSTEM:
        if shutil.which(b):
            return [b, *_flags(b, wl)[1], url], b
    return ["xdg-open", url], "xdg-open"


def _env(name: str = "") -> dict:
    env = config.clean_env()
    for var in ("LD_PRELOAD", "SteamAppId", "SteamGameId", "SteamOverlayGameId", "STEAM_COMPAT_APP_ID"):
        env.pop(var, None)           # a browser started from a Steam game must not load the overlay into itself
    if is_firefox(name):
        env[FIREFOX_TOUCH_ENV] = "1"
        if is_wayland():
            env[FIREFOX_WAYLAND_ENV] = "1"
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
        self.pid = getattr(proc, "pid", None) if proc is not None else None
        self.at = time.time()


_last: Launch | None = None
_open_lock = threading.Lock()
_last_open: tuple[str, float, str] | None = None     # (url, time, browser name) of the last page opened
DEBOUNCE_SECONDS = 5.0                               # the same page is never opened twice within this time


def _state_path() -> str:
    return os.path.join(config.CACHE_DIR, "browser-launch.json")


def _remember_launch(launch: "Launch | None") -> None:
    """Persist the browser DeckNxMods started, so a browser that survived a failed close (or an app restart) is still
    recognised as ours and never mistaken for the user's own."""
    try:
        if launch is None or not launch.we_started or not launch.pid:
            if os.path.exists(_state_path()):
                os.remove(_state_path())
            return
        os.makedirs(config.CACHE_DIR, exist_ok=True)
        with open(_state_path(), "w", encoding="utf-8") as fh:
            json.dump({"name": launch.name, "pid": launch.pid, "at": launch.at}, fh)
    except OSError:
        pass


def _owned_alive(name: str, proc_dir: str = "/proc") -> bool:
    """True when the browser we started earlier (possibly before an app restart) is still running."""
    try:
        with open(_state_path(), encoding="utf-8") as fh:
            st = json.load(fh)
        return st.get("name") == name and int(st.get("pid") or 0) > 0 and os.path.isdir(os.path.join(proc_dir, str(int(st["pid"]))))
    except (OSError, ValueError, TypeError):
        return False


def last_launch() -> Launch | None:
    return _last


PROCESS_NAMES = {"firefox": ("firefox", "firefox-bin"), "chrome": ("chrome", "google-chrome"), "brave": ("brave",),
                 "edge": ("msedge", "microsoft-edge"), "chromium": ("chromium", "chrome")}


def _process_family(name: str) -> str:
    low = name.lower()
    for key in ("firefox", "brave", "edge", "chromium", "chrome"):
        if key in low:
            return key
    return ""


def process_running(name: str, proc_dir: str = "/proc") -> bool | None:
    """Is a process of this browser running (works for native Wayland windows that xdotool cannot see)? None when
    /proc cannot be read."""
    wanted = PROCESS_NAMES.get(_process_family(name))
    if not wanted:
        return None
    try:
        pids = [p for p in os.listdir(proc_dir) if p.isdigit()]
    except OSError:
        return None
    for pid in pids:
        try:
            with open(os.path.join(proc_dir, pid, "comm"), encoding="utf-8", errors="replace") as fh:
                if fh.read().strip() in wanted:
                    return True
        except OSError:
            continue
    return False


def browser_running(name: str) -> bool | None:
    """True when the browser already has a window or a process; None when that cannot be told at all."""
    w, p = window_exists(name), process_running(name)
    if w or p:
        return True
    return None if (w is None and p is None) else False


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


CLOSE_GRACE_SECONDS = 1.5            # how long a polite close may take before the browser is killed


def _alive(launch: "Launch") -> bool:
    proc = launch.proc
    try:
        return proc is not None and proc.poll() is None
    except Exception:  # noqa: BLE001
        return False


def _hard_kill(launch: "Launch", run, which, sleep) -> bool:
    """End the browser at once (e.g. stuck on Firefox's "Close 2 tabs?" dialog): flatpak kill, else SIGTERM then
    SIGKILL for the process DeckNxMods started."""
    done = False
    try:
        if "." in launch.name and which("flatpak"):
            done = run(["flatpak", "kill", launch.name], env=_env(), timeout=10, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        proc = launch.proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
            sleep(0.5)
            if proc.poll() is None:
                proc.kill()
            done = True
    except (OSError, subprocess.SubprocessError) as e:
        log.info("Could not end the browser: %s", e)
    return done


def close_launched(run=subprocess.run, which=shutil.which, x11=_x11_op, sleep=time.sleep,
                   clock=time.monotonic, grace: float = CLOSE_GRACE_SECONDS) -> bool:
    """Close the browser DeckNxMods started (never one that was already running): a polite window close first
    (xdotool, wmctrl, X11 _NET_CLOSE_WINDOW); when the process is still there after ``grace`` seconds (a "Close
    multiple tabs?" dialog) it is killed. Returns True when something was closed."""
    global _last
    launch = _last
    if launch is None or not launch.we_started:
        return False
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
    if done:                                             # give the window a moment to go away
        deadline = clock() + grace
        while _alive(launch) and clock() < deadline:
            sleep(0.1)
    if not done or _alive(launch):                       # nothing worked / blocked by a dialog: end the process
        killed = _hard_kill(launch, run, which, sleep)
        log.info("Browser did not close politely - killed: %s", killed)
        done = done or killed
    if done:
        _last = None                                     # ownership ends only when the browser really went away
        _remember_launch(None)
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


def notify(body: str, title: str = "DeckNxMods", which=shutil.which, popen=subprocess.Popen) -> bool:
    """Desktop notification (``notify-send``) when the tool exists. Never raises."""
    exe = which("notify-send")
    if not exe:
        return False
    clean = re.sub(r"[\x00-\x1f\x7f]", " ", body or "").strip()[:160]
    try:
        popen(["notify-send", title, clean], env=_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


def after_download(mode: str, own_window: int | None, notice: str = "") -> list[str]:
    """What to do with the windows once a download was caught: ``close`` the browser DeckNxMods started and return
    to the app, ``focus`` the app only, ``stay`` in the browser. Returns the actions performed. Only acts when a
    browser was opened by DeckNxMods (``last_launch()``)."""
    mode = mode if mode in AFTER_MODES else "close"
    done: list[str] = []
    if notice and notify(notice):                        # immediately, whatever happens to the windows afterwards
        done.append("notify")
    if mode == "stay" or _last is None or time.time() - _last.at > LAUNCH_VALID_SECONDS:
        return done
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
    with _open_lock:                           # one click = one browser window, even if the tap fires twice
        return _open_locked(url)


SESSION_FILES = ("sessionstore.jsonlz4",)
SESSION_BACKUPS = ("recovery.jsonlz4", "recovery.baklz4")


def firefox_profile_dirs(home: str | None = None) -> list[str]:
    home = home or os.path.expanduser("~")
    out: list[str] = []
    for base in (os.path.join(home, ".var", "app", "org.mozilla.firefox", ".mozilla", "firefox"),
                 os.path.join(home, ".mozilla", "firefox")):
        try:
            names = sorted(os.listdir(base))
        except OSError:
            continue
        for n in names:
            d = os.path.join(base, n)
            # only real profiles (they hold prefs.js / cookies / places), never other folders next to them
            if os.path.isdir(d) and any(os.path.exists(os.path.join(d, f))
                                        for f in ("prefs.js", "cookies.sqlite", "places.sqlite")):
                out.append(d)
    return out


def clean_firefox_session(home: str | None = None) -> list[str]:
    """Remove Firefox's session-restore files so a new instance opens only the page we ask for instead of bringing
    back the tabs of a browser that was closed by force. Cookies, logins and everything else stay. Only call it when
    no Firefox is running. Returns the removed paths."""
    removed: list[str] = []
    for prof in firefox_profile_dirs(home):
        targets = [os.path.join(prof, f) for f in SESSION_FILES]
        targets += [os.path.join(prof, "sessionstore-backups", f) for f in SESSION_BACKUPS]
        for t in targets:
            try:
                if os.path.isfile(t):
                    os.remove(t)
                    removed.append(t)
            except OSError as e:
                log.info("Could not remove %s: %s", t, e)
    if removed:
        log.info("Cleared %d Firefox session-restore file(s)", len(removed))
    return removed


def _open_locked(url: str) -> str:
    global _last, _last_open
    now = time.time()
    if _last_open and _last_open[0] == url and now - _last_open[1] < DEBOUNCE_SECONDS:
        log.info("Ignored a repeated open of the same page (%.1fs after the first)", now - _last_open[1])
        _activate_async(_last_open[2])          # just raise the window that is already opening
        return _last_open[2]
    argv, name = browser_command(url)
    prev = _last
    running = browser_running(name)             # True / False / None (cannot tell)
    ours = (running is False) or bool(running and ((prev and prev.we_started and prev.name == name)
                                                   or _owned_alive(name)))
    proc = None
    if is_firefox(name) and running is False:     # a fresh instance of ours: do not restore the old tabs
        try:
            clean_firefox_session()
        except Exception as e:  # noqa: BLE001 - tidying up must never stop the page from opening
            log.info("Firefox session cleanup skipped: %s", e)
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
    _last_open = (url, time.time(), name)
    _remember_launch(_last)
    log.info("Opened %s with %s (started by DeckNxMods: %s)", url.split("?")[0], name, _last.we_started)
    _activate_async(name)                       # an already running browser only adds a tab: raise its window
    return name
