"""Per-game screen: Browse (collections + mods), Manage (My Mods / Load Order / Health / Updates), Downloads."""
from __future__ import annotations

import glob
import os
import re
import time

import pygame

from .. import health, log, updates
from .. import collections as cols
from ..downloads import Task
from ..nexus import COLLECTION_SORT_LABELS, SORTS, files_pl, human_count, human_size, parse_collection_ref, vtag
from . import gfx
from . import input as inp
from .base import KeyboardDialog, MenuDialog, Screen, confirm, message
from .collection import CollectionScreen
from .extra import FilePicker, ModInspectScreen
from .gfx import W, H, HEADER_H, FOOTER_H
from .screens import GameFormScreen, ModDetailScreen, ScrollGrid, run_async, start_download

CONTENT_TOP = HEADER_H
CONTENT_BOTTOM = H - FOOTER_H

TABS = [("browse", "Browse"), ("mine", "My Mods"), ("order", "Load Order"), ("health", "Health"),
        ("updates", "Updates"), ("local", "Downloads")]
SECTIONS = [("Browse", ("browse",)), ("Manage", ("mine", "order", "health", "updates")), ("Downloads", ("local",))]
MANAGE = ("mine", "order", "health", "updates")
LIST_TABS = {"mine", "order", "health", "updates", "local"}
ROW_H = 76
COL_CW, COL_CH, COL_GAP = 252, 212, 16          # collection carousel tiles
GRID_PAD = 368                                    # where the mods grid starts inside the Browse page
_ENGINES = {"unreal": "Unreal Engine", "unity": "Unity", "re_engine": "RE Engine"}
SORT_LABELS = dict(SORTS, trending="Trending (this week)")
SLUG_RE = re.compile(r"^[a-z0-9]{5,8}$")


