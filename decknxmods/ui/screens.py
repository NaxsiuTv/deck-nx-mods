"""Home, mod detail, downloads, settings and game-profile screens."""
from __future__ import annotations

import glob
import math
import os
import threading
import time

import pygame

from .. import APP_NAME, DISCLAIMER, __version__, backup, config, log, nxm_register, steam
from ..downloads import Task
from ..games import GameProfile, _user_entries, delete_user_game, save_user_game
from ..nexus import fmt_date, gallery_urls, human_count, human_size, strip_markup, vtag
from . import gfx
from . import input as inp
from .base import KeyboardDialog, MenuDialog, Screen, confirm, message, read_clipboard
from .extra import GalleryViewer
from .gfx import W, H, HEADER_H, FOOTER_H

UPDATE_GAP = 12      # between the Update button and Downloads in the home header
CONTENT_TOP = HEADER_H
CONTENT_BOTTOM = H - FOOTER_H


def run_async(app, fn, on_ok, on_err=None):
    """Run fn() on a thread; deliver the result on the UI thread."""
    def worker():
        try:
            res = fn()
        except Exception as e:  # noqa: BLE001
            handler = on_err or (lambda err: app.toast(str(err), "error"))
            app.call_soon(lambda err=e: handler(err))
            return
        app.call_soon(lambda: on_ok(res))
    threading.Thread(target=worker, daemon=True).start()


def start_download(app, game, task) -> None:
    """Validate prerequisites (API key, game folder, Premium) and queue a download."""
    s = app.settings
    if not s.api_key:
        message(app, "API key missing", "To download mods, paste your personal Nexus Mods API key in "
                                        "Settings > Account & API.")
        return
    if not game.game_dir(s.extra_library_paths):
        message(app, "Game not found",
                f"The folder of {game.name} was not found. Install the game in Steam or set its path "
                "manually (MENU > Edit game profile).")
        return

    if not s.nexus_premium:                       # Free: the mod page in a real browser + watch ~/Downloads
        app.open_mod_files_page(game, {"mod_id": task.mod_id, "name": task.name, "thumbnail": task.thumbnail})
        return
    app.downloads.submit(task)
    app.toast(f"Downloading: {task.file_name or task.name}", "info")


class ScrollGrid:
    """Focus + scroll bookkeeping for a grid of equally sized cells."""

    def __init__(self, cols: int, cell_h: int, gap: int, view_h: int):
        self.cols, self.cell_h, self.gap, self.view_h = cols, cell_h, gap, view_h
        self.pad = 0                     # fixed content above the first row (Browse page headers)
        self.sel = 0
        self.scroll = 0.0
        self.target = 0.0

    def content_h(self, count: int) -> float:
        rows = (count + self.cols - 1) // self.cols
        return self.pad + max(0, rows * (self.cell_h + self.gap) - self.gap)

    def move(self, action: str, count: int) -> bool:
        """Returns False when the move would leave the grid upwards (focus goes elsewhere)."""
        if count == 0:
            return action != inp.UP
        s = self.sel
        if action == inp.LEFT:
            if s % self.cols == 0:
                return False
            s -= 1
        elif action == inp.RIGHT:
            if s % self.cols == self.cols - 1 or s + 1 >= count:
                return False
            s += 1
        elif action == inp.UP:
            if s - self.cols < 0:
                return False
            s -= self.cols
        elif action == inp.DOWN:
            if s + self.cols >= count:
                if s // self.cols < (count - 1) // self.cols:
                    s = count - 1
                else:
                    return True
            else:
                s += self.cols
        self.sel = s
        self.ensure_visible()
        return True

    def ensure_visible(self) -> None:
        row = self.sel // self.cols
        top = self.pad + row * (self.cell_h + self.gap)
        if row == 0 and self.pad:
            self.target = 0.0 if top + self.cell_h <= self.view_h else top + self.cell_h - self.view_h
        elif top < self.target:
            self.target = top
        elif top + self.cell_h > self.target + self.view_h:
            self.target = top + self.cell_h - self.view_h

    def clamp(self, count: int) -> None:
        max_scroll = max(0, self.content_h(count) - self.view_h)
        self.target = max(0.0, min(self.target, max_scroll))
        self.sel = max(0, min(self.sel, count - 1)) if count else 0

    def update(self, dt: float) -> None:
        self.scroll += (self.target - self.scroll) * min(1.0, dt * 14)
        if abs(self.target - self.scroll) < 0.5:
            self.scroll = self.target

    def drag(self, dy: float, count: int) -> None:
        self.target -= dy
        self.scroll = self.target
        self.clamp(count)
        self.scroll = self.target


def _small_button(screen, surf, rect, label, fn, primary=False, size=18) -> None:
    gfx.button(surf, rect, label, screen.t, primary=primary, size=size)
    screen.add_hit(rect, fn)


