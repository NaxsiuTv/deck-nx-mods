"""All application screens."""
from __future__ import annotations

import glob
import os
import threading
import time

import pygame

from .. import APP_NAME, __version__, archives, config, steam
from ..downloads import Task
from ..games import INSTALL_MODES, GameProfile, delete_user_game, save_user_game, slugify
from ..nexus import SORTS, NexusError, PremiumRequired, human_count, human_size, strip_markup
from . import gfx
from . import input as inp
from .base import KeyboardDialog, MenuDialog, Screen, confirm, message
from .gfx import W, H, HEADER_H, FOOTER_H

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


class ScrollGrid:
    """Focus + scroll bookkeeping for a grid of equally sized cells."""

    def __init__(self, cols: int, cell_h: int, gap: int, view_h: int):
        self.cols, self.cell_h, self.gap, self.view_h = cols, cell_h, gap, view_h
        self.sel = 0
        self.scroll = 0.0
        self.target = 0.0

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
        top = row * (self.cell_h + self.gap)
        if top < self.target:
            self.target = top
        elif top + self.cell_h > self.target + self.view_h:
            self.target = top + self.cell_h - self.view_h

    def clamp(self, count: int) -> None:
        rows = (count + self.cols - 1) // self.cols
        max_scroll = max(0, rows * (self.cell_h + self.gap) - self.gap - self.view_h)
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


