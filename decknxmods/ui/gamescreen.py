"""Per-game mod browser: browse / trending / tracked / My Mods / Load Order / Health / Updates / Downloads."""
from __future__ import annotations

import glob
import os
import time

import pygame

from .. import health, log, updates
from ..downloads import Task
from ..nexus import SORTS, files_pl, human_count, human_size
from . import gfx
from . import input as inp
from .base import KeyboardDialog, MenuDialog, Screen, confirm, message
from .extra import ModInspectScreen
from .gfx import W, H, HEADER_H, FOOTER_H
from .screens import (DownloadsScreen, GameFormScreen, ModDetailScreen, ScrollGrid, run_async,
                      start_download)

CONTENT_TOP = HEADER_H
CONTENT_BOTTOM = H - FOOTER_H

TABS = [("browse", "Przeglądaj"), ("trending", "Na czasie"), ("tracked", "Śledzone"), ("mine", "Moje mody"),
        ("order", "Kolejność"), ("health", "Zdrowie"), ("updates", "Aktualizacje"), ("local", "Pobrane")]
LIST_TABS = {"mine", "order", "health", "updates", "local"}
ROW_H = 76


class GameScreen(Screen):
    COLS = 4

    def __init__(self, app, game, tab: str = "browse"):
        super().__init__(app)
        self.game = game
        self.tab = next((i for i, t in enumerate(TABS) if t[0] == tab), 0)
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
        self.busy = False
        self.grab = False
        self.req_loading = False
        self.req_issues: list = []
        self.app_update = None
        self.app_update_state = ""
        self.local_count = 0
        self.order_note = ""
        self.load()
        self._rescan_external()
        self._count_local()

    # ---------------------------------------------------------------- state
    @property
    def tab_id(self) -> str:
        return TABS[self.tab][0]

    def is_list_tab(self) -> bool:
        return self.tab_id in LIST_TABS

    @property
    def extra(self):
        return self.app.settings.extra_library_paths

    def installed_ids(self) -> set[int]:
        return {m.mod_id for m in self.app.mods.list(self.game) if m.mod_id}

    # --------------------------------------------------------------- loading
    def load(self, more: bool = False) -> None:
        tab = self.tab_id
        self.error = ""
        self.grab = False
        if not more:
            self.items, self.total = [], 0
            self.grid.sel, self.grid.target, self.grid.scroll = 0, 0, 0
            self.list_sel, self.list_scroll = 0, 0
        if tab == "mine":
            self.items = sorted(self.app.mods.list(self.game), key=lambda m: m.name.lower())
            self.loading = False
            return
        if tab == "order":
            self.items = self.app.mods.list(self.game) if self.app.mods.orderable(self.game) else []
            self.loading = False
            return
        if tab == "local":
            self.items = self._local_archives()
            self.local_count = len([i for i in self.items if not i["installed"]])
            self.loading = False
            return
        if tab == "health":
            self._load_health()
            return
        if tab == "updates":
            self._load_updates()
            return
        client = self.app.client
        self.req += 1
        req = self.req
        self.loading = True
        offset = len(self.items) if more else 0
        s = self.app.settings

        def fetch():
            if tab == "browse":
                return client.browse(self.game.nexus_domain, self.sort, self.search, s.show_adult,
                                     offset, 24, s.mod_language)
            mods = client.trending(self.game.nexus_domain) if tab == "trending" \
                else client.tracked(self.game.nexus_domain)
            if not s.show_adult:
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

    def _rescan_external(self) -> None:
        def work():
            return self.app.mods.scan_unmanaged(self.game)

        def done(new):
            if new:
                self.app.toast(f"Wykryto {len(new)} modów dodanych ręcznie", "info")
                if self.tab_id in ("mine", "order"):
                    self.load()

        run_async(self.app, work, done, lambda e: log.warning("scan failed: %s", e))

    def _count_local(self) -> None:
        try:
            self.local_count = len([i for i in self._local_archives() if not i["installed"]])
        except OSError:
            self.local_count = 0

    def _local_archives(self) -> list[dict]:
        dirs = [os.path.join(self.app.settings.downloads, self.game.id), os.path.expanduser("~/Downloads"),
                os.path.expanduser("~/Pobrane")]
        paths = set()
        for d in dirs:
            for ext in (".zip", ".7z", ".rar"):
                paths.update(glob.glob(os.path.join(d, "*" + ext)))
                paths.update(glob.glob(os.path.join(d, "*" + ext.upper())))
        mods = self.app.mods.list(self.game)
        out = []
        for p in paths:
            meta = updates.parse_archive_name(os.path.basename(p))
            installed = any(m.archive == p for m in mods) or bool(
                meta and any(m.mod_id == meta["mod_id"] and m.version == meta["version"] for m in mods))
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append({"path": p, "meta": meta, "installed": installed, "size": st.st_size, "mtime": st.st_mtime})
        out.sort(key=lambda i: (i["installed"], -i["mtime"]))
        return out

    def _load_health(self) -> None:
        self.loading = True
        self.req += 1
        req = self.req
        self.req_issues = []

        def ok(issues):
            if req != self.req:
                return
            self.items = issues
            self.loading = False
            self._load_requirements(req)

        def err(e):
            self.loading = False
            self.error = str(e)

        run_async(self.app, lambda: health.scan(self.app.mods, self.game), ok, err)

    def _load_requirements(self, req: int) -> None:
        ids = sorted({m.mod_id for m in self.app.mods.list(self.game) if m.mod_id})[:40]
        if not ids:
            return
        self.req_loading = True
        client = self.app.client

        def fetch():
            return client.requirements_many(self.game.nexus_domain, ids), client.game_id(self.game.nexus_domain)

        def ok(res):
            self.req_loading = False
            if req != self.req or self.tab_id != "health":
                return
            reqs, gid = res
            self.req_issues = health.requirement_issues(self.app.mods, self.game, reqs, gid)
            self.items = [i for i in self.items if not i.id.startswith("req:")] + self.req_issues

        def err(e):
            self.req_loading = False
            log.warning("requirements check failed: %s", e)

        run_async(self.app, fetch, ok, err)

    def _load_updates(self) -> None:
        self.loading = True
        self.req += 1
        req = self.req
        mods = [m for m in self.app.mods.list(self.game) if m.mod_id]
        client = self.app.client
        s = self.app.settings
        self.app_update_state = "sprawdzanie…"

        def fetch():
            res = client.files_many(self.game.nexus_domain, sorted({m.mod_id for m in mods})) if mods else {}
            ups = []
            for m in mods:
                u = updates.find_update(m, res.get(m.mod_id, []))
                if u:
                    ups.append(u)
            return ups

        def ok(ups):
            if req != self.req:
                return
            self.items = ups
            self.loading = False

        def err(e):
            self.loading = False
            self.error = str(e)

        run_async(self.app, fetch, ok, err)

        def app_fetch():
            return updates.check_app_update(s.update_repo, s.github_token)

        def app_ok(info):
            self.app_update, self.app_update_state = info, ""

        def app_err(e):
            self.app_update, self.app_update_state = None, str(e)

        run_async(self.app, app_fetch, app_ok, app_err)

    def on_resume(self) -> None:
        self.game = next((g for g in self.app.games if g.id == self.game.id), self.game)
        if self.tab_id in ("mine", "order", "local"):
            sel = self.list_sel
            self.load()
            self.list_sel = min(sel, max(0, len(self.items) - 1))
        self._count_local()

    def on_task_done(self, task) -> None:
        if task.game.id == self.game.id and self.tab_id in ("mine", "order", "local", "updates"):
            if self.tab_id == "updates":
                self.items = [u for u in self.items if u.mod.mod_id != task.mod_id]
            else:
                self.on_resume()

    # ----------------------------------------------------------------- input
    def hints(self):
        tab = self.tab_id
        h = [("LB/RB", "Zakładki")]
        if tab == "mine":
            h += [("A", "Włącz/wyłącz"), ("X", "Usuń"), ("Y", "Szczegóły")]
        elif tab == "order":
            h += [("A", "Upuść" if self.grab else "Chwyć"), ("B", "Gotowe" if self.grab else "Wstecz")]
        elif tab == "health":
            h += [("A", "Napraw"), ("X", "Napraw wszystko"), ("Y", "Skanuj")]
        elif tab == "updates":
            h += [("A", "Aktualizuj"), ("X", "Wszystkie"), ("Y", "Sprawdź")]
        elif tab == "local":
            h += [("A", "Zainstaluj"), ("X", "Usuń plik"), ("Y", "Odśwież")]
        else:
            h += [("A", "Szczegóły"), ("X", "Szukaj")]
            if tab == "browse":
                h.append(("Y", "Sortuj"))
        if not (tab == "order" and self.grab):
            h += [("VIEW", "Uruchom"), ("MENU", "Opcje"), ("B", "Wstecz")]
        return h

    def switch_tab(self, d: int) -> None:
        self.tab = (self.tab + d) % len(TABS)
        self.load()

    def handle_action(self, a: str) -> None:
        if self.grab:
            self.order_action(a)
            return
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
            self.launch()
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

    # ---- grid tabs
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

    # ---- list tabs
    def list_action(self, a: str) -> None:
        n = len(self.items)
        tab = self.tab_id
        if a == inp.UP:
            if self.list_sel == 0:
                self.focus_tabs = True
            else:
                self.list_sel -= 1
            return
        if a == inp.DOWN:
            self.list_sel = min(n - 1, self.list_sel + 1) if n else 0
            return
        if tab == "health":
            self._health_action(a)
        elif tab == "updates":
            self._updates_action(a)
        elif not n:
            if a == inp.Y and tab == "local":
                self.load()
            return
        elif tab == "mine":
            mod = self.items[self.list_sel]
            if a == inp.A:
                self.toggle(mod)
            elif a == inp.X:
                confirm(self.app, "Usunąć mod?", f"„{mod.name}” zostanie usunięty z gry i z dysku.",
                        lambda: self.uninstall(mod), yes="Usuń")
            elif a == inp.Y:
                self.app.push(ModInspectScreen(self.app, self.game, mod.key, on_change=self.on_resume))
        elif tab == "order":
            if a == inp.A:
                self.grab = True
                self.app.toast("UP/DOWN przesuwa mod, A lub B – upuść", "info", 2.5)
        elif tab == "local":
            item = self.items[self.list_sel]
            if a == inp.A:
                self.install_local(item)
            elif a == inp.X:
                confirm(self.app, "Usunąć plik?", os.path.basename(item["path"]),
                        lambda: (os.unlink(item["path"]), self.load()), yes="Usuń")
            elif a == inp.Y:
                self.load()

    def order_action(self, a: str) -> None:
        if self.busy:
            return
        if a in (inp.UP, inp.DOWN):
            self.move_selected(-1 if a == inp.UP else 1)
        elif a in (inp.A, inp.B):
            self.grab = False

    def move_selected(self, delta: int) -> None:
        if not self.items or self.busy:
            return
        j = self.list_sel + delta
        if j < 0 or j >= len(self.items):
            return
        key = self.items[self.list_sel].key
        self.busy = True
        self.list_sel = j
        self.items.insert(j, self.items.pop(j - delta))   # optimistic UI

        def done(_):
            self.busy = False
            self.items = self.app.mods.list(self.game)

        def fail(e):
            self.busy = False
            self.items = self.app.mods.list(self.game)
            self.app.toast(str(e), "error")

        run_async(self.app, lambda: self.app.mods.move(self.game, key, delta), done, fail)

    def toggle(self, mod) -> None:
        if self.busy:
            return
        self.busy = True

        def work():
            self.app.mods.set_enabled(self.game, mod.key, not mod.enabled)
            return not mod.enabled

        def ok(enabled):
            self.busy = False
            self.app.toast(f"{'Włączono' if enabled else 'Wyłączono'}: {mod.name}", "ok")
            self.on_resume()

        def fail(e):
            self.busy = False
            self.app.toast(str(e), "error")

        run_async(self.app, work, ok, fail)

    def uninstall(self, mod) -> None:
        def ok(_):
            self.app.toast(f"Usunięto: {mod.name}", "ok")
            self.on_resume()

        run_async(self.app, lambda: self.app.mods.uninstall(self.game, mod.key), ok)

    def install_local(self, item: dict) -> None:
        """One-click install of a manually downloaded archive."""
        if item["installed"]:
            return
        path, meta = item["path"], item["meta"]
        name = meta["name"] if meta else os.path.splitext(os.path.basename(path))[0]
        mod_id = meta["mod_id"] if meta else 0
        client = self.app.client

        def fetch():
            return client.mod(self.game.nexus_domain, mod_id, quiet=True) if mod_id else None

        def go(info):
            task = Task(game=self.game, name=(info or {}).get("name") or name, mod_id=mod_id,
                        file_name=os.path.basename(path), version=meta["version"] if meta else "",
                        thumbnail=(info or {}).get("thumbnail", ""), local_path=path, size=item["size"])
            self.app.downloads.submit(task)
            self.app.toast(f"Instalowanie: {task.name}", "info")

        run_async(self.app, fetch, go, lambda e: go(None))

    # ---- health / updates
    def _health_action(self, a: str) -> None:
        if a == inp.Y:
            self.load()
            return
        if a == inp.X:
            fixable = [i for i in self.items if i.fix]
            if not fixable:
                self.app.toast("Brak problemów do automatycznej naprawy", "info")
                return
            self._run_fix(lambda: health.fix_all(self.app.mods, self.game, fixable))
            return
        if a == inp.A and self.items:
            issue = self.items[self.list_sel]
            if issue.fix:
                self._run_fix(lambda: [health.apply_fix(self.app.mods, self.game, issue)])
            elif issue.data.get("url"):
                self.app.open_url(issue.data["url"])
            else:
                message(self.app, issue.title, issue.detail or "Brak automatycznej naprawy.")

    def _run_fix(self, fn) -> None:
        if self.busy:
            return
        self.busy = True

        def ok(res):
            self.busy = False
            self.app.toast("; ".join(r for r in res if r) or "Gotowe", "ok", 4)
            self.load()

        def fail(e):
            self.busy = False
            self.app.toast(str(e), "error")

        run_async(self.app, fn, ok, fail)

    def _updates_action(self, a: str) -> None:
        if a == inp.Y:
            self.load()
            return
        rows = self.update_rows()
        if a == inp.X:
            for u in [r for r in rows if isinstance(r, updates.UpdateInfo)]:
                self.update_mod(u)
            return
        if a == inp.A and rows:
            r = rows[min(self.list_sel, len(rows) - 1)]
            if isinstance(r, updates.UpdateInfo):
                self.update_mod(r)
            else:
                self.update_app()

    def update_rows(self) -> list:
        rows = list(self.items)
        if self.app_update and self.app_update["newer"]:
            rows.insert(0, self.app_update)
        return rows

    def update_mod(self, u) -> None:
        m, f = u.mod, u.latest_file
        task = Task(game=self.game, name=m.name, mod_id=m.mod_id, file_id=f["file_id"], file_name=f["name"],
                    version=f["version"], thumbnail=m.thumbnail, size=f["size"], replace_keys=(m.key,))
        start_download(self.app, self.game, task)

    def update_app(self) -> None:
        info = self.app_update
        if not info or not info.get("asset"):
            self.app.open_url(info["url"]) if info else None
            return
        s = self.app.settings

        def go():
            def work():
                return updates.download_app_asset(info["asset"], s.github_token)

            def ok(path):
                message(self.app, "Pobrano aktualizację", f"{path}\n\nRozpakuj paczkę w trybie pulpitu i uruchom "
                                                          "install.sh – zachowa Twoje ustawienia i mody.")

            self.app.toast("Pobieranie aktualizacji DeckNxMods…", "info")
            run_async(self.app, work, ok)

        confirm(self.app, f"DeckNxMods {info['latest']}", (info["notes"] or "Dostępna nowa wersja.")
                + "\n\nPobrać paczkę do ~/Downloads?", go, yes="Pobierz")

    # ------------------------------------------------------- game actions
    def launch(self) -> None:
        try:
            updates.launch_game(self.game)
            self.app.toast(f"Uruchamianie: {self.game.name}"
                           + (" (tryb Vanilla)" if self.app.mods.is_vanilla(self.game) else ""), "ok")
        except RuntimeError as e:
            self.app.toast(str(e), "error", 6)

    def toggle_vanilla(self) -> None:
        if self.busy:
            return
        self.busy = True
        vanilla = self.app.mods.is_vanilla(self.game)

        def work():
            return self.app.mods.restore_mods(self.game) if vanilla else self.app.mods.play_vanilla(self.game)

        def ok(n):
            self.busy = False
            self.app.toast((f"Przywrócono {n} modów" if vanilla else f"Wyłączono {n} modów – tryb Vanilla"), "ok")
            self.on_resume()

        def fail(e):
            self.busy = False
            self.app.toast(str(e), "error")

        run_async(self.app, work, ok, fail)

    def reset_modding(self) -> None:
        def go():
            def ok(n):
                self.app.toast(f"Reset zakończony – usunięto {n} modów", "ok", 5)
                self.on_resume()

            run_async(self.app, lambda: self.app.mods.reset_modding(self.game), ok)

        self.app.push(MenuDialog(
            self.app, f"Reset Game Modding – {self.game.name}",
            [("Nie, zostaw moje mody", None), ("Tak, usuń wszystkie mody", go)],
            message="Wszystkie mody (także dodane ręcznie) zostaną odinstalowane, pliki gry nadpisane przez "
                    f"mody – przywrócone, a folder „{self.game.mod_path}” wyczyszczony. Tej operacji nie można cofnąć.",
            width=720))

    def options_menu(self) -> None:
        vanilla = self.app.mods.is_vanilla(self.game)
        items = [
            (f"Uruchom {self.game.name}", self.launch),
            ("Przywróć mody (koniec trybu Vanilla)" if vanilla else "Disable All – graj bez modów (Vanilla)",
             self.toggle_vanilla),
            ("Reset Game Modding…", self.reset_modding),
            ("Otwórz mod po numerze ID", self.open_by_id),
            ("Odśwież", self.load),
            ("Kolejka pobierania", lambda: self.app.push(DownloadsScreen(self.app))),
            ("Edytuj profil gry / ścieżki", lambda: self.app.push(GameFormScreen(self.app, self.game))),
            ("Pokaż ścieżki", self.show_paths),
            ("Strona gry na Nexus Mods",
             lambda: self.app.open_url(f"https://www.nexusmods.com/{self.game.nexus_domain}")),
        ]
        self.app.push(MenuDialog(self.app, self.game.name, items))

    def show_paths(self) -> None:
        gd = self.game.game_dir(self.extra)
        md = self.game.mods_dir(self.extra)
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

    # ------------------------------------------------------------------ draw
    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        if not hasattr(self, "_gd"):
            self._gd = self.game.game_dir(self.extra)
        status = "folder gry znaleziony" if self._gd else "folder gry NIE znaleziony"
        self.draw_header(surf, self.game.name, f"nexusmods.com/{self.game.nexus_domain} · {status}")
        self._draw_actions(surf)
        # tabs
        x, y = 32, CONTENT_TOP + 14
        gfx.button_glyph(surf, "LB", (x + 20, y + 22), 30)
        x += 50
        for i, (tid, label) in enumerate(TABS):
            if tid == "local" and self.local_count:
                label = f"{label} ({self.local_count})"
            tw = gfx.text_size(label, 17, True)[0] + 26
            r = pygame.Rect(x, y, tw, 42)
            active = i == self.tab
            gfx.rrect(surf, gfx.ACCENT if active else gfx.BG2, r, 21)
            gfx.text(surf, label, r.center, 17, gfx.BG if active else gfx.TEXT, bold=True, anchor="center")
            if active and self.focus_tabs:
                gfx.focus_ring(surf, r, self.t, 21)
            self.add_hit(r, (lambda k=i: (setattr(self, "tab", k), self.load())))
            x += tw + 6
        gfx.button_glyph(surf, "RB", (x + 22, y + 22), 30)
        info = self._info_line()
        if info:
            gfx.text(surf, info, (W - 32, y + 56), 15, gfx.DIM, anchor="midright", max_w=W - 64)
        area = pygame.Rect(32, CONTENT_TOP + 84, W - 64, CONTENT_BOTTOM - CONTENT_TOP - 94)
        tab = self.tab_id
        if tab in ("trending", "tracked") and not self.app.settings.api_key:
            self._empty(surf, area, "Ta zakładka wymaga klucza API Nexus Mods.",
                        "Wejdź w Ustawienia (Y na ekranie głównym) i wpisz swój klucz.")
        elif tab in LIST_TABS:
            self._draw_list(surf, area)
        else:
            self._draw_grid(surf, area)

    def _info_line(self) -> str:
        tab = self.tab_id
        s = self.app.settings
        if tab == "browse":
            info = SORTS[self.sort] + (f" · szukaj: „{self.search}”" if self.search else "")
            if s.mod_language:
                info += f" · język: {s.mod_language}"
            if self.total:
                info += f" · {self.total} modów"
            return info
        if self.search and not self.is_list_tab():
            return f"szukaj: „{self.search}”"
        return ""

    def _draw_actions(self, surf) -> None:
        r = pygame.Rect(W - 32 - 210, 14, 210, 44)
        gfx.rrect(surf, gfx.OK, r, 12)
        tri = [(r.x + 22, r.centery - 11), (r.x + 22, r.centery + 11), (r.x + 42, r.centery)]
        pygame.draw.polygon(surf, gfx.BG, tri)
        gfx.text(surf, "Uruchom grę", (r.x + 56, r.centery), 19, gfx.BG, bold=True, anchor="midleft")
        self.add_hit(r, self.launch)
        vanilla = self.app.mods.is_vanilla(self.game)
        chip = pygame.Rect(r.x - 14 - 190, 14, 190, 44)
        gfx.rrect(surf, gfx.WARN if vanilla else gfx.PANEL_HI, chip, 12)
        gfx.text(surf, "Przywróć mody" if vanilla else "Disable All", chip.center, 17,
                 gfx.BG if vanilla else gfx.TEXT, bold=True, anchor="center")
        self.add_hit(chip, self.toggle_vanilla)

    def _empty(self, surf, area, title, sub="") -> None:
        gfx.text(surf, title, (area.centerx, area.centery - 16), 22, gfx.TEXT, anchor="center",
                 max_w=area.w - 80)
        if sub:
            for i, ln in enumerate(gfx.wrap(sub, 17, area.w - 200, max_lines=4)):
                gfx.text(surf, ln, (area.centerx, area.centery + 20 + i * 24), 17, gfx.DIM, anchor="center")

    # ---- grid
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

    # ---- lists
    def _list_rows(self) -> list:
        return self.update_rows() if self.tab_id == "updates" else self.items

    def _draw_list(self, surf, area) -> None:
        tab = self.tab_id
        banner = self._banner()
        if banner:
            br = pygame.Rect(area.x, area.y, area.w, 40)
            gfx.rrect(surf, banner[1], br, 10)
            gfx.text(surf, banner[0], (br.x + 18, br.centery), 17, gfx.BG, bold=True, anchor="midleft",
                     max_w=br.w - 36)
            area = pygame.Rect(area.x, area.y + 50, area.w, area.h - 50)
        rows = self._list_rows()
        if tab == "order" and not self.app.mods.orderable(self.game):
            self._empty(surf, area, "Ta gra nie ma ustawionego trybu kolejności",
                        "W profilu gry (MENU → Edytuj profil) wybierz „Kolejność ładowania”.")
            return
        if not rows:
            self._empty_list(surf, area)
            return
        n = len(rows)
        self.list_sel = max(0, min(self.list_sel, n - 1))
        top = self.list_sel * (ROW_H + 10)
        if top < self.list_scroll:
            self.list_scroll = top
        if top + ROW_H > self.list_scroll + area.h:
            self.list_scroll = top + ROW_H - area.h
        self.list_scroll = max(0.0, min(self.list_scroll, max(0, n * (ROW_H + 10) - area.h)))
        clip = surf.get_clip()
        surf.set_clip(area.inflate(12, 12))
        for i, item in enumerate(rows):
            r = pygame.Rect(area.x, area.y + i * (ROW_H + 10) - int(self.list_scroll), area.w, ROW_H)
            if r.bottom < area.y - 10 or r.top > area.bottom + 10:
                continue
            focused = i == self.list_sel and not self.focus_tabs
            gfx.rrect(surf, gfx.PANEL_HI if focused else gfx.PANEL, r, 12)
            getattr(self, "_row_" + tab)(surf, r, item, i, focused)
            if focused:
                gfx.focus_ring(surf, r, self.t)
                if self.grab:
                    pygame.draw.rect(surf, gfx.WARN, r.inflate(10, 10), 4, border_radius=16)
            if tab != "order":
                self.add_hit(r.clip(area), (lambda k=i: self._tap_row(k)))
        if self.loading:
            gfx.spinner(surf, (area.centerx, area.bottom - 24), self.t)
        surf.set_clip(clip)

    def _banner(self):
        tab = self.tab_id
        if self.app.mods.is_vanilla(self.game) and tab in ("mine", "order"):
            return ("Tryb Vanilla: mody są wyłączone. Użyj „Przywróć mody”, aby je włączyć.", gfx.WARN)
        if tab == "order" and self.app.mods.orderable(self.game):
            if self.game.load_order == "pak_prefix":
                return ("Kolejność ładowania: mod niżej na liście wygrywa konflikty (ładowany później).", gfx.ACCENT)
            return ("Priorytety (mods.settings): mod wyżej na liście ma wyższy priorytet i wygrywa konflikty.",
                    gfx.ACCENT)
        if tab == "health" and self.req_loading:
            return ("Sprawdzanie wymagań w API Nexus Mods…", gfx.ACCENT)
        if tab == "updates" and self.app_update_state:
            return ("Aplikacja: " + self.app_update_state[:90], gfx.FAINT)
        return None

    def _empty_list(self, surf, area) -> None:
        tab = self.tab_id
        if self.loading:
            gfx.spinner(surf, area.center, self.t)
        elif self.error:
            self._empty(surf, area, "Wystąpił błąd", self.error)
        elif tab == "mine":
            self._empty(surf, area, "Brak modów",
                        "Zainstaluj mod z zakładki Przeglądaj albo wrzuć go ręcznie do folderu modów – zostanie wykryty.")
        elif tab == "order":
            self._empty(surf, area, "Brak modów do uporządkowania")
        elif tab == "health":
            self._empty(surf, area, "Wszystko w porządku", "Nie wykryto konfliktów ani problemów z folderami.")
        elif tab == "updates":
            self._empty(surf, area, "Wszystkie mody są aktualne",
                        "Sprawdzane są mody pobrane z Nexus Mods (z numerem ID).")
        else:
            self._empty(surf, area, "Brak archiwów",
                        "Pobrane ręcznie pliki .zip/.7z/.rar z ~/Downloads pojawią się tutaj do instalacji jednym kliknięciem.")

    def _tap_row(self, k: int) -> None:
        self.focus_tabs = False
        if self.list_sel == k:
            self.list_action(inp.A)
        self.list_sel = k

    def _row_mine(self, surf, r, mod, i, focused) -> None:
        sw = pygame.Rect(r.x + 18, r.centery - 15, 58, 30)
        gfx.rrect(surf, gfx.OK if mod.enabled else gfx.LINE, sw, 15)
        pygame.draw.circle(surf, gfx.TEXT, (sw.right - 15 if mod.enabled else sw.x + 15, sw.centery), 11)
        img_r = pygame.Rect(r.x + 92, r.y + 8, 106, 60)
        img = self.app.images.get(mod.thumbnail, img_r.size) if mod.thumbnail else None
        if img:
            surf.blit(gfx.rounded_image(img, 8), img_r.topleft)
        else:
            gfx.rrect(surf, gfx.BG2, img_r, 8)
            gfx.text(surf, "ręczny" if mod.external else "mod", img_r.center, 14, gfx.FAINT, anchor="center")
        x = img_r.right + 16
        gfx.text(surf, mod.name, (x, r.y + 10), 20, bold=True, max_w=r.right - x - 260)
        sub = " · ".join(p for p in (f"v{mod.version}" if mod.version else "", human_size(
            self.app.mods.mod_size(self.game, mod)), files_pl(len(mod.files)),
            ", ".join(mod.options)[:40] if mod.options else "") if p)
        gfx.text(surf, sub, (x, r.y + 40), 15, gfx.DIM, max_w=r.right - x - 260)
        gfx.text(surf, "Włączony" if mod.enabled else "Wyłączony", (r.right - 20, r.y + 14), 17,
                 gfx.OK if mod.enabled else gfx.DIM, anchor="topright")
        gfx.text(surf, "dodany ręcznie" if mod.external else "z Nexus Mods" if mod.mod_id else "z pliku",
                 (r.right - 20, r.y + 44), 14, gfx.FAINT, anchor="topright")

    def _row_order(self, surf, r, mod, i, focused) -> None:
        gfx.text(surf, str(i + 1), (r.x + 36, r.centery), 26, gfx.ACCENT, bold=True, anchor="center")
        pygame.draw.circle(surf, gfx.OK if mod.enabled else gfx.FAINT, (r.x + 82, r.centery), 7)
        gfx.text(surf, mod.name, (r.x + 104, r.y + 12), 20, bold=True, max_w=r.w - 360)
        gfx.text(surf, ("Włączony" if mod.enabled else "Wyłączony") + (" · dodany ręcznie" if mod.external else ""),
                 (r.x + 104, r.y + 42), 15, gfx.DIM)
        for j, (lbl, d) in enumerate((("▲", -1), ("▼", 1))):
            b = pygame.Rect(r.right - 120 + j * 56, r.centery - 24, 48, 48)
            gfx.rrect(surf, gfx.BG2, b, 10)
            cx, cy = b.center
            pts = [(cx - 11, cy + 6), (cx + 11, cy + 6), (cx, cy - 8)] if d < 0 else \
                [(cx - 11, cy - 6), (cx + 11, cy - 6), (cx, cy + 8)]
            pygame.draw.polygon(surf, gfx.TEXT, pts)
            self.add_hit(b, (lambda k=i, dd=d: self._tap_move(k, dd)))
        self.add_hit(pygame.Rect(r.x, r.y, r.w - 130, r.h), (lambda k=i: self._tap_order_row(k)))

    def _tap_order_row(self, k: int) -> None:
        self.list_sel = k
        self.focus_tabs = False
        self.grab = not self.grab

    def _tap_move(self, k: int, d: int) -> None:
        self.list_sel = k
        self.move_selected(d)

    def _row_health(self, surf, r, issue, i, focused) -> None:
        col = {"error": gfx.ERR, "warn": gfx.WARN, "info": gfx.ACCENT}.get(issue.severity, gfx.DIM)
        pygame.draw.circle(surf, col, (r.x + 30, r.centery), 10)
        gfx.text(surf, issue.title, (r.x + 58, r.y + 10), 19, bold=True, max_w=r.w - 260)
        first = issue.detail.split("\n")[0] if issue.detail else ""
        gfx.text(surf, first, (r.x + 58, r.y + 40), 15, gfx.DIM, max_w=r.w - 260)
        if issue.fix:
            gfx.text(surf, "A – napraw", (r.right - 20, r.centery), 16, gfx.OK, anchor="midright")
        elif issue.data.get("url"):
            gfx.text(surf, "A – otwórz stronę", (r.right - 20, r.centery), 16, gfx.ACCENT, anchor="midright")

    def _row_updates(self, surf, r, item, i, focused) -> None:
        if isinstance(item, dict):   # DeckNxMods itself
            gfx.text(surf, f"DeckNxMods {item['latest']}", (r.x + 24, r.y + 10), 20, gfx.WARN, bold=True)
            gfx.text(surf, "Nowe wydanie aplikacji – A pobiera paczkę do ~/Downloads", (r.x + 24, r.y + 42), 15,
                     gfx.DIM, max_w=r.w - 40)
            return
        m = item.mod
        gfx.text(surf, m.name, (r.x + 24, r.y + 10), 20, bold=True, max_w=r.w - 300)
        gfx.text(surf, f"{m.version or '?'}  →  {item.latest_version or '?'}  ·  {item.latest_file['name']}",
                 (r.x + 24, r.y + 42), 15, gfx.DIM, max_w=r.w - 300)
        gfx.text(surf, human_size(item.latest_file["size"]), (r.right - 20, r.y + 14), 16, gfx.DIM, anchor="topright")
        gfx.text(surf, "A – aktualizuj", (r.right - 20, r.y + 44), 15, gfx.OK, anchor="topright")

    def _row_local(self, surf, r, item, i, focused) -> None:
        meta = item["meta"]
        title = meta["name"] if meta else os.path.basename(item["path"])
        gfx.text(surf, title, (r.x + 20, r.y + 10), 20, bold=True, max_w=r.w - 260)
        sub = f"{os.path.dirname(item['path'])} · {time.strftime('%Y-%m-%d %H:%M', time.localtime(item['mtime']))}"
        if meta:
            sub = f"Nexus #{meta['mod_id']} · v{meta['version']} · " + sub
        gfx.text(surf, sub, (r.x + 20, r.y + 42), 14, gfx.DIM, max_w=r.w - 260)
        gfx.text(surf, human_size(item["size"]), (r.right - 20, r.y + 14), 16, gfx.DIM, anchor="topright")
        if item["installed"]:
            gfx.text(surf, "zainstalowany", (r.right - 20, r.y + 44), 15, gfx.OK, anchor="topright")
        else:
            gfx.text(surf, "A – zainstaluj", (r.right - 20, r.y + 44), 15, gfx.ACCENT, anchor="topright")
