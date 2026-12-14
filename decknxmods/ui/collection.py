"""Nexus Collection screen: description, mod list, bug reports and the Install Collection button."""
from __future__ import annotations

import pygame

from .. import collections as cols
from ..nexus import fmt_date, human_count, human_size, vtag
from . import gfx
from . import input as inp
from .base import MenuDialog, Screen, message
from .extra import BugList
from .gfx import W, H, HEADER_H, FOOTER_H
from .screens import ModDetailScreen, run_async

TOP = HEADER_H
BOTTOM = H - FOOTER_H
ROW_H = 66


class CollectionScreen(Screen):
    TABS = ("Mods", "Description", "Bugs")

    def __init__(self, app, game, slug: str, domain: str | None = None, summary: dict | None = None):
        super().__init__(app)
        self.game = game
        self.domain = domain or game.nexus_domain
        self.col: dict = dict(summary) if summary else {"slug": slug, "name": slug, "mods": []}
        self.col.setdefault("mods", [])
        self.loading = True
        self.error = ""
        self.tab = 0
        self.focus = "install"          # install | page | list
        self.sel = 0
        self.scroll = 0.0
        self.desc_scroll = 0.0
        self.desc_lines: list[str] | None = None
        self.bugs = BugList(app, url=self._page_url() + "?tab=bugs")
        self.bugs_state = ""            # "" | loading | done
        self.bug_total = None
        self.status: dict = {}
        self.busy = False
        self.load()

    # ----------------------------------------------------------------- data
    def _page_url(self) -> str:
        return f"https://www.nexusmods.com/games/{self.domain}/collections/{self.col['slug']}"

    def load(self) -> None:
        s = self.app.settings

        def ok(c):
            keep = self.col.get("mods") or []
            self.col.update(c)
            if not c.get("mods"):
                self.col["mods"] = keep
            self.loading = False
            self.desc_lines = None
            self._refresh()
            self._sync_registry()

        def err(e):
            self.loading = False
            self.error = str(e)

        run_async(self.app, lambda: self.app.client.collection(self.col["slug"], self.domain, bool(s.show_adult)),
                  ok, err)

    def _refresh(self) -> None:
        self.status = cols.status(self.app.mods, self.game, self.col)

    def _sync_registry(self) -> None:
        """Tag mods that were installed before the collection was registered (cheap, runs only if registered)."""
        if self.col["slug"] in self.app.mods.collections(self.game):
            cols.register(self.app.mods, self.game, self.col, cols.selected_mods(self.col, True))

    def on_resume(self) -> None:
        self._refresh()

    def on_task_done(self, task) -> None:
        """A download / install finished in the background: the list shows it as Installed right away."""
        self._refresh()

    def refresh(self) -> None:
        self._refresh()
        have, total = self.counts()
        self.app.toast(f"Refreshed: {have} of {total} installed", "info", 2.5)

    def load_bugs(self) -> None:
        if self.bugs_state:
            return
        self.bugs_state = "loading"
        self.bugs.loading = True
        slug, dom = self.col["slug"], self.domain
        client = self.app.client

        def fetch():
            op, n_open = client.collection_bugs(slug, dom, "open")
            cl, n_closed = client.collection_bugs(slug, dom, "closed")
            return op + cl, n_open + n_closed

        def ok(res):
            self.bugs.items, self.bug_total = res
            self.bugs.loading = False
            self.bugs.empty_text = "No bug reports - nothing has been reported for this collection."
            self.bugs_state = "done"

        def err(e):
            self.bugs.loading = False
            self.bugs.error = str(e)
            self.bugs_state = "done"

        run_async(self.app, fetch, ok, err)

    # ---------------------------------------------------------------- input
    def hints(self):
        return [("A", "Select"), ("Y", "Install"), ("View", "Refresh"), ("B", "Back")]

    def counts(self) -> tuple[int, int]:
        mods = self.col.get("mods", [])
        have = sum(1 for m in mods if self.status.get((m["mod_id"], m["file_id"])) == "installed")
        return have, len(mods)

    def handle_action(self, a: str) -> None:
        if a == inp.B:
            self.close()
        elif a in (inp.LB, inp.RB):
            self.set_tab((self.tab + (-1 if a == inp.LB else 1)) % len(self.TABS))
        elif a == inp.Y:
            self.install()
        elif a == inp.SELECT:
            self.refresh()
        elif a == inp.X:
            self.app.open_url(self._page_url())
        elif self.focus in ("install", "page", "refresh"):
            order = ["install", "page", "refresh"]
            i = order.index(self.focus)
            if a == inp.UP:
                self.focus = order[max(0, i - 1)]
            elif a == inp.DOWN:
                self.focus = order[min(len(order) - 1, i + 1)]
            elif a == inp.RIGHT:
                self.focus = "list"
            elif a == inp.A:
                if self.focus == "install":
                    self.install()
                elif self.focus == "page":
                    self.app.open_url(self._page_url())
                else:
                    self.refresh()
        else:
            self._list_action(a)

    def set_tab(self, i: int) -> None:
        self.tab = i
        self.sel, self.scroll, self.desc_scroll = 0, 0.0, 0.0
        if i == 2:
            self.load_bugs()

    def _list_action(self, a: str) -> None:
        if a == inp.LEFT:
            self.focus = "install"
        elif self.tab == 0:
            mods = self.col.get("mods", [])
            if a == inp.UP:
                self.sel = max(0, self.sel - 1)
            elif a == inp.DOWN:
                self.sel = min(max(0, len(mods) - 1), self.sel + 1)
            elif a == inp.A and mods:
                self.open_mod(mods[self.sel])
        elif self.tab == 1:
            if a in (inp.UP, inp.DOWN):
                self.desc_scroll = max(0.0, self.desc_scroll + (-52 if a == inp.UP else 52))
        else:
            self.bugs.handle_action(a)

    def on_drag(self, dx, dy) -> None:
        if self._down_pos and self._down_pos[0] < 480:
            return
        if self.tab == 0:
            self.scroll = max(0.0, self.scroll - dy)
        elif self.tab == 1:
            self.desc_scroll = max(0.0, self.desc_scroll - dy)
        else:
            self.bugs.on_drag(dy)

    def open_mod(self, m: dict) -> None:
        self.app.push(ModDetailScreen(self.app, self.game, {"mod_id": m["mod_id"], "name": m["name"],
                                                            "thumbnail": m.get("thumbnail", ""),
                                                            "author": m.get("author", "")},
                                       source_collection_screen=self))

    # -------------------------------------------------------------- install
    def install(self) -> None:
        s = self.app.settings
        mods = self.col.get("mods", [])
        if self.loading or not mods:
            self.app.toast("The collection is still loading" if self.loading else "This collection has no mods", "warn")
            return
        if not s.api_key:
            message(self.app, "API key missing", "Installing a collection needs your personal Nexus Mods API key. "
                                                 "Paste it in Settings > Account & API.")
            return
        if not self.game.game_dir(s.extra_library_paths):
            message(self.app, "Game not found", f"The folder of {self.game.name} was not found. Install the game in "
                                                "Steam or set its path under Options > Edit game profile.")
            return
        required = cols.selected_mods(self.col, False)
        if len(required) != len(mods):
            items = [(f"Required mods only ({len(required)} mods, {human_size(cols.total_size(required))})",
                      lambda: self._start(False)),
                     (f"Required + optional ({len(mods)} mods, {human_size(cols.total_size(mods))})",
                      lambda: self._start(True)),
                     ("Cancel", None)]
            self.app.push(MenuDialog(self.app, "Install Collection", items, width=760,
                                     message=f"\"{self.col['name']}\" has optional mods. Which ones do you want?"))
        else:
            self._start(False)

    def _start(self, include_optional: bool) -> None:
        if self.busy:
            return
        self.busy = True
        app, game, col, s = self.app, self.game, self.col, self.app.settings
        mods = cols.selected_mods(col, include_optional)
        free = not s.nexus_premium
        notes: list[str] = []

        def work():
            if not free:
                cols.preflight(s, mods)                          # Disk Safety for the whole collection
            if col.get("download_link"):
                try:
                    cols.merge_manifest(col, cols.load_manifest(app.client, col["download_link"]))
                except Exception as e:  # noqa: BLE001 - the install still works with default FOMOD choices
                    notes.append(f"FOMOD choices could not be loaded ({e}); defaults are used.")
            cols.register(app.mods, game, col, mods)
            if free:
                for m in mods:
                    app.pending_collection[(game.id, m["mod_id"], m["file_id"])] = (col["slug"], m.get("choices"))
                return []
            tasks = cols.build_tasks(app.mods, game, col, mods)
            for t in tasks:
                app.downloads.submit(t)
            return tasks

        def ok(tasks):
            self.busy = False
            self._refresh()
            if free:
                self.set_tab(0)
                self.focus = "list"
                missing = sum(1 for m in mods if self.status.get((m["mod_id"], m["file_id"])) != "installed")
                message(app, "Free account - get the archives",
                        f"Nexus does not allow direct downloads for Free accounts. {missing} archive(s) are listed "
                        "under Mods. Use \"Get\" on each one (Mod Manager Download): it is installed automatically "
                        "and added to this collection when it arrives. Archives already in ~/Downloads can be "
                        "installed from the game's Downloaded tab.")
            elif tasks:
                app.toast(f"Queued {len(tasks)} mod(s) of \"{col['name']}\"", "ok", 4)
            else:
                app.toast("Everything in this collection is already installed", "info", 4)
            for n in notes:
                app.toast(n, "warn", 7)

        def err(e):
            self.busy = False
            app.toast(str(e), "error", 8)

        run_async(app, work, ok, err)

    # ----------------------------------------------------------------- draw
    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        c = self.col
        sub = " | ".join(p for p in (f"by {c['author']}" if c.get("author") else "",
                                      f"revision {c['revision']}" if c.get("revision") else "",
                                      self.game.name) if p)
        self.draw_header(surf, c.get("name") or "Collection", sub)
        left = pygame.Rect(32, TOP + 16, 440, BOTTOM - TOP - 28)

        img_r = pygame.Rect(left.x, left.y, left.w, 200)
        src = c.get("image") or c.get("thumbnail")
        img = self.app.images.get(src, img_r.size) if src else None
        if img:
            gfx.blit(surf, gfx.rounded_image(img, 14), img_r.topleft)
        else:
            gfx.card(surf, img_r, False, 14)
            if self.loading:
                gfx.spinner(surf, img_r.center, self.t)
        y = img_r.bottom + 10
        stats = [("Mods", str(c.get("mod_count") or len(c.get("mods", [])))), ("Size", human_size(c.get("size", 0))),
                 ("Updated", fmt_date(c.get("updated")))]
        cw = left.w // 3
        for i, (k, v) in enumerate(stats):
            gfx.text(surf, k.upper(), (left.x + i * cw, y), 12, gfx.FAINT, bold=True)
            gfx.text(surf, v, (left.x + i * cw, y + 18), 18, gfx.TEXT, bold=True, max_w=cw - 8)
        gfx.text(surf, f"{human_count(c.get('downloads', 0))} downloads  |  {human_count(c.get('endorsements', 0))} endorsements",
                 (left.x, y + 50), 15, gfx.DIM, max_w=left.w)
        y += 78

        have, total = self.counts()
        btn = pygame.Rect(left.x, y, left.w, 68)
        fl = self.focus == "install"
        gfx.rrect(surf, gfx.ACCENT_DIM if fl else gfx.ACCENT, btn, 14)
        if fl:
            gfx.focus_ring(surf, btn, self.t, 14)
        label = "Working..." if self.busy else "Install Collection"
        gfx.text(surf, label, (btn.centerx, btn.y + 24), 26, (255, 255, 255), bold=True, anchor="center")
        subl = f"{have} of {total} installed" if have else f"{total} mods | {human_size(c.get('size', 0))}"
        gfx.text(surf, subl, (btn.centerx, btn.y + 50), 14, (255, 220, 245), anchor="center")
        self.add_hit(btn, lambda: (setattr(self, "focus", "install"), self.install()))
        y = btn.bottom + 12
        pg = pygame.Rect(left.x, y, left.w, gfx.BTN_H)
        gfx.button(surf, pg, "Open on Nexus Mods", self.t, focused=self.focus == "page", size=18)
        self.add_hit(pg, lambda: (setattr(self, "focus", "page"), self.app.open_url(self._page_url())))
        y = pg.bottom + 10
        rf = pygame.Rect(left.x, y, left.w, gfx.BTN_H)
        gfx.button(surf, rf, "Refresh", self.t, focused=self.focus == "refresh", size=18)
        self.add_hit(rf, lambda: (setattr(self, "focus", "refresh"), self.refresh()))
        y = rf.bottom + 10
        if not self.app.settings.nexus_premium and self.app.settings.api_key:
            for i, ln in enumerate(gfx.wrap("Free account: archives are fetched one by one with \"Get\" "
                                            "(Mod Manager Download).", 14, left.w, max_lines=3)):
                gfx.text(surf, ln, (left.x, y + i * 20), 14, gfx.WARN)

        right = pygame.Rect(left.right + 32, left.y, W - left.right - 32 - 32, left.h)
        gfx.card(surf, right, self.focus == "list", 14)
        tx = right.x + 20
        for i, name in enumerate(self.TABS):
            lab = name
            if i == 0 and total:
                lab = f"Mods ({total})"
            if i == 2 and self.bug_total is not None:
                lab = f"Bugs ({self.bug_total})"
            tw = gfx.text_size(lab, 18, True)[0] + 36
            tr = pygame.Rect(tx, right.y + 14, tw, 40)
            gfx.rrect(surf, gfx.ACCENT if i == self.tab else gfx.BG2, tr, 20)
            if i != self.tab:
                gfx.rrect(surf, gfx.LINE, tr, 20, width=1)
            gfx.text(surf, lab, tr.center, 18, gfx.TEXT, bold=True, anchor="center")
            self.add_hit(tr, (lambda k=i: self.set_tab(k)))
            tx = tr.right + 10
        inner = pygame.Rect(right.x + 20, right.y + 68, right.w - 40, right.h - 82)
        if self.loading and not c.get("mods"):
            gfx.spinner(surf, inner.center, self.t)
        elif self.error and not c.get("mods"):
            for i, ln in enumerate(gfx.wrap(self.error, 18, inner.w, max_lines=6)):
                gfx.text(surf, ln, (inner.x, inner.y + i * 26), 18, gfx.ERR)
        elif self.tab == 0:
            self._draw_mods(surf, inner, right)
        elif self.tab == 1:
            self._draw_desc(surf, inner, right)
        else:
            self.bugs.draw(surf, inner, self.t, self.focus == "list", self.add_hit)

    def _draw_mods(self, surf, inner, card) -> None:
        mods = self.col.get("mods", [])
        free = not self.app.settings.nexus_premium
        total = len(mods) * ROW_H
        want = self.sel * ROW_H
        if self.focus == "list":
            if want < self.scroll:
                self.scroll = want
            elif want + ROW_H > self.scroll + inner.h:
                self.scroll = want + ROW_H - inner.h
        self.scroll = max(0.0, min(self.scroll, max(0, total - inner.h)))
        clip = gfx.get_clip(surf)
        gfx.set_clip(surf, inner)
        first = int(self.scroll // ROW_H)
        for i in range(first, min(len(mods), first + inner.h // ROW_H + 2)):
            m = mods[i]
            r = pygame.Rect(inner.x, inner.y + i * ROW_H - int(self.scroll), inner.w - 16, ROW_H - 8)
            st = self.status.get((m["mod_id"], m["file_id"]), "missing")
            self.add_hit(r, (lambda k=i: (setattr(self, "sel", k), setattr(self, "focus", "list"),
                                          self.open_mod(self.col["mods"][k]))))
            gfx.card(surf, r, self.focus == "list" and i == self.sel, 10)
            col, txt = {"installed": (gfx.OK, "Installed"), "other": (gfx.WARN, "Other version")}.get(
                st, (gfx.DIM, "Optional" if m.get("optional") else "Not installed"))
            cw = gfx.text_size(txt, 14, True)[0] + 22
            right_edge = r.right - 12
            if st != "installed" and free:
                gb = pygame.Rect(r.right - 12 - 84, r.centery - 22, 84, 44)
                gfx.button(surf, gb, "Get", self.t, primary=True, size=17)
                self.add_hit(gb, (lambda k=i: self.get_mod(k)))
                right_edge = gb.x - 10
            chip = pygame.Rect(right_edge - cw, r.centery - 13, cw, 26)
            gfx.rrect(surf, gfx.BG, chip, 13)
            gfx.rrect(surf, col, chip, 13, width=1)
            gfx.text(surf, txt, chip.center, 14, col, bold=True, anchor="center")
            gfx.text(surf, m["name"], (r.x + 14, r.y + 8), 18, bold=True, max_w=chip.x - r.x - 30)
            meta = " | ".join(p for p in (m.get("author", ""), vtag(m.get('version')),
                                           human_size(m["size"]) if m.get("size") else "",
                                           "optional" if m.get("optional") else "") if p)
            gfx.text(surf, meta, (r.x + 14, r.y + 34), 14, gfx.DIM, max_w=chip.x - r.x - 30)
        gfx.set_clip(surf, clip)
        gfx.scrollbar(surf, inner, self.scroll, total, inner.h, gap=0)

    def get_mod(self, k: int) -> None:
        m = self.col["mods"][k]
        self.app.pending_collection[(self.game.id, m["mod_id"], m["file_id"])] = (self.col["slug"], m.get("choices"))
        if self.app.settings.nexus_premium:
            self.app.open_url(cols.mod_page_url(self.domain, m))
        else:                                   # Free: the same full browser + waiting screen as a mod page
            self.app.open_mod_files_page(self.game, {"mod_id": m["mod_id"], "name": m["name"],
                                                     "thumbnail": m.get("thumbnail", "")}, source=self)

    def _draw_desc(self, surf, inner, card) -> None:
        if self.desc_lines is None:
            text = self.col.get("description") or self.col.get("summary") or "No description."
            if self.col.get("install_info"):
                text += "\n\nInstallation notes\n" + self.col["install_info"]
            self.desc_lines = gfx.wrap(text, 18, inner.w - 14)
        lh = 26
        total = len(self.desc_lines) * lh
        self.desc_scroll = max(0.0, min(self.desc_scroll, max(0, total - inner.h)))
        clip = gfx.get_clip(surf)
        gfx.set_clip(surf, inner)
        first = int(self.desc_scroll // lh)
        for i in range(first, min(len(self.desc_lines), first + inner.h // lh + 2)):
            gfx.text(surf, self.desc_lines[i], (inner.x, inner.y + i * lh - int(self.desc_scroll)), 18)
        gfx.set_clip(surf, clip)
        gfx.scrollbar(surf, card, self.desc_scroll, total, inner.h, gap=6)