# ============================================================================ home
class HomeScreen(Screen):
    COLS = 3

    def __init__(self, app):
        super().__init__(app)
        self.grid = ScrollGrid(self.COLS, 300, 28, CONTENT_BOTTOM - CONTENT_TOP - 150)
        self.detected: dict[str, str | None] = {}
        self.counts: dict[str, int] = {}
        self.refresh()

    def refresh(self) -> None:
        self.app.reload_games()
        self.detected = {}
        self.counts = {g.id: len(self.app.mods.list(g)) for g in self.app.games}

        def detect():
            return {g.id: g.game_dir(self.app.settings.extra_library_paths) for g in self.app.games}

        run_async(self.app, detect, lambda d: setattr(self, "detected", d))

    def on_resume(self) -> None:
        self.refresh()

    @property
    def count(self) -> int:
        return len(self.app.games) + 1  # + "add game" tile

    def hints(self):
        h = [("A", "Otwórz"), ("X", "Edytuj grę"), ("Y", "Ustawienia")]
        if self.app.downloads.tasks:
            h.append(("VIEW", "Pobrane"))
        h.append(("B", "Wyjdź"))
        return h

    def handle_action(self, a: str) -> None:
        if a in inp.DIRS:
            self.grid.move(a, self.count)
        elif a == inp.A:
            self.open(self.grid.sel)
        elif a == inp.X:
            if self.grid.sel < len(self.app.games):
                self.app.push(GameFormScreen(self.app, self.app.games[self.grid.sel]))
        elif a == inp.Y:
            self.app.push(SettingsScreen(self.app))
        elif a == inp.SELECT:
            self.app.push(DownloadsScreen(self.app))
        elif a == inp.START:
            self.app.push(MenuDialog(self.app, APP_NAME, [
                ("Ustawienia", lambda: self.app.push(SettingsScreen(self.app))),
                ("Dodaj grę", lambda: self.app.push(GameFormScreen(self.app, None))),
                ("Pobrane i instalowane", lambda: self.app.push(DownloadsScreen(self.app))),
                ("Wyjdź", self.app.quit),
            ]))
        elif a == inp.B:
            confirm(self.app, "Wyjść z DeckNxMods?", "Wrócisz do Steam.", self.app.quit, yes="Wyjdź",
                    no="Zostań")

    def open(self, i: int) -> None:
        if i >= len(self.app.games):
            self.app.push(GameFormScreen(self.app, None))
            return
        self.app.push(GameScreen(self.app, self.app.games[i]))

    def on_drag(self, dx, dy) -> None:
        self.grid.drag(dy, self.count)

    def update(self, dt) -> None:
        self.grid.clamp(self.count)
        self.grid.update(dt)

    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        s = self.app.settings
        if s.api_key:
            who = f"Zalogowano: {s.nexus_user}" if s.nexus_user else "Klucz API ustawiony"
            who += " (Premium)" if s.nexus_premium else ""
        else:
            who = "Brak klucza API – naciśnij Y"
        self.draw_header(surf, APP_NAME, "Menedżer modów Nexus Mods dla Steam Decka", who)

        top = CONTENT_TOP + 28
        gfx.text(surf, "Twoje gry", (40, top), 24, bold=True)
        gfx.text(surf, f"{len(self.app.games)} profili · biblioteki Steam: "
                       f"{len(steam.library_steamapps(s.extra_library_paths))}",
                 (40, top + 34), 16, gfx.DIM)
        area = pygame.Rect(40, top + 80, W - 80, CONTENT_BOTTOM - top - 92)
        cw = (area.w - (self.COLS - 1) * 28) // self.COLS
        ch = self.grid.cell_h
        self.grid.view_h = area.h
        clip = surf.get_clip()
        surf.set_clip(area.inflate(16, 16))
        for i in range(self.count):
            r = pygame.Rect(area.x + (i % self.COLS) * (cw + 28),
                            area.y + (i // self.COLS) * (ch + 28) - int(self.grid.scroll), cw, ch)
            if r.bottom < area.y - 20 or r.top > area.bottom + 20:
                continue
            focused = i == self.grid.sel
            self.add_hit(r.clip(area), (lambda k=i: (setattr(self.grid, "sel", k), self.open(k))))
            if i == len(self.app.games):
                self._draw_add(surf, r, focused)
            else:
                self._draw_game(surf, r, self.app.games[i], focused)
        surf.set_clip(clip)

    def _draw_add(self, surf, r, focused) -> None:
        gfx.rrect(surf, gfx.PANEL_HI if focused else gfx.BG2, r, 14)
        pygame.draw.rect(surf, gfx.LINE, r, 2, border_radius=14)
        if focused:
            gfx.focus_ring(surf, r, self.t)
        pygame.draw.line(surf, gfx.DIM, (r.centerx - 24, r.centery - 20), (r.centerx + 24, r.centery - 20), 5)
        pygame.draw.line(surf, gfx.DIM, (r.centerx, r.centery - 44), (r.centerx, r.centery + 4), 5)
        gfx.text(surf, "Dodaj grę", (r.centerx, r.centery + 40), 22, gfx.TEXT, bold=True, anchor="center")
        gfx.text(surf, "lub edytuj games.json", (r.centerx, r.centery + 68), 16, gfx.DIM, anchor="center")

    def _draw_game(self, surf, r, g: GameProfile, focused) -> None:
        gfx.rrect(surf, gfx.PANEL_HI if focused else gfx.PANEL, r, 14)
        img_r = pygame.Rect(r.x, r.y, r.w, int(r.w * 215 / 460))
        src = steam.local_header_image(g.steam_appid) if g.steam_appid else None
        if not src and g.steam_appid:
            src = steam.header_image_url(g.steam_appid)
        img = self.app.images.get(src, img_r.size) if src else None
        if img:
            surf.blit(gfx.rounded_image(img, 14), img_r.topleft)
        else:
            surf.blit(gfx.vgradient(img_r.size, (40, 66, 96), gfx.PANEL), img_r.topleft)
            gfx.text(surf, g.name, img_r.center, 26, gfx.TEXT, bold=True, anchor="center", max_w=img_r.w - 30)
        y = img_r.bottom + 12
        gfx.text(surf, g.name, (r.x + 16, y), 21, bold=True, max_w=r.w - 32)
        path = self.detected.get(g.id, "…")
        n = self.counts.get(g.id, 0)
        if g.id not in self.detected:
            status, col = "Szukam gry…", gfx.DIM
        elif path:
            status, col = "Zainstalowana", gfx.OK
        else:
            status, col = "Nie znaleziono w Steam", gfx.WARN
        pygame.draw.circle(surf, col, (r.x + 22, y + 42), 5)
        gfx.text(surf, status, (r.x + 34, y + 32), 16, col)
        gfx.text(surf, f"{n} modów", (r.right - 16, y + 32), 16, gfx.DIM, anchor="topright")
        gfx.text(surf, f"nexusmods.com/{g.nexus_domain}", (r.x + 16, y + 56), 15, gfx.FAINT, max_w=r.w - 32)
        if focused:
            gfx.focus_ring(surf, r, self.t)


# ============================================================================ game
TABS = [("browse", "Przeglądaj"), ("trending", "Na czasie"), ("tracked", "Śledzone"),
        ("installed", "Zainstalowane"), ("local", "Pliki lokalne")]


class GameScreen(Screen):
    COLS = 4

    def __init__(self, app, game: GameProfile):
        super().__init__(app)
        self.game = game
        self.tab = 0
        self.sort = "downloads"
        self.search = ""
        self.items: list = []
        self.total = 0
        self.loading = False
        self.error = ""
        self.req = 0
        self.grid = ScrollGrid(self.COLS, 262, 22, 500)
        self.list_sel = 0
        self.list_scroll = 0.0
        self.focus_tabs = False
        self.load()

    # ----------------------------------------------------------- data
    @property
    def tab_id(self) -> str:
        return TABS[self.tab][0]

    def load(self, more: bool = False) -> None:
        tab = self.tab_id
        self.error = ""
        if not more:
            self.items, self.total = [], 0
            self.grid.sel, self.grid.target, self.grid.scroll = 0, 0, 0
            self.list_sel, self.list_scroll = 0, 0
        if tab == "installed":
            self.items = self.app.mods.list(self.game)
            self.items.sort(key=lambda m: m.name.lower())
            return
        if tab == "local":
            self.items = self._local_archives()
            return
        client = self.app.client
        self.req += 1
        req = self.req
        self.loading = True
        offset = len(self.items) if more else 0

        def fetch():
            if tab == "browse":
                return client.browse(self.game.nexus_domain, self.sort, self.search,
                                     self.app.settings.show_adult, offset, 24)
            if tab == "trending":
                mods = client.trending(self.game.nexus_domain)
            else:
                mods = client.tracked(self.game.nexus_domain)
            if not self.app.settings.show_adult:
                mods = [m for m in mods if not m["adult"]]
            if self.search:
                mods = [m for m in mods if self.search.lower() in m["name"].lower()]
            return mods, len(mods)

        def ok(res):
            if req != self.req:
                return
            mods, total = res
            self.items = (self.items + mods) if more else mods
            self.total = total
            self.loading = False

        def err(e):
            if req != self.req:
                return
            self.loading = False
            self.error = str(e)

        run_async(self.app, fetch, ok, err)

    def _local_archives(self) -> list[str]:
        dirs = [os.path.join(self.app.settings.downloads, self.game.id), os.path.expanduser("~/Downloads"),
                os.path.expanduser("~/Pobrane")]
        out = []
        for d in dirs:
            for ext in archives.ARCHIVE_EXTS:
                out.extend(glob.glob(os.path.join(d, "*" + ext)))
                out.extend(glob.glob(os.path.join(d, "*" + ext.upper())))
        out = sorted(set(out), key=lambda p: -os.path.getmtime(p))
        return out

    def on_resume(self) -> None:
        self.__dict__.pop("_gd", None)
        self.game = next((g for g in self.app.games if g.id == self.game.id), self.game)
        if self.tab_id in ("installed", "local"):
            sel = self.list_sel
            self.load()
            self.list_sel = min(sel, max(0, len(self.items) - 1))

    def on_task_done(self, task) -> None:
        if task.game.id == self.game.id and self.tab_id in ("installed", "local"):
            self.on_resume()

    def installed_ids(self) -> set[int]:
        return {m.mod_id for m in self.app.mods.list(self.game) if m.mod_id}

    # -------------------------------------------------------- input
    def hints(self):
        tab = self.tab_id
        h = [("LB/RB", "Zakładki")]
        if tab == "installed":
            h += [("A", "Włącz/wyłącz"), ("X", "Usuń"), ("Y", "Szczegóły")]
        elif tab == "local":
            h += [("A", "Zainstaluj"), ("X", "Usuń plik")]
        else:
            h += [("A", "Szczegóły"), ("X", "Szukaj")]
            if tab == "browse":
                h.append(("Y", "Sortuj"))
        h += [("MENU", "Opcje"), ("B", "Wstecz")]
        return h

    def switch_tab(self, d: int) -> None:
        self.tab = (self.tab + d) % len(TABS)
        self.load()

    def is_list_tab(self) -> bool:
        return self.tab_id in ("installed", "local")

    def handle_action(self, a: str) -> None:
        if a == inp.LB:
            self.switch_tab(-1)
        elif a == inp.RB:
            self.switch_tab(1)
        elif a == inp.B:
            if self.search and not self.is_list_tab():
                self.search = ""
                self.load()
            else:
                self.close()
        elif a == inp.START:
            self.options_menu()
        elif a == inp.SELECT:
            self.app.push(DownloadsScreen(self.app))
        elif self.focus_tabs:
            if a == inp.LEFT:
                self.switch_tab(-1)
            elif a == inp.RIGHT:
                self.switch_tab(1)
            elif a in (inp.DOWN, inp.A):
                self.focus_tabs = False
        elif self.is_list_tab():
            self.list_action(a)
        else:
            self.grid_action(a)

    def grid_action(self, a: str) -> None:
        if a in inp.DIRS:
            if not self.grid.move(a, len(self.items)) and a == inp.UP:
                self.focus_tabs = True
            if (a == inp.DOWN and self.tab_id == "browse" and not self.loading
                    and self.grid.sel >= len(self.items) - self.COLS and len(self.items) < self.total):
                self.load(more=True)
        elif a == inp.A and self.items:
            self.app.push(ModDetailScreen(self.app, self.game, self.items[self.grid.sel]))
        elif a == inp.A and self.error:
            self.load()
        elif a == inp.X:
            self.app.push(KeyboardDialog(self.app, "Szukaj modów", self.search, self.set_search,
                                         placeholder="np. outfit, hair, armor…", max_len=80))
        elif a == inp.Y and self.tab_id == "browse":
            keys = list(SORTS)
            self.app.push(MenuDialog(self.app, "Sortowanie", [
                (("• " if k == self.sort else "   ") + SORTS[k], (lambda k=k: self.set_sort(k)))
                for k in keys], selected=keys.index(self.sort)))

    def set_search(self, s: str) -> None:
        self.search = s.strip()
        self.load()

    def set_sort(self, k: str) -> None:
        self.sort = k
        self.load()

    def list_action(self, a: str) -> None:
        n = len(self.items)
        if a == inp.UP:
            if self.list_sel == 0:
                self.focus_tabs = True
            else:
                self.list_sel -= 1
        elif a == inp.DOWN:
            self.list_sel = min(n - 1, self.list_sel + 1) if n else 0
        elif not n:
            return
        elif self.tab_id == "installed":
            mod = self.items[self.list_sel]
            if a == inp.A:
                self.toggle(mod)
            elif a == inp.X:
                confirm(self.app, "Usunąć mod?", f"„{mod.name}” zostanie usunięty z gry i z dysku.",
                        lambda: self.uninstall(mod), yes="Usuń")
            elif a == inp.Y and mod.mod_id:
                self.app.push(ModDetailScreen(self.app, self.game, {"mod_id": mod.mod_id, "name": mod.name,
                                                                    "thumbnail": mod.thumbnail}))
        elif self.tab_id == "local":
            path = self.items[self.list_sel]
            if a == inp.A:
                self.install_local(path)
            elif a == inp.X:
                confirm(self.app, "Usunąć plik?", os.path.basename(path),
                        lambda: (os.unlink(path), self.load()), yes="Usuń")

    def toggle(self, mod) -> None:
        def work():
            self.app.mods.set_enabled(self.game, mod.key, not mod.enabled)
            return not mod.enabled

        def ok(enabled):
            self.app.toast(f"{'Włączono' if enabled else 'Wyłączono'}: {mod.name}", "ok")
            self.on_resume()

        run_async(self.app, work, ok)

    def uninstall(self, mod) -> None:
        def ok(_):
            self.app.toast(f"Usunięto: {mod.name}", "ok")
            self.on_resume()

        run_async(self.app, lambda: self.app.mods.uninstall(self.game, mod.key), ok)

    def install_local(self, path: str) -> None:
        base = os.path.splitext(os.path.basename(path))[0]

        def go(name):
            name = name.strip() or base
            self.app.downloads.submit(Task(game=self.game, name=name, local_path=path))
            self.app.toast(f"Instalowanie: {name}", "info")

        self.app.push(KeyboardDialog(self.app, "Nazwa moda", base, go, max_len=80,
                                     help_text="Pod tą nazwą mod pojawi się na liście zainstalowanych."))

    def options_menu(self) -> None:
        items = [
            ("Otwórz mod po numerze ID", self.open_by_id),
            ("Odśwież", self.load),
            ("Edytuj profil gry / ścieżki", lambda: self.app.push(GameFormScreen(self.app, self.game))),
            ("Pokaż folder modów", self.show_paths),
            ("Otwórz stronę gry na Nexus Mods",
             lambda: self.app.open_url(f"https://www.nexusmods.com/{self.game.nexus_domain}")),
        ]
        self.app.push(MenuDialog(self.app, self.game.name, items))

    def show_paths(self) -> None:
        gd = self.game.game_dir(self.app.settings.extra_library_paths)
        md = self.game.mods_dir(self.app.settings.extra_library_paths)
        message(self.app, "Ścieżki", f"Gra: {gd or 'nie znaleziono'}\n\nMody: {md or '-'}\n\n"
                                     f"Pobrane archiwa: {os.path.join(self.app.settings.downloads, self.game.id)}")

    def open_by_id(self) -> None:
        def go(txt):
            digits = "".join(ch for ch in txt if ch.isdigit())
            if digits:
                self.app.push(ModDetailScreen(self.app, self.game, {"mod_id": int(digits), "name": f"Mod #{digits}"}))
        self.app.push(KeyboardDialog(self.app, "Numer moda (z adresu strony)", "", go, max_len=12,
                                     placeholder="np. 1496"))

    def on_drag(self, dx, dy) -> None:
        if self.is_list_tab():
            self.list_scroll = max(0.0, self.list_scroll - dy)
        else:
            self.grid.drag(dy, len(self.items))
            if (self.tab_id == "browse" and dy < 0 and not self.loading and len(self.items) < self.total
                    and self.grid.target > 0 and
                    self.grid.target >= ((len(self.items) + self.COLS - 1) // self.COLS) *
                    (self.grid.cell_h + self.grid.gap) - self.grid.view_h - 40):
                self.load(more=True)

    def update(self, dt) -> None:
        self.grid.clamp(len(self.items))
        self.grid.update(dt)

    # -------------------------------------------------------- draw
    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        gd = self.game.game_dir(self.app.settings.extra_library_paths) if not hasattr(self, "_gd") else self._gd
        self._gd = gd
        right = "Folder gry: znaleziono" if gd else "Folder gry: NIE znaleziono"
        self.draw_header(surf, self.game.name, f"nexusmods.com/{self.game.nexus_domain} · mody: {self.game.mod_path}",
                         right)
        # tabs
        x = 32
        y = CONTENT_TOP + 14
        gfx.button_glyph(surf, "LB", (x + 20, y + 22), 30)
        x += 52
        for i, (_tid, label) in enumerate(TABS):
            tw = gfx.text_size(label, 20, True)[0] + 36
            r = pygame.Rect(x, y, tw, 44)
            active = i == self.tab
            gfx.rrect(surf, gfx.ACCENT if active else gfx.BG2, r, 22)
            gfx.text(surf, label, r.center, 20, gfx.BG if active else gfx.TEXT, bold=True, anchor="center")
            if active and self.focus_tabs:
                gfx.focus_ring(surf, r, self.t, 22)
            self.add_hit(r, (lambda k=i: (setattr(self, "tab", k), self.load())))
            x += tw + 10
        gfx.button_glyph(surf, "RB", (x + 20, y + 22), 30)
        info = ""
        if self.tab_id == "browse":
            info = SORTS[self.sort] + (f" · szukaj: „{self.search}”" if self.search else "")
            if self.total:
                info += f" · {self.total} modów"
        elif self.search and not self.is_list_tab():
            info = f"szukaj: „{self.search}”"
        if info:
            gfx.text(surf, info, (W - 32, y + 22), 16, gfx.DIM, anchor="midright", max_w=W - x - 100)

        area = pygame.Rect(32, CONTENT_TOP + 76, W - 64, CONTENT_BOTTOM - CONTENT_TOP - 86)
        if self.tab_id in ("trending", "tracked") and not self.app.settings.api_key:
            self._empty(surf, area, "Ta zakładka wymaga klucza API Nexus Mods.",
                        "Wejdź w Ustawienia (Y na ekranie głównym) i wpisz swój klucz.")
            return
        if self.is_list_tab():
            self._draw_list(surf, area)
        else:
            self._draw_grid(surf, area)

    def _empty(self, surf, area, title, sub="") -> None:
        gfx.text(surf, title, (area.centerx, area.centery - 16), 22, gfx.TEXT, anchor="center",
                 max_w=area.w - 80)
        if sub:
            for i, ln in enumerate(gfx.wrap(sub, 17, area.w - 200, max_lines=4)):
                gfx.text(surf, ln, (area.centerx, area.centery + 20 + i * 24), 17, gfx.DIM, anchor="center")

    def _draw_grid(self, surf, area) -> None:
        if not self.items:
            if self.loading:
                gfx.spinner(surf, area.center, self.t)
            elif self.error:
                self._empty(surf, area, "Nie udało się pobrać listy modów", self.error + "\n\nA – spróbuj ponownie")
            else:
                self._empty(surf, area, "Brak modów", "Zmień wyszukiwanie lub zakładkę.")
            return
        gap = self.grid.gap
        cw = (area.w - (self.COLS - 1) * gap) // self.COLS
        ch = self.grid.cell_h
        self.grid.view_h = area.h
        installed = self.installed_ids()
        clip = surf.get_clip()
        surf.set_clip(area.inflate(12, 12))
        for i, m in enumerate(self.items):
            r = pygame.Rect(area.x + (i % self.COLS) * (cw + gap),
                            area.y + (i // self.COLS) * (ch + gap) - int(self.grid.scroll), cw, ch)
            if r.bottom < area.y - 10 or r.top > area.bottom + 10:
                continue
            focused = i == self.grid.sel and not self.focus_tabs
            self._draw_card(surf, r, m, focused, m["mod_id"] in installed)
            self.add_hit(r.clip(area), (lambda k=i: self._tap_card(k)))
        if self.loading:
            gfx.spinner(surf, (area.centerx, area.bottom - 30), self.t)
        surf.set_clip(clip)

    def _tap_card(self, k: int) -> None:
        self.grid.sel = k
        self.focus_tabs = False
        self.app.push(ModDetailScreen(self.app, self.game, self.items[k]))

    def _draw_card(self, surf, r, m, focused, installed) -> None:
        gfx.rrect(surf, gfx.PANEL_HI if focused else gfx.PANEL, r, 12)
        img_r = pygame.Rect(r.x, r.y, r.w, int(r.w * 9 / 16))
        img = self.app.images.get(m.get("thumbnail"), img_r.size)
        if img:
            surf.blit(gfx.rounded_image(img, 12), img_r.topleft)
        else:
            gfx.rrect(surf, gfx.BG2, img_r, 12)
            if m.get("thumbnail") and self.app.images.is_loading(m["thumbnail"]):
                gfx.spinner(surf, img_r.center, self.t, 12, gfx.FAINT)
        if m.get("adult"):
            gfx.rrect(surf, gfx.ERR, (img_r.x + 8, img_r.y + 8, 44, 24), 6)
            gfx.text(surf, "18+", (img_r.x + 30, img_r.y + 20), 15, gfx.TEXT, True, "center")
        if installed:
            b = pygame.Rect(0, 0, 118, 26)
            b.topright = (img_r.right - 8, img_r.y + 8)
            gfx.rrect(surf, gfx.OK, b, 6)
            gfx.text(surf, "Zainstalowany", b.center, 14, gfx.BG, True, "center")
        y = img_r.bottom + 8
        for ln in gfx.wrap(m["name"], 18, r.w - 24, bold=True, max_lines=2):
            gfx.text(surf, ln, (r.x + 12, y), 18, bold=True)
            y += 22
        gfx.text(surf, m.get("author") or "", (r.x + 12, r.bottom - 50), 15, gfx.DIM, max_w=r.w - 24)
        gfx.text(surf, f"{human_count(m.get('downloads', 0))} pobrań · "
                       f"{human_count(m.get('endorsements', 0))} polubień",
                 (r.x + 12, r.bottom - 28), 15, gfx.FAINT, max_w=r.w - 24)
        if focused:
            gfx.focus_ring(surf, r, self.t)

    def _draw_list(self, surf, area) -> None:
        n = len(self.items)
        if not n:
            if self.tab_id == "installed":
                self._empty(surf, area, "Brak zainstalowanych modów",
                            "Przeglądaj mody (RB) i zainstaluj je jednym przyciskiem A.")
            else:
                self._empty(surf, area, "Brak archiwów",
                            f"Umieść pliki .zip/.7z/.rar w ~/Downloads lub "
                            f"{os.path.join(self.app.settings.downloads, self.game.id)}")
            return
        row_h, gap = 76, 10
        self.list_sel = max(0, min(self.list_sel, n - 1))
        top = self.list_sel * (row_h + gap)
        if top < self.list_scroll:
            self.list_scroll = top
        if top + row_h > self.list_scroll + area.h:
            self.list_scroll = top + row_h - area.h
        self.list_scroll = max(0.0, min(self.list_scroll, max(0, n * (row_h + gap) - area.h)))
        clip = surf.get_clip()
        surf.set_clip(area.inflate(12, 12))
        for i, item in enumerate(self.items):
            r = pygame.Rect(area.x, area.y + i * (row_h + gap) - int(self.list_scroll), area.w, row_h)
            if r.bottom < area.y - 10 or r.top > area.bottom + 10:
                continue
            focused = i == self.list_sel and not self.focus_tabs
            gfx.rrect(surf, gfx.PANEL_HI if focused else gfx.PANEL, r, 12)
            if self.tab_id == "installed":
                self._draw_installed_row(surf, r, item)
            else:
                name = os.path.basename(item)
                try:
                    st = os.stat(item)
                    meta = f"{human_size(st.st_size)} · {time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime))}"
                except OSError:
                    meta = ""
                gfx.text(surf, name, (r.x + 20, r.y + 14), 20, bold=True, max_w=r.w - 40)
                gfx.text(surf, f"{os.path.dirname(item)} · {meta}", (r.x + 20, r.y + 44), 15, gfx.DIM,
                         max_w=r.w - 40)
            if focused:
                gfx.focus_ring(surf, r, self.t)
            self.add_hit(r.clip(area), (lambda k=i: self._tap_row(k)))
        surf.set_clip(clip)

    def _tap_row(self, k: int) -> None:
        self.focus_tabs = False
        if self.list_sel == k:
            self.list_action(inp.A)
        self.list_sel = k

    def _draw_installed_row(self, surf, r, mod) -> None:
        sw = pygame.Rect(r.x + 18, r.centery - 15, 58, 30)
        gfx.rrect(surf, gfx.OK if mod.enabled else gfx.LINE, sw, 15)
        knob_x = sw.right - 15 if mod.enabled else sw.x + 15
        pygame.draw.circle(surf, gfx.TEXT, (knob_x, sw.centery), 11)
        img_r = pygame.Rect(r.x + 92, r.y + 8, 106, 60)
        img = self.app.images.get(mod.thumbnail, img_r.size) if mod.thumbnail else None
        if img:
            surf.blit(gfx.rounded_image(img, 8), img_r.topleft)
        else:
            gfx.rrect(surf, gfx.BG2, img_r, 8)
        x = img_r.right + 16
        gfx.text(surf, mod.name, (x, r.y + 12), 20, bold=True, max_w=r.right - x - 200)
        sub = " · ".join(p for p in (mod.file_name, f"v{mod.version}" if mod.version else "",
                                     f"{len(mod.files)} plików") if p)
        gfx.text(surf, sub, (x, r.y + 42), 15, gfx.DIM, max_w=r.right - x - 200)
        gfx.text(surf, "Włączony" if mod.enabled else "Wyłączony", (r.right - 20, r.centery), 17,
                 gfx.OK if mod.enabled else gfx.DIM, anchor="midright")


# ====================================================================== mod detail
class ModDetailScreen(Screen):
    def __init__(self, app, game: GameProfile, mod: dict):
        super().__init__(app)
        self.game = game
        self.mod = dict(mod)
        self.files: list[dict] = []
        self.show_old = False
        self.loading = True
        self.files_loading = True
        self.error = ""
        self.focus = "files"   # files | desc
        self.file_sel = 0
        self.file_scroll = 0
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

    def hints(self):
        return [("A", "Pobierz i zainstaluj"), ("X", "Strona moda"),
                ("Y", "Ukryj stare" if self.show_old else "Stare wersje"), ("B", "Wstecz")]

    def handle_action(self, a: str) -> None:
        files = self.visible_files
        if a == inp.B:
            self.close()
        elif a == inp.LEFT:
            self.focus = "files"
        elif a == inp.RIGHT:
            self.focus = "desc"
        elif a in (inp.UP, inp.DOWN):
            d = -1 if a == inp.UP else 1
            if self.focus == "files" and files:
                self.file_sel = max(0, min(len(files) - 1, self.file_sel + d))
            else:
                self.desc_scroll = max(0.0, self.desc_scroll + d * 52)
        elif a in (inp.LB, inp.RB):
            self.desc_scroll = max(0.0, self.desc_scroll + (-1 if a == inp.LB else 1) * 400)
        elif a == inp.A and files:
            self.download(files[self.file_sel])
        elif a == inp.X:
            self.app.open_url(f"https://www.nexusmods.com/{self.game.nexus_domain}/mods/{self.mod['mod_id']}?tab=files")
        elif a == inp.Y:
            self.show_old = not self.show_old
            self.file_sel = 0

    def download(self, f: dict) -> None:
        s = self.app.settings
        if not s.api_key:
            message(self.app, "Brak klucza API", "Aby pobierać mody, wpisz swój osobisty klucz API "
                                                 "Nexus Mods w Ustawieniach.")
            return
        if not self.game.game_dir(s.extra_library_paths):
            message(self.app, "Nie znaleziono gry",
                    f"Nie znaleziono folderu gry {self.game.name}. Zainstaluj grę w Steam albo ustaw "
                    "ścieżkę ręcznie (MENU → Edytuj profil gry).")
            return
        if not s.nexus_premium:
            confirm(self.app, "Pobieranie bez Premium",
                    "Nexus Mods pozwala na bezpośrednie pobieranie z aplikacji tylko kontom Premium. "
                    "Na koncie darmowym otwórz stronę moda i kliknij „Mod Manager Download” – "
                    "DeckNxMods przejmie link nxm:// (działa w trybie pulpitu).\n\nSpróbować mimo to?",
                    lambda: self._start(f), yes="Spróbuj", no="Anuluj")
            return
        self._start(f)

    def _start(self, f: dict) -> None:
        task = Task(game=self.game, name=self.mod.get("name") or f["name"], mod_id=self.mod["mod_id"],
                    file_id=f["file_id"], file_name=f["name"], version=f.get("version") or "",
                    thumbnail=self.mod.get("thumbnail") or "")
        self.app.downloads.submit(task)
        self.app.toast(f"Pobieranie: {f['name']}", "info")

    def on_drag(self, dx, dy) -> None:
        if self._down_pos and self._down_pos[0] < 560:
            self.file_scroll = max(0, self.file_scroll - dy / 66)
        else:
            self.desc_scroll = max(0.0, self.desc_scroll - dy)

    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        m = self.mod
        self.draw_header(surf, m.get("name") or "Mod", f"{self.game.name} · mod #{m['mod_id']}"
                         + (f" · autor: {m['author']}" if m.get("author") else ""),
                         f"v{m['version']}" if m.get("version") else "")
        left = pygame.Rect(32, CONTENT_TOP + 20, 520, CONTENT_BOTTOM - CONTENT_TOP - 36)
        img_r = pygame.Rect(left.x, left.y, left.w, int(left.w * 9 / 16))
        src = m.get("picture") or m.get("thumbnail")
        img = self.app.images.get(src, img_r.size) if src else None
        if img:
            surf.blit(gfx.rounded_image(img, 14), img_r.topleft)
        else:
            gfx.rrect(surf, gfx.PANEL, img_r, 14)
            if self.loading:
                gfx.spinner(surf, img_r.center, self.t)
        y = img_r.bottom + 12
        if self.app.mods.find(self.game, m["mod_id"]):
            inst = self.app.mods.find(self.game, m["mod_id"])[0]
            gfx.text(surf, f"Zainstalowano: {inst.file_name or inst.name} "
                           f"({'włączony' if inst.enabled else 'wyłączony'})", (left.x, y), 16, gfx.OK,
                     max_w=left.w)
        else:
            gfx.text(surf, f"{human_count(m.get('downloads', 0))} pobrań · "
                           f"{human_count(m.get('endorsements', 0))} polubień", (left.x, y), 16, gfx.DIM)
        y += 30
        gfx.text(surf, "Pliki", (left.x, y), 20, bold=True)
        y += 32
        files_area = pygame.Rect(left.x, y, left.w, left.bottom - y)
        files = self.visible_files
        if self.files_loading:
            gfx.spinner(surf, (files_area.centerx, files_area.y + 40), self.t)
        elif not files:
            gfx.text(surf, "Brak plików do pobrania." if not self.error else self.error, files_area.topleft, 16,
                     gfx.DIM, max_w=left.w)
        row_h = 60
        per_page = max(1, files_area.h // (row_h + 6))
        if self.file_sel < self.file_scroll:
            self.file_scroll = self.file_sel
        if self.file_sel >= self.file_scroll + per_page:
            self.file_scroll = self.file_sel - per_page + 1
        self.file_scroll = int(max(0, min(self.file_scroll, max(0, len(files) - per_page))))
        for idx in range(self.file_scroll, min(len(files), self.file_scroll + per_page)):
            f = files[idx]
            r = pygame.Rect(files_area.x, files_area.y + (idx - self.file_scroll) * (row_h + 6), files_area.w, row_h)
            focused = self.focus == "files" and idx == self.file_sel
            gfx.rrect(surf, gfx.PANEL_HI if focused else gfx.PANEL, r, 10)
            cat = {"MAIN": "GŁÓWNY", "OPTIONAL": "OPCJONALNY", "UPDATE": "AKTUALIZACJA",
                   "MISCELLANEOUS": "INNE", "OLD_VERSION": "STARA WERSJA"}.get(f["category"], f["category"])
            cat_col = gfx.ACCENT if f["category"] == "MAIN" else gfx.DIM
            gfx.text(surf, f["name"], (r.x + 14, r.y + 8), 18, bold=True, max_w=r.w - 150)
            gfx.text(surf, f"{cat} · v{f['version']} · {human_size(f['size'])}", (r.x + 14, r.y + 34), 14,
                     cat_col, max_w=r.w - 28)
            if focused:
                gfx.focus_ring(surf, r, self.t, 10)
                gfx.button_glyph(surf, "A", (r.right - 26, r.centery), 28)
            self.add_hit(r, (lambda k=idx: self._tap_file(k)))

        # description
        right = pygame.Rect(left.right + 32, left.y, W - left.right - 64, left.h)
        gfx.rrect(surf, gfx.PANEL, right, 14)
        if self.focus == "desc":
            gfx.focus_ring(surf, right, self.t, 14)
        inner = right.inflate(-40, -36)
        if self.desc_lines is None and not self.loading:
            body = strip_markup(m.get("description") or "") or m.get("summary") or ""
            summary = m.get("summary") or ""
            text_all = (summary + "\n\n" + body) if summary and not body.startswith(summary[:40]) else body
            self.desc_lines = gfx.wrap(text_all or "Brak opisu.", 18, inner.w)
        if self.loading:
            gfx.spinner(surf, right.center, self.t)
        elif self.error and not self.desc_lines:
            gfx.text(surf, self.error, inner.topleft, 17, gfx.ERR, max_w=inner.w)
        else:
            lh = 26
            total = len(self.desc_lines) * lh
            self.desc_scroll = max(0.0, min(self.desc_scroll, max(0, total - inner.h)))
            clip = surf.get_clip()
            surf.set_clip(inner)
            first = int(self.desc_scroll // lh)
            for i in range(first, min(len(self.desc_lines), first + inner.h // lh + 2)):
                gfx.text(surf, self.desc_lines[i], (inner.x, inner.y + i * lh - int(self.desc_scroll)), 18,
                         gfx.TEXT if i else gfx.TEXT)
            surf.set_clip(clip)
            if total > inner.h:
                bar_h = max(30, inner.h * inner.h // total)
                by = inner.y + (inner.h - bar_h) * self.desc_scroll / max(1, total - inner.h)
                gfx.rrect(surf, gfx.LINE, (right.right - 12, int(by), 5, bar_h), 3)
        self.add_hit(right, lambda: setattr(self, "focus", "desc"))

    def _tap_file(self, k: int) -> None:
        if self.focus == "files" and self.file_sel == k:
            self.download(self.visible_files[k])
        self.focus = "files"
        self.file_sel = k


# ======================================================================== downloads
class DownloadsScreen(Screen):
    def __init__(self, app):
        super().__init__(app)
        self.sel = 0

    def hints(self):
        return [("X", "Anuluj zadanie"), ("Y", "Wyczyść zakończone"), ("B", "Wstecz")]

    def handle_action(self, a):
        tasks = list(reversed(self.app.downloads.tasks))
        if a == inp.B:
            self.close()
        elif a == inp.UP:
            self.sel = max(0, self.sel - 1)
        elif a == inp.DOWN:
            self.sel = min(max(0, len(tasks) - 1), self.sel + 1)
        elif a == inp.X and tasks:
            tasks[self.sel].cancel.set()
        elif a == inp.Y:
            self.app.downloads.clear_finished()
            self.sel = 0
        elif a == inp.A and tasks and tasks[self.sel].state == "error":
            message(self.app, "Szczegóły błędu", tasks[self.sel].error)

    def draw(self, surf):
        surf.fill(gfx.BG)
        self.draw_header(surf, "Pobieranie i instalacja", "Kolejka zadań")
        tasks = list(reversed(self.app.downloads.tasks))
        area = pygame.Rect(32, CONTENT_TOP + 24, W - 64, CONTENT_BOTTOM - CONTENT_TOP - 40)
        if not tasks:
            gfx.text(surf, "Brak zadań.", area.center, 22, gfx.DIM, anchor="center")
            return
        self.sel = min(self.sel, len(tasks) - 1)
        row_h = 88
        start = max(0, self.sel - (area.h // (row_h + 10)) + 1)
        for i, task in enumerate(tasks[start:], start):
            r = pygame.Rect(area.x, area.y + (i - start) * (row_h + 10), area.w, row_h)
            if r.bottom > area.bottom:
                break
            gfx.rrect(surf, gfx.PANEL_HI if i == self.sel else gfx.PANEL, r, 12)
            if i == self.sel:
                gfx.focus_ring(surf, r, self.t)
            gfx.text(surf, task.name, (r.x + 20, r.y + 12), 20, bold=True, max_w=r.w - 300)
            col = {"done": gfx.OK, "error": gfx.ERR, "cancelled": gfx.DIM}.get(task.state, gfx.ACCENT)
            st = task.status
            if task.state == "downloading" and task.total_bytes:
                st += f" {human_size(task.done_bytes)} / {human_size(task.total_bytes)}"
            gfx.text(surf, st, (r.right - 20, r.y + 14), 17, col, anchor="topright")
            sub = f"{task.game.name}" + (f" · {task.file_name}" if task.file_name else "")
            if task.error:
                sub = task.error
            gfx.text(surf, sub, (r.x + 20, r.y + 40), 15, gfx.ERR if task.error else gfx.DIM, max_w=r.w - 40)
            if task.active:
                bar = (r.x + 20, r.bottom - 18, r.w - 40, 8)
                if task.state == "downloading" and task.total_bytes:
                    gfx.progress_bar(surf, bar, task.progress, col)
                else:  # indeterminate
                    gfx.progress_bar(surf, bar, 0)
                    seg = pygame.Rect(0, 0, 120, 8)
                    seg.topleft = (bar[0] + int((bar[2] - 120) * ((self.t * 0.6) % 1)), bar[1])
                    gfx.rrect(surf, col, seg, 4)
            self.add_hit(r, (lambda k=i: setattr(self, "sel", k)))


# ========================================================================= settings
class SettingsScreen(Screen):
    def __init__(self, app):
        super().__init__(app)
        self.sel = 0
        self.checking = False

    def rows(self):
        s = self.app.settings
        key = s.api_key
        masked = ("•" * 8 + key[-4:]) if key else "nie ustawiono"
        acct = "nie sprawdzono"
        if s.nexus_user:
            acct = f"{s.nexus_user} · {'Premium' if s.nexus_premium else 'konto darmowe'}"
        return [
            ("Klucz API Nexus Mods", masked, self.edit_key),
            ("Wczytaj klucz z pliku", "~/nexus_apikey.txt lub ~/Downloads/*apikey*.txt", self.load_key_file),
            ("Sprawdź klucz / konto", "sprawdzanie…" if self.checking else acct, self.validate),
            ("Gdzie znaleźć klucz?", "nexusmods.com → Settings → API Keys", self.open_key_page),
            ("Treści dla dorosłych", "pokazuj" if s.show_adult else "ukrywaj", self.toggle_adult),
            ("Zachowuj pobrane archiwa", "tak" if s.keep_archives else "nie (usuwaj po instalacji)",
             self.toggle_keep),
            ("Wykryte biblioteki Steam", f"{len(steam.library_steamapps(s.extra_library_paths))} – pokaż",
             self.show_libraries),
            ("Dodatkowa biblioteka Steam", ", ".join(s.extra_library_paths) or "brak", self.add_library),
            ("Dodaj DeckNxMods do Steam", "skrót Non-Steam Game + grafiki", self.add_to_steam),
            ("O programie", f"{APP_NAME} {__version__}", self.about),
        ]

    def hints(self):
        return [("A", "Zmień"), ("B", "Wstecz")]

    def handle_action(self, a):
        rows = self.rows()
        if a == inp.UP:
            self.sel = (self.sel - 1) % len(rows)
        elif a == inp.DOWN:
            self.sel = (self.sel + 1) % len(rows)
        elif a == inp.A:
            rows[self.sel][2]()
        elif a == inp.B:
            self.close()

    # actions
    def edit_key(self):
        def done(v):
            v = v.strip()
            self.app.set_api_key(v)
            if v:
                self.validate()

        self.app.push(KeyboardDialog(self.app, "Klucz API Nexus Mods", self.app.settings.api_key, done,
                                     secret=True, placeholder="wklej lub wpisz klucz",
                                     help_text="Wskazówka: Steam + X otwiera klawiaturę Steam; "
                                               "„Wklej” pobiera tekst ze schowka."))

    def load_key_file(self):
        cands = [os.path.expanduser("~/nexus_apikey.txt"), os.path.expanduser("~/apikey.txt")]
        for d in ("~/Downloads", "~/Pobrane", "~/Desktop", "~"):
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
                self.app.toast(f"Wczytano klucz z {c}", "ok")
                self.validate()
                return
        message(self.app, "Nie znaleziono pliku",
                "Zapisz klucz API w pliku ~/nexus_apikey.txt (np. w trybie pulpitu) i spróbuj ponownie.")

    def validate(self):
        if not self.app.settings.api_key:
            message(self.app, "Brak klucza", "Najpierw wpisz klucz API.")
            return
        self.checking = True

        def ok(info):
            self.checking = False
            s = self.app.settings
            s.nexus_user = info.get("name") or ""
            s.nexus_premium = bool(info.get("is_premium"))
            s.save()
            self.app.toast(f"Klucz poprawny: {s.nexus_user}" + (" (Premium)" if s.nexus_premium else ""), "ok")

        def err(e):
            self.checking = False
            self.app.settings.nexus_user = ""
            self.app.settings.save()
            message(self.app, "Błąd klucza API", str(e))

        run_async(self.app, self.app.client.validate, ok, err)

    def open_key_page(self):
        message(self.app, "Klucz API", "Zaloguj się na nexusmods.com, otwórz Ustawienia konta → zakładka "
                                       "„API Keys” i skopiuj „Personal API Key” na dole strony.",
                then=lambda: self.app.open_url("https://next.nexusmods.com/settings/api-keys"))

    def toggle_adult(self):
        self.app.settings.show_adult = not self.app.settings.show_adult
        self.app.settings.save()

    def toggle_keep(self):
        self.app.settings.keep_archives = not self.app.settings.keep_archives
        self.app.settings.save()

    def show_libraries(self):
        libs = steam.library_steamapps(self.app.settings.extra_library_paths)
        message(self.app, "Biblioteki Steam", "\n".join(libs) or "Nie znaleziono bibliotek Steam.")

    def add_library(self):
        def done(v):
            v = v.strip()
            s = self.app.settings
            s.extra_library_paths = [v] if v else []
            s.save()
        self.app.push(KeyboardDialog(self.app, "Ścieżka dodatkowej biblioteki Steam",
                                     ", ".join(self.app.settings.extra_library_paths), done,
                                     placeholder="/run/media/deck/SD/SteamLibrary"))

    def add_to_steam(self):
        from .. import art, steam_shortcuts
        import sys
        if not getattr(sys, "frozen", False):
            message(self.app, "Niedostępne", "Dodawanie do Steam działa w zbudowanej wersji (paczka SteamOS).")
            return

        def go():
            art_dir = os.path.join(config.DATA_DIR, "art")
            art.export_art(art_dir)
            files = steam_shortcuts.add_shortcut(os.path.abspath(sys.executable), art_dir)
            if files:
                message(self.app, "Dodano do Steam",
                        "Skrót zapisany. Uruchom ponownie Steam, aby go zobaczyć. Uwaga: jeśli Steam "
                        "działa w tle, może nadpisać zmianę – najpewniej użyć skryptu install.sh.")
            else:
                message(self.app, "Nie znaleziono Steam", "Brak katalogu userdata Steam.")

        confirm(self.app, "Dodać do Steam?", "Zapisze skrót DeckNxMods w shortcuts.vdf.", go, yes="Dodaj")

    def about(self):
        message(self.app, f"{APP_NAME} {__version__}",
                "Menedżer modów Nexus Mods dla Steam Decka.\n\nSterowanie: krzyżak/analog – nawigacja, "
                "A – wybierz, B – wstecz, X/Y – akcje i filtry, LB/RB – zakładki, MENU – opcje, "
                "VIEW – kolejka pobierania. Ekran dotykowy: stuknij aby wybrać, przeciągnij aby przewinąć.\n\n"
                f"Dane: {config.DATA_DIR}\nKonfiguracja: {config.CONFIG_DIR}")

    def on_tap(self, pos):
        super().on_tap(pos)

    def draw(self, surf):
        surf.fill(gfx.BG)
        self.draw_header(surf, "Ustawienia", "Klucz API, filtry treści, integracja ze Steam")
        rows = self.rows()
        area = pygame.Rect(120, CONTENT_TOP + 24, W - 240, CONTENT_BOTTOM - CONTENT_TOP - 40)
        row_h = 56
        start = max(0, self.sel - area.h // (row_h + 8) + 1)
        for i, (label, value, _fn) in enumerate(rows[start:], start):
            r = pygame.Rect(area.x, area.y + (i - start) * (row_h + 8), area.w, row_h)
            if r.bottom > area.bottom:
                break
            focused = i == self.sel
            gfx.rrect(surf, gfx.PANEL_HI if focused else gfx.PANEL, r, 12)
            if focused:
                gfx.focus_ring(surf, r, self.t)
            gfx.text(surf, label, (r.x + 22, r.centery), 20, bold=True, anchor="midleft")
            gfx.text(surf, value, (r.right - 22, r.centery), 17, gfx.DIM, anchor="midright", max_w=r.w // 2)
            self.add_hit(r, (lambda k=i: self._tap(k)))

    def _tap(self, k):
        self.sel = k
        self.rows()[k][2]()


# ======================================================================= game form
FORM_FIELDS = [
    ("name", "Nazwa gry", "np. Cyberpunk 2077"),
    ("steam_appid", "Steam AppID", "np. 1091500 (z adresu sklepu Steam)"),
    ("nexus_domain", "Domena Nexus", "np. cyberpunk2077 (z adresu nexusmods.com/…)"),
    ("mod_path", "Folder modów (względem gry)", "np. archive/pc/mod"),
    ("install_mode", "Tryb instalacji", ""),
    ("game_root_markers", "Foldery od katalogu gry", "np. bin, r6, archive (oddzielone przecinkami)"),
    ("game_path", "Ścieżka gry (ręcznie)", "puste = wykryj automatycznie"),
]


class GameFormScreen(Screen):
    def __init__(self, app, game: GameProfile | None):
        super().__init__(app)
        self.original = game
        self.data = game.to_dict() if game else {
            "id": "", "name": "", "steam_appid": "", "nexus_domain": "", "mod_path": "mods",
            "install_mode": "subfolder", "game_root_markers": [], "strip_prefixes": [],
            "wrap_markers": [], "steam_dir_names": [], "game_path": ""}
        self.sel = 0
        self.detected = None
        self._detect()

    def _detect(self):
        g = GameProfile.from_dict({**self.data, "id": self.data.get("id") or "tmp"})
        run_async(self.app, lambda: g.game_dir(self.app.settings.extra_library_paths),
                  lambda p: setattr(self, "detected", p or ""))

    def buttons(self):
        b = [("Zapisz", self.save)]
        if self.original:
            b.append(("Przywróć domyślne" if self.original.builtin else "Usuń grę", self.delete))
        b.append(("Anuluj", self.close))
        return b

    def count(self):
        return len(FORM_FIELDS) + len(self.buttons())

    def hints(self):
        return [("A", "Edytuj"), ("MENU", "Zapisz"), ("B", "Anuluj")]

    def handle_action(self, a):
        if a == inp.UP:
            self.sel = (self.sel - 1) % self.count()
        elif a == inp.DOWN:
            self.sel = (self.sel + 1) % self.count()
        elif a == inp.A:
            self.activate(self.sel)
        elif a == inp.START:
            self.save()
        elif a == inp.B:
            self.close()

    def _value(self, key):
        v = self.data.get(key, "")
        return ", ".join(v) if isinstance(v, list) else str(v or "")

    def activate(self, i):
        if i >= len(FORM_FIELDS):
            self.buttons()[i - len(FORM_FIELDS)][1]()
            return
        key, label, ph = FORM_FIELDS[i]
        if key == "install_mode":
            modes = list(INSTALL_MODES)
            self.data[key] = modes[(modes.index(self.data.get(key, "subfolder")) + 1) % len(modes)]
            return

        def done(v):
            v = v.strip()
            if key == "game_root_markers":
                self.data[key] = [p.strip() for p in v.split(",") if p.strip()]
            elif key == "steam_appid":
                self.data[key] = "".join(ch for ch in v if ch.isdigit())
            elif key == "nexus_domain":
                self.data[key] = v.lower().replace("https://", "").replace("www.nexusmods.com/", "").strip("/")
            else:
                self.data[key] = v
            if key in ("steam_appid", "game_path", "name"):
                self.detected = None
                self._detect()

        self.app.push(KeyboardDialog(self.app, label, self._value(key), done, placeholder=ph, max_len=200))

    def save(self):
        d = self.data
        if not d.get("name") or not d.get("nexus_domain") or not d.get("mod_path"):
            message(self.app, "Brakujące pola", "Uzupełnij co najmniej nazwę, domenę Nexus i folder modów.")
            return
        if not d.get("id"):
            d["id"] = slugify(d["nexus_domain"] or d["name"])
            if any(g.id == d["id"] for g in self.app.games):
                d["id"] = slugify(d["name"]) + "-" + d["id"]
        save_user_game(GameProfile.from_dict(d))
        self.app.reload_games()
        self.app.toast(f"Zapisano profil: {d['name']}", "ok")
        self.close()

    def delete(self):
        g = self.original

        def go():
            delete_user_game(g.id)
            self.app.reload_games()
            self.app.toast("Przywrócono profil domyślny" if g.builtin else f"Usunięto grę {g.name}", "ok")
            self.app.pop_to_home()

        if g.builtin:
            confirm(self.app, "Przywrócić domyślne?", "Twoje zmiany tego profilu zostaną usunięte.", go)
        else:
            confirm(self.app, "Usunąć grę?", "Profil zostanie usunięty (zainstalowane mody pozostaną w grze).",
                    go, yes="Usuń")

    def draw(self, surf):
        surf.fill(gfx.BG)
        self.draw_header(surf, "Edytuj grę" if self.original else "Dodaj grę",
                         "Profil zapisywany w ~/.config/DeckNxMods/games.json")
        area = pygame.Rect(100, CONTENT_TOP + 20, W - 200, CONTENT_BOTTOM - CONTENT_TOP - 30)
        row_h, gap = 54, 8
        y = area.y
        for i, (key, label, ph) in enumerate(FORM_FIELDS):
            r = pygame.Rect(area.x, y, area.w, row_h)
            focused = i == self.sel
            gfx.rrect(surf, gfx.PANEL_HI if focused else gfx.PANEL, r, 10)
            if focused:
                gfx.focus_ring(surf, r, self.t, 10)
            gfx.text(surf, label, (r.x + 20, r.centery), 19, bold=True, anchor="midleft")
            val = self._value(key)
            if key == "install_mode":
                val = {"subfolder": "osobny folder na mod (UE / .pak)",
                       "root": "układ z archiwum (np. Wiedźmin 3)"}.get(val, val)
            gfx.text(surf, val or ph, (r.right - 20, r.centery), 17, gfx.TEXT if val else gfx.FAINT,
                     anchor="midright", max_w=r.w - 360)
            self.add_hit(r, (lambda k=i: (setattr(self, "sel", k), self.activate(k))))
            y += row_h + gap
        det = self.detected
        msg = ("Szukam gry…" if det is None else f"Wykryto: {det}" if det else
               "Gra nie została znaleziona w bibliotekach Steam (sprawdź AppID lub podaj ścieżkę).")
        gfx.text(surf, msg, (area.x + 6, y + 4), 16, gfx.OK if det else gfx.DIM, max_w=area.w)
        y += 40
        bx = area.x
        for j, (label, _fn) in enumerate(self.buttons()):
            i = len(FORM_FIELDS) + j
            tw = gfx.text_size(label, 20, True)[0] + 60
            r = pygame.Rect(bx, y, tw, 52)
            focused = i == self.sel
            primary = j == 0
            gfx.rrect(surf, gfx.ACCENT if primary else (gfx.PANEL_HI if focused else gfx.PANEL), r, 12)
            if focused:
                gfx.focus_ring(surf, r, self.t)
            gfx.text(surf, label, r.center, 20, gfx.BG if primary else gfx.TEXT, bold=True, anchor="center")
            self.add_hit(r, (lambda k=i: (setattr(self, "sel", k), self.activate(k))))
            bx += tw + 16
