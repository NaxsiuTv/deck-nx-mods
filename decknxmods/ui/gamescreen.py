"""Per-game mod browser: browse / trending / tracked / My Mods / Load Order / Health / Updates / Downloads."""
from __future__ import annotations

import glob
import os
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
from .extra import ModInspectScreen
from .gfx import W, H, HEADER_H, FOOTER_H
from .screens import (DownloadsScreen, GameFormScreen, ModDetailScreen, ScrollGrid, run_async,
                      start_download)

CONTENT_TOP = HEADER_H
CONTENT_BOTTOM = H - FOOTER_H

TABS = [("browse", "Browse"), ("trending", "Trending"), ("tracked", "Tracked"), ("collections", "Collections"),
        ("mine", "My Mods"),
        ("order", "Load Order"), ("health", "Health"), ("updates", "Updates"), ("local", "Downloaded")]
LIST_TABS = {"mine", "order", "health", "updates", "local"}
ROW_H = 76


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
            self.items = self._group_rows(self.app.mods.list(self.game))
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
            if tab == "collections":
                return client.collections(self.game.nexus_domain, self.col_sort, self.search, s.show_adult,
                                          offset, 24)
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
        if self.tab_id == "collections":
            self.grid.clamp(len(self.items))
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
        if tab == "mine":
            if self.items and isinstance(self.items[min(self.list_sel, len(self.items) - 1)], CollectionRow):
                return [("A", "Expand"), ("Y", "Enable / disable all"), ("X", "Uninstall")]
            return [("A", "Toggle"), ("X", "Remove"), ("Y", "Details")]
        if tab == "collections":
            return [("A", "Open"), ("X", "Search"), ("Y", "Link / code")]
        if tab == "order":
            return [("A", "Drop"), ("B", "Done")] if self.grab else [("A", "Grab"), ("B", "Back")]
        if tab == "health":
            return [("A", "Fix"), ("X", "Fix all"), ("Y", "Rescan"), ("B", "Back")]
        if tab == "updates":
            return [("A", "Update"), ("X", "Update all"), ("Y", "Check"), ("B", "Back")]
        if tab == "local":
            return [("A", "Install"), ("X", "Delete file"), ("Y", "Refresh"), ("B", "Back")]
        if tab == "browse":
            return [("A", "Details"), ("X", "Search"), ("Y", "Sort"), ("B", "Back")]
        return [("A", "Details"), ("X", "Search"), ("B", "Back")]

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
            if (a == inp.DOWN and self.tab_id in ("browse", "collections") and not self.loading
                    and self.grid.sel >= len(self.items) - self.COLS and len(self.items) < self.total):
                self.load(more=True)
        elif a == inp.A and self.items:
            self._open_item(self.grid.sel)
        elif a == inp.A and self.error:
            self.load()
        elif a == inp.X:
            what = "collections" if self.tab_id == "collections" else "mods"
            self.app.push(KeyboardDialog(self.app, f"Search {what}", self.search, self.set_search,
                                         placeholder="e.g. outfit, hair, armor", max_len=80))
        elif a == inp.Y and self.tab_id == "collections":
            self.open_collection_prompt()
        elif a == inp.Y and self.tab_id == "browse":
            keys = list(SORTS)
            self.app.push(MenuDialog(self.app, "Sort by", [
                (("> " if k == self.sort else "  ") + SORTS[k], (lambda k=k: self.set_sort(k)))
                for k in keys], selected=keys.index(self.sort)))

    def _open_item(self, k: int) -> None:
        item = self.items[k]
        if self.tab_id == "collections":
            self.app.push(CollectionScreen(self.app, self.game, item["slug"], item.get("domain") or None, item))
        else:
            self.app.push(ModDetailScreen(self.app, self.game, item))

    def open_collection_prompt(self) -> None:
        self.app.push(KeyboardDialog(self.app, "Collection link or code", "", self.open_collection_ref,
                                     placeholder="e.g. cdj7fh or a nexusmods.com collection link", max_len=200))

    def open_collection_ref(self, text: str) -> None:
        slug, dom = parse_collection_ref(text)
        if not slug:
            self.app.toast("That is not a collection link or code", "warn", 5)
            return
        game = self.game
        if dom and dom != game.nexus_domain:
            other = next((g for g in self.app.games if g.nexus_domain == dom), None)
            if other is None:
                message(self.app, "Game not available",
                        f"This collection is for \"{dom}\", which is not on your home screen. Install the game "
                        "in Steam (or turn on Settings > Show every supported game) and try again.")
                return
            game = other
        self.app.push(CollectionScreen(self.app, game, slug, dom))

    def sort_collections(self) -> None:
        keys = list(COLLECTION_SORT_LABELS)
        self.app.push(MenuDialog(self.app, "Sort collections by", [
            (("> " if k == self.col_sort else "  ") + COLLECTION_SORT_LABELS[k],
             (lambda k=k: (setattr(self, "col_sort", k), self.load()))) for k in keys],
            selected=keys.index(self.col_sort)))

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
            if a == inp.A:
                self.grab = True
                self.app.toast("UP/DOWN moves the mod, A or B drops it", "info", 2.5)
        elif tab == "local":
            item = self.items[self.list_sel]
            if a == inp.A:
                self.install_local(item)
            elif a == inp.X:
                confirm(self.app, "Delete file?", os.path.basename(item["path"]),
                        lambda: (os.unlink(item["path"]), self.load()), yes="Delete")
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
                self.app.toast("No problems to fix automatically", "info")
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
                message(self.app, issue.title, issue.detail or "No automatic fix is available.")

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

    def options_menu(self) -> None:
        vanilla = self.app.mods.is_vanilla(self.game)
        items = [
            (f"Launch {self.game.name}", self.launch),
            ("Restore mods (leave Vanilla mode)" if vanilla else "Disable All - play without mods (Vanilla)",
             self.toggle_vanilla),
            ("Reset Game Modding...", self.reset_modding),
            ("Open a mod by ID", self.open_by_id),
            ("Open a collection by link or code", self.open_collection_prompt),
            ("Sort collections", self.sort_collections),
            ("Refresh", self.load),
            ("Download queue", lambda: self.app.push(DownloadsScreen(self.app))),
            ("Edit game profile / paths", lambda: self.app.push(GameFormScreen(self.app, self.game))),
            ("Show paths", self.show_paths),
            ("Game page on Nexus Mods",
             lambda: self.app.open_url(f"https://www.nexusmods.com/{self.game.nexus_domain}")),
        ]
        self.app.push(MenuDialog(self.app, self.game.name, items))

    def show_paths(self) -> None:
        gd = self.game.game_dir(self.extra)
        md = self.game.mods_dir(self.extra)
        message(self.app, "Paths", f"Game: {gd or 'not found'}\n\nMods: {md or '-'}\n\n"
                                     f"Downloaded archives: {os.path.join(self.app.settings.downloads, self.game.id)}")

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
        status = "game folder found" if self._gd else "game folder NOT found"
        self.draw_header(surf, self.game.name, f"nexusmods.com/{self.game.nexus_domain}  |  {status}")
        self._draw_actions(surf)
        # tabs
        x, y = 24, CONTENT_TOP + 10
        gfx.button_glyph(surf, "LB", (x + 20, y + 24), 30)
        x += 50
        for i, (tid, label) in enumerate(TABS):
            if tid == "local" and self.local_count:
                label = f"{label} ({self.local_count})"
            tw = gfx.text_size(label, 17, True)[0] + 24
            r = pygame.Rect(x, y, tw, gfx.BTN_H)
            active = i == self.tab
            gfx.rrect(surf, gfx.ACCENT if active else gfx.PANEL, r, 24)
            if not active:
                gfx.rrect(surf, gfx.LINE, r, 24, width=1)
            gfx.text(surf, label, r.center, 17, (255, 255, 255) if active else gfx.TEXT, bold=True, anchor="center")
            if active and self.focus_tabs:
                gfx.focus_ring(surf, r, self.t, 24)
            self.add_hit(r, (lambda k=i: (setattr(self, "tab", k), self.load())))
            x += tw + 5
        gfx.button_glyph(surf, "RB", (x + 22, y + 24), 30)
        ob = pygame.Rect(W - 24 - 132, y, 132, gfx.BTN_H)
        gfx.button(surf, ob, "Options", self.t, size=17)
        self.add_hit(ob, self.options_menu)
        info = self._info_line()
        if info:
            gfx.text(surf, info, (W - 32, y + 64), 15, gfx.DIM, anchor="midright", max_w=W - 64)
        area = pygame.Rect(32, CONTENT_TOP + 84, W - 64 - 14, CONTENT_BOTTOM - CONTENT_TOP - 94)
        tab = self.tab_id
        if tab in ("trending", "tracked") and not self.app.settings.api_key:
            self._empty(surf, area, "This tab needs a Nexus Mods API key.",
                        "Open Settings from the home screen and paste your key.")
        elif tab in LIST_TABS:
            self._draw_list(surf, area)
        else:
            self._draw_grid(surf, area)

    def _info_line(self) -> str:
        tab = self.tab_id
        s = self.app.settings
        if tab == "browse":
            info = SORTS[self.sort] + (f"  |  search: \"{self.search}\"" if self.search else "")
            if s.mod_language:
                info += f"  |  language: {s.mod_language}"
            if self.total:
                info += f"  |  {self.total} mods"
            return info
        if tab == "collections":
            info = COLLECTION_SORT_LABELS.get(self.col_sort, "") + (f"  |  search: \"{self.search}\"" if self.search else "")
            return info + (f"  |  {self.total} collections" if self.total else "")
        if self.search and not self.is_list_tab():
            return f"search: \"{self.search}\""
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

    # ---- grid
    def _draw_grid(self, surf, area) -> None:
        if not self.items:
            if self.loading:
                gfx.spinner(surf, area.center, self.t)
            elif self.error:
                self._empty(surf, area, "Could not load the mod list", self.error + "\n\nPress A to retry")
            elif self.tab_id == "collections":
                self._empty(surf, area, "No collections", "Change the search, or press Y to open one by link or code.")
            else:
                self._empty(surf, area, "No mods", "Change the search or switch tab.")
            return
        gap = self.grid.gap
        cw = (area.w - (self.COLS - 1) * gap) // self.COLS
        ch = self.grid.cell_h
        self.grid.view_h = area.h
        installed = self.installed_ids()
        registry = self.app.mods.collections(self.game) if self.tab_id == "collections" else {}
        clip = gfx.get_clip(surf)
        gfx.set_clip(surf, area.inflate(12, 12))
        for i, m in enumerate(self.items):
            r = pygame.Rect(area.x + (i % self.COLS) * (cw + gap),
                            area.y + (i // self.COLS) * (ch + gap) - int(self.grid.scroll), cw, ch)
            if r.bottom < area.y - 10 or r.top > area.bottom + 10:
                continue
            focused = i == self.grid.sel and not self.focus_tabs
            if self.tab_id == "collections":
                self._draw_collection_card(surf, r, m, focused, m["slug"] in registry)
            else:
                self._draw_card(surf, r, m, focused, m["mod_id"] in installed)
            self.add_hit(r.clip(area), (lambda k=i: self._tap_card(k)))
        if self.loading:
            gfx.spinner(surf, (area.centerx, area.bottom - 30), self.t)
        gfx.set_clip(surf, clip)
        gfx.scrollbar(surf, area, self.grid.scroll, self.grid.content_h(len(self.items)), area.h, gap=6)

    def _tap_card(self, k: int) -> None:
        self.grid.sel = k
        self.focus_tabs = False
        self._open_item(k)

    def _draw_collection_card(self, surf, r, c, focused, installed) -> None:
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
            b = pygame.Rect(0, 0, 118, 26)
            b.topright = (img_r.right - 8, img_r.y + 8)
            gfx.rrect(surf, gfx.OK, b, 6)
            gfx.text(surf, "Installed", b.center, 14, gfx.BG, True, "center")
        y = img_r.bottom + 8
        for ln in gfx.wrap(c["name"], 18, r.w - 24, bold=True, max_lines=2):
            gfx.text(surf, ln, (r.x + 12, y), 18, bold=True)
            y += 22
        gfx.text(surf, f"by {c.get('author') or '?'}", (r.x + 12, r.bottom - 50), 15, gfx.DIM, max_w=r.w - 24)
        gfx.text(surf, f"{c.get('mod_count', 0)} mods  |  {human_size(c.get('size', 0))}  |  "
                       f"{human_count(c.get('downloads', 0))} dl",
                 (r.x + 12, r.bottom - 28), 15, gfx.FAINT, max_w=r.w - 24)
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
        return self.update_rows() if self.tab_id == "updates" else self.items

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
            if self.game.load_order == "pak_prefix":
                return ("Load order: the mod lower in the list wins conflicts (it loads later).", gfx.ACCENT)
            return ("Priorities (mods.settings): the mod higher in the list has priority and wins conflicts.",
                    gfx.ACCENT)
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
            self._empty(surf, area, "No mods to order")
        elif tab == "health":
            self._empty(surf, area, "All good", "No conflicts or folder problems found.")
        elif tab == "updates":
            self._empty(surf, area, "All mods are up to date",
                        "Only mods installed from Nexus Mods (with a mod ID) are checked.")
        else:
            self._empty(surf, area, "No archives",
                        "Archives (.zip/.7z/.rar) you downloaded manually into ~/Downloads show up here for one-tap install.")

    def _tap_row(self, k: int) -> None:
        self.focus_tabs = False
        if self.tab_id == "mine" and isinstance(self.items[k], CollectionRow):
            self.list_sel = k
            self.toggle_expand(self.items[k])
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
        rb = pygame.Rect(db.x - 8 - 100, db.y, 100, gfx.BTN_H)
        gfx.button(surf, rb, "Remove", self.t, size=16)
        self.add_hit(rb, lambda m=mod: confirm(self.app, "Remove mod?",
                                               f"\"{m.name}\" will be removed from the game and from disk.",
                                               lambda: self.uninstall(m), yes="Remove"))

    def _row_order(self, surf, r, mod, i, focused) -> None:
        gfx.text(surf, str(i + 1), (r.x + 36, r.centery), 26, gfx.ACCENT, bold=True, anchor="center")
        gfx.circle(surf, gfx.OK if mod.enabled else gfx.FAINT, (r.x + 82, r.centery), 7)
        gfx.text(surf, mod.name, (r.x + 104, r.y + 12), 20, bold=True, max_w=r.w - 360)
        gfx.text(surf, ("Enabled" if mod.enabled else "Disabled") + ("  |  added manually" if mod.external else ""),
                 (r.x + 104, r.y + 42), 15, gfx.DIM)
        for j, (lbl, d) in enumerate(((None, -1), (None, 1))):
            b = pygame.Rect(r.right - 124 + j * 58, r.centery - 24, 52, 48)
            gfx.rrect(surf, gfx.BG2, b, 10)
            gfx.rrect(surf, gfx.LINE, b, 10, width=1)
            cx, cy = b.center
            pts = [(cx - 11, cy + 6), (cx + 11, cy + 6), (cx, cy - 8)] if d < 0 else \
                [(cx - 11, cy - 6), (cx + 11, cy - 6), (cx, cy + 8)]
            gfx.polygon(surf, gfx.TEXT, pts)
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
        gfx.circle(surf, col, (r.x + 30, r.centery), 10)
        gfx.text(surf, issue.title, (r.x + 58, r.y + 10), 19, bold=True, max_w=r.w - 260)
        first = issue.detail.split("\n")[0] if issue.detail else ""
        gfx.text(surf, first, (r.x + 58, r.y + 40), 15, gfx.DIM, max_w=r.w - 260)
        if issue.fix or issue.data.get("url"):
            b = pygame.Rect(r.right - 16 - 150, r.centery - 24, 150, gfx.BTN_H)
            gfx.button(surf, b, "Fix" if issue.fix else "Open page", self.t, primary=bool(issue.fix), size=17)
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

    def _row_local(self, surf, r, item, i, focused) -> None:
        meta = item["meta"]
        title = meta["name"] if meta else os.path.basename(item["path"])
        gfx.text(surf, title, (r.x + 20, r.y + 10), 20, bold=True, max_w=r.w - 280)
        sub = f"{os.path.dirname(item['path'])}  |  {time.strftime('%Y-%m-%d %H:%M', time.localtime(item['mtime']))}"
        if meta:
            sub = f"Nexus #{meta['mod_id']}  |  v{meta['version']}  |  " + sub
        gfx.text(surf, sub, (r.x + 20, r.y + 42), 14, gfx.DIM, max_w=r.w - 280)
        if item["installed"]:
            gfx.text(surf, human_size(item["size"]) + "  |  installed", (r.right - 20, r.centery), 16, gfx.OK,
                     anchor="midright")
        else:
            gfx.text(surf, human_size(item["size"]), (r.right - 182, r.centery), 16, gfx.DIM, anchor="midright")
            b = pygame.Rect(r.right - 16 - 150, r.centery - 24, 150, gfx.BTN_H)
            gfx.button(surf, b, "Install", self.t, primary=True, size=17)
            self.add_hit(b, lambda k=i: (setattr(self, "list_sel", k), self.install_local(self.items[k])))