# ============================================================================ home
class HomeScreen(Screen):
    COLS = 3

    def __init__(self, app):
        super().__init__(app)
        self.hdr_focus = False
        self.update_rect = None
        self.grid = ScrollGrid(self.COLS, 292, 24, CONTENT_BOTTOM - CONTENT_TOP - 130)
        self.detected: dict[str, str | None] = {}
        self.counts: dict[str, int] = {}
        self.refresh()

    def refresh(self) -> None:
        self.app.reload_games()
        self.detected = {}
        self.counts = {g.id: len(self.app.mods.list(g)) for g in self.app.games if not g.layout_guess}

        def detect():
            games = list(self.app.games)
            paths = {g.id: g.game_dir(self.app.settings.extra_library_paths) for g in games}
            return paths, {g.id: self.app.mods.installed_count(g) for g in games}

        def done(res):
            self.counts = res[1]
            self.detected = res[0]

        run_async(self.app, detect, done)

    def on_resume(self) -> None:
        self.refresh()

    def refresh_counts(self) -> None:
        mods = self.app.mods
        games = list(self.app.games)
        run_async(self.app, lambda: {g.id: mods.installed_count(g) for g in games},
                  lambda c: setattr(self, "counts", c))

    @property
    def count(self) -> int:
        return len(self.app.games) + 1  # + "add game" tile

    def update_label(self) -> str:
        v = str((self.app.update_info or {}).get("latest", "")).lstrip("vV")
        return f"Update v{v}"

    def hints(self):
        if self.hdr_focus:
            return [("A", self.update_label()), ("Y", "Settings"), ("B", "Back to games")]
        return [("A", "Open"), ("Y", "Settings"), ("X", "Game options"), ("VIEW", "Downloads"), ("B", "Exit")]

    def open_settings(self) -> None:
        self.app.push(SettingsScreen(self.app))

    def open_downloads(self) -> None:
        self.app.push(DownloadsScreen(self.app))

    def handle_action(self, a: str) -> None:
        if self.hdr_focus and not self.app.update_available:
            self.hdr_focus = False
            return                                           # the button went away: swallow this press
        if self.hdr_focus:                                   # the Update button in the header has the focus
            if a == inp.A:
                self.app.confirm_update()
            elif a in (inp.DOWN, inp.B):
                self.hdr_focus = False
                if a == inp.B:
                    return
            elif a == inp.Y:
                self.open_settings()
            return
        if a in inp.DIRS:
            if not self.grid.move(a, self.count) and a == inp.UP and self.app.update_available:
                self.hdr_focus = True                        # up from the first row reaches the Update button
        elif a == inp.A:
            self.open(self.grid.sel)
        elif a == inp.X:
            if self.grid.sel < len(self.app.games):
                self.game_menu(self.app.games[self.grid.sel])
            else:
                self.add_game()
        elif a == inp.Y:
            self.open_settings()
        elif a == inp.SELECT:
            self.open_downloads()
        elif a == inp.START:
            self.app.push(MenuDialog(self.app, APP_NAME, ([(self.update_label(), self.app.confirm_update)]
                                                           if self.app.update_available else []) + [
                ("Settings", self.open_settings),
                ("Add a game", self.add_game),
                ("Downloads and installs", self.open_downloads),
                ("Exit", self.app.quit),
            ]))
        elif a == inp.B:
            n = self.app.downloads.active_count()
            extra = (f"\n\n{n} unfinished download(s) will be saved and continue next time you open the app."
                     if n else "")
            confirm(self.app, "Exit DeckNxMods?", "You will return to Steam." + extra, self.app.quit, yes="Exit",
                    no="Stay")

    def add_game(self) -> None:
        """Games in your Steam libraries appear by themselves; this is for anything else."""
        locate_game_folder(self.app)

    def game_menu(self, g: GameProfile) -> None:
        def remove():
            def go():
                delete_user_game(g.id)
                self.app.reload_games()
                self.app.toast(f"Removed {g.name}", "ok")
            confirm(self.app, "Remove this game?", "Only the entry is removed (installed mods stay in the game).",
                    go, yes="Remove")

        items = [("Locate Game Folder...", lambda: locate_game_folder(self.app, g))]
        if g.nexus_url:
            items.append(("Open Nexus Mods page", lambda: self.app.open_url(g.nexus_url)))
        items.append(("Hide from home screen", lambda: (self.app.hide_game(g), self.app.toast(
            f"Hidden: {g.name} (Settings > Restore hidden games)", "info", 4))))
        if any(u.get("id") == g.id for u in _user_entries()):
            items.append(("Remove from the list" if not g.builtin else "Restore default profile", remove))
        path = g.install_dir(self.app.settings.extra_library_paths)
        if path and not self.app.gaming_mode():              # Dolphin has no pad navigation inside Gaming Mode
            items.append(("Open Game Folder (Desktop Mode)", lambda: self.app.open_path(path)))
        self.app.push(MenuDialog(self.app, g.name, items, width=640))

    def open(self, i: int) -> None:
        if i >= len(self.app.games):
            self.add_game()
            return
        g = self.app.games[i]
        if not g.managed:
            self.app.push(GameInfoScreen(self.app, g))
            return
        from .gamescreen import GameScreen
        self.app.push(GameScreen(self.app, g))

    def on_drag(self, dx, dy) -> None:
        self.grid.drag(dy, self.count)

    def update(self, dt) -> None:
        self.grid.clamp(self.count)
        self.grid.update(dt)

    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        s = self.app.settings
        if s.api_key:
            who = f"Signed in as {s.nexus_user}" if s.nexus_user else "API key set"
            who += " (Premium)" if s.nexus_premium and s.nexus_user else " (Free)" if s.nexus_user else ""
        else:
            who = "No API key - open Settings"
        self.draw_header(surf, APP_NAME, back_label="Exit", brand=True)
        # compact touch shortcuts in the header
        sb = pygame.Rect(W - 24, (HEADER_H - gfx.BTN_H) // 2, 0, gfx.BTN_H)    # right edge anchor for Downloads
        n_act = self.app.downloads.active_count()
        label = f"Downloads ({n_act})" if n_act else "Downloads"
        db = pygame.Rect(sb.x - 10 - (gfx.text_size(label, 17, True)[0] + 36), sb.y,
                         gfx.text_size(label, 17, True)[0] + 36, gfx.BTN_H)
        _small_button(self, surf, db, label, self.open_downloads, size=17)
        self.update_rect = None
        if self.app.update_available:                       # only when a newer release exists
            label = self.update_label()
            uw = gfx.text_size(label, 18, True)[0] + 44
            ub = pygame.Rect(db.x - UPDATE_GAP - uw, sb.y, uw, gfx.BTN_H)       # left of Downloads, never over the logo
            self.update_rect = ub
            pulse = 0.5 + 0.5 * math.sin(self.t * 3)
            gfx.rrect(surf, gfx.ACCENT_DIM, ub, 12)
            gfx.rrect(surf, gfx.ACCENT, ub, 12, width=2 + (1 if self.hdr_focus else 0))
            gfx.text(surf, label, ub.center, 18, (255, 255, 255), bold=True, anchor="center")
            if self.hdr_focus:
                gfx.focus_ring(surf, ub, self.t)
            self.add_hit(ub.inflate(8, 8), self.app.confirm_update)

        top = CONTENT_TOP + 14
        gfx.section_title(surf, "Your games", (40, top), 24)
        gfx.text(surf, who, (W - 56, top + 4), 16, gfx.DIM, anchor="topright", max_w=W - 400)
        area = pygame.Rect(40, top + 44, W - 96, CONTENT_BOTTOM - top - 52)
        cw = (area.w - (self.COLS - 1) * 24) // self.COLS
        ch = self.grid.cell_h
        self.grid.view_h = area.h
        clip = gfx.get_clip(surf)
        gfx.set_clip(surf, area.inflate(16, 16))
        for i in range(self.count):
            r = pygame.Rect(area.x + (i % self.COLS) * (cw + 24),
                            area.y + (i // self.COLS) * (ch + 24) - int(self.grid.scroll), cw, ch)
            if r.bottom < area.y - 20 or r.top > area.bottom + 20:
                continue
            focused = i == self.grid.sel
            self.add_hit(r.clip(area), (lambda k=i: (setattr(self.grid, "sel", k), self.open(k))))
            if i == len(self.app.games):
                self._draw_add(surf, r, focused)
            else:
                self._draw_game(surf, r, self.app.games[i], focused)
        gfx.set_clip(surf, clip)
        gfx.scrollbar(surf, area.inflate(16, 0), self.grid.scroll, self.grid.content_h(self.count), area.h,
                      gap=4)

    def _draw_add(self, surf, r, focused) -> None:
        gfx.card(surf, r, focused, 14)
        gfx.line(surf, gfx.ACCENT, (r.centerx - 24, r.centery - 20), (r.centerx + 24, r.centery - 20), 5)
        gfx.line(surf, gfx.ACCENT, (r.centerx, r.centery - 44), (r.centerx, r.centery + 4), 5)
        gfx.text(surf, "Add a game", (r.centerx, r.centery + 40), 22, gfx.TEXT, bold=True, anchor="center")
        gfx.text(surf, "Locate Game Folder", (r.centerx, r.centery + 68), 16, gfx.DIM, anchor="center")

    def _draw_game(self, surf, r, g: GameProfile, focused) -> None:
        gfx.card(surf, r, focused, 14)
        img_r = pygame.Rect(r.x + 1, r.y + 1, r.w - 2, int((r.w - 2) * 215 / 460))
        src = self.app.covers.source(g)            # Steam's cache, else the CDN, else a looked-up cover (new releases)
        img = self.app.images.get(src, img_r.size) if src else None
        if src and img is None and self.app.images.failed(src):
            self.app.covers.mark_failed(g)         # e.g. a 2026 release whose header is not on the classic CDN path
        if img:
            gfx.blit(surf, gfx.rounded_image(img, 14), img_r.topleft)
        else:
            gfx.blit(surf, gfx.rounded_image(gfx.vgradient(img_r.size, (58, 24, 52), gfx.PANEL), 14),
                     img_r.topleft)
            gfx.text(surf, g.name, img_r.center, 26, gfx.TEXT, bold=True, anchor="center", max_w=img_r.w - 30)
        y = img_r.bottom + 12
        gfx.text(surf, g.name, (r.x + 16, y), 21, bold=True, max_w=r.w - 32)
        n = self.counts.get(g.id, 0)
        if g.id not in self.detected:
            status, col = "Looking for the game...", gfx.DIM
        elif self.detected.get(g.id):
            status, col = ("Installed", gfx.OK) if g.managed else ("Installed - info only", gfx.DIM)
        else:
            status, col = "Not found in Steam", gfx.WARN
        gfx.circle(surf, col, (r.x + 22, y + 42), 5)
        gfx.text(surf, status, (r.x + 34, y + 32), 16, col)
        gfx.text(surf, f"{n} installed", (r.right - 16, y + 32), 16, gfx.DIM, anchor="topright")
        gfx.text(surf, f"nexusmods.com/{g.nexus_domain}" if g.nexus_domain else "Not listed on Nexus Mods",
                 (r.x + 16, y + 56), 15, gfx.FAINT, max_w=r.w - 32)


# ====================================================================== mod detail
CATEGORY_LABELS = {"MAIN": "Main file", "OPTIONAL": "Optional", "UPDATE": "Update",
                   "MISCELLANEOUS": "Misc", "OLD_VERSION": "Old version"}


class ModDetailScreen(Screen):
    ORDER = ("gal", "dl", "sel", "page")
    TABS = ("Description",)                    # LB / RB only cycle real views; Nexus pages open from the pill
    PILL = "Posts \u00b7 Bugs \u00b7 Logs \u00b7 Stats"
    SECTIONS = (("Posts", "posts"), ("Bugs", "bugs"), ("Logs", "logs"), ("Stats", "stats"))

    def __init__(self, app, game: GameProfile, mod: dict, source_collection_screen=None):
        super().__init__(app)
        self.game = game
        self.mod = dict(mod)
        self.source_collection_screen = source_collection_screen   # opened from a collection: go back there after a download
        self.files: list[dict] = []
        self.show_old = False
        self.loading = True
        self.files_loading = True
        self.error = ""
        self.focus = "dl"      # gal | dl | sel | page | desc
        self.tab = 0           # index into TABS
        self.gal_i = 0
        self.file_id = 0       # chosen file
        self.desc_scroll = 0.0
        self.desc_lines: list[str] | None = None
        self.load()

    def load(self) -> None:
        client = self.app.client
        mod_id = self.mod["mod_id"]

        def ok_mod(m):
            self.mod.update(m)
            self.desc_lines = None
            self.loading = False

        def err_mod(e):
            self.loading = False
            self.error = str(e)

        def ok_files(fs):
            self.files = fs
            self.files_loading = False
            self._pick_default()

        def err_files(e):
            self.files_loading = False
            self.error = self.error or str(e)

        run_async(self.app, lambda: client.mod(self.game.nexus_domain, mod_id), ok_mod, err_mod)
        run_async(self.app, lambda: client.files(self.game.nexus_domain, mod_id), ok_files, err_files)

    @property
    def visible_files(self) -> list[dict]:
        if self.show_old:
            return self.files
        return [f for f in self.files if f["category"] != "OLD_VERSION"]

    @property
    def chosen(self) -> dict | None:
        files = self.visible_files
        for f in files:
            if f["file_id"] == self.file_id:
                return f
        return files[0] if files else None

    def _pick_default(self) -> None:
        files = self.visible_files
        main = [f for f in files if f["category"] == "MAIN"]
        pick = (main or files or [None])[0]
        self.file_id = pick["file_id"] if pick else 0

    def hints(self):
        return [("A", "Select"), ("X", "Files"), ("Y", "Old files")]

    def handle_action(self, a: str) -> None:
        if a == inp.B:
            self.close()
        elif a == inp.LEFT:
            if self.focus == "sections":
                self.focus = "desc"
            elif self.focus == "desc":
                self.focus = "dl"
            elif self.focus == "gal":
                self.gal_step(-1)
        elif a == inp.RIGHT:
            if self.focus == "gal":
                self.gal_step(1)
            elif self.focus == "desc":
                self.focus = "sections"
            elif self.focus != "sections":
                self.focus = "desc"
        elif a in (inp.UP, inp.DOWN):
            d = -1 if a == inp.UP else 1
            if self.focus == "sections":
                self.focus = "desc"
            elif self.focus == "desc":
                self.desc_scroll = max(0.0, self.desc_scroll + d * 52)
            else:
                i = self.ORDER.index(self.focus)
                self.focus = self.ORDER[max(0, min(len(self.ORDER) - 1, i + d))]
        elif a in (inp.LB, inp.RB):
            # the tab row: Description and the Posts / Bugs / Logs / Stats pill
            row = ("desc", "sections")
            i = row.index(self.focus) if self.focus in row else -1
            self.focus = row[(i + (-1 if a == inp.LB else 1)) % len(row)]
            self.desc_scroll = 0.0
        elif a == inp.A:
            {"gal": self.open_gallery, "dl": self.download_chosen, "sel": self.pick_file, "page": self.open_page,
             "desc": lambda: None, "sections": self.sections_menu}[self.focus]()
        elif a == inp.X:
            self.open_page()
        elif a == inp.Y:
            self.toggle_old()

    def open_page(self) -> None:
        self.app.open_url(f"https://www.nexusmods.com/{self.game.nexus_domain}/mods/{self.mod['mod_id']}?tab=files")

    def sections_menu(self) -> None:
        """Quick jump to the parts of the Nexus mod page the public API does not expose."""
        items = [(label, (lambda t=tab: self.open_section(t))) for label, tab in self.SECTIONS]
        self.app.push(MenuDialog(self.app, "Mod page on Nexus Mods", items, width=520,
                                 message="Opens the page in the browser."))

    def open_section(self, tab: str) -> None:
        self.app.open_url(f"https://www.nexusmods.com/{self.game.nexus_domain}/mods/{self.mod['mod_id']}?tab={tab}")

    @property
    def gallery(self) -> list[str]:
        return gallery_urls(self.mod)

    def gal_step(self, d: int) -> None:
        n = len(self.gallery)
        if n:
            self.gal_i = (self.gal_i + d) % n

    def open_gallery(self) -> None:
        urls = self.gallery
        if urls:
            self.app.push(GalleryViewer(self.app, self.mod.get("name") or "Pictures", urls, self.gal_i))

    def toggle_old(self) -> None:
        self.show_old = not self.show_old
        if not any(f["file_id"] == self.file_id for f in self.visible_files):
            self._pick_default()

    @property
    def is_free(self) -> bool:
        return not self.app.settings.nexus_premium

    def open_files_tab(self) -> None:
        """Free account: the Files tab of this mod in a full browser; "Mod Manager Download" there is handed to the
        running DeckNxMods (nxm://), and a Manual Download in ~/Downloads is picked up by the watcher."""
        self.app.open_mod_files_page(self.game, self.mod)       # also shows the "Waiting for Browser Download" screen

    def download_chosen(self) -> None:
        if self.is_free:
            self.open_files_tab()
            return
        f = self.chosen
        if f:
            self.download(f)
        elif not self.files_loading:
            message(self.app, "No files", "This mod has no downloadable files for this game.")

    def pick_file(self) -> None:
        files = self.visible_files
        if not files:
            return
        items = []
        for f in files:
            cat = CATEGORY_LABELS.get(f["category"], f["category"].title())
            size_txt = f"  -  {human_size(f['size'])}" if f.get("size") else ""
            items.append((f"{f['name']}  -  {vtag(f['version'])}{size_txt}  [{cat}]",
                          (lambda fid=f["file_id"]: setattr(self, "file_id", fid))))
        items.append(("Hide older versions" if self.show_old else "Show older versions", self.toggle_old))
        sel = next((i for i, f in enumerate(files) if f["file_id"] == self.file_id), 0)
        self.app.push(MenuDialog(self.app, "Choose a file / version", items, selected=sel, width=820))

    def download(self, f: dict) -> None:
        task = Task(game=self.game, name=self.mod.get("name") or f["name"], mod_id=self.mod["mod_id"],
                    file_id=f["file_id"], file_name=f["name"], version=f.get("version") or "",
                    thumbnail=self.mod.get("thumbnail") or "", size=f.get("size", 0))
        start_download(self.app, self.game, task)

    def on_drag(self, dx, dy) -> None:
        if self._down_pos and self._down_pos[0] >= 560:
            self.desc_scroll = max(0.0, self.desc_scroll - dy)

    def _meta_cell(self, surf, x, y, w, label, value) -> None:
        gfx.text(surf, label.upper(), (x, y), 12, gfx.FAINT, bold=True)
        gfx.text(surf, value or "-", (x, y + 18), 17, gfx.TEXT, bold=True, max_w=w)

    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        m = self.mod
        self.draw_header(surf, m.get("name") or "Mod", f"{self.game.name}  |  mod #{m['mod_id']}"
                         + (f"  |  by {m['author']}" if m.get("author") else ""),
                         vtag(m.get('version')))
        left = pygame.Rect(32, CONTENT_TOP + 16, 500, CONTENT_BOTTOM - CONTENT_TOP - 28)

        # --- gallery (tap the picture for full screen)
        img_r = pygame.Rect(left.x, left.y, left.w, 196)
        urls = self.gallery
        self.gal_i = min(self.gal_i, max(0, len(urls) - 1))
        src = urls[self.gal_i] if urls else (m.get("picture") or m.get("thumbnail"))
        img = self.app.images.get(src, img_r.size) if src else None
        if img:
            gfx.blit(surf, gfx.rounded_image(img, 14), img_r.topleft)
        else:
            gfx.card(surf, img_r, False, 14)
            if self.loading or (src and self.app.images.is_loading(src)):
                gfx.spinner(surf, img_r.center, self.t)
        if self.focus == "gal":
            gfx.focus_ring(surf, img_r, self.t, 14)
        self.add_hit(img_r, lambda: (setattr(self, "focus", "gal"), self.open_gallery()))
        if len(urls) > 1:
            for side, d in ((img_r.x + 8, -1), (img_r.right - 8 - 48, 1)):
                r = pygame.Rect(side, img_r.centery - 24, 48, 48)
                gfx.alpha_fill(surf, (0, 0, 0), r, 150, 24)
                cx, cy = r.center
                gfx.polygon(surf, gfx.TEXT, [(cx - 6 * d, cy - 11), (cx - 6 * d, cy + 11), (cx + 8 * d, cy)])
                self.add_hit(r.inflate(10, 30), (lambda dd=d: self.gal_step(dd)))
            tag = f"{self.gal_i + 1}/{len(urls)}"
            tw = gfx.text_size(tag, 14, True)[0] + 20
            chip = pygame.Rect(img_r.right - tw - 10, img_r.bottom - 34, tw, 24)
            gfx.alpha_fill(surf, (0, 0, 0), chip, 170, 12)
            gfx.text(surf, tag, chip.center, 14, gfx.TEXT, bold=True, anchor="center")
        y = img_r.bottom + 8
        if len(urls) > 1:
            y = self._draw_thumbs(surf, pygame.Rect(left.x, y, left.w, 60), urls) + 8
        found = self.app.mods.find(self.game, m["mod_id"])
        if found:
            inst = found[0]
            gfx.text(surf, f"Installed: {inst.file_name or inst.name} ({'enabled' if inst.enabled else 'disabled'})",
                     (left.x, y), 16, gfx.OK, max_w=left.w)
        else:
            gfx.text(surf, f"{human_count(m.get('downloads', 0))} downloads  |  "
                           f"{human_count(m.get('endorsements', 0))} endorsements", (left.x, y), 16, gfx.DIM)
        y += 28

        # --- big Download & Install button
        f = self.chosen
        dl = pygame.Rect(left.x, y, left.w, 68)
        fl = self.focus == "dl"
        gfx.rrect(surf, gfx.ACCENT_DIM if fl else gfx.ACCENT, dl, 14)
        if fl:
            gfx.focus_ring(surf, dl, self.t, 14)
        gfx.text(surf, "Download from Mod Page" if self.is_free else "Download & Install", (dl.centerx, dl.y + 24), 26,
                 (255, 255, 255), bold=True, anchor="center")
        sub = ("Opens the Files tab in your browser - use Mod Manager Download" if self.is_free else
               f"{f['name']}  |  {vtag(f['version'])}" + (f"  |  {human_size(f['size'])}" if f.get("size") else "") if f
               else ("Loading files..." if self.files_loading else "No files available"))
        gfx.text(surf, sub, (dl.centerx, dl.y + 50), 14, (255, 220, 245), anchor="center", max_w=dl.w - 40)
        self.add_hit(dl, lambda: (setattr(self, "focus", "dl"), self.download_chosen()))
        y = dl.bottom + 12

        # --- file / version selector
        sel = pygame.Rect(left.x, y, left.w, 60)
        gfx.card(surf, sel, self.focus == "sel", 12)
        gfx.text(surf, "FILE / VERSION", (sel.x + 18, sel.y + 8), 12, gfx.FAINT, bold=True)
        label = (f"{f['name']}  -  {vtag(f['version'])}" if f else "-")
        gfx.text(surf, label, (sel.x + 18, sel.y + 28), 19, gfx.TEXT, bold=True, max_w=sel.w - 90)
        n = len(self.visible_files)
        if n > 1:
            gfx.text(surf, f"{n} files", (sel.right - 56, sel.centery), 14, gfx.DIM, anchor="midright")
        gfx.polygon(surf, gfx.ACCENT, [(sel.right - 40, sel.centery - 5), (sel.right - 22, sel.centery - 5),
                                       (sel.right - 31, sel.centery + 6)])
        self.add_hit(sel, lambda: (setattr(self, "focus", "sel"), self.pick_file()))
        y = sel.bottom + 12

        half = (left.w - 12) // 2
        pg = pygame.Rect(left.x, y, half, gfx.BTN_H)
        gfx.button(surf, pg, "Mod page", self.t, focused=self.focus == "page", size=18)
        self.add_hit(pg, lambda: (setattr(self, "focus", "page"), self.open_page()))
        ob = pygame.Rect(pg.right + 12, y, half, gfx.BTN_H)
        gfx.button(surf, ob, "Hide old files" if self.show_old else "Show old files", self.t, size=18)
        self.add_hit(ob, self.toggle_old)

        # --- right card: author / date strip, tabs, content
        right = pygame.Rect(left.right + 36, left.y, W - left.right - 36 - 32, left.h)
        gfx.card(surf, right, self.focus == "desc", 14)
        cw = (right.w - 44) // 3
        cx = right.x + 22
        self._meta_cell(surf, cx, right.y + 14, cw - 10, "Last updated", fmt_date(m.get("updated")))
        self._meta_cell(surf, cx + cw, right.y + 14, cw - 10, "Created by", m.get("author") or "")
        self._meta_cell(surf, cx + 2 * cw, right.y + 14, cw - 10, "Uploaded by", m.get("uploader") or m.get("author") or "")
        gfx.line(surf, gfx.LINE, (right.x + 16, right.y + 60), (right.right - 16, right.y + 60))
        tx = right.x + 22
        for i, name in enumerate(self.TABS):
            tw = gfx.text_size(name, 18, True)[0] + 36
            tr = pygame.Rect(tx, right.y + 70, tw, 40)
            gfx.rrect(surf, gfx.ACCENT if i == self.tab else gfx.BG2, tr, 20)
            if i != self.tab:
                gfx.rrect(surf, gfx.LINE, tr, 20, width=1)
            gfx.text(surf, name, tr.center, 18, gfx.TEXT, bold=True, anchor="center")
            self.add_hit(tr, (lambda k=i: (setattr(self, "tab", k), setattr(self, "desc_scroll", 0.0))))
            tx = tr.right + 10
        pw = gfx.text_size(self.PILL, 17, True)[0] + 40
        pill = pygame.Rect(tx, right.y + 70, pw, 40)
        gfx.rrect(surf, gfx.PANEL_HI, pill, 20)
        gfx.rrect(surf, gfx.ACCENT if self.focus == "sections" else gfx.LINE, pill, 20,
                  width=2 if self.focus == "sections" else 1)
        gfx.text(surf, self.PILL, pill.center, 17, gfx.TEXT, bold=True, anchor="center")
        if self.focus == "sections":
            gfx.focus_ring(surf, pill, self.t, 20)
        self.add_hit(pill, lambda: (setattr(self, "focus", "sections"), self.sections_menu()))
        inner = pygame.Rect(right.x + 22, right.y + 124, right.w - 44, right.h - 138)
        if self.desc_lines is None and not self.loading:
            body = strip_markup(m.get("description") or "") or m.get("summary") or ""
            summary = m.get("summary") or ""
            text_all = (summary + "\n\n" + body) if summary and not body.startswith(summary[:40]) else body
            self.desc_lines = gfx.wrap(text_all or "No description.", 18, inner.w)
        if self.loading:
            gfx.spinner(surf, inner.center, self.t)
        elif self.error and not self.desc_lines:
            for i, ln in enumerate(gfx.wrap(self.error, 17, inner.w, max_lines=6)):
                gfx.text(surf, ln, (inner.x, inner.y + i * 24), 17, gfx.ERR)
        else:
            lh = 26
            total = len(self.desc_lines) * lh
            self.desc_scroll = max(0.0, min(self.desc_scroll, max(0, total - inner.h)))
            clip = gfx.get_clip(surf)
            gfx.set_clip(surf, inner)
            first = int(self.desc_scroll // lh)
            for i in range(first, min(len(self.desc_lines), first + inner.h // lh + 2)):
                gfx.text(surf, self.desc_lines[i], (inner.x, inner.y + i * lh - int(self.desc_scroll)), 18)
            gfx.set_clip(surf, clip)
            gfx.scrollbar(surf, right, self.desc_scroll, total, inner.h, gap=6)
        self.add_hit(right, lambda: setattr(self, "focus", "desc"))

    def _draw_thumbs(self, surf, strip, urls) -> int:
        """Row of small previews under the main picture; the active one has a magenta frame."""
        tw, th, gap = 96, 54, 8
        per = max(1, (strip.w + gap) // (tw + gap))
        first = max(0, min(self.gal_i - per // 2, len(urls) - per))
        clip = gfx.get_clip(surf)
        gfx.set_clip(surf, strip.inflate(4, 4))
        for k in range(first, min(len(urls), first + per)):
            r = pygame.Rect(strip.x + (k - first) * (tw + gap), strip.y + 3, tw, th)
            img = self.app.images.get(urls[k], r.size)
            if img:
                gfx.blit(surf, gfx.rounded_image(img, 8), r.topleft)
            else:
                gfx.rrect(surf, gfx.BG2, r, 8)
            if k == self.gal_i:
                gfx.rrect(surf, gfx.ACCENT, r.inflate(6, 6), 10, width=3)
            else:
                gfx.alpha_fill(surf, (0, 0, 0), r, 90, 8)
            self.add_hit(r, (lambda kk=k: setattr(self, "gal_i", kk)))
        gfx.set_clip(surf, clip)
        return strip.y + th + 6


# ======================================================================== downloads
class DownloadsScreen(Screen):
    ROW_H = 92

    def __init__(self, app):
        super().__init__(app)
        self.sel = 0
        self.scroll = 0.0

    def hints(self):
        return [("X", "Cancel task"), ("Y", "Clear finished"), ("B", "Back")]

    def tasks(self):
        return list(reversed(self.app.downloads.tasks))

    def clear(self) -> None:
        self.app.downloads.clear_finished()
        self.sel = 0

    def handle_action(self, a):
        tasks = self.tasks()
        if a == inp.B:
            self.close()
        elif a == inp.UP:
            self.sel = max(0, self.sel - 1)
        elif a == inp.DOWN:
            self.sel = min(max(0, len(tasks) - 1), self.sel + 1)
        elif a == inp.X and tasks:
            tasks[self.sel].cancel.set()
        elif a == inp.Y:
            self.clear()
        elif a == inp.A and tasks and tasks[self.sel].state == "error":
            message(self.app, "Error details", tasks[self.sel].error)

    def on_drag(self, dx, dy):
        self.scroll -= dy

    def draw(self, surf):
        surf.fill(gfx.BG)
        self.draw_header(surf, "Downloads & installs", "Task queue")
        cb = pygame.Rect(W - 28 - 200, (HEADER_H - gfx.BTN_H) // 2, 200, gfx.BTN_H)
        _small_button(self, surf, cb, "Clear finished", self.clear)
        tasks = self.tasks()
        area = pygame.Rect(32, CONTENT_TOP + 20, W - 78, CONTENT_BOTTOM - CONTENT_TOP - 36)
        if not tasks:
            gfx.text(surf, "No tasks yet.", (area.centerx, area.centery - 10), 24, gfx.TEXT, anchor="center")
            gfx.text(surf, "Downloads and installs from the mod browser show up here.",
                     (area.centerx, area.centery + 24), 17, gfx.DIM, anchor="center")
            return
        pitch = self.ROW_H + 10
        self.sel = min(self.sel, len(tasks) - 1)
        top = self.sel * pitch
        if getattr(self, "_seen", None) != self.sel:
            self._seen = self.sel
            if top < self.scroll:
                self.scroll = top
            elif top + self.ROW_H > self.scroll + area.h:
                self.scroll = top + self.ROW_H - area.h
        self.scroll = max(0.0, min(self.scroll, max(0, len(tasks) * pitch - 10 - area.h)))
        clip = gfx.get_clip(surf)
        gfx.set_clip(surf, area.inflate(10, 10))
        for i, task in enumerate(tasks):
            r = pygame.Rect(area.x, area.y + i * pitch - int(self.scroll), area.w, self.ROW_H)
            if r.bottom < area.y - 10 or r.top > area.bottom + 10:
                continue
            gfx.card(surf, r, i == self.sel, 12)
            col = {"done": gfx.OK, "error": gfx.ERR, "cancelled": gfx.DIM,
                   "choose": gfx.WARN}.get(task.state, gfx.ACCENT)
            right_w = 130 if task.active else 0
            gfx.text(surf, task.name, (r.x + 20, r.y + 12), 20, bold=True, max_w=r.w - 340 - right_w)
            st = task.status
            if task.state == "downloading" and task.total_bytes:
                st += f"  {human_size(task.done_bytes)} / {human_size(task.total_bytes)}"
            gfx.text(surf, st, (r.right - 20 - right_w, r.y + 14), 17, col, anchor="topright", max_w=320)
            sub = f"{task.game.name}" + (f"  |  {task.file_name}" if task.file_name else "")
            if task.error:
                sub = task.error
            gfx.text(surf, sub, (r.x + 20, r.y + 42), 15, gfx.ERR if task.error else gfx.DIM,
                     max_w=r.w - 40 - right_w)
            if task.active:
                bar = (r.x + 20, r.bottom - 20, r.w - 40 - right_w, 8)
                if task.state == "downloading" and task.total_bytes:
                    gfx.progress_bar(surf, bar, task.progress, col)
                else:  # indeterminate
                    gfx.progress_bar(surf, bar, 0)
                    seg = pygame.Rect(0, 0, 120, 8)
                    seg.topleft = (bar[0] + int((bar[2] - 120) * ((self.t * 0.6) % 1)), bar[1])
                    gfx.rrect(surf, col, seg, 4)
                xb = pygame.Rect(r.right - 16 - 110, r.y + 20, 110, gfx.BTN_H)
                gfx.button(surf, xb, "Cancel", self.t, size=17)
                self.add_hit(xb, (lambda tk=task: tk.cancel.set()))
            self.add_hit(r, (lambda k=i: self._tap(k)))
        gfx.set_clip(surf, clip)
        gfx.scrollbar(surf, area, self.scroll, len(tasks) * pitch - 10, area.h, gap=8)

    def _tap(self, k):
        self.sel = k
        t = self.tasks()[k]
        if t.state == "error":
            message(self.app, "Error details", t.error)


# ========================================================================= settings
BANDWIDTH_LABELS = {0: "Unlimited"}


def _fmt_bandwidth(kb: int) -> str:
    if kb == 0:
        return "Unlimited"
    return f"{kb // 1024} MB/s" if kb >= 1024 else f"{kb} KB/s"


SPEED_LABELS = {0.75: "Slow", 1.0: "Normal", 1.5: "Fast", 2.0: "Very fast"}


class SettingsScreen(Screen):
    """Two-column settings: categories on the left, options with descriptions on the right."""
    CTRL_W = 330

    def __init__(self, app):
        super().__init__(app)
        self.col = 0            # 0 = categories, 1 = options
        self.cat = 0
        self.opt = 0
        self.scroll = 0.0
        self.checking = False
        self._ctl: list = []
        self._geom: list = []
        self._sl = None
        self._ensure = False
        self.panel = pygame.Rect(0, 0, 1, 1)

    # ---------------------------------------------------------------- model
    def categories(self):
        s = self.app.settings
        key = s.api_key
        masked = ("*" * 8 + key[-4:]) if key else "not set"
        if self.checking:
            acct, acol = "Checking...", gfx.DIM
        elif s.nexus_user:
            acct, acol = f"{s.nexus_user}  -  {'Premium' if s.nexus_premium else 'Free'}", \
                (gfx.OK if s.nexus_premium else gfx.WARN)
        else:
            acct, acol = "Not verified", gfx.DIM
        adult_state = {True: "on", False: "off", None: "unknown - verify your key"}[s.nexus_adult]
        adult_desc = ("Hide: never show 18+ mods.  Follow Nexus profile: use the Adult Content setting of your "
                      f"Nexus account (currently {adult_state}).  Show: always show 18+ mods.")
        return [
            ("Account & API", [
                dict(kind="info", label="Nexus Mods account", value=acct, color=acol, button="Verify",
                     fn=self.validate,
                     desc="Shows your account type. Premium accounts can download directly in the app; "
                          "Free accounts install files they downloaded in a browser (Downloaded tab)."),
                dict(kind="button", label="API key", value=masked, button="Edit", fn=self.edit_key,
                     desc="Your personal Nexus Mods API key. It is stored only on this device."),
                dict(kind="button", label="Paste API key from clipboard", button="Paste", fn=self.paste_key,
                     button2="Clear", fn2=self.clear_key,
                     desc="Copy the key in a browser first, then paste it here. Clear removes the saved key."),
                dict(kind="button", label="Load key from a file", button="Load", fn=self.load_key_file,
                     desc="Reads ~/nexus_apikey.txt or a *apikey*.txt file from ~/Downloads."),
                dict(kind="button", label="Where do I find my key?", button="Open", fn=self.open_key_page,
                     desc="Opens next.nexusmods.com/settings/api-keys. Your key is the \"Personal API Key\" section at the very "
                          "bottom of that page - scroll all the way down."),
                dict(kind="cycle", label="Adult content filter (NSFW)", values=list(config.ADULT_MODES),
                     get=lambda: s.adult_mode, set=self.set_adult, desc=adult_desc,
                     fmt=lambda v: {"hide": "Hide", "profile": "Follow Nexus profile", "show": "Show"}[v]),
            ]),
            ("Downloads & Storage", [
                dict(kind="slider", label="Parallel downloads", values=[1, 2, 3, 4],
                     get=lambda: s.parallel_downloads, set=lambda v: self.put("parallel_downloads", v),
                     fmt=str, desc="How many files are downloaded at the same time."),
                dict(kind="slider", label="Download-ahead buffer", values=list(config.DOWNLOAD_AHEAD_STEPS),
                     get=lambda: s.download_ahead, set=lambda v: self.put("download_ahead", v),
                     fmt=lambda v: f"{v} file{'s' if v != 1 else ''}",
                     desc="How many finished downloads may wait to be unpacked before new downloads start."),
                dict(kind="toggle", label="Unpack ahead", get=lambda: s.unpack_ahead,
                     set=lambda v: self.put("unpack_ahead", v),
                     desc="Unpack and install in the background while the next file is still downloading."),
                dict(kind="slider", label="Bandwidth limit", values=list(config.BANDWIDTH_STEPS_KB),
                     get=lambda: s.bandwidth_kb, set=lambda v: self.put("bandwidth_kb", v), fmt=_fmt_bandwidth,
                     desc="Caps the total download speed so the connection stays usable for other things."),
                dict(kind="slider", label="Disk Safety", values=list(config.DISK_SAFETY_STEPS_GB),
                     get=lambda: s.min_free_gb, set=lambda v: self.put("min_free_gb", v),
                     fmt=lambda v: "Off" if v == 0 else f"{v} GB free",
                     desc="Blocks a download or install if less than this much free space would be left."),
                dict(kind="cycle", label="After browser download", values=list(config.AFTER_BROWSER_MODES),
                     get=lambda: s.after_browser, set=lambda v: self.put("after_browser", v),
                     fmt=lambda v: {"close": "Close browser", "focus": "Switch to app",
                                    "stay": "Stay in browser"}[v],
                     desc="Free accounts: what happens when DeckNxMods catches the download (the nxm:// link or a "
                          "file in ~/Downloads). Close browser also returns to the app; Stay in browser is handy "
                          "when downloading several mods at once."),
                dict(kind="toggle", label="Keep downloaded archives", get=lambda: s.keep_archives,
                     set=lambda v: self.put("keep_archives", v),
                     desc="Keep the .zip/.7z/.rar files after installing (lets you reinstall without downloading)."),
            ]),
            ("Content & Display", [
                dict(kind="cycle", label="Mod language", values=list(config.LANGUAGES),
                     get=lambda: s.mod_language, set=lambda v: self.put("mod_language", v),
                     fmt=lambda v: v or "Any",
                     desc="Browse only lists mods that are available in this language."),
                dict(kind="slider", label="Touch scroll speed", values=list(config.TOUCH_SPEEDS),
                     get=lambda: s.touch_speed, set=lambda v: self.put("touch_speed", v),
                     fmt=lambda v: SPEED_LABELS.get(v, str(v)),
                     desc="How far lists move when you drag with a finger."),
                dict(kind="toggle", label="Show every supported game", get=lambda: s.show_all_games,
                     set=self._set_show_all,
                     desc="Installed Steam games from the built-in catalog appear automatically. Turn this on to list all of them."),
                dict(kind="toggle", label="Show unlisted Steam apps", get=lambda: s.show_unlisted_apps,
                     set=lambda v: (self.put("show_unlisted_apps", bool(v)), self.app.reload_games()),
                     desc="Steam apps without a Nexus Mods page (tools like Lossless Scaling) are hidden by default."),
                dict(kind="button", label="Hidden games", value=str(len(s.hidden_games)), button="Restore",
                     fn=self.restore_hidden,
                     desc="Games you hid with X > Hide from home screen, plus live-service titles hidden by default."),
                dict(kind="toggle", label="Controller hints", get=lambda: s.show_hints,
                     set=lambda v: self.put("show_hints", v),
                     desc="Show the button hints (A / B / X / Y) in the bar at the bottom of each screen."),
            ]),
            ("Diagnostics", [
                dict(kind="button", label="Report Error (Save Log & GitHub)", button="Report", fn=self.report_github,
                     desc="Cleans the last log lines of your API key, account name, home folder and Steam ID, saves "
                          "them to ~/Downloads/DeckNxMods-error-report.txt, copies them to the clipboard and opens a "
                          "pre-filled GitHub issue. No GitHub account needed: just send the saved file."),
                dict(kind="button", label="Report a problem", button="Open", fn=self.report,
                     desc="Review the diagnostic report and export anonymized logs to ~/Downloads."),
                dict(kind="button", label="Steam libraries", value=str(len(self.app.library_paths())),
                     button="Show", fn=self.show_libraries,
                     desc="Steam library folders found on this device, including the SD card."),
                dict(kind="button", label="Extra Steam library path",
                     value=", ".join(s.extra_library_paths) or "none", button="Edit", fn=self.add_library,
                     desc="Add a library that is not detected automatically."),
                dict(kind="button", label="Add DeckNxMods to Steam", button="Add", fn=self.add_to_steam,
                     desc="Creates a Non-Steam Game shortcut with artwork (best done with Steam closed)."),
                dict(kind="button", label="Register NXM handler", button="Register", fn=self.register_nxm,
                     value=("registered" if self._nxm_ok() else "not registered"),
                     color=gfx.OK if self._nxm_ok() else gfx.WARN,
                     desc="Makes \"Mod Manager Download\" on Nexus Mods send the file to DeckNxMods "
                          "(Desktop Mode browser)."),
                dict(kind="button", label="Export Backup", button="Export", fn=self.export_backup,
                     desc="Saves settings, game profiles, mod profiles and the mod registry to "
                          "~/Downloads/DeckNxMods-backup-<date>.zip (mod files are not included)."),
                dict(kind="button", label="Import Backup", button="Import", fn=self.import_backup,
                     desc="Restores a backup zip. Your current API key can be kept."),
            ]),
            ("Updates & About", [
                dict(kind="button", label="App updates", button="Check",
                     value=self._update_text(), color=gfx.OK if self.app.update_available else gfx.DIM,
                     fn=self.app.check_update, desc="Checks GitHub Releases for a newer DeckNxMods. "
                     "Your API key and all data in ~/.config/DeckNxMods are never touched by an update."),
                dict(kind="button", label="Update & Restart", button="Update", fn=self._do_update,
                     value=("v" + self.app.update_info["latest"] + " ready") if self.app.update_available else "",
                     color=gfx.OK, desc="Downloads the new release, verifies its SHA-256, installs it and "
                     "restarts DeckNxMods."),
                dict(kind="info", label="Version", value=f"{APP_NAME} {__version__}", button="About",
                     fn=self.about, desc="Data folder: " + config.DATA_DIR),
                dict(kind="info", label="Not affiliated with Nexus Mods", value="", button="Read",
                     fn=self.about, desc=DISCLAIMER),
            ]),
        ]

    def options(self):
        cats = self.categories()
        self.cat = max(0, min(self.cat, len(cats) - 1))
        return cats[self.cat][1]

    def put(self, name: str, value) -> None:
        setattr(self.app.settings, name, value)
        self.app.settings.save()

    def restore_hidden(self) -> None:
        n = self.app.restore_hidden_games()
        self.app.toast(f"Restored {n} hidden game(s)" if n else "No hidden games", "ok")

    def _set_show_all(self, v) -> None:
        self.put("show_all_games", bool(v))
        self.app.reload_games()

    def set_adult(self, v: str) -> None:
        st = self.app.settings
        st.adult_mode = v
        st.save()
        if v == "profile" and st.api_key:
            self.fetch_preferences()

    # ---------------------------------------------------------------- input
    def hints(self):
        return [("A", "Change"), ("B", "Back")]

    def go_back(self) -> None:
        self.close()

    def _cur_idx(self, o):
        vals = o["values"]
        cur = o["get"]()
        return vals.index(cur) if cur in vals else 0

    def adjust(self, o, d: int) -> bool:
        if o["kind"] not in ("slider", "cycle"):
            return False
        vals = o["values"]
        i = self._cur_idx(o)
        j = max(0, min(len(vals) - 1, i + d)) if o["kind"] == "slider" else (i + d) % len(vals)
        if j != i:
            o["set"](vals[j])
        return True

    def activate(self, o) -> None:
        k = o["kind"]
        if k == "toggle":
            o["set"](not o["get"]())
        elif k == "cycle":
            self.adjust(o, 1)
        elif k in ("button", "info") and o.get("fn"):
            o["fn"]()

    def handle_action(self, a: str) -> None:
        cats = self.categories()
        if self.col == 0:
            if a == inp.UP:
                self.cat = (self.cat - 1) % len(cats)
                self.opt, self.scroll = 0, 0.0
            elif a == inp.DOWN:
                self.cat = (self.cat + 1) % len(cats)
                self.opt, self.scroll = 0, 0.0
            elif a in (inp.RIGHT, inp.A):
                self.col = 1
                self._ensure = True
            elif a == inp.B:
                self.close()
            return
        opts = cats[self.cat][1]
        self.opt = max(0, min(self.opt, len(opts) - 1))
        if a == inp.UP:
            self.opt = max(0, self.opt - 1)
            self._ensure = True
        elif a == inp.DOWN:
            self.opt = min(len(opts) - 1, self.opt + 1)
            self._ensure = True
        elif a in (inp.LEFT, inp.RIGHT):
            if not self.adjust(opts[self.opt], -1 if a == inp.LEFT else 1) and a == inp.LEFT:
                self.col = 0
        elif a in (inp.LB, inp.RB):
            self.cat = (self.cat + (-1 if a == inp.LB else 1)) % len(cats)
            self.opt, self.scroll = 0, 0.0
        elif a == inp.A:
            self.activate(opts[self.opt])
        elif a == inp.B:
            self.col = 0

    # ------------------------------------------------------- pointer / sliders
    def _slide(self, pos) -> None:
        o, rect = self._sl
        if not self.panel.collidepoint((pos[0], min(max(pos[1], self.panel.y), self.panel.bottom - 1))):
            return
        vals = o["values"]
        track_x, track_w = rect.x + 14, rect.w - 28
        i = int(round((pos[0] - track_x) / max(1, track_w) * (len(vals) - 1)))
        i = max(0, min(len(vals) - 1, i))
        if vals[i] != o["get"]():
            o["set"](vals[i])

    def pointer_down(self, pos) -> None:
        self._sl = None
        if self.panel.collidepoint(pos):
            for rect, o, kind in self._ctl:
                if kind == "slider" and rect.collidepoint(pos):
                    self._sl = (o, rect)
                    self.col = 1
                    self._slide(pos)
                    return
        super().pointer_down(pos)

    def pointer_move(self, pos) -> None:
        if self._sl:
            self._slide(pos)
            return
        super().pointer_move(pos)

    def pointer_up(self, pos) -> None:
        if self._sl:
            self._sl = None
            return
        super().pointer_up(pos)

    def on_drag(self, dx, dy):
        if self._down_pos and self._down_pos[0] > 330:
            self.scroll -= dy

    # --------------------------------------------------------------- actions
    def edit_key(self):
        def done(v):
            v = v.strip()
            self.app.set_api_key(v)
            if v:
                self.validate()

        self.app.push(KeyboardDialog(self.app, "Nexus Mods API key", self.app.settings.api_key, done,
                                     secret=True, placeholder="paste or type your key",
                                     help_text="Tip: use the Paste key, or Steam + X to open Steam's keyboard."))

    def clear_key(self):
        if not self.app.settings.api_key:
            self.app.toast("There is no API key to clear", "info")
            return
        self.app.set_api_key("")
        self.app.toast("API key cleared", "ok")

    def paste_key(self):
        key = read_clipboard().strip().split()
        key = key[0] if key else ""
        if len(key) < 20:
            self.app.toast("The clipboard does not contain an API key", "warn", 5)
            return
        self.app.set_api_key(key)
        self.app.toast("API key pasted", "ok")
        self.validate()

    def load_key_file(self):
        cands = [os.path.expanduser("~/nexus_apikey.txt"), os.path.expanduser("~/apikey.txt")]
        for d in ("~/Downloads", "~/Desktop", "~"):
            cands += glob.glob(os.path.join(os.path.expanduser(d), "*apikey*.txt"))
            cands += glob.glob(os.path.join(os.path.expanduser(d), "*api_key*.txt"))
        for c in cands:
            try:
                with open(c, "r", encoding="utf-8") as fh:
                    key = fh.read().strip().split()[0]
            except (OSError, IndexError):
                continue
            if len(key) > 20:
                self.app.set_api_key(key)
                self.app.toast(f"Key loaded from {c}", "ok")
                self.validate()
                return
        message(self.app, "No key file found",
                "Save your API key to ~/nexus_apikey.txt (for example in Desktop Mode) and try again.")

    def validate(self):
        if not self.app.settings.api_key:
            message(self.app, "No API key", "Enter or paste your API key first.")
            return
        self.checking = True

        def ok(info):
            self.checking = False
            s = self.app.settings
            s.nexus_user = info.get("name") or ""
            s.nexus_premium = bool(info.get("is_premium"))
            s.save()
            log.register_secret(s.api_key)
            log.info("Nexus account validated: %s premium=%s", s.nexus_user, s.nexus_premium)
            self.app.toast(f"Key accepted: {s.nexus_user}" + (" (Premium)" if s.nexus_premium else " (Free)"), "ok")
            self.fetch_preferences()

        def err(e):
            self.checking = False
            self.app.settings.nexus_user = ""
            self.app.settings.save()
            message(self.app, "API key problem", str(e))

        run_async(self.app, self.app.client.validate, ok, err)

    def open_key_page(self):
        message(self.app, "API key", "Sign in at nexusmods.com, open Account Settings > API Keys and copy the "
                                     "\"Personal API Key\" at the very bottom of the page (scroll all the way down).",
                then=lambda: self.app.open_url("https://next.nexusmods.com/settings/api-keys"))

    def fetch_preferences(self):
        def ok(pref):
            st = self.app.settings
            st.nexus_adult = bool(pref.get("adult")) if "adult" in pref else None
            st.save()

        run_async(self.app, self.app.client.preferences, ok, lambda e: log.warning("preferences: %s", e))

    def report_github(self):
        self.app.report_error()

    def report(self):
        from .extra import ReportScreen
        self.app.push(ReportScreen(self.app))

    def show_libraries(self):
        libs = self.app.library_paths()
        message(self.app, "Steam libraries", "\n".join(libs) or "No Steam libraries found.")

    def add_library(self):
        def done(v):
            v = v.strip()
            s = self.app.settings
            s.extra_library_paths = [v] if v else []
            s.save()
        self.app.push(KeyboardDialog(self.app, "Extra Steam library path",
                                     ", ".join(self.app.settings.extra_library_paths), done,
                                     placeholder="/run/media/deck/SD/SteamLibrary"))

    def _update_text(self) -> str:
        a = self.app
        if a.update_state:
            return a.update_state
        if a.update_available:
            return f"v{__version__} -> v{a.update_info['latest']} available"
        return f"v{__version__}" + (" - up to date" if a.update_info else "")

    def _do_update(self):
        if self.app.update_available:
            self.app.confirm_update()
        else:
            self.app.toast("No newer version - press Check first", "info")

    def _nxm_ok(self) -> bool:
        if getattr(self, "_nxm_cache", None) is None:          # one xdg-mime query, not one per frame
            self._nxm_cache = nxm_register.is_registered()
        return self._nxm_cache

    def register_nxm(self):
        try:
            path = nxm_register.register()
            self._nxm_cache = None
        except OSError as e:
            message(self.app, "Could not register", str(e))
            return
        message(self.app, "NXM handler registered",
                f"{path}\n\nClick \"Mod Manager Download\" on Nexus Mods in your browser; the mod is queued in "
                "DeckNxMods. If the browser asks which app to use, choose DeckNxMods.")

    def export_backup(self):
        def go(with_secrets: bool):
            def ok(path):
                message(self.app, "Backup saved", path + ("\n\nIt contains your API key - keep it private."
                                                         if with_secrets else ""))

            run_async(self.app, lambda: backup.export_backup(include_secrets=with_secrets), ok,
                      lambda e: self.app.toast(f"Backup failed: {e}", "error", 6))

        self.app.push(MenuDialog(self.app, "Export Backup", [
            ("Export without my API key (safe to share)", lambda: go(False)),
            ("Export including my API key", lambda: go(True)),
            ("Cancel", None)], message="Settings, game profiles, mod profiles and the installed-mod registry go "
                                       "into one zip in ~/Downloads."))

    def import_backup(self):
        from .extra import FilePicker

        def picked(path):
            try:
                info = backup.inspect(path)
            except ValueError as e:
                message(self.app, "Cannot import", str(e))
                return

            def go(keep_key: bool):
                def ok(n):
                    new = config.Settings.load()
                    self.app.settings.__dict__.update(new.__dict__)
                    self.app.set_api_key(self.app.settings.api_key)
                    self.app.mods._cache.clear()
                    self.app.reload_games()
                    message(self.app, "Backup restored", f"{n} file(s) restored. Restart DeckNxMods to be safe.")

                run_async(self.app, lambda: backup.import_backup(path, keep_current_secrets=keep_key), ok,
                          lambda e: self.app.toast(f"Import failed: {e}", "error", 6))

            self.app.push(MenuDialog(self.app, "Import Backup", [
                ("Restore - keep my current API key", lambda: go(True)),
                ("Restore everything from the backup", lambda: go(False)),
                ("Cancel", None)],
                message=f"Backup from {info.get('created', '?')} (v{info.get('version', '?')}). Current settings, "
                        "profiles and the mod registry are replaced. Mod files themselves are not part of a backup, "
                        "so this is meant for the same device.", width=720))

        self.app.push(FilePicker(self.app, os.path.expanduser("~/Downloads"), picked, "Import Backup"))

    def add_to_steam(self):
        from .. import art, steam_shortcuts
        import sys
        if not getattr(sys, "frozen", False):
            message(self.app, "Not available", "Adding to Steam works in the packaged SteamOS build.")
            return

        def go():
            art_dir = os.path.join(config.DATA_DIR, "art")
            art.export_art(art_dir)
            files = steam_shortcuts.add_shortcut(os.path.abspath(sys.executable), art_dir,
                                                 launch_options=steam_shortcuts.DEFAULT_LAUNCH_OPTIONS)
            if files:
                message(self.app, "Added to Steam",
                        "Shortcut saved. Restart Steam to see it. If Steam was running it may overwrite the "
                        "change - the install.sh script is the most reliable way.")
            else:
                message(self.app, "Steam not found", "The Steam userdata folder was not found.")

        confirm(self.app, "Add to Steam?", "This writes a DeckNxMods shortcut to shortcuts.vdf.", go, yes="Add")

    def about(self):
        message(self.app, f"{APP_NAME} {__version__}",
                "Nexus Mods manager for Steam Deck.\n\nControls: D-pad / stick to move, A select, B back, "
                "X / Y actions, LB / RB tabs, MENU options, VIEW launch game. Every screen also works with "
                "touch: tap to select, drag to scroll.\n\n"
                f"{DISCLAIMER}\n\nData: {config.DATA_DIR}\nConfig: {config.CONFIG_DIR}")

    # ----------------------------------------------------------------- draw
    def draw(self, surf):
        surf.fill(gfx.BG)
        self.draw_header(surf, "Settings", "Account, downloads, display, diagnostics and updates")
        cats = self.categories()
        top = CONTENT_TOP + 16
        left = pygame.Rect(32, top, 290, CONTENT_BOTTOM - top - 12)
        y = left.y
        for i, (name, opts) in enumerate(cats):
            r = pygame.Rect(left.x, y, left.w, 64)
            sel = i == self.cat
            focused = sel and self.col == 0
            if sel and not focused:
                gfx.rrect(surf, gfx.ACCENT_SOFT, r, 12)
            else:
                gfx.card(surf, r, focused, 12)
            if sel:
                gfx.rrect(surf, gfx.ACCENT, (r.x + 10, r.y + 14, 5, r.h - 28), 2)
            gfx.text(surf, name, (r.x + 30, r.centery), 20, gfx.TEXT, bold=sel, anchor="midleft", max_w=r.w - 50)
            self.add_hit(r, (lambda k=i: self._tap_cat(k)))
            y += 74

        panel = pygame.Rect(346, top, W - 346 - 32 - 14, CONTENT_BOTTOM - top - 12)
        self.panel = panel
        gfx.card(surf, panel, False, 14)
        gfx.section_title(surf, cats[self.cat][0], (panel.x + 24, panel.y + 18), 24)
        area = pygame.Rect(panel.x + 14, panel.y + 66, panel.w - 28, panel.h - 78)
        opts = cats[self.cat][1]
        self._ctl = []
        # row geometry
        text_w = area.w - 48 - self.CTRL_W
        rows = []
        yy = 0
        for o in opts:
            lines = gfx.wrap(o.get("desc", ""), 15, text_w if o["kind"] != "info" or True else area.w)
            h = max(78, 26 + 28 + len(lines) * 20 + 14)
            rows.append((yy, h, lines))
            yy += h + 8
        total = yy - 8
        self.opt = max(0, min(self.opt, len(opts) - 1))
        if self._ensure and self.col == 1:
            ry, rh, _ = rows[self.opt]
            if ry < self.scroll:
                self.scroll = ry
            elif ry + rh > self.scroll + area.h:
                self.scroll = ry + rh - area.h
            self._ensure = False
        self.scroll = max(0.0, min(self.scroll, max(0, total - area.h)))
        clip = gfx.get_clip(surf)
        gfx.set_clip(surf, area)             # exactly the list area: rows slide cleanly under the section title
        for i, (o, (ry, rh, lines)) in enumerate(zip(opts, rows)):
            r = pygame.Rect(area.x, area.y + ry - int(self.scroll), area.w, rh)
            if r.bottom < area.y or r.top > area.bottom:
                continue
            focused = self.col == 1 and i == self.opt
            gfx.rrect(surf, gfx.PANEL_HI if focused else gfx.BG2, r, 12)
            gfx.rrect(surf, gfx.ACCENT if focused else gfx.LINE, r, 12, width=2 if focused else 1)
            self.add_hit(r.clip(area), (lambda k=i: self._tap_row(k)))
            gfx.text(surf, o["label"], (r.x + 20, r.y + 14), 20, gfx.TEXT, bold=True, max_w=text_w)
            for j, ln in enumerate(lines):
                gfx.text(surf, ln, (r.x + 20, r.y + 44 + j * 20), 15, gfx.DIM)
            self._draw_control(surf, r, o, i, area)
        gfx.set_clip(surf, clip)
        gfx.scrollbar(surf, area, self.scroll, total, area.h, gap=6)

    def _draw_control(self, surf, r, o, i, area) -> None:
        k = o["kind"]
        cx0 = r.right - 20 - self.CTRL_W + 10
        cw = self.CTRL_W - 10
        if k == "toggle":
            sw = pygame.Rect(r.right - 20 - 68, r.centery - 18, 68, 36)
            on = bool(o["get"]())
            gfx.toggle_switch(surf, sw, on)
            gfx.text(surf, "On" if on else "Off", (sw.x - 12, sw.centery), 17, gfx.TEXT if on else gfx.DIM,
                     anchor="midright")
            self.add_hit(sw.inflate(20, 12).clip(area), (lambda oo=o, ii=i: (setattr(self, "opt", ii),
                                                                          setattr(self, "col", 1), self.activate(oo))))
        elif k == "slider":
            vals = o["values"]
            idx = self._cur_idx(o)
            gfx.text(surf, o["fmt"](vals[idx]), (r.right - 24, r.y + 14), 18, gfx.ACCENT, bold=True,
                     anchor="topright")
            sl = pygame.Rect(cx0, r.centery - 2, cw, 48)
            steps = gfx.slider(surf, sl, idx, len(vals), self.col == 1 and i == self.opt)
            self._ctl.append((sl, o, "slider"))
        elif k == "cycle":
            pill = pygame.Rect(cx0 + 20, r.centery - 24, cw - 20, 48)
            gfx.rrect(surf, gfx.PANEL, pill, 12)
            gfx.rrect(surf, gfx.LINE, pill, 12, width=1)
            val = o["fmt"](o["get"]())
            gfx.text(surf, val, pill.center, 18, gfx.TEXT, bold=True, anchor="center", max_w=pill.w - 100)
            for sign, px in ((-1, pill.x + 24), (1, pill.right - 24)):
                gfx.polygon(surf, gfx.ACCENT, [(px + 6 * -sign, pill.centery - 8), (px + 6 * -sign, pill.centery + 8),
                                               (px + 6 * sign, pill.centery)])
            left_zone = pygame.Rect(pill.x, pill.y, 56, pill.h)
            right_zone = pygame.Rect(pill.right - 56, pill.y, 56, pill.h)
            self.add_hit(left_zone.clip(area), (lambda oo=o, ii=i: (setattr(self, "opt", ii), setattr(self, "col", 1),
                                                                    self.adjust(oo, -1))))
            self.add_hit(right_zone.clip(area), (lambda oo=o, ii=i: (setattr(self, "opt", ii), setattr(self, "col", 1),
                                                                     self.adjust(oo, 1))))
        else:   # button / info
            bw = 150 if o.get("button") else 0
            bx = None
            if o.get("button"):
                bx = pygame.Rect(r.right - 20 - bw, r.centery - 24, bw, 48)
                gfx.button(surf, bx, o["button"], self.t, primary=False, focused=False, size=18)
                self.add_hit(bx.clip(area), (lambda oo=o, ii=i: (setattr(self, "opt", ii), setattr(self, "col", 1),
                                                                 self.activate(oo))))
                if o.get("button2"):
                    b2 = pygame.Rect(bx.x - 10 - 110, bx.y, 110, 48)
                    gfx.button(surf, b2, o["button2"], self.t, size=18)
                    self.add_hit(b2.clip(area), o["fn2"])
                    bx = b2
            val = o.get("value")
            if val:
                vx = (bx.x - 16) if bx else r.right - 24
                gfx.text(surf, val, (vx, r.centery), 17, o.get("color", gfx.DIM), anchor="midright",
                         max_w=self.CTRL_W - bw - 20 if bw else self.CTRL_W)

    def _tap_cat(self, k: int) -> None:
        self.cat, self.opt, self.scroll = k, 0, 0.0
        self.col = 0

    def _tap_row(self, k: int) -> None:
        self.col, self.opt = 1, k
        o = self.options()[k]
        if o["kind"] == "toggle":
            self.activate(o)


# ======================================================================= locate / info
def locate_game_folder(app, game: GameProfile | None = None, on_done=None) -> None:
    """The one way to add a game by hand: pick its folder; name, layout and Nexus page are worked out from it.

    With `game` given, only that game's folder is re-pointed.
    """
    from .extra import FilePicker
    libs = app.library_paths()
    start = os.path.join(libs[0], "common") if libs and os.path.isdir(os.path.join(libs[0], "common")) \
        else os.path.expanduser("~")

    def picked(path: str) -> None:
        run_async(app, lambda: _profile_for(app, path, game), done)

    def done(g: GameProfile) -> None:
        save_user_game(g)
        app.reload_games()
        how = "with mod management" if g.managed else "(info only - no mod layout known)"
        app.toast(f"Added {g.name} {how}" if game is None else f"Folder set for {g.name}", "ok", 4)
        if on_done:
            on_done(g)

    app.push(FilePicker(app, start, picked, "Locate Game Folder", pick_dir=True))


def _profile_for(app, path: str, game: GameProfile | None) -> GameProfile:
    from ..games import profile_from_folder
    found = profile_from_folder(path, extra_paths=app.settings.extra_library_paths)
    if game is None:
        known = next((g for g in app.games if (found.steam_appid and g.steam_appid == found.steam_appid)
                      or g.id == found.id), None)
        if known is None:
            return found
        game = known
    out = GameProfile.from_dict(game.to_dict(), builtin=game.builtin)       # keep the profile, re-point the folder
    out.game_path = found.game_path
    if not out.managed and found.managed:
        for k in ("mod_path", "install_mode", "load_order", "game_root_markers", "strip_prefixes"):
            setattr(out, k, getattr(found, k))
    out.nexus_domain = out.nexus_domain or found.nexus_domain
    return out


class GameInfoScreen(Screen):
    """Clean info view for a detected game without a mod profile: paths, Nexus page and shortcuts."""

    def __init__(self, app, game: GameProfile):
        super().__init__(app)
        self.game = game
        self.sel = 0
        self.path = None
        run_async(app, lambda: game.install_dir(app.settings.extra_library_paths),
                  lambda p: setattr(self, "path", p or ""))

    def buttons(self):
        g = self.game
        return [("Open Nexus Mods page" if g.nexus_url else "Not listed on Nexus Mods",
                 (lambda: self.app.open_url(g.nexus_url)) if g.nexus_url else None),
                ("Locate Game Folder...", lambda: locate_game_folder(self.app, g, lambda _g: self.app.pop_to_home()))]

    def hints(self):
        return [("A", "Select"), ("B", "Back")]

    def handle_action(self, a: str) -> None:
        n = len(self.buttons())
        if a == inp.UP:
            self.sel = (self.sel - 1) % n
        elif a == inp.DOWN:
            self.sel = (self.sel + 1) % n
        elif a == inp.A:
            fn = self.buttons()[self.sel][1]
            if fn:
                fn()
        elif a == inp.B:
            self.close()

    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        g = self.game
        self.draw_header(surf, g.name, "No mod profile for this game yet", back_label="<")
        x, y = 80, CONTENT_TOP + 40
        status = "Looking for the game folder..." if self.path is None else (self.path or "Game folder not found")
        gfx.text(surf, "Game folder", (x, y), 16, gfx.DIM)
        gfx.text(surf, status, (x, y + 24), 20, gfx.TEXT if self.path else gfx.WARN, max_w=W - 2 * x)
        gfx.text(surf, "Nexus Mods", (x, y + 76), 16, gfx.DIM)
        gfx.text(surf, g.nexus_url or "Not listed on Nexus Mods", (x, y + 100), 20,
                 gfx.TEXT if g.nexus_url else gfx.WARN, max_w=W - 2 * x)
        for i, ln in enumerate(gfx.wrap("DeckNxMods can only manage mods for games with a known mod layout "
                                        "(Unreal paks, REDengine, BepInEx and the built-in profiles). "
                                        "This game is listed so you can reach its Nexus page and folder.",
                                        17, W - 2 * x, max_lines=3)):
            gfx.text(surf, ln, (x, y + 150 + i * 24), 17, gfx.FAINT)
        by = y + 250
        for i, (label, fn) in enumerate(self.buttons()):
            r = pygame.Rect(x, by + i * 66, 420, 54)
            gfx.button(surf, r, label, self.t, primary=(i == 0 and fn is not None), focused=(i == self.sel),
                       size=20, enabled=fn is not None)
            if fn:
                self.add_hit(r, (lambda f=fn, k=i: (setattr(self, "sel", k), f())))