class CollectionRow:
    """A group header in My Mods: one Nexus Collection and the mods installed from it."""

    def __init__(self, slug: str, info: dict, mods: list):
        self.slug = slug
        self.name = info.get("name") or slug
        self.author = info.get("author", "")
        self.total = int(info.get("total") or len(mods))
        self.mods = mods
        self.installed = len(mods)
        self.enabled = sum(1 for m in mods if m.enabled)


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
        self.expanded: set[str] = set()
        self.col_sort = "downloads"
        self.grid.pad = GRID_PAD
        self.bfocus = "mods"                 # Browse focus: search | cols | mods
        self.cols: list = []
        self.cols_total = 0
        self.cols_loading = False
        self.cols_err = ""
        self.cols_req = 0
        self.col_sel = 0
        self.col_scroll = 0.0
        self.col_target = 0.0
        self.col_area_w = 800
        self._car_rect = None
        self.selected: set[str] = set()      # Downloads: ticked archive paths
        self.conflicts_only = False
        self.conflict_idx: dict = {}
        self.manage_last = "mine"
        self._post_fix = False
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
        self.req += 1                      # any answer still on its way for another tab is stale now
        if not more:
            self.items, self.total = [], 0
            self.grid.sel, self.grid.target, self.grid.scroll = 0, 0, 0
            self.list_sel, self.list_scroll = 0, 0
        if tab == "mine":
            mods = self.app.mods.list(self.game)
            self.conflict_idx = health.conflict_index(self.app.mods, self.game) if mods else {}
            self.items = self._group_rows(mods)
            self.loading = False
            return
        if tab == "order":
            self._load_order()
            return
        if tab == "local":
            self.items = self._local_archives()
            self.local_count = len([i for i in self.items if not i["installed"]])
            self.selected &= {i["path"] for i in self.items}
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
        if not more:
            self.load_collections()

        def fetch():
            if self.sort == "trending":
                if not s.api_key:
                    raise RuntimeError("Trending needs a Nexus Mods API key (Settings > Account & API).")
                mods = client.trending(self.game.nexus_domain)
                if not s.show_adult:
                    mods = [m for m in mods if not m["adult"]]
                if self.search:
                    mods = [m for m in mods if self.search.lower() in m["name"].lower()]
                return mods, len(mods)
            return client.browse(self.game.nexus_domain, self.sort, self.search, s.show_adult,
                                 offset, 24, s.mod_language)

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

    def load_collections(self, more: bool = False) -> None:
        """Fill the Collections carousel of the Browse page."""
        s = self.app.settings
        client = self.app.client
        if not more:
            self.cols, self.cols_total = [], 0
            self.col_sel, self.col_scroll, self.col_target = 0, 0.0, 0.0
        self.cols_req += 1
        req = self.cols_req
        self.cols_loading, self.cols_err = True, ""
        offset = len(self.cols) if more else 0

        def fetch():
            return client.collections(self.game.nexus_domain, self.col_sort, self.search, s.show_adult, offset, 24)

        def ok(res):
            if req != self.cols_req:
                return
            items, total = res
            self.cols = (self.cols + items) if more else items
            self.cols_total = total
            self.cols_loading = False

        def err(e):
            if req != self.cols_req:
                return
            self.cols_loading = False
            self.cols_err = str(e)

        run_async(self.app, fetch, ok, err)

    def _order_data(self):
        mm = self.app.mods
        if not mm.orderable(self.game):
            return [], {}
        mods = mm.list(self.game)
        idx = health.conflict_index(mm, self.game)
        if self.conflicts_only:
            mods = [m for m in mods if m.key in idx]
        return mods, idx

    def _load_order(self) -> None:
        self.items, self.conflict_idx = self._order_data()
        self.loading = False

    def _group_rows(self, mods: list) -> list:
        """My Mods rows: one expandable row per installed Nexus Collection, then the loose mods."""
        registry = self.app.mods.collections(self.game)
        groups: dict[str, list] = {}
        loose = []
        for m in sorted(mods, key=lambda m: m.name.lower()):
            if m.collection:
                groups.setdefault(m.collection, []).append(m)
            else:
                loose.append(m)
        rows: list = []
        for slug in sorted(set(groups) | set(registry), key=lambda k: (registry.get(k) or {}).get("name", k).lower()):
            g = CollectionRow(slug, registry.get(slug) or {}, groups.get(slug, []))
            rows.append(g)
            if slug in self.expanded:
                rows.extend(g.mods)
        return rows + loose

    def _rescan_external(self) -> None:
        def work():
            return self.app.mods.scan_unmanaged(self.game)

        def done(new):
            if new:
                self.app.toast(f"Detected {len(new)} mod(s) added outside DeckNxMods", "info")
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
            out.append({"kind": "file", "path": p, "meta": meta, "installed": installed, "size": st.st_size,
                        "mtime": st.st_mtime})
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
            if self._post_fix:
                self._post_fix = False
                note = health.describe_manual(issues)
                if note:
                    self.app.toast(note, "warn", 8)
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
        mods = [m for m in self.app.mods.list(self.game) if m.mod_id and not m.collection]   # collection mods follow their collection
        client = self.app.client
        s = self.app.settings
        self.app_update_state = "checking..."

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
        if task.game.id == self.game.id:
            self._count_local()

    # ----------------------------------------------------------------- input
    def hints(self):
        tab = self.tab_id
        if tab == "mine":
            if self.items and isinstance(self.items[min(self.list_sel, len(self.items) - 1)], CollectionRow):
                return [("A", "Expand"), ("Y", "Enable / disable all"), ("X", "Uninstall")]
            return [("A", "Toggle"), ("X", "Remove"), ("Y", "Details")]
        if tab == "order":
            return [("A", "Drop"), ("B", "Done")] if self.grab else [("A", "Grab"), ("X", "Enable / disable"),
                                                                     ("Y", "Conflicts only")]
        if tab == "health":
            return [("A", "Fix"), ("X", "Fix all"), ("Y", "Rescan")]
        if tab == "updates":
            return [("A", "Update"), ("X", "Update all"), ("Y", "Check")]
        if tab == "local":
            return [("A", "Install"), ("X", "Select"), ("Y", "Actions")]
        if self.bfocus == "cols":
            return [("A", "Open"), ("X", "Search"), ("Y", "Sort collections")]
        return [("A", "Open"), ("X", "Search"), ("Y", "Sort mods")]

    def set_tab(self, tid: str) -> None:
        k = next((i for i, t in enumerate(TABS) if t[0] == tid), 0)
        self.tab = k
        if tid in MANAGE:
            self.manage_last = tid
        self.focus_tabs = False
        self.load()

    def switch_tab(self, d: int) -> None:
        self.set_tab(TABS[(self.tab + d) % len(TABS)][0])

    def handle_action(self, a: str) -> None:
        if self.grab:
            self.order_action(a)
            return
        if a in (inp.PGUP, inp.PGDN):
            self.page(-1 if a == inp.PGUP else 1)
        elif a == inp.LB:
            self.switch_tab(-1)
        elif a == inp.RB:
            self.switch_tab(1)
        elif a == inp.B:
            if self.search and self.tab_id == "browse":
                self.set_search("")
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

    def page(self, d: int) -> None:
        """L2 / R2: move a whole page through long lists, the mod grid or the collection carousel."""
        if self.focus_tabs:
            return
        if self.is_list_tab():
            n = len(self._list_rows())
            step = max(3, int(self.grid.view_h // (ROW_H + 10)) - 1)
            self.list_sel = max(0, min(max(0, n - 1), self.list_sel + d * step))
        elif self.bfocus == "cols":
            self.col_sel = max(0, min(max(0, len(self.cols) - 1), self.col_sel + d * 3))
            self._col_visible()
            if self.col_sel >= len(self.cols) - 3 and not self.cols_loading and len(self.cols) < self.cols_total:
                self.load_collections(more=True)
        elif self.bfocus == "mods" and self.items:
            self.grid.sel = max(0, min(len(self.items) - 1, self.grid.sel + d * 2 * self.COLS))
            self.grid.ensure_visible()
            if d > 0 and not self.loading and self.grid.sel >= len(self.items) - self.COLS and len(self.items) < self.total:
                self.load(more=True)

    # ---- Browse page (search bar, collection carousel, mod grid)
    def _focus_page_top(self) -> None:
        self.grid.target = 0.0

    def grid_action(self, a: str) -> None:
        f = self.bfocus
        if a in inp.DIRS:
            if f == "search":
                if a == inp.UP:
                    self.focus_tabs = True
                elif a == inp.DOWN:
                    self.bfocus = "cols" if self.cols or self.cols_loading else "mods"
            elif f == "cols":
                if a == inp.UP:
                    self.bfocus = "search"
                    self._focus_page_top()
                elif a == inp.DOWN:
                    self.bfocus = "mods"
                    self.grid.sel = min(self.grid.sel, max(0, len(self.items) - 1))
                    self.grid.ensure_visible()
                elif a in (inp.LEFT, inp.RIGHT):
                    self.col_sel = max(0, min(len(self.cols) - 1, self.col_sel + (1 if a == inp.RIGHT else -1)))
                    self._col_visible()
                    if (self.col_sel >= len(self.cols) - 3 and not self.cols_loading
                            and len(self.cols) < self.cols_total):
                        self.load_collections(more=True)
            else:
                if not self.grid.move(a, len(self.items)) and a == inp.UP:
                    self.bfocus = "cols" if self.cols or self.cols_loading else "search"
                    self._focus_page_top()
                if (a == inp.DOWN and not self.loading and self.grid.sel >= len(self.items) - self.COLS
                        and len(self.items) < self.total):
                    self.load(more=True)
        elif a == inp.A:
            if f == "search":
                self.open_search()
            elif f == "cols" and self.cols:
                self._open_collection(self.col_sel)
            elif f == "mods" and self.items:
                self._open_item(self.grid.sel)
            elif self.error:
                self.load()
        elif a == inp.X:
            self.open_search()
        elif a == inp.Y:
            self.sort_collections() if f == "cols" else self.sort_mods()

    def _col_visible(self) -> None:
        left = self.col_sel * (COL_CW + COL_GAP)
        if left < self.col_target:
            self.col_target = left
        elif left + COL_CW > self.col_target + self.col_area_w:
            self.col_target = left + COL_CW - self.col_area_w

    def _col_max(self) -> float:
        return max(0.0, len(self.cols) * (COL_CW + COL_GAP) - COL_GAP - self.col_area_w)

    def col_scroll_by(self, px: float) -> None:
        self.col_target = max(0.0, min(self._col_max(), self.col_target + px))
        if (self.col_target >= self._col_max() - COL_CW and not self.cols_loading
                and len(self.cols) < self.cols_total):
            self.load_collections(more=True)

    def open_search(self) -> None:
        self.app.push(KeyboardDialog(self.app, "Search", self.search, self.set_search, max_len=200,
                                     placeholder="Words, a mod ID, or paste a Nexus mod / collection link"))

    def sort_mods(self) -> None:
        keys = list(SORT_LABELS)
        self.app.push(MenuDialog(self.app, "Sort mods by", [
            (("> " if k == self.sort else "  ") + SORT_LABELS[k], (lambda k=k: self.set_sort(k)))
            for k in keys], selected=keys.index(self.sort)))

    def _open_item(self, k: int) -> None:
        self.app.push(ModDetailScreen(self.app, self.game, self.items[k]))

    def _open_collection(self, k: int) -> None:
        item = self.cols[k]
        self.app.push(CollectionScreen(self.app, self.game, item["slug"], item.get("domain") or None, item))

    def _game_for_domain(self, dom: str | None):
        if not dom or dom == self.game.nexus_domain:
            return self.game
        return next((g for g in self.app.games if g.nexus_domain == dom), None)

    def _open_mod(self, mod_id: int, dom: str | None = None) -> None:
        game = self._game_for_domain(dom)
        if game is None:
            message(self.app, "Game not available",
                    f"This mod is for \"{dom}\", which is not on your home screen. Install the game in Steam "
                    "(or turn on Settings > Show every supported game) and try again.")
            return
        self.app.push(ModDetailScreen(self.app, game, {"mod_id": mod_id, "name": f"Mod #{mod_id}"}))

    def open_collection_prompt(self) -> None:
        self.open_search()

    def open_collection_ref(self, text: str) -> None:
        slug, dom = parse_collection_ref(text)
        if not slug:
            self.app.toast("That is not a collection link or code", "warn", 5)
            return
        game = self._game_for_domain(dom)
        if game is None:
            message(self.app, "Game not available",
                    f"This collection is for \"{dom}\", which is not on your home screen. Install the game "
                    "in Steam (or turn on Settings > Show every supported game) and try again.")
            return
        self.app.push(CollectionScreen(self.app, game, slug, dom))

    def smart_open(self, text: str) -> bool:
        """The search box doubles as 'open by ID' / 'open by link or code'. True if it opened something."""
        t = text.strip()
        low = t.lower()
        if not t:
            return False
        if t.lstrip("#").isdigit():
            self._open_mod(int(t.lstrip("#")))
            return True
        if "nexusmods.com" in low:
            if "/collections/" in low:
                self.open_collection_ref(t)
                return True
            m = re.search(r"nexusmods\.com/(?:games/)?([a-z0-9]+)/mods/(\d+)", low)
            if m:
                self._open_mod(int(m.group(2)), m.group(1))
                return True
        if SLUG_RE.match(low) and any(c.isdigit() for c in low) and any(c.isalpha() for c in low):
            self._probe_collection(low, t)
            return True
        return False

    def _probe_collection(self, slug: str, original: str) -> None:
        """A short code like 'cdj7fh' may be a collection; if it is not, fall back to a normal search."""
        client, dom = self.app.client, self.game.nexus_domain

        def found(res):
            if res:
                self.app.push(CollectionScreen(self.app, self.game, slug, dom, res))
            else:
                self.set_search(original, smart=False)

        run_async(self.app, lambda: client.collection(slug, dom), found, lambda e: found(None))

    def sort_collections(self) -> None:
        keys = list(COLLECTION_SORT_LABELS)
        self.app.push(MenuDialog(self.app, "Sort collections by", [
            (("> " if k == self.col_sort else "  ") + COLLECTION_SORT_LABELS[k],
             (lambda k=k: (setattr(self, "col_sort", k), self.load_collections()))) for k in keys],
            selected=keys.index(self.col_sort)))

    def set_search(self, s: str, smart: bool = True) -> None:
        if smart and self.smart_open(s):
            return
        self.search = s.strip()
        self.load()

    def set_sort(self, k: str) -> None:
        self.sort = k
        self.load()

    # ---- list tabs
    def list_action(self, a: str) -> None:
        rows = self._list_rows()
        n = len(rows)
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
        if tab == "order" and a == inp.Y:
            self.toggle_conflicts_only()
            return
        if tab == "local" and a == inp.Y:
            self.downloads_menu()
            return
        if tab == "health":
            self._health_action(a)
        elif tab == "updates":
            self._updates_action(a)
        elif not n:
            return
        elif tab == "mine" and isinstance(self.items[self.list_sel], CollectionRow):
            row = self.items[self.list_sel]
            if a == inp.A:
                self.toggle_expand(row)
            elif a == inp.Y:
                self.toggle_collection(row)
            elif a == inp.X:
                self.uninstall_collection(row)
        elif tab == "mine":
            mod = self.items[self.list_sel]
            if a == inp.A:
                self.toggle(mod)
            elif a == inp.X:
                confirm(self.app, "Remove mod?", f"\"{mod.name}\" will be removed from the game and from disk.",
                        lambda: self.uninstall(mod), yes="Delete")
            elif a == inp.Y:
                self.app.push(ModInspectScreen(self.app, self.game, mod.key, on_change=self.on_resume))
        elif tab == "order":
            mod = self.items[self.list_sel]
            if a == inp.A:
                self.grab = True
                self.app.toast("UP/DOWN moves the mod, A or B drops it", "info", 2.5)
            elif a == inp.X:
                self.toggle(mod)
        elif tab == "local":
            item = rows[min(self.list_sel, n - 1)]
            if item.get("kind") == "task":
                if a == inp.A:
                    self._task_action(item["task"])
                return
            if a == inp.A:
                self.install_local(item)
            elif a == inp.X:
                self.toggle_select(item["path"])

    # ---- Downloads tab: queue + archives, multi-select
    def _task_action(self, task) -> None:
        if task.state == "error":
            message(self.app, "Error details", task.error)
        elif task.active:
            task.cancel.set()
            self.app.toast(f"Cancelling: {task.name}", "info")

    def toggle_select(self, path: str) -> None:
        self.selected.symmetric_difference_update({path})

    def select_all(self) -> None:
        paths = {i["path"] for i in self.items}
        self.selected = set() if self.selected >= paths else paths

    def clear_finished(self) -> None:
        self.app.downloads.clear_finished()
        self.list_sel = 0

    def delete_files(self, paths: list[str], what: str) -> None:
        if not paths:
            self.app.toast("Nothing selected", "info")
            return
        total = 0
        for p in paths:
            try:
                total += os.path.getsize(p)
            except OSError:
                pass

        def go():
            def work():
                n = 0
                for p in paths:
                    try:
                        os.unlink(p)
                        n += 1
                    except OSError as e:
                        log.warning("Could not delete %s: %s", p, e)
                return n

            def ok(n):
                self.selected -= set(paths)
                self.app.toast(f"Deleted {n} archive(s)", "ok")
                self.load()

            run_async(self.app, work, ok)

        confirm(self.app, "Delete archives?", f"{what}: {len(paths)} file(s), {human_size(total)}. "
                "Installed mods are not affected, but you will have to download the files again.",
                go, yes="Delete")

    def downloads_menu(self) -> None:
        files = self.items
        sel = [i["path"] for i in files if i["path"] in self.selected]
        inst = [i["path"] for i in files if i["installed"]]
        fin = self.app.downloads.finished_count()
        items = [
            ("Install from file...", self.install_from_file),
            ("Select none" if self.selected and self.selected >= {i["path"] for i in files} else "Select all files",
             self.select_all),
            (f"Delete selected ({len(sel)})", lambda: self.delete_files(sel, "Selected archives")),
            (f"Delete archives that are already installed ({len(inst)})",
             lambda: self.delete_files(inst, "Installed archives")),
            (f"Delete ALL archives ({len(files)})", lambda: self.delete_files([i["path"] for i in files],
                                                                              "All archives")),
            (f"Clear finished tasks ({fin})", self.clear_finished),
            ("Refresh", self.load),
        ]
        self.app.push(MenuDialog(self.app, "Downloads", items, width=720))

    def install_from_file(self) -> None:
        """Pick any archive on disk; it goes through the same installer as Nexus downloads (FOMOD, layout...)."""
        start = os.path.expanduser("~/Downloads")
        self.app.push(FilePicker(self.app, start, self._install_picked))

    def _install_picked(self, path: str) -> None:
        try:
            size = os.path.getsize(path)
        except OSError as e:
            self.app.toast(str(e), "error")
            return
        meta = updates.parse_archive_name(os.path.basename(path))
        self.install_local({"kind": "file", "path": path, "meta": meta, "installed": False, "size": size,
                            "mtime": time.time()})
        self.set_tab("local")

    # ---- Mod profiles / export
    def _profile_matches(self, prof: dict) -> bool:
        mods = self.app.mods.list(self.game)
        return (set(prof.get("enabled", [])) == {m.key for m in mods if m.enabled}
                and [k for k in prof.get("order", []) if k in {m.key for m in mods}] == [m.key for m in mods
                                                                                    if m.key in prof.get("order", [])])

    def profiles_menu(self) -> None:
        mm = self.app.mods
        profs = mm.profiles(self.game)
        items = []
        for name, prof in sorted(profs.items(), key=lambda kv: kv[0].lower()):
            mark = "> " if self._profile_matches(prof) else "   "
            items.append((f"{mark}{name}  ({len(prof.get('enabled', []))} enabled)",
                          (lambda n=name: self.apply_profile(n))))
        items.append(("+ Save the current mods as a new profile", self.new_profile))
        if profs:
            items.append(("Update a profile with the current state...", lambda: self._pick_profile(
                "Overwrite which profile?", self.save_profile_named, "Overwrite")))
            items.append(("Delete a profile...", lambda: self._pick_profile(
                "Delete which profile?", self.delete_profile, "Delete")))
        self.app.push(MenuDialog(
            self.app, f"Mod profiles - {self.game.name}", items, width=700,
            message="A profile remembers which mods are enabled and their load order. Pick one to switch."
                    if profs else "Save the current enabled / disabled mods and load order under a name "
                                  "(for example Default, Performance, Full Pack)."))

    def _pick_profile(self, title: str, fn, yes: str) -> None:
        names = sorted(self.app.mods.profiles(self.game), key=str.lower)
        self.app.push(MenuDialog(self.app, title, [
            (n, (lambda n=n: confirm(self.app, f"{yes} \"{n}\"?", "This cannot be undone." if yes == "Delete"
                                     else "It will be replaced by the current state.", lambda: fn(n), yes=yes)))
            for n in names] + [("Cancel", None)]))

    def new_profile(self) -> None:
        self.app.push(KeyboardDialog(self.app, "Profile name", "", self.save_profile_named, max_len=40,
                                     placeholder="e.g. Performance"))

    def save_profile_named(self, name: str) -> None:
        name = name.strip()
        if not name:
            return
        existed = name in self.app.mods.profiles(self.game)
        try:
            self.app.mods.save_profile(self.game, name)
        except ValueError as e:
            self.app.toast(str(e), "warn")
            return
        self.app.toast(f"Profile \"{name}\" {'updated' if existed else 'saved'}", "ok")

    def delete_profile(self, name: str) -> None:
        self.app.mods.delete_profile(self.game, name)
        self.app.toast(f"Deleted profile \"{name}\"", "ok")

    def apply_profile(self, name: str) -> None:
        if self.busy:
            return
        self.busy = True

        def ok(res):
            self.busy = False
            self.app.toast(f"Profile \"{name}\": {res[0]} enabled, {res[1]} disabled", "ok", 4)
            self.on_resume()

        def fail(e):
            self.busy = False
            self.app.toast(str(e), "error")

        run_async(self.app, lambda: self.app.mods.apply_profile(self.game, name), ok, fail)

    def export_list(self) -> None:
        def ok(path):
            message(self.app, "Mod list exported", f"{path}\n\nShare it or attach it when you report a crash.")

        run_async(self.app, lambda: self.app.mods.export_list(
            self.game, engine=_ENGINES.get(self.game.engine, "")), ok,
            lambda e: self.app.toast(f"Export failed: {e}", "error"))

    def toggle_conflicts_only(self) -> None:
        if not self.conflicts_only and not self.conflict_idx:
            self.app.toast("No conflicts between enabled mods", "ok")
            return
        self.conflicts_only = not self.conflicts_only
        self.list_sel, self.list_scroll = 0, 0.0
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
        key, other = self.items[self.list_sel].key, self.items[j].key
        self.busy = True
        if not self.conflicts_only:
            self.list_sel = j
            self.items.insert(j, self.items.pop(j - delta))   # optimistic UI

        def work():
            full = {m.key: i for i, m in enumerate(self.app.mods.list(self.game))}
            self.app.mods.move(self.game, key, full[other] - full[key])
            return self._order_data()

        def done(res):
            self.busy = False
            self.items, self.conflict_idx = res
            self.list_sel = next((i for i, m in enumerate(self.items) if m.key == key), self.list_sel)

        def fail(e):
            self.busy = False
            self.items, self.conflict_idx = self._order_data()
            self.app.toast(str(e), "error")

        run_async(self.app, work, done, fail)

    def toggle(self, mod) -> None:
        if self.busy:
            return
        self.busy = True

        def work():
            self.app.mods.set_enabled(self.game, mod.key, not mod.enabled)
            return not mod.enabled

        def ok(enabled):
            self.busy = False
            self.app.toast(f"{'Enabled' if enabled else 'Disabled'}: {mod.name}", "ok")
            self.on_resume()

        def fail(e):
            self.busy = False
            self.app.toast(str(e), "error")

        run_async(self.app, work, ok, fail)

    def toggle_expand(self, row) -> None:
        self.expanded.symmetric_difference_update({row.slug})
        sel = self.list_sel
        self.load()
        self.list_sel = sel

    def toggle_collection(self, row) -> None:
        if self.busy or not row.mods:
            return
        self.busy = True
        enable = row.enabled < len(row.mods)

        def ok(n):
            self.busy = False
            self.app.toast(f"{'Enabled' if enable else 'Disabled'} {n} mod(s) of \"{row.name}\"", "ok")
            self.on_resume()

        def fail(e):
            self.busy = False
            self.app.toast(str(e), "error")

        run_async(self.app, lambda: self.app.mods.set_collection_enabled(self.game, row.slug, enable), ok, fail)

    def uninstall_collection(self, row) -> None:
        def go():
            def ok(n):
                self.app.toast(f"Removed collection \"{row.name}\" ({n} mods)", "ok", 4)
                self.on_resume()

            run_async(self.app, lambda: self.app.mods.uninstall_collection(self.game, row.slug), ok)

        confirm(self.app, "Uninstall collection?", f"\"{row.name}\" and its {row.installed} installed mod(s) will be "
                "removed from the game and from disk.", go, yes="Uninstall")

    def uninstall(self, mod) -> None:
        def ok(_):
            self.app.toast(f"Removed: {mod.name}", "ok")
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
            self.app.toast(f"Installing: {task.name}", "info")

        run_async(self.app, fetch, go, lambda e: go(None))

    # ---- health / updates
    def _health_action(self, a: str) -> None:
        if a == inp.Y:
            self.load()
            return
        if a == inp.X:
            fixable = [i for i in self.items if i.fix]
            if not fixable:
                note = health.describe_manual(self.items)
                message(self.app, "Nothing can be fixed automatically",
                        note or "No problems were found - everything looks fine.")
                return
            self._post_fix = True
            self._run_fix(lambda: health.fix_all(self.app.mods, self.game, fixable))
            return
        if a == inp.A and self.items:
            issue = self.items[self.list_sel]
            if issue.fix:
                self._run_fix(lambda: [health.apply_fix(self.app.mods, self.game, issue)])
            elif issue.data.get("url"):
                self.app.open_url(issue.data["url"])
            elif issue.id.startswith("conflict:"):
                self.choose_winner(issue)
            else:
                message(self.app, issue.title, issue.detail or "No automatic fix is available.")

    def choose_winner(self, issue) -> None:
        """Ask which of the conflicting mods should win, then reorder (or disable the others)."""
        names = set(issue.data.get("mods", []))
        mods = [m for m in self.app.mods.list(self.game) if m.enabled and m.name in names]
        if len(mods) < 2:
            message(self.app, "Conflict", "These mods no longer conflict. Rescan with Y.")
            return
        orderable = self.app.mods.orderable(self.game)

        def pick(m):
            others = [o.key for o in mods if o.key != m.key]
            if orderable:
                def ok(n):
                    self.app.toast(f"{m.name} now wins" + (f" (moved {n})" if n else " (already did)"), "ok", 4)
                    self.load()

                run_async(self.app, lambda: self.app.mods.make_winner(self.game, m.key, others), ok,
                          lambda e: self.app.toast(str(e), "error"))
            else:
                def work():
                    for k in others:
                        self.app.mods.set_enabled(self.game, k, False)
                    return len(others)

                run_async(self.app, work, lambda n: (self.app.toast(f"Kept {m.name}, disabled {n} other mod(s)", "ok", 4),
                                                     self.load()), lambda e: self.app.toast(str(e), "error"))

        items = [(f"Keep: {m.name}", (lambda m=m: pick(m))) for m in mods]
        if orderable:
            items.append(("Show them in Load Order", lambda: (setattr(self, "conflicts_only", True),
                                                              self.set_tab("order"))))
        items.append(("Cancel", None))
        how = ("The winner is moved in Load Order so it loads after the others." if orderable else
               "This game has no load order, so the other mods are disabled.")
        self.app.push(MenuDialog(self.app, "Choose Winner", items, width=760,
                                 message=f"{len(mods)} mods ship the same files. Which one should win? " + how))

    def _run_fix(self, fn) -> None:
        if self.busy:
            return
        self.busy = True

        def ok(res):
            self.busy = False
            self.app.toast("; ".join(r for r in res if r) or "Done", "ok", 4)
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
        from .. import selfupdate
        if selfupdate.app_dir() and self.app_update and self.app_update.get("newer"):
            self.app.update_info = self.app_update
            self.app.confirm_update()
            return
        info = self.app_update
        if not info or not info.get("asset"):
            self.app.open_url(info["url"]) if info else None
            return
        s = self.app.settings

        def go():
            def work():
                return updates.download_app_asset(info["asset"], s.github_token)

            def ok(path):
                message(self.app, "Update downloaded", f"{path}\n\nExtract the package in Desktop Mode and run "
                                                          "install.sh - your settings and mods are kept.")

            self.app.toast("Downloading the DeckNxMods update...", "info")
            run_async(self.app, work, ok)

        confirm(self.app, f"DeckNxMods {info['latest']}", (info["notes"] or "A new version is available.")
                + "\n\nDownload the package to ~/Downloads?", go, yes="Download")

    # ------------------------------------------------------- game actions
    def launch(self) -> None:
        try:
            updates.launch_game(self.game)
            self.app.toast(f"Launching {self.game.name}"
                           + (" (Vanilla mode)" if self.app.mods.is_vanilla(self.game) else ""), "ok")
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
            self.app.toast((f"Restored {n} mod(s)" if vanilla else f"Disabled {n} mod(s) - Vanilla mode"), "ok")
            self.on_resume()

        def fail(e):
            self.busy = False
            self.app.toast(str(e), "error")

        run_async(self.app, work, ok, fail)

    def reset_modding(self) -> None:
        def go():
            def ok(n):
                self.app.toast(f"Reset complete - removed {n} mod(s)", "ok", 5)
                self.on_resume()

            run_async(self.app, lambda: self.app.mods.reset_modding(self.game), ok)

        self.app.push(MenuDialog(
            self.app, f"Reset Game Modding - {self.game.name}",
            [("No, keep my mods", None), ("Yes, remove all mods", go)],
            message="All mods (including ones added by hand) will be uninstalled and game files overwritten by mods "
                    + ("will be restored. This cannot be undone." if self.game.shared_mod_dir else
                       f"will be restored and the \"{self.game.mod_path}\" folder will be emptied. "
                       "This cannot be undone."),
            width=720))

    def refresh(self) -> None:
        self.selected = set()
        self.load()
        self._count_local()
        self.app.toast("Refreshed", "info", 1.5)

    def options_menu(self) -> None:
        items = [
            ("Refresh", self.refresh),
            ("Mod profiles...", self.profiles_menu),
            ("Export mod list", self.export_list),
            ("Show paths", self.show_paths),
            ("Edit game profile / paths", lambda: self.app.push(GameFormScreen(self.app, self.game))),
            ("Game page on Nexus Mods",
             lambda: self.app.open_url(f"https://www.nexusmods.com/{self.game.nexus_domain}")),
            ("Reset Game Modding...  (removes EVERY mod)", self.reset_modding),
        ]
        self.app.push(MenuDialog(
            self.app, self.game.name, items, width=680,
            message="Launch game and Disable All are the buttons at the top right. Search the Browse page for a "
                    "mod ID or paste a mod / collection link. Downloads and the queue live in the Downloads tab."))

    def show_paths(self) -> None:
        gd = self.game.game_dir(self.extra)
        md = self.game.mods_dir(self.extra)
        eng = _ENGINES.get(self.game.engine)
        message(self.app, "Paths", f"Game: {gd or 'not found'}\n\nMods: {md or '-'}\n\n"
                                     + (f"Engine: {eng} (detected)\n\n" if eng else "")
                                     + (f"LogicMods folder: {self.game.logic_mods}\n\n" if self.game.logic_mods else "")
                                     + f"Downloaded archives: {os.path.join(self.app.settings.downloads, self.game.id)}")

    def open_by_id(self) -> None:
        def go(txt):
            digits = "".join(ch for ch in txt if ch.isdigit())
            if digits:
                self.app.push(ModDetailScreen(self.app, self.game, {"mod_id": int(digits), "name": f"Mod #{digits}"}))
        self.app.push(KeyboardDialog(self.app, "Mod number (from the page address)", "", go, max_len=12,
                                     placeholder="e.g. 1496"))

    def on_drag(self, dx, dy) -> None:
        if self.is_list_tab():
            self.list_scroll = max(0.0, self.list_scroll - dy)
            return
        if (self._car_rect is not None and self._down_pos is not None
                and self._car_rect.collidepoint(self._down_pos)):
            self.col_scroll_by(-dx)
            self.col_scroll = self.col_target
            return
        self.grid.drag(dy, len(self.items))
        if (dy < 0 and not self.loading and len(self.items) < self.total and self.grid.target > 0 and
                self.grid.target >= GRID_PAD + ((len(self.items) + self.COLS - 1) // self.COLS) *
                (self.grid.cell_h + self.grid.gap) - self.grid.view_h - 40):
            self.load(more=True)

    def update(self, dt) -> None:
        self.grid.clamp(len(self.items))
        self.grid.update(dt)
        self.col_target = max(0.0, min(self.col_target, self._col_max()))
        self.col_scroll += (self.col_target - self.col_scroll) * min(1.0, dt * 14)
        if abs(self.col_target - self.col_scroll) < 0.5:
            self.col_scroll = self.col_target

    # ------------------------------------------------------------------ draw
    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        if not hasattr(self, "_gd"):
            self._gd = self.game.game_dir(self.extra)
        status = "game folder found" if self._gd else "game folder NOT found"
        self.draw_header(surf, self.game.name, f"nexusmods.com/{self.game.nexus_domain}  |  {status}",
                         back_label="<")
        self._draw_actions(surf)
        cur = self.tab_id
        # top tabs: Browse | Manage | Downloads
        x, y = 36, CONTENT_TOP + 10
        gfx.button_glyph(surf, "LB", (x + 18, y + 24), 30)
        x += 54
        for label, tids in SECTIONS:
            n = 0
            if label == "Downloads":
                n = self.app.downloads.active_count() + self.local_count
            text = f"{label} ({n})" if n else label
            tw = gfx.text_size(text, 18, True)[0] + 40
            r = pygame.Rect(x, y, tw, gfx.BTN_H)
            active = cur in tids
            gfx.rrect(surf, gfx.ACCENT if active else gfx.PANEL, r, 24)
            if not active:
                gfx.rrect(surf, gfx.LINE, r, 24, width=1)
            gfx.text(surf, text, r.center, 18, (255, 255, 255) if active else gfx.TEXT, bold=True, anchor="center")
            if active and self.focus_tabs and cur not in MANAGE:
                gfx.focus_ring(surf, r, self.t, 24)
            target = self.manage_last if label == "Manage" else tids[0]
            self.add_hit(r, (lambda tid=target: self.set_tab(tid)))
            x += tw + 8
        gfx.button_glyph(surf, "RB", (x + 20, y + 24), 30)
        ob = pygame.Rect(W - 28 - 132, y, 132, gfx.BTN_H)
        gfx.button(surf, ob, "Options", self.t, size=17)
        self.add_hit(ob, self.options_menu)
        top = CONTENT_TOP + 84
        if cur in MANAGE:                                   # second row: the management tools in one place
            x, y2 = 36, y + gfx.BTN_H + 8
            for tid, label in TABS:
                if tid not in MANAGE:
                    continue
                text = label
                if tid == "order" and self.conflict_idx:
                    text += f"  ({len(self.conflict_idx)} in conflict)"
                tw = gfx.text_size(text, 16, True)[0] + 32
                r = pygame.Rect(x, y2, tw, 40)
                active = tid == cur
                gfx.rrect(surf, gfx.ACCENT_DIM if active else gfx.BG2, r, 20)
                gfx.rrect(surf, gfx.ACCENT if active else gfx.LINE, r, 20, width=2 if active else 1)
                gfx.text(surf, text, r.center, 16, (255, 255, 255) if active else gfx.TEXT, bold=True,
                         anchor="center")
                if active and self.focus_tabs:
                    gfx.focus_ring(surf, r, self.t, 20)
                self.add_hit(r, (lambda t=tid: self.set_tab(t)))
                x += tw + 8
            top += 46
        area = pygame.Rect(32, top, W - 64 - 14, CONTENT_BOTTOM - top - 10)
        if cur in LIST_TABS:
            self._draw_list(surf, area)
        else:
            self._draw_browse(surf, area)

    def _info_line(self) -> str:
        return ""

    def _draw_actions(self, surf) -> None:
        r = pygame.Rect(W - 24 - 210, (HEADER_H - gfx.BTN_H) // 2, 210, gfx.BTN_H)
        gfx.rrect(surf, gfx.ACCENT, r, 12)
        tri = [(r.x + 22, r.centery - 11), (r.x + 22, r.centery + 11), (r.x + 42, r.centery)]
        gfx.polygon(surf, (255, 255, 255), tri)
        gfx.text(surf, "Launch game", (r.x + 56, r.centery), 19, (255, 255, 255), bold=True, anchor="midleft")
        self.add_hit(r, self.launch)
        vanilla = self.app.mods.is_vanilla(self.game)
        chip = pygame.Rect(r.x - 12 - 190, r.y, 190, gfx.BTN_H)
        gfx.rrect(surf, gfx.WARN if vanilla else gfx.PANEL_HI, chip, 12)
        if not vanilla:
            gfx.rrect(surf, gfx.LINE, chip, 12, width=1)
        gfx.text(surf, "Restore mods" if vanilla else "Disable All", chip.center, 17,
                 gfx.BG if vanilla else gfx.TEXT, bold=True, anchor="center")
        self.add_hit(chip, self.toggle_vanilla)

    def _empty(self, surf, area, title, sub="") -> None:
        gfx.text(surf, title, (area.centerx, area.centery - 16), 22, gfx.TEXT, anchor="center",
                 max_w=area.w - 80)
        if sub:
            for i, ln in enumerate(gfx.wrap(sub, 17, area.w - 200, max_lines=4)):
                gfx.text(surf, ln, (area.centerx, area.centery + 20 + i * 24), 17, gfx.DIM, anchor="center")

    # ---- Browse page
    def _chip(self, surf, right, y, label, fn) -> None:
        """Small tappable 'Sort: ...' pill aligned to the right edge."""
        text = f"{label}  v"
        w = gfx.text_size(text, 15, True)[0] + 28
        r = pygame.Rect(right - w, y, w, 32)
        gfx.rrect(surf, gfx.PANEL, r, 16)
        gfx.rrect(surf, gfx.LINE, r, 16, width=1)
        gfx.text(surf, text, r.center, 15, gfx.TEXT, bold=True, anchor="center")
        self.add_hit(r.inflate(6, 10), fn)

    def _draw_browse(self, surf, area) -> None:
        g = self.grid
        g.view_h = area.h
        self.col_area_w = area.w
        sc = int(g.scroll)
        clip = gfx.get_clip(surf)
        gfx.set_clip(surf, area.inflate(12, 12))
        focus_page = not self.focus_tabs
        # --- search bar
        sb = pygame.Rect(area.x, area.y - sc, area.w, 48)
        gfx.rrect(surf, gfx.PANEL, sb, 14)
        gfx.rrect(surf, gfx.ACCENT if (focus_page and self.bfocus == "search") else gfx.LINE, sb, 14,
                  width=2 if (focus_page and self.bfocus == "search") else 1)
        gfx.circle(surf, gfx.DIM, (sb.x + 28, sb.centery - 2), 8, 2)
        gfx.line(surf, gfx.DIM, (sb.x + 34, sb.centery + 4), (sb.x + 41, sb.centery + 11), 2)
        if self.search:
            gfx.text(surf, self.search, (sb.x + 56, sb.centery), 19, gfx.TEXT, anchor="midleft", max_w=sb.w - 190)
        else:
            gfx.text(surf, "Search mods and collections - or type a mod ID / paste a Nexus link",
                     (sb.x + 56, sb.centery), 18, gfx.FAINT, anchor="midleft", max_w=sb.w - 80)
        self.add_hit(sb, lambda: (setattr(self, "bfocus", "search"), setattr(self, "focus_tabs", False),
                                  self.open_search()))
        if self.search:
            xb = pygame.Rect(sb.right - 118, sb.y + 6, 104, 36)
            gfx.button(surf, xb, "Clear", self.t, size=16)
            self.add_hit(xb, lambda: self.set_search(""))
        # --- collections carousel
        hy = area.y + 62 - sc
        gfx.section_title(surf, "Collections", (area.x, hy), 22)
        if self.cols_total:
            gfx.text(surf, f"{self.cols_total}", (area.x + 168, hy + 5), 16, gfx.FAINT)
        self._chip(surf, area.right, hy - 3, COLLECTION_SORT_LABELS.get(self.col_sort, "Sort"), self.sort_collections)
        car = pygame.Rect(area.x, area.y + 100 - sc, area.w, COL_CH)
        self._car_rect = car.clip(area)
        if self.cols:
            registry = self.app.mods.collections(self.game)
            c_clip = gfx.get_clip(surf)
            gfx.set_clip(surf, car.clip(area).inflate(8, 8) if car.clip(area).h > 0 else car)
            for i, c in enumerate(self.cols):
                r = pygame.Rect(car.x - int(self.col_scroll) + i * (COL_CW + COL_GAP), car.y, COL_CW, COL_CH)
                if r.right < car.x - 10 or r.x > car.right + 10:
                    continue
                focused = focus_page and self.bfocus == "cols" and i == self.col_sel
                self._draw_col_tile(surf, r, c, focused, c["slug"] in registry)
                self.add_hit(r.clip(area), (lambda k=i: self._tap_col(k)))
            gfx.set_clip(surf, c_clip)
            if self._col_max() > 0:
                for side, d in ((car.x + 4, -1), (car.right - 4 - 44, 1)):
                    if (d < 0 and self.col_scroll < 4) or (d > 0 and self.col_scroll > self._col_max() - 4):
                        continue
                    ar = pygame.Rect(side, car.centery - 22, 44, 44)
                    gfx.alpha_fill(surf, (0, 0, 0), ar, 170, 22)
                    cx, cy = ar.center
                    gfx.polygon(surf, gfx.TEXT, [(cx - 5 * d, cy - 10), (cx - 5 * d, cy + 10), (cx + 8 * d, cy)])
                    self.add_hit(ar.inflate(8, 24).clip(area),
                                 (lambda dd=d: self.col_scroll_by(dd * (COL_CW + COL_GAP) * 2)))
        elif self.cols_loading:
            gfx.spinner(surf, car.center, self.t)
        else:
            gfx.text(surf, self.cols_err or "No collections found" + (" for this search" if self.search else ""),
                     (car.x + 6, car.centery), 18, gfx.ERR if self.cols_err else gfx.DIM, anchor="midleft",
                     max_w=car.w - 12)
        if self.cols_loading and self.cols:
            gfx.spinner(surf, (car.right - 30, hy + 12), self.t, 10, gfx.FAINT)
        # --- mods grid
        my = area.y + 328 - sc
        gfx.section_title(surf, "Mods", (area.x, my), 22)
        if self.total:
            gfx.text(surf, f"{self.total}", (area.x + 80, my + 5), 16, gfx.FAINT)
        self._chip(surf, area.right, my - 3, SORT_LABELS.get(self.sort, "Sort"), self.sort_mods)
        gx = area.y + GRID_PAD - sc
        gap = g.gap
        cw = (area.w - (self.COLS - 1) * gap) // self.COLS
        if not self.items:
            box = pygame.Rect(area.x, gx, area.w, 150)
            if self.loading:
                gfx.spinner(surf, box.center, self.t)
            elif self.error:
                self._empty(surf, box, "Could not load the mod list", self.error)
            else:
                self._empty(surf, box, "No mods found", "Change the search or the sort order.")
        else:
            installed = self.installed_ids()
            for i, m in enumerate(self.items):
                r = pygame.Rect(area.x + (i % self.COLS) * (cw + gap), gx + (i // self.COLS) * (g.cell_h + gap),
                                cw, g.cell_h)
                if r.bottom < area.y - 10 or r.top > area.bottom + 10:
                    continue
                focused = focus_page and self.bfocus == "mods" and i == g.sel
                self._draw_card(surf, r, m, focused, m["mod_id"] in installed)
                self.add_hit(r.clip(area), (lambda k=i: self._tap_card(k)))
            if self.loading:
                gfx.spinner(surf, (area.centerx, min(area.bottom - 30, gx + g.content_h(len(self.items)) - GRID_PAD
                                                      + 20)), self.t)
        gfx.set_clip(surf, clip)
        gfx.scrollbar(surf, area, g.scroll, g.content_h(len(self.items)), area.h, gap=6)

    def _tap_card(self, k: int) -> None:
        self.grid.sel = k
        self.bfocus = "mods"
        self.focus_tabs = False
        self._open_item(k)

    def _tap_col(self, k: int) -> None:
        self.col_sel = k
        self.bfocus = "cols"
        self.focus_tabs = False
        self._open_collection(k)

    def _draw_col_tile(self, surf, r, c, focused, installed) -> None:
        gfx.card(surf, r, focused, 12)
        img_r = pygame.Rect(r.x + 1, r.y + 1, r.w - 2, int((r.w - 2) * 9 / 16))
        img = self.app.images.get(c.get("thumbnail"), img_r.size)
        if img:
            gfx.blit(surf, gfx.rounded_image(img, 12), img_r.topleft)
        else:
            gfx.rrect(surf, gfx.BG2, img_r, 12)
            if c.get("thumbnail") and self.app.images.is_loading(c["thumbnail"]):
                gfx.spinner(surf, img_r.center, self.t, 12, gfx.FAINT)
        if c.get("adult"):
            gfx.rrect(surf, gfx.ERR, (img_r.x + 8, img_r.y + 8, 44, 24), 6)
            gfx.text(surf, "18+", (img_r.x + 30, img_r.y + 20), 15, (255, 255, 255), True, "center")
        if installed:
            b = pygame.Rect(0, 0, 104, 24)
            b.topright = (img_r.right - 8, img_r.y + 8)
            gfx.rrect(surf, gfx.OK, b, 6)
            gfx.text(surf, "Installed", b.center, 14, gfx.BG, True, "center")
        gfx.text(surf, c["name"], (r.x + 12, img_r.bottom + 6), 17, bold=True, max_w=r.w - 24)
        gfx.text(surf, f"{c.get('author') or '?'}  |  {c.get('mod_count', 0)} mods  |  "
                       f"{human_size(c.get('size', 0))}", (r.x + 12, img_r.bottom + 30), 14, gfx.DIM, max_w=r.w - 24)
        if focused:
            gfx.focus_ring(surf, r, self.t)

    def _draw_card(self, surf, r, m, focused, installed) -> None:
        gfx.card(surf, r, focused, 12)
        img_r = pygame.Rect(r.x + 1, r.y + 1, r.w - 2, int((r.w - 2) * 9 / 16))
        img = self.app.images.get(m.get("thumbnail"), img_r.size)
        if img:
            gfx.blit(surf, gfx.rounded_image(img, 12), img_r.topleft)
        else:
            gfx.rrect(surf, gfx.BG2, img_r, 12)
            if m.get("thumbnail") and self.app.images.is_loading(m["thumbnail"]):
                gfx.spinner(surf, img_r.center, self.t, 12, gfx.FAINT)
        if m.get("adult"):
            gfx.rrect(surf, gfx.ERR, (img_r.x + 8, img_r.y + 8, 44, 24), 6)
            gfx.text(surf, "18+", (img_r.x + 30, img_r.y + 20), 15, (255, 255, 255), True, "center")
        if installed:
            b = pygame.Rect(0, 0, 118, 26)
            b.topright = (img_r.right - 8, img_r.y + 8)
            gfx.rrect(surf, gfx.OK, b, 6)
            gfx.text(surf, "Installed", b.center, 14, gfx.BG, True, "center")
        y = img_r.bottom + 8
        for ln in gfx.wrap(m["name"], 18, r.w - 24, bold=True, max_lines=2):
            gfx.text(surf, ln, (r.x + 12, y), 18, bold=True)
            y += 22
        gfx.text(surf, m.get("author") or "", (r.x + 12, r.bottom - 50), 15, gfx.DIM, max_w=r.w - 24)
        gfx.text(surf, f"{human_count(m.get('downloads', 0))} downloads  |  "
                       f"{human_count(m.get('endorsements', 0))} endorsements",
                 (r.x + 12, r.bottom - 28), 15, gfx.FAINT, max_w=r.w - 24)
        if focused:
            gfx.focus_ring(surf, r, self.t)

    # ---- lists
    def _list_rows(self) -> list:
        tab = self.tab_id
        if tab == "updates":
            return self.update_rows()
        if tab == "local":
            tasks = [{"kind": "task", "task": t} for t in reversed(self.app.downloads.tasks)]
            return tasks + self.items
        return self.items

    def _toolbar(self, surf, area, buttons) -> pygame.Rect:
        """Row of action buttons above a list: [(label, fn, primary, enabled)]. Returns the remaining area."""
        x = area.x
        for label, fn, primary, enabled in buttons:
            w = gfx.text_size(label, 16, True)[0] + 36
            r = pygame.Rect(x, area.y, w, 44)
            if enabled:
                gfx.button(surf, r, label, self.t, primary=primary, size=16)
                self.add_hit(r, fn)
            else:
                gfx.rrect(surf, gfx.BG2, r, 12)
                gfx.rrect(surf, gfx.LINE, r, 12, width=1)
                gfx.text(surf, label, r.center, 16, gfx.FAINT, bold=True, anchor="center")
            x = r.right + 10
        return pygame.Rect(area.x, area.y + 56, area.w, area.h - 56)

    def _draw_list(self, surf, area) -> None:
        tab = self.tab_id
        banner = self._banner()
        if banner:
            br = pygame.Rect(area.x, area.y, area.w, 40)
            gfx.rrect(surf, banner[1], br, 10)
            gfx.text(surf, banner[0], (br.x + 18, br.centery), 17,
                     (255, 255, 255) if banner[1] == gfx.ACCENT else gfx.BG, bold=True, anchor="midleft",
                     max_w=br.w - 36)
            area = pygame.Rect(area.x, area.y + 50, area.w, area.h - 50)
        if tab == "local":
            files = self.items
            allsel = bool(files) and self.selected >= {i["path"] for i in files}
            nsel = len(self.selected)
            fin = self.app.downloads.finished_count()
            area = self._toolbar(surf, area, [
                ("Install from file", self.install_from_file, True, True),
                ("Select none" if allsel else "Select all", self.select_all, False, bool(files)),
                (f"Delete selected ({nsel})", lambda: self.delete_files(
                    [i["path"] for i in files if i["path"] in self.selected], "Selected archives"), True, nsel > 0),
                (f"Delete all ({len(files)})", lambda: self.delete_files([i["path"] for i in files], "All archives"),
                 False, bool(files)),
                (f"Clear finished ({fin})", self.clear_finished, False, fin > 0),
            ])
        elif tab == "mine":
            area = self._toolbar(surf, area, [
                (f"Profiles ({len(self.app.mods.profiles(self.game))})", self.profiles_menu, True, True),
                ("Export mod list", self.export_list, False, bool(self.app.mods.list(self.game)))])
        elif tab == "order" and self.app.mods.orderable(self.game):
            ncf = len(self.conflict_idx)
            area = self._toolbar(surf, area, [
                ("Showing conflicts only - show all" if self.conflicts_only else
                 f"Show only conflicting mods ({ncf})", self.toggle_conflicts_only, self.conflicts_only, True)])
        rows = self._list_rows()
        if tab == "order" and not self.app.mods.orderable(self.game):
            self._empty(surf, area, "This game has no load order mode",
                        "Open Options > Edit game profile and choose a Load order.")
            return
        if not rows:
            self._empty_list(surf, area)
            return
        n = len(rows)
        self.list_sel = max(0, min(self.list_sel, n - 1))
        top = self.list_sel * (ROW_H + 10)
        self.grid.view_h = area.h
        if getattr(self, "_sel_seen", None) != (tab, self.list_sel):     # only follow the selection when it moved,
            self._sel_seen = (tab, self.list_sel)                        # so touch / stick scrolling is not undone
            if top < self.list_scroll:
                self.list_scroll = top
            if top + ROW_H > self.list_scroll + area.h:
                self.list_scroll = top + ROW_H - area.h
        self.list_scroll = max(0.0, min(self.list_scroll, max(0, n * (ROW_H + 10) - area.h)))
        clip = gfx.get_clip(surf)
        gfx.set_clip(surf, area.inflate(12, 12))
        for i, item in enumerate(rows):
            r = pygame.Rect(area.x, area.y + i * (ROW_H + 10) - int(self.list_scroll), area.w, ROW_H)
            if r.bottom < area.y - 10 or r.top > area.bottom + 10:
                continue
            if tab == "mine" and getattr(item, "collection", ""):
                r = pygame.Rect(r.x + 34, r.y, r.w - 34, r.h)               # mods of an expanded collection
            focused = i == self.list_sel and not self.focus_tabs
            gfx.card(surf, r, focused, 12)
            if tab != "order":
                self.add_hit(r.clip(area), (lambda k=i: self._tap_row(k)))     # first: buttons drawn later win
            if tab == "local" and item.get("kind") == "task":
                self._row_task(surf, r, item["task"], i, focused)
            else:
                getattr(self, "_row_" + tab)(surf, r, item, i, focused)
            if focused:
                gfx.focus_ring(surf, r, self.t)
                if self.grab:
                    gfx.rrect(surf, gfx.WARN, r.inflate(10, 10), 16, width=4)
        if self.loading:
            gfx.spinner(surf, (area.centerx, area.bottom - 24), self.t)
        gfx.set_clip(surf, clip)
        gfx.scrollbar(surf, area, self.list_scroll, n * (ROW_H + 10) - 10, area.h, gap=6)

    def _banner(self):
        tab = self.tab_id
        if self.app.mods.is_vanilla(self.game) and tab in ("mine", "order"):
            return ("Vanilla mode: all mods are disabled. Use \"Restore mods\" to enable them again.", gfx.WARN)
        if tab == "order" and self.app.mods.orderable(self.game):
            rule = ("the mod lower in the list wins (it loads later)" if self.game.load_order == "pak_prefix"
                    else "the mod higher in the list has priority")
            if self.conflict_idx:
                return (f"{len(self.conflict_idx)} mod(s) share files and are marked with !  -  {rule}.", gfx.WARN)
            return (f"No file conflicts. Load order: {rule}.", gfx.ACCENT)
        if tab == "health" and self.req_loading:
            return ("Checking requirements with the Nexus Mods API...", gfx.ACCENT)
        if tab == "updates" and self.app_update_state:
            return ("App update: " + self.app_update_state[:90], gfx.FAINT)
        return None

    def _empty_list(self, surf, area) -> None:
        tab = self.tab_id
        if self.loading:
            gfx.spinner(surf, area.center, self.t)
        elif self.error:
            self._empty(surf, area, "Something went wrong", self.error)
        elif tab == "mine":
            self._empty(surf, area, "No mods",
                        "Install a mod from the Browse tab, or drop it into the game's mod folder - it will be detected.")
        elif tab == "order":
            self._empty(surf, area, "No conflicting mods" if self.conflicts_only else "No mods to order",
                        "Everything is fine." if self.conflicts_only else "")
        elif tab == "health":
            self._empty(surf, area, "All good", "No conflicts or folder problems found.")
        elif tab == "updates":
            self._empty(surf, area, "All mods are up to date",
                        "Only mods installed from Nexus Mods (with a mod ID) are checked.")
        else:
            self._empty(surf, area, "No archives or tasks",
                        "Downloads and installs show up here, together with archives (.zip/.7z/.rar) you saved "
                        "into ~/Downloads - tick them to install or delete several at once.")

    def _tap_row(self, k: int) -> None:
        self.focus_tabs = False
        if self.tab_id == "mine" and isinstance(self.items[k], CollectionRow):
            self.list_sel = k
            self.toggle_expand(self.items[k])
            return
        if self.tab_id == "local":
            self.list_sel = k                 # buttons / checkbox do the work; a tap only focuses the row
            return
        if self.list_sel == k:
            self.list_action(inp.A)
        self.list_sel = k

    def _row_collection(self, surf, r, g, i, focused) -> None:
        open_ = g.slug in self.expanded
        cx, cy = r.x + 28, r.centery
        gfx.polygon(surf, gfx.ACCENT, [(cx - 8, cy - 6), (cx + 8, cy - 6), (cx, cy + 8)] if open_ else
                    [(cx - 6, cy - 9), (cx - 6, cy + 9), (cx + 8, cy)])
        x = r.x + 56
        gfx.text(surf, g.name, (x, r.y + 10), 20, bold=True, max_w=r.w - 420)
        bits = [f"Collection", f"{g.installed} of {g.total} installed", f"{g.enabled} enabled"]
        if g.author:
            bits.append(f"by {g.author}")
        gfx.text(surf, "  |  ".join(bits), (x, r.y + 42), 15, gfx.DIM, max_w=r.w - 420)
        ub = pygame.Rect(r.right - 16 - 120, r.centery - 24, 120, gfx.BTN_H)
        gfx.button(surf, ub, "Uninstall", self.t, size=16)
        self.add_hit(ub, lambda g=g: self.uninstall_collection(g))
        tb = pygame.Rect(ub.x - 8 - 150, ub.y, 150, gfx.BTN_H)
        all_on = g.mods and g.enabled == len(g.mods)
        gfx.button(surf, tb, "Disable all" if all_on else "Enable all", self.t, primary=not all_on, size=16)
        self.add_hit(tb, lambda g=g: self.toggle_collection(g))

    def _row_mine(self, surf, r, mod, i, focused) -> None:
        if isinstance(mod, CollectionRow):
            return self._row_collection(surf, r, mod, i, focused)
        sw = pygame.Rect(r.x + 18, r.centery - 17, 60, 34)
        gfx.toggle_switch(surf, sw, mod.enabled)
        img_r = pygame.Rect(r.x + 92, r.y + 8, 106, 60)
        img = self.app.images.get(mod.thumbnail, img_r.size) if mod.thumbnail else None
        if img:
            gfx.blit(surf, gfx.rounded_image(img, 8), img_r.topleft)
        else:
            gfx.rrect(surf, gfx.BG2, img_r, 8)
            gfx.text(surf, "manual" if mod.external else "mod", img_r.center, 14, gfx.FAINT, anchor="center")
        x = img_r.right + 16
        gfx.text(surf, mod.name, (x, r.y + 10), 20, bold=True, max_w=r.right - x - 330)
        sub = "  |  ".join(p for p in (vtag(mod.version), human_size(
            self.app.mods.mod_size(self.game, mod)), files_pl(len(mod.files)),
            ", ".join(mod.options)[:40] if mod.options else "") if p)
        gfx.text(surf, sub, (x, r.y + 40), 15, gfx.DIM, max_w=r.right - x - 330)
        src = "added manually" if mod.external else "from Nexus Mods" if mod.mod_id else "from file"
        gfx.text(surf, ("Enabled" if mod.enabled else "Disabled") + "  |  " + src, (x, r.y + 56), 13,
                 gfx.OK if mod.enabled else gfx.FAINT, max_w=r.right - x - 330)
        db = pygame.Rect(r.right - 16 - 100, r.centery - 24, 100, gfx.BTN_H)
        gfx.button(surf, db, "Details", self.t, size=16)
        self.add_hit(db, lambda m=mod: self.app.push(ModInspectScreen(self.app, self.game, m.key,
                                                                      on_change=self.on_resume)))
        cf = self.conflict_idx.get(mod.key) if mod.enabled else None
        if cf:
            bd = pygame.Rect(r.right - 16 - 100 - 8 - 100 - 10 - 132, r.centery - 16, 132, 32)
            gfx.rrect(surf, gfx.WARN, bd, 16)
            gfx.text(surf, f"! {cf['files']} conflict(s)", bd.center, 15, gfx.BG, bold=True, anchor="center")
        rb = pygame.Rect(db.x - 8 - 100, db.y, 100, gfx.BTN_H)
        gfx.button(surf, rb, "Remove", self.t, size=16)
        self.add_hit(rb, lambda m=mod: confirm(self.app, "Remove mod?",
                                               f"\"{m.name}\" will be removed from the game and from disk.",
                                               lambda: self.uninstall(m), yes="Remove"))

    def _row_order(self, surf, r, mod, i, focused) -> None:
        cf = self.conflict_idx.get(mod.key) if mod.enabled else None
        if cf:                                              # conflicting mods: warm stripe + frame + badge
            gfx.alpha_fill(surf, gfx.WARN, r, 26, 12)
            gfx.rrect(surf, gfx.WARN, r, 12, width=2)
            gfx.rrect(surf, gfx.WARN, (r.x, r.y + 10, 6, r.h - 20), 3)
        gfx.text(surf, str(i + 1), (r.x + 38, r.centery), 26, gfx.ACCENT, bold=True, anchor="center")
        gfx.circle(surf, gfx.OK if mod.enabled else gfx.FAINT, (r.x + 82, r.centery), 7)
        reserve = 470 if cf else 350
        gfx.text(surf, mod.name, (r.x + 104, r.y + 12), 20, bold=True, max_w=r.w - reserve)
        sub = ("Enabled" if mod.enabled else "Disabled") + ("  |  added manually" if mod.external else "")
        col = gfx.DIM
        if cf:
            others = ", ".join(cf["with"][:2]) + (f" +{len(cf['with']) - 2}" if len(cf["with"]) > 2 else "")
            sub = f"Overrides {cf['wins']} / overridden in {cf['loses']} file(s)  |  shares files with {others}"
            col = gfx.WARN
        gfx.text(surf, sub, (r.x + 104, r.y + 42), 15, col, max_w=r.w - reserve)
        x = r.right - 124
        for j, d in enumerate((-1, 1)):
            b = pygame.Rect(x + j * 58, r.centery - 24, 52, 48)
            gfx.rrect(surf, gfx.BG2, b, 10)
            gfx.rrect(surf, gfx.LINE, b, 10, width=1)
            cx, cy = b.center
            pts = [(cx - 11, cy + 6), (cx + 11, cy + 6), (cx, cy - 8)] if d < 0 else \
                [(cx - 11, cy - 6), (cx + 11, cy - 6), (cx, cy + 8)]
            gfx.polygon(surf, gfx.TEXT, pts)
            self.add_hit(b, (lambda k=i, dd=d: self._tap_move(k, dd)))
        tb = pygame.Rect(x - 8 - 104, r.centery - 24, 104, 48)
        gfx.button(surf, tb, "Disable" if mod.enabled else "Enable", self.t, size=16)
        self.add_hit(tb, lambda m=mod: self.toggle(m))
        if cf:
            label = f"! {cf['files']} file(s)"
            bw = gfx.text_size(label, 16, True)[0] + 28
            bd = pygame.Rect(tb.x - 10 - bw, r.centery - 16, bw, 32)
            gfx.rrect(surf, gfx.WARN, bd, 16)
            gfx.text(surf, label, bd.center, 16, gfx.BG, bold=True, anchor="center")
        self.add_hit(pygame.Rect(r.x, r.y, max(10, r.w - 132 - 120 - (130 if cf else 0)), r.h),
                     (lambda k=i: self._tap_order_row(k)))

    def _tap_order_row(self, k: int) -> None:
        self.list_sel = k
        self.focus_tabs = False
        self.grab = not self.grab

    def _tap_move(self, k: int, d: int) -> None:
        self.list_sel = k
        self.move_selected(d)

    def _row_health(self, surf, r, issue, i, focused) -> None:
        col = {"error": gfx.ERR, "warn": gfx.WARN, "info": gfx.ACCENT}.get(issue.severity, gfx.DIM)
        gfx.circle(surf, col, (r.x + 30, r.centery), 10)
        gfx.text(surf, issue.title, (r.x + 58, r.y + 10), 19, bold=True, max_w=r.w - 260)
        first = issue.detail.split("\n")[0] if issue.detail else ""
        gfx.text(surf, first, (r.x + 58, r.y + 40), 15, gfx.DIM, max_w=r.w - 260)
        conflict = issue.id.startswith("conflict:")
        if issue.fix or issue.data.get("url") or conflict:
            b = pygame.Rect(r.right - 16 - 150, r.centery - 24, 150, gfx.BTN_H)
            gfx.button(surf, b, "Fix" if issue.fix else "Choose Winner" if conflict else "Open page", self.t,
                       primary=bool(issue.fix), size=17)
            self.add_hit(b, lambda k=i: (setattr(self, "list_sel", k), self._health_action(inp.A)))

    def _row_updates(self, surf, r, item, i, focused) -> None:
        if isinstance(item, dict):   # DeckNxMods itself
            gfx.text(surf, f"DeckNxMods {item['latest']}", (r.x + 24, r.y + 10), 20, gfx.WARN, bold=True)
            gfx.text(surf, "New app release - press A to download the package to ~/Downloads", (r.x + 24, r.y + 42), 15,
                     gfx.DIM, max_w=r.w - 40)
            return
        m = item.mod
        gfx.text(surf, m.name, (r.x + 24, r.y + 10), 20, bold=True, max_w=r.w - 300)
        gfx.text(surf, f"{m.version or '?'}  ->  {item.latest_version or '?'}  |  {item.latest_file['name']}",
                 (r.x + 24, r.y + 42), 15, gfx.DIM, max_w=r.w - 300)
        gfx.text(surf, human_size(item.latest_file["size"]), (r.right - 182, r.centery), 16, gfx.DIM, anchor="midright")
        b = pygame.Rect(r.right - 16 - 150, r.centery - 24, 150, gfx.BTN_H)
        gfx.button(surf, b, "Update", self.t, primary=True, size=17)
        self.add_hit(b, lambda k=i: (setattr(self, "list_sel", k), self._updates_action(inp.A)))

    def _row_task(self, surf, r, task, i, focused) -> None:
        col = {"done": gfx.OK, "error": gfx.ERR, "cancelled": gfx.DIM, "choose": gfx.WARN}.get(task.state, gfx.ACCENT)
        right_w = 130 if task.active else 0
        gfx.rrect(surf, col, (r.x, r.y + 12, 5, r.h - 24), 2)
        gfx.text(surf, task.name, (r.x + 22, r.y + 10), 19, bold=True, max_w=r.w - 360 - right_w)
        st = task.status
        if task.state == "downloading" and task.total_bytes:
            st += f"  {human_size(task.done_bytes)} / {human_size(task.total_bytes)}"
        gfx.text(surf, st, (r.right - 20 - right_w, r.y + 12), 16, col, anchor="topright", max_w=340)
        sub = task.error or (f"{task.game.name}" + (f"  |  {task.file_name}" if task.file_name else ""))
        gfx.text(surf, sub, (r.x + 22, r.y + 38), 14, gfx.ERR if task.error else gfx.DIM, max_w=r.w - 40 - right_w)
        if task.active:
            bar = (r.x + 22, r.bottom - 16, r.w - 44 - right_w, 7)
            if task.state == "downloading" and task.total_bytes:
                gfx.progress_bar(surf, bar, task.progress, col)
            else:
                gfx.progress_bar(surf, bar, 0)
                seg = pygame.Rect(0, 0, 120, 7)
                seg.topleft = (bar[0] + int((bar[2] - 120) * ((self.t * 0.6) % 1)), bar[1])
                gfx.rrect(surf, col, seg, 4)
            xb = pygame.Rect(r.right - 16 - 110, r.y + 14, 110, 44)
            gfx.button(surf, xb, "Cancel", self.t, size=16)
            self.add_hit(xb, (lambda tk=task: tk.cancel.set()))

    def _row_local(self, surf, r, item, i, focused) -> None:
        meta = item["meta"]
        picked = item["path"] in self.selected
        cb = pygame.Rect(r.x + 16, r.centery - 17, 34, 34)
        gfx.rrect(surf, gfx.ACCENT if picked else gfx.BG2, cb, 8)
        gfx.rrect(surf, gfx.ACCENT if picked else gfx.FAINT, cb, 8, width=2)
        if picked:
            gfx.line(surf, (255, 255, 255), (cb.x + 8, cb.centery), (cb.x + 14, cb.centery + 7), 3)
            gfx.line(surf, (255, 255, 255), (cb.x + 14, cb.centery + 7), (cb.right - 7, cb.y + 9), 3)
        self.add_hit(cb.inflate(14, 24), (lambda p=item["path"]: (setattr(self, "list_sel", i),
                                                                self.toggle_select(p))))
        x0 = r.x + 66
        title = meta["name"] if meta else os.path.basename(item["path"])
        gfx.text(surf, title, (x0, r.y + 10), 20, bold=True, max_w=r.w - 330)
        sub = f"{os.path.dirname(item['path'])}  |  {time.strftime('%Y-%m-%d %H:%M', time.localtime(item['mtime']))}"
        if meta:
            sub = f"Nexus #{meta['mod_id']}  |  v{meta['version']}  |  " + sub
        gfx.text(surf, sub, (x0, r.y + 42), 14, gfx.DIM, max_w=r.w - 330)
        if item["installed"]:
            gfx.text(surf, human_size(item["size"]) + "  |  installed", (r.right - 20, r.centery), 16, gfx.OK,
                     anchor="midright")
        else:
            gfx.text(surf, human_size(item["size"]), (r.right - 182, r.centery), 16, gfx.DIM, anchor="midright")
            b = pygame.Rect(r.right - 16 - 150, r.centery - 24, 150, gfx.BTN_H)
            gfx.button(surf, b, "Install", self.t, primary=True, size=17)
            self.add_hit(b, lambda k=i: (setattr(self, "list_sel", k), self.install_local(self._list_rows()[k])))
