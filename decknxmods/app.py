"""Application object, main loop and command line entry point."""
from __future__ import annotations

import argparse
import os
import queue
import subprocess
import sys
import threading
import time
import traceback

from . import APP_NAME, __version__, browser, config, covers, dlwatch, log, nxm, report


STARTUP_UPDATE_TIMEOUT = 6      # seconds: the launch-time release check gives up quickly and stays silent


class App:
    def __init__(self, windowed: bool = False, headless: bool = False):
        import pygame

        from .downloads import DownloadManager
        from .modmanager import ModManager
        from .nexus import NexusClient
        from .ui import gfx
        from .ui.input import InputMapper

        self.pg = pygame
        config.ensure_dirs()
        log.setup()
        os.environ.setdefault("SDL_VIDEO_MINIMIZE_ON_FOCUS_LOSS", "0")
        pygame.display.init()
        pygame.font.init()
        pygame.joystick.init()
        self.canvas = None
        self.canvas_origin = (0, 0)
        self._open_display(windowed, headless)
        pygame.display.set_caption(APP_NAME)
        self._set_icon()
        pygame.mouse.set_visible(False)
        try:
            pygame.key.stop_text_input()
        except Exception:  # noqa: BLE001
            pass

        self.settings = config.Settings.load()
        log.register_secret(self.settings.api_key)
        log.register_secret(self.settings.github_token)
        self.client = NexusClient(self.settings.api_key)
        self.mods = ModManager(self.settings)
        self.images = gfx.ImageCache(lambda: self.client.session)
        self.covers = covers.CoverResolver()            # fallback pictures for games Steam has no art for
        self.layout()
        self.inputs = InputMapper()
        self.games = []
        self.pending_collection: dict[tuple[str, int, int], tuple] = {}   # (game, mod, file) -> (collection slug, FOMOD choices)
        self.reload_games()
        self.stack = []
        self.toasts: list[tuple[str, str, float]] = []
        self._calls: "queue.Queue" = queue.Queue()
        self.running = True
        self.downloads = DownloadManager(lambda: self.client, self.mods, self.settings,
                                         on_event=lambda kind, task: self.call_soon(
                                             lambda: self._on_task_event(kind, task)))
        self._nxm_poll = 0.0
        self.wait_source = None                      # CollectionScreen to return to after a Free-account download
        self.wait_screen = None                     # BrowserWaitScreen while waiting for a Free-account download
        self.dl_watch = None                        # DownloadWatcher after "Download from Mod Page"
        self._watch_poll = 0.0
        self.pending_manual: list[tuple] = []       # (game, mod, archive path) waiting for a one-click install offer
        self.last_error = ""                        # last error shown to the user, for "Report Error to GitHub"
        self._report_offered = 0.0
        self._toast_hits: list[tuple] = []
        self.errors = 0
        self.update_info: dict | None = None        # latest release check (None = unknown)
        self.update_state = ""                      # "", "checking...", "Downloading 40%", error text...
        self.update_busy = False
        self.queue_file = os.path.join(config.CONFIG_DIR, "queue.json")
        if not headless:
            try:
                n = self.downloads.restore_queue(self.queue_file, self.games)
            except Exception as e:  # noqa: BLE001
                n = 0
                log.warning("Could not restore the download queue: %s", e)
            if n:
                self.toast(f"Resuming {n} unfinished download(s) from last time", "info", 5)

        from .ui.screens import HomeScreen
        self.push(HomeScreen(self))
        self._startup_scan()
        self._startup_validate()
        self._refresh_nexus_games()
        if not headless:
            self.check_update(silent=True, timeout=STARTUP_UPDATE_TIMEOUT)
            self._startup_art()
            self._startup_nxm()

    def _startup_nxm(self) -> None:
        """Make sure nxm:// still points at THIS executable (also when started from Gaming Mode). Installed build
        only, background thread, silent."""
        if not getattr(sys, "frozen", False):
            return

        def work():
            from . import nxm_register
            try:
                if nxm_register.ensure_registered():
                    log.info("nxm:// handler (re)registered at startup")
            except Exception as e:  # noqa: BLE001 - never disturb the app
                log.warning("nxm:// registration check failed: %s", e)

        threading.Thread(target=work, daemon=True).start()

    def _startup_art(self) -> None:
        """First start of a new installed version: make sure the Steam library artwork matches it (see
        steam_shortcuts.refresh_if_stale). Frozen builds only, background thread, never shown to the user."""
        if not getattr(sys, "frozen", False):
            return

        def work():
            from . import art, steam_shortcuts
            art_dir = os.path.join(config.DATA_DIR, "art")
            art.export_art(art_dir)
            n = steam_shortcuts.refresh_if_stale(os.path.abspath(sys.executable), art_dir, config.DATA_DIR, __version__)
            if n:
                art.refresh_desktop_icon(art_dir)
            return n

        threading.Thread(target=lambda: self._art_done(work), daemon=True).start()

    @staticmethod
    def _art_done(work) -> None:
        try:
            n = work()
            log.info("Startup artwork check: %d file(s) installed", n)
        except Exception as e:  # noqa: BLE001 - artwork must never disturb the app
            log.warning("Startup artwork check failed: %s", e)

    # ----------------------------------------------------------------- display
    def _open_display(self, windowed: bool, headless: bool) -> None:
        """Open a window at the real native resolution (no SCALED pixel-doubling or blurry upscaling)."""
        pygame = self.pg
        forced = os.environ.get("DECKNXMODS_SIZE", "")          # e.g. 1280x800 (set by the Steam shortcut)
        size = (0, 0)
        if "x" in forced:
            try:
                size = tuple(int(v) for v in forced.lower().split("x", 1))
            except ValueError:
                size = (0, 0)
        if headless:
            self.screen = pygame.display.set_mode(size if size != (0, 0) else (1280, 800))
        elif windowed:
            self.screen = pygame.display.set_mode(size if size != (0, 0) else (1280, 800), pygame.RESIZABLE)
        else:
            self.screen = pygame.display.set_mode(size, pygame.FULLSCREEN)   # (0, 0) = native desktop mode
        self.layout()

    def layout(self) -> None:
        """Map the logical 1280x800 layout onto the real window: uniform scale, centred, native pixels."""
        from .ui import gfx
        pygame = self.pg
        self.screen = pygame.display.get_surface() or self.screen
        ww, wh = pygame.display.get_window_size()
        sw, sh = self.screen.get_size()
        if (ww, wh) != (sw, sh):          # high-DPI: draw into the real drawable
            ww, wh = sw, sh
        scale = min(ww / gfx.W, wh / gfx.H)
        gfx.set_scale(scale)
        cw, ch = min(ww, round(gfx.W * scale)), min(wh, round(gfx.H * scale))
        ox, oy = (ww - cw) // 2, (wh - ch) // 2
        self.canvas = self.screen.subsurface(pygame.Rect(ox, oy, cw, ch))
        self.canvas_origin = (ox, oy)
        self.images.clear_scaled() if hasattr(self, "images") else None

    def to_logical(self, pos):
        from .ui import gfx
        return gfx.to_logical((pos[0] - self.canvas_origin[0], pos[1] - self.canvas_origin[1]))

    # ----------------------------------------------------------------- helpers
    def _set_icon(self) -> None:
        try:
            from . import art
            self.pg.display.set_icon(self.pg.image.load(art.brand_path("icon-64.png")))
        except Exception:  # noqa: BLE001 - cosmetic only
            pass

    def reload_games(self) -> None:
        from .games import load_games
        from .games import recover_installed, visible_games
        self.games = load_games(self.settings.extra_library_paths, self.settings.show_all_games)
        try:
            found, libs = recover_installed(self.games, self.settings.extra_library_paths)
            if found:
                log.info("Recovered games from installed/*.json: %s", ", ".join(g.id for g in found))
                if libs:
                    self.settings.extra_library_paths = list(self.settings.extra_library_paths) + libs
                    self.settings.save()
                self.games = load_games(self.settings.extra_library_paths, self.settings.show_all_games)
                have = {g.id: g for g in self.games}
                for g in found:
                    if g.id in have:
                        have[g.id].game_path = have[g.id].game_path or g.game_path
                    else:
                        self.games.append(g)
        except Exception as e:  # noqa: BLE001 - recovery must never block startup
            log.info("Game recovery failed: %s", e)
        self.games = visible_games(self.games, self.settings.hidden_games, self.settings.show_unlisted_apps)

    def library_paths(self) -> list[str]:
        from . import steam
        return steam.library_steamapps(self.settings.extra_library_paths)

    def _startup_scan(self) -> None:
        """Detect mods that were put into the games' mod folders by hand or by other tools."""
        from .ui.screens import run_async

        def work():
            found = {}
            for g in self.games:
                for note in self.mods.heal(g):                  # undo what an interrupted re-sort left behind
                    log.warning("Self-heal %s: %s", g.id, note)
                new = self.mods.scan_unmanaged(g)
                if new:
                    found[g.name] = len(new)
            return found

        def done(found):
            if found:
                self.toast("Found existing mods: " + ", ".join(f"{n} ({c})" for n, c in found.items()), "info", 6)

        run_async(self, work, done, lambda e: log.warning("startup scan failed: %s", e))

    def _refresh_nexus_games(self) -> None:
        """Keep the cached Nexus game list (/v1/games.json, 7 days) fresh so games resolve to their Nexus page."""
        from . import discovery
        if not self.settings.api_key or not discovery.nexus_cache_stale():
            return
        from .ui.screens import run_async
        run_async(self, lambda: discovery.refresh_nexus_games(self.client),
                  lambda games: self.reload_games(),
                  lambda e: log.warning("Nexus game list refresh failed: %s", e))

    def _startup_validate(self) -> None:
        """A key saved by install.sh has no account info yet - fetch it in the background."""
        if not self.settings.api_key or self.settings.nexus_user:
            return
        from .ui.screens import run_async

        def ok(info):
            st = self.settings
            st.nexus_user = info.get("name") or ""
            st.nexus_premium = bool(info.get("is_premium"))
            st.save()
            log.register_identity(st.nexus_user)

        run_async(self, self.client.validate, ok, lambda e: log.warning("startup key check failed: %s", e))

    # ------------------------------------------------------------ self-update
    @property
    def update_available(self) -> bool:
        return bool(self.update_info and self.update_info.get("newer"))

    def check_update(self, silent: bool = False, timeout: float = 15) -> None:
        from . import updates
        from .ui.screens import run_async
        if self.update_busy:
            return
        self.update_state = "checking..."
        s = self.settings

        def ok(info):
            self.update_info, self.update_state = info, ""
            if not silent:
                self.toast(f"New version {info['latest']} is available" if info["newer"]
                           else "DeckNxMods is up to date", "info" if info["newer"] else "ok")

        def err(e):
            self.update_state = "" if silent else str(e)
            log.warning("update check failed: %s", e)
            if not silent:
                self.toast(f"Update check failed: {e}", "warn", 5)

        run_async(self, lambda: updates.check_app_update(s.update_repo, s.github_token, timeout), ok, err)

    def confirm_update(self) -> None:
        """Ask, then download + verify + install the latest release and restart into it."""
        from . import selfupdate
        from .ui.base import confirm
        info = self.update_info
        if not info or not info.get("newer"):
            self.toast("DeckNxMods is already up to date", "ok")
            return
        if not selfupdate.app_dir():                       # not the installed build: open the release page instead
            url = info.get("url") or f"https://github.com/{self.settings.update_repo}/releases/latest"
            self.open_url(url)
            return
        active = self.downloads.active_count()
        confirm(self, f"Update to {info['latest']}?",
                (info.get("notes") or "A new version is available.")[:360]
                + ("\n\nYour API key, settings, profiles and installed mods are kept."
                   + (f" {active} unfinished download(s) resume after the restart." if active else "")),
                self.run_update, yes="Update & Restart", no="Later")

    def run_update(self) -> None:
        from . import selfupdate
        from .ui.screens import run_async
        if self.update_busy:
            return
        self.update_busy = True
        info, token = self.update_info, self.settings.github_token

        def progress(done, total):
            self.update_state = f"Downloading {int(100 * done / total)}%" if total else "Downloading..."

        def ok(_):
            self.update_busy = False
            if self.in_gaming_mode():                # no new process can be started under Steam: close on purpose
                self.update_state = "Update installed"
                self.call_soon(self.show_update_installed)
                return
            self.update_state = "Restarting..."
            self.toast("Updated - restarting", "ok", 3)
            self.call_soon(self.restart)

        def err(e):
            self.update_busy = False
            self.update_state = ""
            from .ui.base import message
            message(self, "Update failed", f"{e}\n\nNothing was changed.")

        self.update_state = "Downloading..."
        run_async(self, lambda: selfupdate.perform(info, token, progress=progress), ok, err)

    @staticmethod
    def in_gaming_mode() -> bool:
        """Started by Steam (Gaming Mode / Gamescope), where a self-restart would not be tracked by Steam."""
        env = os.environ
        return bool(env.get("SteamAppId") or env.get("SteamGameId") or env.get("GAMESCOPE_WAYLAND_DISPLAY")
                    or (env.get("XDG_CURRENT_DESKTOP") or "").lower() == "gamescope")

    def show_update_installed(self) -> None:
        from .ui.extra import UpdateInstalledScreen
        if not any(isinstance(s, UpdateInstalledScreen) for s in self.stack):
            self.push(UpdateInstalledScreen(self))

    def restart(self) -> None:
        """Leave cleanly (queue saved, installs finished), then replace this process with the new version."""
        from . import selfupdate
        cmd = selfupdate.restart_command()
        self.shutdown()
        try:
            self.pg.quit()
        except Exception:  # noqa: BLE001
            pass
        log.info("Restarting: %s", cmd)
        os.execv(cmd[0], cmd)

    def set_api_key(self, key: str) -> None:
        from .nexus import NexusClient
        log.register_secret(key)
        self.settings.api_key = key
        if not key:
            self.settings.nexus_user = ""
            self.settings.nexus_premium = False
        self.settings.save()
        self.client = NexusClient(key)

    def call_soon(self, fn) -> None:
        self._calls.put(fn)

    def toast(self, text: str, kind: str = "info", seconds: float = 3.5) -> None:
        if kind == "error":
            self.last_error = text
        self.toasts.append((text, kind, time.time() + seconds))
        self.toasts = self.toasts[-4:]

    def status_line(self) -> str:
        active = [t for t in self.downloads.tasks if t.active]
        if active:
            t = active[0]
            pct = f" {int(t.progress * 100)}%" if t.state == "downloading" and t.total_bytes else ""
            more = f" (+{len(active) - 1})" if len(active) > 1 else ""
            return f"{t.status}{pct}: {t.name}{more}"
        if not self.inputs.has_pad:
            return "No controller - use touch or keyboard"
        return ""

    @staticmethod
    def gaming_mode() -> bool:
        """True inside Steam Gaming Mode (gamescope), where Dolphin / xdg-open folders cannot be used with a pad."""
        e = os.environ
        return bool(e.get("SteamAppId") or e.get("SteamGameId") or e.get("GAMESCOPE_WAYLAND_DISPLAY")
                    or e.get("XDG_CURRENT_DESKTOP", "").lower() == "gamescope")

    def refresh_home_counts(self) -> None:
        """Recount the mods shown on the home tiles right now (the home screen sits below the open game)."""
        for s in self.stack:
            f = getattr(s, "refresh_counts", None)
            if f:
                f()

    def hide_game(self, g) -> None:
        from .games import game_token
        tok = game_token(g)
        if tok not in self.settings.hidden_games:
            self.settings.hidden_games = list(self.settings.hidden_games) + [tok]
            self.settings.save()
        self.reload_games()

    def restore_hidden_games(self) -> int:
        n = len(self.settings.hidden_games)
        self.settings.hidden_games = []
        self.settings.save()
        self.reload_games()
        return n

    def open_path(self, path: str) -> None:
        """Open a folder in the desktop file manager."""
        try:
            subprocess.Popen(["xdg-open", path], env=config.clean_env(),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            self.toast(path, "warn", 8)

    def open_external(self, url: str) -> bool:
        """Open ``url`` in a full browser window (Flatpak / system browser, even from Gaming Mode)."""
        try:
            name = browser.open_external(url)
        except (OSError, ValueError) as e:
            log.warning("Could not open a browser: %s", e)
            self.toast(url, "warn", 8)
            return False
        self.toast(f"Opening in browser ({name.split('.')[-1]})...", "info")
        return True

    def open_mod_files_page(self, game, mod: dict, source=None) -> None:
        """Free accounts: the Files tab of the mod in the browser (never Steam's overlay browser), and watch
        ~/Downloads for a manual download. ``source``: the collection screen to return to afterwards."""
        from .ui.extra import BrowserWaitScreen
        url = f"https://www.nexusmods.com/{game.nexus_domain}/mods/{mod['mod_id']}?tab=files"
        self.wait_source = source or next((s.source_collection_screen for s in reversed(self.stack)
                                           if getattr(s, "source_collection_screen", None) is not None), None)
        if self.open_external(url):
            self.watch_manual_downloads(game, mod)
            if self.wait_screen is None or self.wait_screen not in self.stack:
                self.wait_screen = BrowserWaitScreen(self, game, mod, url)
                self.push(self.wait_screen)

    def after_browser_download(self, name: str = "") -> None:
        """A browser download was caught (nxm:// link or a file in ~/Downloads): send a desktop notification and apply
        the "After browser download" setting (close the browser / switch to the app / stay) - in the background, and
        only when DeckNxMods itself opened the browser for this download."""
        mode = getattr(self.settings, "after_browser", "close")
        launch = browser.last_launch()
        fresh = launch is not None and time.time() - launch.at <= browser.LAUNCH_VALID_SECONDS
        notice = (f"Download started: {name}" if name else "Download started") if fresh else ""
        if not fresh or (mode == "stay" and not notice):
            return
        try:
            win = self.pg.display.get_wm_info().get("window")
        except Exception:  # noqa: BLE001
            win = None
        threading.Thread(target=self._after_browser_work, args=(mode, win, notice), daemon=True).start()

    @staticmethod
    def _after_browser_work(mode: str, win, notice: str = "") -> None:
        try:
            log.info("After browser download (%s): %s", mode, browser.after_download(mode, win, notice))
        except Exception as e:  # noqa: BLE001 - window juggling must never break a download
            log.warning("After browser download failed: %s", e)

    def wait_captured(self, game, mod: dict | None = None) -> None:
        """The nxm:// link or a manual download arrived: close the waiting screen and show the Downloads tab."""
        shown = mod or getattr(self.wait_screen, "mod", None) or {}
        self.after_browser_download(shown.get("name") or "")
        ws, self.wait_screen = self.wait_screen, None
        source, self.wait_source = self.wait_source, None
        if ws is None or ws not in self.stack:
            return
        self.stack.remove(ws)
        self.inputs.reset()
        if source is not None and source in self.stack:      # the mod was opened from a collection: back to its list
            del self.stack[self.stack.index(source) + 1:]
            name = (getattr(ws, "mod", None) or {}).get("name") or "the mod"
            self.toast(f"Download started: {name} - back in the collection", "ok", 5)
            self.stack[-1].on_resume()
            return
        from .ui.gamescreen import GameScreen
        idx = next((i for i, s in enumerate(self.stack)
                    if isinstance(s, GameScreen) and getattr(s, "game", None) is game), None)
        if idx is not None:
            del self.stack[idx + 1:]                  # drop the mod page (and anything above) ...
            self.stack[idx].set_tab("local")          # ... and show the Downloads tab of that game
        if self.stack:
            self.stack[-1].on_resume()

    def watch_manual_downloads(self, game, mod: dict, seconds: float = dlwatch.WATCH_SECONDS) -> None:
        dest = os.path.join(self.settings.downloads, game.id)
        if self.dl_watch is not None and not self.dl_watch.expired and self.dl_watch.mod.get("mod_id") == mod.get("mod_id"):
            self.dl_watch.extend(seconds)
            return
        self.dl_watch = dlwatch.DownloadWatcher(dlwatch.downloads_folder(), dest, game, mod, seconds)
        log.info("Watching %s for a manual download of mod %s", self.dl_watch.folder, mod.get("mod_id"))

    def _poll_manual_downloads(self, dt: float) -> None:
        w = self.dl_watch
        if w is None:
            return
        self._watch_poll -= dt
        if self._watch_poll <= 0:
            self._watch_poll = 2.0
            for path in w.poll():
                log.info("Manual download detected and moved: %s", os.path.basename(path))
                self.pending_manual.append((w.game, w.mod, path))
                self.wait_captured(w.game, w.mod)
                self.toast(f"Downloaded: {os.path.basename(path)} - return to DeckNxMods to install it", "ok", 6)
            if w.expired:
                self.dl_watch = None
        if self.pending_manual and self.stack and not getattr(self.stack[-1], "overlay", False):
            try:
                focused = bool(self.pg.key.get_focused())
            except Exception:  # noqa: BLE001
                focused = True
            if focused:
                self.offer_install(*self.pending_manual.pop(0))

    def offer_install(self, game, mod: dict, path: str) -> None:
        from .downloads import Task
        from .ui.base import confirm
        name = mod.get("name") or os.path.basename(path)

        def go():
            self.downloads.submit(Task(game=game, name=name, mod_id=mod.get("mod_id", 0), file_id=0,
                                       file_name=os.path.basename(path), local_path=path,
                                       thumbnail=mod.get("thumbnail", "")))
            self.toast(f"Installing: {os.path.basename(path)}", "info")

        confirm(self, "Install the downloaded file?",
                f"{os.path.basename(path)}\n\nFound in your Downloads and moved to DeckNxMods. "
                f"Install it for {game.name} now?", go, yes="Install", no="Later")

    # -------------------------------------------------------------- error reports
    def report_error(self, error: str | None = None) -> None:
        """Report Error to GitHub: sanitized report -> clipboard + ~/Downloads file + pre-filled GitHub issue."""
        from .ui.base import message, write_clipboard
        err = error or self.last_error or "(no error recorded - manual report)"
        try:
            info = report.prepare(err, write_clipboard)
        except Exception as e:  # noqa: BLE001
            log.exception("report failed")
            self.toast(f"Could not prepare the report: {e}", "error", 6)
            return
        opened = self.open_external(info["url"])
        lines = ["The report was cleaned of your API key, account name, home folder and Steam ID."]
        if info["path"]:
            shown = info["path"].replace(os.path.expanduser("~"), "~")
            lines.append(f"Already saved to {shown}"
                         + (" and copied to the clipboard." if info["copied"] else " (the clipboard is not available here)."))
            lines.append("You do not need a GitHub account: just send that file to the developer. "
                         "With an account, paste it into the issue form that opens in the browser.")
        else:
            lines.append("It is in your clipboard - press Ctrl+V / Paste in the GitHub form." if info["copied"]
                         else "The clipboard is not available here.")
        if not opened:
            lines.append("The browser could not be opened - open the file above and report it manually.")
        message(self, "Report Error (Save Log & GitHub)", "\n\n".join(lines))

    def offer_report(self, error: str) -> None:
        """After a crash-type error: a dialog (controller friendly) with Report Error to GitHub / Dismiss."""
        from .ui.base import confirm
        now = time.time()
        if now - self._report_offered < 120:
            return
        self._report_offered = now
        shown = report.sanitize_log_for_report(error)[:300]
        confirm(self, "Something went wrong", shown + "\n\nSend a cleaned report to GitHub? (your API key and "
                "personal paths are removed first)", lambda: self.report_error(error),
                yes="Report Error to GitHub", no="Dismiss")

    def open_url(self, url: str) -> None:
        # Inside Steam (Gaming Mode) open it in the Steam overlay browser.
        target = f"steam://openurl/{url}" if os.environ.get("SteamAppId") or os.environ.get("SteamGameId") else url
        try:
            subprocess.Popen(["xdg-open", target], env=config.clean_env(),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.toast("Opening page...", "info")
        except OSError:
            self.toast(url, "warn", 8)

    # ------------------------------------------------------------- screen stack
    def push(self, screen) -> None:
        self.stack.append(screen)
        self.inputs.reset()
        screen.on_enter()

    def pop(self, screen=None) -> None:
        if screen is not None and screen in self.stack:
            self.stack.remove(screen)
        elif self.stack:
            self.stack.pop()
        self.inputs.reset()
        if not self.stack:
            self.running = False
        else:
            self.stack[-1].on_resume()

    def pop_to_home(self) -> None:
        while len(self.stack) > 1:
            self.stack.pop()
        self.stack[0].on_resume()

    def quit(self) -> None:
        self.running = False

    def shutdown(self) -> None:
        """Called once when the window closes: finish running installs, save everything still queued."""
        try:
            self.downloads.wait_for_installs()
            n = self.downloads.save_queue(self.queue_file)
            if n:
                log.info("Saved %d unfinished task(s) for the next start", n)
        except Exception as e:  # noqa: BLE001
            log.warning("Could not save the download queue: %s", e)

    def _on_task_event(self, kind: str, task) -> None:
        if kind == "choose":
            from .ui.extra import FomodScreen, VariantScreen
            kind_cls = FomodScreen if task.prepared.kind == "fomod" else VariantScreen
            self.push(kind_cls(self, task))
            self.toast(f"\"{task.name}\" needs a variant choice", "info", 4)
            return
        if kind == "done":
            self.toast(f"Installed: {task.name}", "ok")
        else:
            self.toast(f"Error: {task.name} - {task.error}", "error", 8)
        for s in self.stack:
            fn = getattr(s, "on_task_done", None)
            if fn:
                fn(task)

    # ------------------------------------------------------------------- nxm
    def handle_nxm(self, url: str) -> None:
        from .downloads import Task
        from .games import GameProfile
        try:
            link = nxm.parse(url)
        except ValueError as e:
            self.toast(str(e), "error")
            return
        game = next((g for g in self.games if g.nexus_domain == link.domain), None)
        if game is None:
            self.toast(f"Unknown game \"{link.domain}\" - add it in DeckNxMods.", "error", 8)
            return
        if not self.settings.api_key:
            self.toast("Set your API key to download through nxm://", "error", 8)
            return
        self.wait_captured(game)                     # leave the "Waiting for Browser Download" screen

        def fetch():
            mod = self.client.mod(link.domain, link.mod_id, quiet=True) or {}
            files = {f["file_id"]: f for f in self.client.files(link.domain, link.mod_id)}
            return mod, files.get(link.file_id, {})

        def go(res):
            mod, f = res
            slug_, choices = self.pending_collection.pop((game.id, link.mod_id, link.file_id), ("", None))
            self.downloads.submit(Task(game=game, name=mod.get("name") or f"Mod {link.mod_id}",
                                       mod_id=link.mod_id, file_id=link.file_id,
                                       file_name=f.get("name", ""), version=f.get("version", ""),
                                       thumbnail=mod.get("thumbnail", ""), nxm_key=link.key,
                                       nxm_expires=link.expires,
                                       collection=slug_, unattended=bool(slug_), fomod_choices=choices))
            self.toast(f"Downloading from nxm://: {mod.get('name') or link.mod_id}", "info")

        from .ui.screens import run_async
        run_async(self, fetch, go, lambda e: go(({}, {})))
        _ = GameProfile  # keep import for type checkers

    # ------------------------------------------------------------------- loop
    def run(self, max_frames: int | None = None, script=None) -> None:
        pg = self.pg
        clock = pg.time.Clock()
        t0 = time.time()
        frame = 0
        while self.running:
            dt = clock.tick(60) / 1000.0
            now = time.time() - t0
            top = self.stack[-1]
            for ev in pg.event.get():
                if ev.type == pg.QUIT:
                    self.running = False
                elif ev.type in (getattr(pg, "VIDEORESIZE", -1), getattr(pg, "WINDOWSIZECHANGED", -1),
                                 getattr(pg, "WINDOWRESIZED", -1)):
                    self.layout()
                elif ev.type in (pg.MOUSEBUTTONDOWN, pg.MOUSEBUTTONUP, pg.MOUSEMOTION, pg.MOUSEWHEEL):
                    if ev.type == pg.MOUSEMOTION and not pg.mouse.get_visible() and not ev.buttons[0]:
                        if abs(ev.rel[0]) + abs(ev.rel[1]) > 2:
                            pg.mouse.set_visible(True)
                    if ev.type == pg.MOUSEBUTTONDOWN and ev.button == 1 and self._tap_error_toast(self.to_logical(ev.pos)):
                        pass
                    elif ev.type == pg.MOUSEBUTTONDOWN and ev.button == 1:
                        top.pointer_down(self.to_logical(ev.pos))
                    elif ev.type == pg.MOUSEBUTTONUP and ev.button == 1:
                        top.pointer_up(self.to_logical(ev.pos))
                    elif ev.type == pg.MOUSEMOTION and ev.buttons[0]:
                        top.pointer_move(self.to_logical(ev.pos))
                    elif ev.type == pg.MOUSEWHEEL:
                        top.on_wheel(ev.y)
                elif ev.type == getattr(pg, "WINDOWFOCUSGAINED", -1):
                    top.on_focus_gain()
                elif ev.type == pg.TEXTINPUT and self.inputs.text_mode:
                    top.handle_text(ev.text)
                else:
                    typed = ev.type == pg.KEYDOWN and self.inputs.text_mode
                    if typed:
                        top.handle_key(ev)
                    # Enter / Esc belong to the text dialog (Steam's keyboard sends them): never also map them to A / B
                    swallow = typed and ev.key in (pg.K_RETURN, pg.K_KP_ENTER, pg.K_ESCAPE)
                    for action in ([] if swallow else self.inputs.handle(ev)):
                        pg.mouse.set_visible(False)
                        self._guard(lambda a=action: self.stack[-1].handle_action(a), "input")
                    if not self.running or not self.stack:
                        break
                top = self.stack[-1] if self.stack else top
            if not self.running or not self.stack:
                break
            for action in self.inputs.update(dt):
                self._guard(lambda a=action: self.stack[-1].handle_action(a), "input")
            sy = self.inputs.stick_y()
            if sy and self.stack and not self.inputs.text_mode:
                self.stack[-1].on_stick(sy * dt)
            if script:
                script(self, frame)
            while not self._calls.empty():
                try:
                    self._calls.get_nowait()()
                except Exception:  # noqa: BLE001
                    self.errors += 1
                    traceback.print_exc()
                    log.exception("UI callback failed")
            if not self.stack:
                break
            self._nxm_poll -= dt
            if self._nxm_poll <= 0:
                self._nxm_poll = 1.0
                self.downloads.prune_finished()
                for url in nxm.drain():
                    self.handle_nxm(url)
            self._guard(lambda: [s.update(dt) for s in list(self.stack)], "update")
            self._guard(lambda: self.stack[-1].fling_update(dt), "update")
            self._poll_manual_downloads(dt)
            if self._guard(lambda: self.draw(now), "draw"):
                self._draw_fails = 0
            else:
                self._draw_fails = getattr(self, "_draw_fails", 0) + 1
                if self._draw_fails >= 3 and len(self.stack) > 1:        # a screen that cannot draw is closed
                    bad = self.stack.pop()
                    self._draw_fails = 0
                    self.call_soon(lambda m=self.last_error, n=type(bad).__name__:
                                   self.offer_report(f"Closed a screen that failed to draw ({n}): {m}"))
                    self.toast(f"Closed a screen that failed to draw ({type(bad).__name__}) - see the log", "error", 6)
            frame += 1
            if max_frames is not None and frame >= max_frames:
                break

    def _tap_error_toast(self, pos) -> bool:
        for rect, text in self._toast_hits:
            if rect.collidepoint(pos):
                self.toasts = [t for t in self.toasts if t[0] != text]
                self.report_error(text)
                return True
        return False

    def _guard(self, fn, what: str) -> bool:
        """Run one piece of the frame; an exception is logged and shown as a toast instead of ending the app."""
        try:
            fn()
            return True
        except Exception as e:  # noqa: BLE001
            self.errors += 1
            traceback.print_exc()
            log.exception("%s failed", what)
            self.last_error = f"{what} failed: {type(e).__name__}: {e}"
            now = time.time()
            if now - getattr(self, "_err_toast", 0.0) > 3.0:             # never a toast per frame
                self._err_toast = now
                self.toast(f"Something went wrong ({type(e).__name__}: {e}) - see the log", "error", 5)
            return False

    def draw(self, now: float) -> None:
        from .ui import gfx
        pg = self.pg
        self.screen.fill(gfx.BG)            # letterbox bars when the window is not 16:10
        surf = self.canvas
        # draw the topmost opaque screen and every overlay above it
        start = len(self.stack) - 1
        while start > 0 and self.stack[start].overlay:
            start -= 1
        for s in self.stack[start:]:
            s.render(surf, now)
        # toasts
        tnow = time.time()
        self.toasts = [t for t in self.toasts if t[2] > tnow]
        y = gfx.H - gfx.FOOTER_H - 12
        self._toast_hits = []
        for text, kind, _exp in reversed(self.toasts):
            col = {"ok": gfx.OK, "error": gfx.ERR, "warn": gfx.WARN}.get(kind, gfx.ACCENT)
            lines = gfx.wrap(text, 18, 500, max_lines=3)
            extra = 22 if kind == "error" else 0
            h = 24 + 24 * len(lines) + extra
            y -= h
            r = pg.Rect(gfx.W - 556, y, 532, h)
            gfx.card(surf, r, False, 12)
            gfx.rrect(surf, col, (r.x + 1, r.y + 10, 5, r.h - 20), 3)
            for i, ln in enumerate(lines):
                gfx.text(surf, ln, (r.x + 22, r.y + 12 + i * 24), 18)
            if kind == "error":
                gfx.text(surf, "Tap to report this error to GitHub", (r.x + 22, r.bottom - 26), 14, gfx.DIM)
                self._toast_hits.append((r, text))
            y -= 8
        pg.display.flip()


# ======================================================================= CLI
def _selftest() -> int:
    """Headless smoke test used by CI: build every screen and render a few frames."""
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
    from . import archives, games
    from .ui import base, input as inp, screens

    print(f"{APP_NAME} {__version__} selftest")
    print("archive tools:", archives.external_tools())
    gl = games.load_games()
    assert {g.id for g in gl} >= {"stellarblade", "witcher3"}, "built-in profiles missing"
    assert len(games.catalog_games()) >= 15, "game catalog missing"
    app = App(headless=True)
    g = app.games[0]
    sample = {"mod_id": 1, "name": "Test", "thumbnail": "", "downloads": 10, "endorsements": 2,
              "author": "x", "adult": False}
    from .ui import extra, gamescreen
    from .ui.collection import CollectionScreen
    col_sample = {"slug": "cdj7fh", "name": "Sample collection", "author": "x", "mod_count": 1, "size": 1,
                  "mods": [{"mod_id": 1, "file_id": 2, "name": "Mod", "version": "1.0", "size": 5, "optional": False}]}
    builders = [
        lambda: base.TextInputDialog(app, "Search mods", "abc", lambda v: None),
        lambda: extra.GalleryViewer(app, "Pictures", ["", ""]),
        lambda: extra.TextViewer(app, "Title", "sub", "text " * 400, "https://example.com"),
        lambda: CollectionScreen(app, g, "cdj7fh", "residentevil42023", col_sample),
        lambda: screens.SettingsScreen(app),
        lambda: extra.ReportScreen(app),
        lambda: screens.GameInfoScreen(app, g),
        lambda: extra.FilePicker(app, os.path.expanduser("~"), lambda p: None, "Locate Game Folder", pick_dir=True),
        lambda: screens.DownloadsScreen(app),
        lambda: gamescreen.GameScreen(app, g),
        lambda: extra.FilePicker(app, os.path.expanduser("~"), lambda p: None),
        lambda: screens.ModDetailScreen(app, g, sample),
        lambda: base.KeyboardDialog(app, "Test", "abc", lambda v: None, secret=True),
        lambda: base.MenuDialog(app, "Menu", [("A", None), ("B", None)], message="msg"),
    ]
    for b in builders:
        s = b()
        app.push(s)
        for a in (inp.DOWN, inp.RIGHT, inp.UP, inp.LEFT, inp.RB, inp.LB):
            s.handle_action(a)
        app.run(max_frames=3)
        if s in app.stack:
            app.pop(s)
    gs = gamescreen.GameScreen(app, g)
    app.push(gs)
    for i in range(len(gamescreen.TABS)):
        gs.tab = i
        gs.load()
        app.run(max_frames=2)
    # Browse views with data: page, all collections, all mods, empty search
    gs.tab = 0
    gs.req += 1
    gs.items = [dict(sample, mod_id=i, name=f"Mod {i}") for i in range(40)]
    gs.total = 40
    gs.cols = [{"slug": f"s{i}", "name": f"Collection {i}", "author": "x", "mod_count": 3, "size": 1,
                "thumbnail": "", "downloads": 1, "endorsements": 1} for i in range(30)]
    gs.cols_total, gs.loading, gs.cols_loading = 30, False, False
    for view in ("page", "cols", "mods", "page"):
        gs.set_view(view)
        for a in (inp.DOWN, inp.DOWN, inp.RIGHT, inp.UP, inp.PGDN, inp.PGUP, inp.UP, inp.UP):
            gs.handle_action(a)
        app.run(max_frames=2)
    gs.set_view("page")
    gs.search, gs.items, gs.cols = "zzz", [], []
    app.run(max_frames=2)
    gs.search = ""
    assert app.errors == 0, f"{app.errors} UI callback error(s)"
    print("selftest OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="DeckNxMods", description="Nexus Mods manager for Steam Deck")
    p.add_argument("url", nargs="?", help="nxm:// link (from 'Mod Manager Download')")
    p.add_argument("--nxm", metavar="URL", help="queue an nxm:// link (what the .desktop handler passes)")
    p.add_argument("--register-nxm", action="store_true", help="register DeckNxMods as the nxm:// link handler")
    p.add_argument("--windowed", action="store_true", help="run in a window (development)")
    p.add_argument("--selftest", action="store_true", help="headless smoke test")
    p.add_argument("--refresh-steam-art", action="store_true",
                   help="re-install the artwork of the existing Steam shortcut (used by install.sh on updates)")
    p.add_argument("--add-to-steam", action="store_true", help="add a Non-Steam Game shortcut (close Steam first)")
    p.add_argument("--set-api-key", action="store_true",
                   help="read a Nexus Mods API key from stdin and save it to settings.json (used by install.sh)")
    p.add_argument("--export-art", metavar="DIR", help="write icon and Steam artwork PNGs to DIR")
    p.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    args = p.parse_args(argv)

    if args.selftest:
        return _selftest()
    if args.set_api_key:
        key = (sys.stdin.read() if not sys.stdin.isatty() else input()).strip().split()
        key = key[0] if key else ""
        if len(key) < 20:
            print("That does not look like a Nexus Mods API key - nothing was changed.")
            return 1
        config.ensure_dirs()
        st = config.Settings.load()
        st.api_key = key
        st.nexus_user, st.nexus_premium, st.nexus_adult = "", False, None   # re-verified on first start
        st.save()                                                          # chmod 600, other settings kept
        print(f"API key saved to {config.SETTINGS_FILE}")
        return 0
    if args.export_art:
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        from . import art
        for path in art.export_art(args.export_art).values():
            print(path)
        return 0
    if args.refresh_steam_art:
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        from . import art, steam_shortcuts
        config.ensure_dirs()
        log.setup()                                        # so the appids and files below end up in decknxmods.log
        art_dir = os.path.join(config.DATA_DIR, "art")
        art.export_art(art_dir)
        exe = os.path.abspath(sys.executable if getattr(sys, "frozen", False) else sys.argv[0])
        n = steam_shortcuts.refresh_art(exe, art_dir)
        icon = art.refresh_desktop_icon(art_dir)
        log.info("--refresh-steam-art: %d file(s), desktop icon %s", n, "refreshed" if icon else "not installed")
        print(f"Steam artwork refreshed ({n} file(s)); desktop icon {'refreshed' if icon else 'not installed'}")
        return 0
    if args.add_to_steam:
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        from . import art, steam_shortcuts
        art_dir = os.path.join(config.DATA_DIR, "art")
        art.export_art(art_dir)
        exe = os.path.abspath(sys.executable if getattr(sys, "frozen", False) else sys.argv[0])
        written = steam_shortcuts.add_shortcut(exe, art_dir, launch_options=steam_shortcuts.DEFAULT_LAUNCH_OPTIONS)
        if not written:
            print("Steam userdata folder not found - sign in to Steam at least once.")
            return 1
        for w in written:
            print("Updated:", w)
        return 0

    config.ensure_dirs()
    if args.register_nxm:
        from . import nxm_register
        print("Registered:", nxm_register.register())
        return 0
    link = args.nxm or args.url
    if link and link.lower().startswith("nxm://"):
        nxm.enqueue(link)
        if not nxm.acquire_instance_lock():
            print("DeckNxMods is already running - the nxm link was handed over.")
            return 0
    elif not nxm.acquire_instance_lock():
        print("DeckNxMods is already running.")
        return 0

    app = App(windowed=args.windowed)
    try:
        app.run()
    finally:
        app.shutdown()
        app.pg.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
