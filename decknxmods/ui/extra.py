"""Variant / FOMOD pickers, installed-mod inspector and problem report screens."""
from __future__ import annotations

import os
import time

import pygame

from .. import APP_NAME, log
from ..nexus import files_pl, fmt_date, human_size
from . import gfx
from . import input as inp
from .base import MenuDialog, Screen, confirm, message
from .gfx import W, H, HEADER_H, FOOTER_H

TOP = HEADER_H
BOTTOM = H - FOOTER_H


def _checkbox(surf, rect, checked: bool, radio: bool = False, locked: bool = False) -> None:
    r = pygame.Rect(rect)
    col = gfx.FAINT if locked else gfx.ACCENT
    if radio:
        gfx.circle(surf, col, r.center, r.w // 2, 3)
        if checked:
            gfx.circle(surf, col, r.center, r.w // 2 - 6)
    else:
        gfx.rrect(surf, col, r, 6, width=3)
        if checked:
            gfx.rrect(surf, col, r.inflate(-12, -12), 3)


class _ChoiceBase(Screen):
    def __init__(self, app, task):
        super().__init__(app)
        self.task = task

    def finish(self, selection) -> None:
        self.app.downloads.provide_choice(self.task, selection)
        self.close()

    def ask_cancel(self) -> None:
        confirm(self.app, "Cancel installation?", "The mod will not be installed.",
                lambda: self.finish(None), yes="Cancel installation", no="Go back")


# ======================================================================= FOMOD
class FomodScreen(_ChoiceBase):
    def __init__(self, app, task):
        super().__init__(app, task)
        self.wiz = task.prepared.wizard
        self.sel = 0
        self.scroll = 0.0
        self.err = ""
        self._step = None

    def rows(self):
        out = []
        st = self.wiz.step
        if not st:
            return out
        for gi, g in enumerate(st.groups):
            out.append(("group", gi, None))
            for pi in range(len(g.plugins)):
                out.append(("plugin", gi, pi))
        return out

    def plugin_rows(self):
        return [i for i, r in enumerate(self.rows()) if r[0] == "plugin"]

    def hints(self):
        last = not self.wiz.has_next()
        return [("A", "Toggle"), ("X", "Install" if last else "Next"), ("B", "Cancel")]

    def next_step(self) -> None:
        errs = self.wiz.errors()
        if errs:
            self.err = errs[0]
            self.app.toast(errs[0], "warn")
            return
        self.err = ""
        self.wiz.advance()
        if self.wiz.done:
            self.finish(self.wiz)
        else:
            self.sel, self.scroll = 0, 0

    def prev_step(self) -> None:
        if self.wiz.back():
            self.sel, self.scroll = 0, 0

    def handle_action(self, a: str) -> None:
        pr = self.plugin_rows()
        if not pr:
            return
        if a == inp.UP:
            self.sel = max(0, self.sel - 1)
        elif a == inp.DOWN:
            self.sel = min(len(pr) - 1, self.sel + 1)
        elif a == inp.A:
            _, gi, pi = self.rows()[pr[self.sel]]
            self.wiz.toggle(gi, pi)
        elif a in (inp.X, inp.START, inp.RB):
            self.next_step()
        elif a in (inp.Y, inp.LB):
            self.prev_step()
        elif a == inp.B:
            self.ask_cancel()

    def on_drag(self, dx, dy) -> None:
        self.scroll = max(0.0, self.scroll - dy)

    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        w = self.wiz
        st = w.step
        if st is None:
            return
        idx = len([s for s in w.history]) + 1
        self.draw_header(surf, w.cfg.name or "Mod installer (FOMOD)",
                         f"Step {idx}: {st.name or 'Options'}", "Choose install options")
        rows = self.rows()
        pr = self.plugin_rows()
        self.sel = max(0, min(self.sel, len(pr) - 1)) if pr else 0
        left = pygame.Rect(32, TOP + 16, 640, BOTTOM - TOP - 84)
        # keep focus visible
        y = 0
        focus_y = 0
        heights = []
        for i, r in enumerate(rows):
            h = 46 if r[0] == "group" else 64
            heights.append(h)
            if pr and i == pr[self.sel]:
                focus_y = y
            y += h + (4 if r[0] == "plugin" else 0)
        total = y
        fh = heights[pr[self.sel]] if pr else 0
        if focus_y < self.scroll:
            self.scroll = focus_y - 40
        if focus_y + fh > self.scroll + left.h:
            self.scroll = focus_y + fh - left.h
        self.scroll = max(0.0, min(self.scroll, max(0, total - left.h)))
        clip = gfx.get_clip(surf)
        gfx.set_clip(surf, left.inflate(10, 10))
        y = left.y - int(self.scroll)
        focused_plugin = None
        for i, (kind, gi, pi) in enumerate(rows):
            h = heights[i]
            if kind == "group":
                g = st.groups[gi]
                hint = {"SelectExactlyOne": "pick one", "SelectAtMostOne": "pick at most one",
                        "SelectAtLeastOne": "pick at least one", "SelectAll": "all required",
                        "SelectAny": "pick any"}.get(g.gtype, "")
                if y + h > left.y - 20 and y < left.bottom + 20:
                    gfx.text(surf, g.name, (left.x + 4, y + 10), 21, gfx.ACCENT, bold=True, max_w=left.w - 200)
                    gfx.text(surf, hint, (left.right - 8, y + 14), 15, gfx.DIM, anchor="topright")
            else:
                g = st.groups[gi]
                pl = g.plugins[pi]
                is_focus = bool(pr) and i == pr[self.sel]
                if is_focus:
                    focused_plugin = pl
                if y + h > left.y - 20 and y < left.bottom + 20:
                    r = pygame.Rect(left.x, y, left.w, h)
                    typ = w.plugin_type(gi, pi)
                    locked = w.locked(gi, pi)
                    gfx.rrect(surf, gfx.PANEL_HI if is_focus else gfx.PANEL, r, 10)
                    if is_focus:
                        gfx.focus_ring(surf, r, self.t, 10)
                    radio = g.gtype in ("SelectExactlyOne", "SelectAtMostOne")
                    _checkbox(surf, (r.x + 16, r.centery - 14, 28, 28), w.selected(gi, pi), radio, locked)
                    col = gfx.FAINT if typ == "NotUsable" else gfx.TEXT
                    gfx.text(surf, pl.name, (r.x + 62, r.y + 10), 20, col, bold=True, max_w=r.w - 200)
                    tag = {"Recommended": "recommended", "Required": "required", "NotUsable": "unavailable",
                           "CouldBeUsable": "may not work"}.get(typ, "")
                    if tag:
                        gfx.text(surf, tag, (r.right - 16, r.y + 12), 15, gfx.WARN if typ == "CouldBeUsable"
                                 else gfx.DIM, anchor="topright")
                    first = pl.description.strip().split("\n")[0] if pl.description else ""
                    gfx.text(surf, first, (r.x + 62, r.y + 36), 15, gfx.DIM, max_w=r.w - 80)
                    self.add_hit(r.clip(left), (lambda k=i: self._tap_row(k)))
            y += h + (4 if kind == "plugin" else 0)
        gfx.set_clip(surf, clip)
        gfx.scrollbar(surf, left, self.scroll, total, left.h, gap=6)

        right = pygame.Rect(left.right + 28, TOP + 16, W - left.right - 60, BOTTOM - TOP - 84)
        gfx.rrect(surf, gfx.PANEL, right, 14)
        if focused_plugin:
            inner = right.inflate(-32, -28)
            img_path = w.image_path(focused_plugin.image)
            cy = inner.y
            if img_path:
                ir = pygame.Rect(inner.x, inner.y, inner.w, int(inner.w * 9 / 16))
                img = self.app.images.get(img_path, ir.size, cover=False)
                if img:
                    gfx.blit_center(surf, img, ir.center)
                cy = ir.bottom + 12
            gfx.text(surf, focused_plugin.name, (inner.x, cy), 21, bold=True, max_w=inner.w)
            cy += 34
            for ln in gfx.wrap(focused_plugin.description or "No description.", 17, inner.w, max_lines=(inner.bottom - cy) // 24):
                gfx.text(surf, ln, (inner.x, cy), 17, gfx.TEXT)
                cy += 24
        # bottom bar: step buttons
        by = BOTTOM - 62
        last = not w.has_next()
        nb = pygame.Rect(W - 32 - 200, by, 200, 52)
        gfx.rrect(surf, gfx.ACCENT, nb, 12)
        gfx.text(surf, "Install" if last else "Next", nb.center, 20, (255, 255, 255), bold=True, anchor="center")
        self.add_hit(nb, self.next_step)
        if w.history:
            bb = pygame.Rect(nb.x - 16 - 160, by, 160, 52)
            gfx.rrect(surf, gfx.PANEL_HI, bb, 12)
            gfx.rrect(surf, gfx.LINE, bb, 12, width=1)
            gfx.text(surf, "Previous", bb.center, 20, gfx.TEXT, bold=True, anchor="center")
            self.add_hit(bb, self.prev_step)
        if self.err:
            gfx.text(surf, self.err, (32, by + 23), 17, gfx.WARN, anchor="midleft", max_w=640)

    def _tap_row(self, k: int) -> None:
        pr = self.plugin_rows()
        if k in pr:
            self.sel = pr.index(k)
            _, gi, pi = self.rows()[k]
            self.wiz.toggle(gi, pi)


# ===================================================================== variants
class VariantScreen(_ChoiceBase):
    def __init__(self, app, task):
        super().__init__(app, task)
        from ..fomod import VariantSelection
        p = task.prepared
        self.selection = VariantSelection(p.tmp, p.variants)
        self.vs = p.variants
        self.sel = 0
        self._acc = 0.0

    def hints(self):
        return [("A", "Toggle"), ("X", "Install"), ("B", "Cancel")]

    def on_drag(self, dx, dy) -> None:
        """Touch: dragging the list moves the highlighted row (one row per ~80 px)."""
        self._acc -= dy
        while abs(self._acc) >= 80:
            step = 1 if self._acc > 0 else -1
            self.sel = max(0, min(len(self.vs.variants) - 1, self.sel + step))
            self._acc -= 80 * step

    def go(self) -> None:
        if not self.selection.chosen:
            self.app.toast("Select at least one variant", "warn")
            return
        self.finish(self.selection)

    def handle_action(self, a: str) -> None:
        n = len(self.vs.variants)
        if a == inp.UP:
            self.sel = max(0, self.sel - 1)
        elif a == inp.DOWN:
            self.sel = min(n - 1, self.sel + 1)
        elif a == inp.A:
            self.selection.toggle(self.vs.variants[self.sel].name)
        elif a in (inp.X, inp.START):
            self.go()
        elif a == inp.B:
            self.ask_cancel()

    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        self.draw_header(surf, self.task.name, "This archive contains several variants - choose which to install",
                         f"{len(self.selection.chosen)} of {len(self.vs.variants)} selected")
        area = pygame.Rect(120, TOP + 20, W - 250, BOTTOM - TOP - 96)
        row_h = 74
        per = max(1, area.h // (row_h + 8))
        start = max(0, min(self.sel - per // 2, len(self.vs.variants) - per))
        for i, v in enumerate(self.vs.variants[start:start + per], start):
            r = pygame.Rect(area.x, area.y + (i - start) * (row_h + 8), area.w, row_h)
            focused = i == self.sel
            gfx.rrect(surf, gfx.PANEL_HI if focused else gfx.PANEL, r, 12)
            if focused:
                gfx.focus_ring(surf, r, self.t)
            _checkbox(surf, (r.x + 20, r.centery - 15, 30, 30), v.name in self.selection.chosen)
            gfx.text(surf, v.name, (r.x + 72, r.y + 12), 22, bold=True, max_w=r.w - 260)
            sample = ", ".join(os.path.basename(f) for f in v.files[:3]) + ("..." if len(v.files) > 3 else "")
            gfx.text(surf, sample, (r.x + 72, r.y + 44), 15, gfx.DIM, max_w=r.w - 260)
            gfx.text(surf, f"{files_pl(len(v.files))}  |  {human_size(v.size)}", (r.right - 20, r.centery), 16,
                     gfx.DIM, anchor="midright")
            self.add_hit(r, (lambda k=i: self._tap(k)))
        gfx.scrollbar(surf, area, start * (row_h + 8), len(self.vs.variants) * (row_h + 8), per * (row_h + 8), gap=8)
        if self.vs.common:
            gfx.text(surf, f"+ {len(self.vs.common)} shared file(s) are always installed",
                     (area.x, area.bottom + 8), 16, gfx.DIM)
        bb = pygame.Rect(W - 32 - 220, BOTTOM - 62, 220, 52)
        gfx.rrect(surf, gfx.ACCENT, bb, 12)
        gfx.text(surf, "Install", bb.center, 20, (255, 255, 255), bold=True, anchor="center")
        self.add_hit(bb, self.go)

    def _tap(self, k: int) -> None:
        self.sel = k
        self.selection.toggle(self.vs.variants[k].name)


# ===================================================================== inspector
class ModInspectScreen(Screen):
    """Full manager view of one installed mod: files, size, version, enable/disable, uninstall."""

    def __init__(self, app, game, mod_key: str, on_change=None):
        super().__init__(app)
        self.game, self.key = game, mod_key
        self.on_change = on_change or (lambda: None)
        self.scroll = 0.0
        self.busy = False

    @property
    def mod(self):
        return self.app.mods.get(self.game, self.key)

    def hints(self):
        m = self.mod
        return [("A", "Disable" if m and m.enabled else "Enable"), ("X", "Uninstall"), ("B", "Back")]

    def toggle(self) -> None:
        m = self.mod
        if not m or self.busy:
            return
        self.busy = True
        from .screens import run_async

        def work():
            self.app.mods.set_enabled(self.game, m.key, not m.enabled)

        def done(_):
            self.busy = False
            self.on_change()

        def fail(e):
            self.busy = False
            self.app.toast(str(e), "error")

        run_async(self.app, work, done, fail)

    def uninstall(self) -> None:
        m = self.mod
        if not m:
            return
        from .screens import run_async

        def go():
            def done(_):
                self.on_change()
                self.app.toast(f"Removed: {m.name}", "ok")
                self.close()
            run_async(self.app, lambda: self.app.mods.uninstall(self.game, m.key), done)

        confirm(self.app, "Uninstall mod?", f"\"{m.name}\" will be removed from the game and from disk.", go, yes="Uninstall")

    def handle_action(self, a: str) -> None:
        m = self.mod
        if a == inp.B:
            self.close()
        elif a == inp.A:
            self.toggle()
        elif a == inp.X:
            self.uninstall()
        elif a == inp.Y and m and m.mod_id:
            self.app.open_url(f"https://www.nexusmods.com/{self.game.nexus_domain}/mods/{m.mod_id}")
        elif a == inp.UP:
            self.scroll = max(0.0, self.scroll - 52)
        elif a == inp.DOWN:
            self.scroll += 52

    def on_drag(self, dx, dy) -> None:
        self.scroll = max(0.0, self.scroll - dy)

    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        m = self.mod
        if not m:
            self.close()
            return
        self.draw_header(surf, m.name, f"{self.game.name}  |  {'added manually' if m.external else 'installed'}",
                         "Enabled" if m.enabled else "Disabled")
        left = pygame.Rect(32, TOP + 20, 420, BOTTOM - TOP - 36)
        gfx.card(surf, left, False, 14)
        thumb = self.app.images.get(m.thumbnail, (left.w - 32, int((left.w - 32) * 9 / 16))) if m.thumbnail else None
        y = left.y + 16
        if thumb:
            gfx.blit(surf, gfx.rounded_image(thumb, 10), (left.x + 16, y))
            y += gfx.image_size(thumb)[1] + 14
        size = self.app.mods.mod_size(self.game, m)
        info = [("Version", m.version or "-"), ("File", m.file_name or "-"), ("Size", human_size(size)),
                ("Files", str(len(m.files))),
                ("Installed", time.strftime("%Y-%m-%d %H:%M", time.localtime(m.installed_at)) if m.installed_at else "-")]
        if m.mod_id:
            info.append(("Nexus", f"#{m.mod_id}"))
        if m.options:
            info.append(("Options", ", ".join(m.options)))
        for k, v in info:
            gfx.text(surf, k, (left.x + 20, y), 16, gfx.DIM)
            lines = gfx.wrap(v, 17, left.w - 160, max_lines=3)
            for i, ln in enumerate(lines):
                gfx.text(surf, ln, (left.x + 150, y + i * 22), 17)
            y += max(1, len(lines)) * 22 + 8
        sw = pygame.Rect(left.x + 20, left.bottom - 72, left.w - 40, 52)
        gfx.rrect(surf, gfx.ACCENT if m.enabled else gfx.PANEL_HI, sw, 12)
        if not m.enabled:
            gfx.rrect(surf, gfx.LINE, sw, 12, width=1)
        gfx.text(surf, "Enabled - tap to disable" if m.enabled else "Disabled - tap to enable",
                 sw.center, 18, (255, 255, 255) if m.enabled else gfx.TEXT, bold=True, anchor="center")
        self.add_hit(sw, self.toggle)
        if m.mod_id:
            nb2 = pygame.Rect(left.x + 20, sw.y - 60, left.w - 40, gfx.BTN_H)
            gfx.button(surf, nb2, "Open Nexus page", self.t, size=17)
            self.add_hit(nb2, lambda: self.app.open_url(
                f"https://www.nexusmods.com/{self.game.nexus_domain}/mods/{m.mod_id}"))

        right = pygame.Rect(left.right + 24, left.y, W - left.right - 24 - 46, left.h)
        gfx.card(surf, right, False, 14)
        gfx.section_title(surf, "Mod files", (right.x + 22, right.y + 14), 22)
        inner = pygame.Rect(right.x + 22, right.y + 58, right.w - 44, right.h - 72)
        lh = 26
        files = sorted(m.files)
        self.scroll = max(0.0, min(self.scroll, max(0, len(files) * lh - inner.h)))
        clip = gfx.get_clip(surf)
        gfx.set_clip(surf, inner)
        first = int(self.scroll // lh)
        stage = self.app.mods.staging_dir(self.game, m.key)
        root = self.game.game_dir(self.app.settings.extra_library_paths)
        for i in range(first, min(len(files), first + inner.h // lh + 2)):
            f = files[i]
            py = inner.y + i * lh - int(self.scroll)
            sz = 0
            for base in (stage, root):
                try:
                    sz = os.path.getsize(os.path.join(base, *f.split("/")))
                    break
                except (OSError, TypeError):
                    continue
            gfx.text(surf, f, (inner.x, py), 15, gfx.TEXT, max_w=inner.w - 110)
            gfx.text(surf, human_size(sz), (inner.right, py), 15, gfx.DIM, anchor="topright")
        gfx.set_clip(surf, clip)
        gfx.scrollbar(surf, right, self.scroll, len(files) * lh, inner.h, gap=6)


# ======================================================================= report
class ReportScreen(Screen):
    def __init__(self, app):
        super().__init__(app)
        self.text = log.diagnostics(app, 80)
        self.lines = None
        self.scroll = 0.0

    def hints(self):
        return [("A", "Export to ~/Downloads"), ("X", "Refresh"), ("B", "Back")]

    def export(self) -> None:
        try:
            path = log.export_report(self.app)
            message(self.app, "Report saved", f"{path}\n\nAttach this file when you report a problem. "
                                             "Your API key and tokens are hidden in the report.")
        except OSError as e:
            self.app.toast(f"Could not save the report: {e}", "error")

    def handle_action(self, a: str) -> None:
        if a == inp.B:
            self.close()
        elif a == inp.A:
            self.export()
        elif a == inp.X:
            self.text, self.lines = log.diagnostics(self.app, 80), None
        elif a == inp.UP:
            self.scroll = max(0.0, self.scroll - 60)
        elif a == inp.DOWN:
            self.scroll += 60
        elif a == inp.LB:
            self.scroll = max(0.0, self.scroll - 400)
        elif a == inp.RB:
            self.scroll += 400

    def on_drag(self, dx, dy) -> None:
        self.scroll = max(0.0, self.scroll - dy)

    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        self.draw_header(surf, "Report a problem", "Diagnostic report and recent log entries (API key is redacted)")
        area = pygame.Rect(32, TOP + 16, W - 78, BOTTOM - TOP - 88)
        gfx.card(surf, area, False, 12)
        inner = area.inflate(-28, -24)
        if self.lines is None:
            self.lines = gfx.wrap(self.text, 15, inner.w)
        lh = 20
        self.scroll = max(0.0, min(self.scroll, max(0, len(self.lines) * lh - inner.h)))
        first = int(self.scroll // lh)
        clip = gfx.get_clip(surf)
        gfx.set_clip(surf, inner)
        for i in range(first, min(len(self.lines), first + inner.h // lh + 2)):
            ln = self.lines[i]
            col = gfx.ACCENT if ln.startswith("[") else gfx.ERR if " ERROR " in ln else gfx.WARN if " WARNING " in ln \
                else gfx.TEXT
            gfx.text(surf, ln, (inner.x, inner.y + i * lh - int(self.scroll)), 15, col)
        gfx.set_clip(surf, clip)
        gfx.scrollbar(surf, area, self.scroll, len(self.lines) * lh, inner.h, gap=8)
        bw = 340
        eb = pygame.Rect(W - 32 - bw, BOTTOM - 62, bw, 52)
        gfx.rrect(surf, gfx.ACCENT, eb, 12)
        gfx.text(surf, "Export to ~/Downloads", eb.center, 19, (255, 255, 255), bold=True, anchor="center")
        self.add_hit(eb, self.export)
        gfx.text(surf, f"{APP_NAME}  |  logs: {log.LOG_FILE}", (32, BOTTOM - 36), 14, gfx.FAINT,
                 anchor="midleft", max_w=W - bw - 100)


# ================================================================= text viewer
class TextViewer(Screen):
    """Scrollable read-only text (bug reports, collection notes) with a Back button and optional web link."""

    def __init__(self, app, title: str, subtitle: str, text: str, url: str = "", url_label: str = "Open on Nexus Mods"):
        super().__init__(app)
        self.title, self.subtitle, self.text = title, subtitle, text
        self.url, self.url_label = url, url_label
        self.scroll = 0.0
        self.lines: list[str] | None = None

    def hints(self):
        h = [("B", "Back")]
        return ([("A", self.url_label)] + h) if self.url else h

    def handle_action(self, a: str) -> None:
        if a == inp.B:
            self.close()
        elif a == inp.UP:
            self.scroll = max(0.0, self.scroll - 52)
        elif a == inp.DOWN:
            self.scroll += 52
        elif a in (inp.LB, inp.RB):
            self.scroll = max(0.0, self.scroll + (-1 if a == inp.LB else 1) * 400)
        elif a == inp.A and self.url:
            self.app.open_url(self.url)

    def on_drag(self, dx, dy) -> None:
        self.scroll = max(0.0, self.scroll - dy)

    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        self.draw_header(surf, self.title, self.subtitle)
        card = pygame.Rect(32, TOP + 16, W - 64, BOTTOM - TOP - 32 - (64 if self.url else 0))
        gfx.card(surf, card, False, 14)
        inner = pygame.Rect(card.x + 24, card.y + 20, card.w - 60, card.h - 40)
        if self.lines is None:
            self.lines = gfx.wrap(self.text or "(empty)", 19, inner.w)
        lh = 28
        total = len(self.lines) * lh
        self.scroll = max(0.0, min(self.scroll, max(0, total - inner.h)))
        clip = gfx.get_clip(surf)
        gfx.set_clip(surf, inner)
        first = int(self.scroll // lh)
        for i in range(first, min(len(self.lines), first + inner.h // lh + 2)):
            gfx.text(surf, self.lines[i], (inner.x, inner.y + i * lh - int(self.scroll)), 19)
        gfx.set_clip(surf, clip)
        gfx.scrollbar(surf, card, self.scroll, total, inner.h, gap=6)
        if self.url:
            b = pygame.Rect(card.x, card.bottom + 12, card.w, gfx.BTN_H + 4)
            gfx.button(surf, b, self.url_label, self.t, primary=True, focused=True, size=20)
            self.add_hit(b, lambda: self.app.open_url(self.url))


# ===================================================================== gallery
class GalleryViewer(Screen):
    """Full-screen picture viewer: swipe, arrows, D-pad left / right. A or B closes it."""
    overlay = True

    def __init__(self, app, title: str, urls: list[str], index: int = 0):
        super().__init__(app)
        self.title, self.urls = title, list(urls)
        self.i = max(0, min(index, len(self.urls) - 1))
        self._swipe = 0.0

    def hints(self):
        return [("B", "Close")]

    def go(self, d: int) -> None:
        if self.urls:
            self.i = (self.i + d) % len(self.urls)

    def handle_action(self, a: str) -> None:
        if a in (inp.B, inp.A):
            self.close()
        elif a in (inp.LEFT, inp.LB):
            self.go(-1)
        elif a in (inp.RIGHT, inp.RB):
            self.go(1)

    def on_drag(self, dx, dy) -> None:
        self._swipe += dx
        if abs(self._swipe) > 90:
            self.go(-1 if self._swipe > 0 else 1)
            self._swipe = 0.0

    def pointer_up(self, pos) -> None:
        self._swipe = 0.0
        super().pointer_up(pos)

    def draw(self, surf) -> None:
        surf.fill((6, 7, 9))
        area = pygame.Rect(16, 76, W - 32, H - 76 - 16)
        url = self.urls[self.i] if self.urls else ""
        img = self.app.images.get(url, area.size, cover=False) if url else None
        if img:
            gfx.blit_center(surf, img, area.center)
        elif url and self.app.images.is_loading(url):
            gfx.spinner(surf, area.center, self.t)
        else:
            gfx.text(surf, "Could not load this picture", area.center, 20, gfx.DIM, anchor="center")
        if url:                                   # warm the neighbours so swiping feels instant
            for d in (-1, 1):
                self.app.images.get(self.urls[(self.i + d) % len(self.urls)], area.size, cover=False)
        gfx.rrect(surf, gfx.BG2, (0, 0, W, 68), 0)
        back = pygame.Rect(16, 10, 118, gfx.BTN_H)
        gfx.rrect(surf, gfx.PANEL_HI, back, 12)
        gfx.rrect(surf, gfx.LINE, back, 12, width=1)
        gfx.text(surf, "<- Back", back.center, 20, bold=True, anchor="center")
        self.add_hit(back.inflate(8, 8), self.close)
        gfx.text(surf, self.title, (back.right + 20, 34), 22, gfx.TEXT, bold=True, anchor="midleft", max_w=W - 420)
        gfx.text(surf, f"{self.i + 1} / {len(self.urls)}", (W - 24, 34), 20, gfx.DIM, anchor="midright")
        if len(self.urls) > 1:
            for side, d in ((16, -1), (W - 16 - 64, 1)):
                r = pygame.Rect(side, H // 2 - 32, 64, 64)
                gfx.alpha_fill(surf, (0, 0, 0), r, 150, 32)
                cx, cy = r.center
                pts = [(cx + 8 * -d, cy - 14), (cx + 8 * -d, cy + 14), (cx + 8 * d + (0), cy)]
                gfx.polygon(surf, gfx.ACCENT, pts)
                self.add_hit(r.inflate(24, 60), (lambda dd=d: self.go(dd)))


# ================================================================== bug reports
class BugList:
    """Bug reports (title, status, version, replies, last activity) with tap-to-read; used by collections."""
    ROW_H = 84

    def __init__(self, app, title_prefix: str = "", url: str = ""):
        self.app, self.url, self.prefix = app, url, title_prefix
        self.items: list[dict] = []
        self.sel = 0
        self.scroll = 0.0
        self.loading = False
        self.error = ""
        self.empty_text = "No bug reports."

    def handle_action(self, a: str) -> bool:
        if a == inp.UP:
            self.sel = max(0, self.sel - 1)
        elif a == inp.DOWN:
            self.sel = min(max(0, len(self.items) - 1), self.sel + 1)
        elif a == inp.A and self.items:
            self.open(self.sel)
        else:
            return False
        return True

    def on_drag(self, dy: float) -> None:
        self.scroll -= dy

    def open(self, i: int) -> None:
        b = self.items[i]
        meta = (f"{b['status']}  |  {b['version'] or 'any version'}  |  {b['replies']} replies  |  "
                f"reported {fmt_date(b['created'])}" + (f" by {b['author']}" if b["author"] else ""))
        self.app.push(TextViewer(self.app, b["title"], meta, b["text"] or "(no description)", self.url,
                                 "Open bug reports on Nexus Mods"))

    def draw(self, surf, rect, t: float, focused: bool, add_hit) -> None:
        rect = pygame.Rect(rect)
        if self.loading:
            gfx.spinner(surf, rect.center, t)
            return
        if self.error or not self.items:
            for i, ln in enumerate(gfx.wrap(self.error or self.empty_text, 18, rect.w - 20, max_lines=5)):
                gfx.text(surf, ln, (rect.x + 4, rect.y + 8 + i * 26), 18, gfx.ERR if self.error else gfx.DIM)
            return
        row_h = self.ROW_H
        total = len(self.items) * row_h
        want = self.sel * row_h
        if want < self.scroll:
            self.scroll = want
        elif want + row_h > self.scroll + rect.h:
            self.scroll = want + row_h - rect.h
        self.scroll = max(0.0, min(self.scroll, max(0, total - rect.h)))
        clip = gfx.get_clip(surf)
        gfx.set_clip(surf, rect)
        first = int(self.scroll // row_h)
        for i in range(first, min(len(self.items), first + rect.h // row_h + 2)):
            b = self.items[i]
            r = pygame.Rect(rect.x, rect.y + i * row_h - int(self.scroll), rect.w - 14, row_h - 8)
            add_hit(r, (lambda k=i: (setattr(self, "sel", k), self.open(k))))
            gfx.card(surf, r, focused and i == self.sel, 12)
            col = gfx.ACCENT if b["status"] in ("Fixed",) else (gfx.WARN if b["status"] == "Open" else gfx.DIM)
            chip_w = gfx.text_size(b["status"], 14, True)[0] + 22
            chip = pygame.Rect(r.right - chip_w - 14, r.y + 12, chip_w, 26)
            gfx.rrect(surf, gfx.BG, chip, 13)
            gfx.rrect(surf, col, chip, 13, width=1)
            gfx.text(surf, b["status"], chip.center, 14, col, bold=True, anchor="center")
            gfx.text(surf, b["title"], (r.x + 16, r.y + 12), 18, gfx.TEXT, bold=True, max_w=r.w - chip_w - 56)
            gfx.text(surf, f"{b['version'] or 'any version'}  |  {b['replies']} replies  |  last activity {fmt_date(b['last'])}",
                     (r.x + 16, r.y + 44), 15, gfx.DIM, max_w=r.w - 32)
        gfx.set_clip(surf, clip)
        gfx.scrollbar(surf, rect, self.scroll, total, rect.h, gap=0)


# ================================================================== file picker
ARCHIVE_EXTS = (".zip", ".7z", ".rar")


def list_folder(path: str, archives_only: bool = True) -> tuple[list[dict], str]:
    """Folders first, then archives (.zip/.7z/.rar, or every file), each sorted by name. Returns (rows, error)."""
    rows: list[dict] = []
    try:
        entries = sorted(os.scandir(path), key=lambda e: e.name.lower())
    except OSError as e:
        return [], e.strerror or str(e)
    for e in entries:
        if e.name.startswith("."):
            continue
        try:
            if e.is_dir():
                rows.append({"name": e.name, "path": e.path, "dir": True, "size": 0, "mtime": 0})
            elif not archives_only or e.name.lower().endswith(ARCHIVE_EXTS):
                st = e.stat()
                rows.append({"name": e.name, "path": e.path, "dir": False, "size": st.st_size, "mtime": st.st_mtime})
        except OSError:
            continue
    rows.sort(key=lambda r: not r["dir"])
    return rows, ""


class FilePicker(Screen):
    """Touch / controller friendly file browser that returns one archive path to `on_pick`."""
    ROW = 64

    def __init__(self, app, start: str, on_pick, title: str = "Install from file", pick_dir: bool = False):
        super().__init__(app)
        self.title = title
        self.on_pick = on_pick
        self.pick_dir = pick_dir                    # folder chooser: only folders are listed, Y picks the open one
        self.archives_only = True
        self.sel = 0
        self.scroll = 0.0
        self.path = ""
        self.rows: list[dict] = []
        self.error = ""
        self.go(start if os.path.isdir(start) else os.path.expanduser("~"))

    def go(self, path: str) -> None:
        self.path = os.path.abspath(path)
        self.rows, self.error = list_folder(self.path, self.archives_only)
        if self.pick_dir:
            self.rows = [r for r in self.rows if r["dir"]]
        self.sel, self.scroll = 0, 0.0

    def up(self) -> None:
        parent = os.path.dirname(self.path)
        if parent and parent != self.path:
            child = os.path.basename(self.path)
            self.go(parent)
            self.sel = next((i for i, r in enumerate(self.rows) if r["name"] == child), 0)

    def toggle_filter(self) -> None:
        self.archives_only = not self.archives_only
        self.go(self.path)

    def choose_here(self) -> None:
        self.close()
        self.on_pick(self.path)

    def hints(self):
        if self.pick_dir:
            return [("A", "Open folder"), ("X", "Up one folder"), ("Y", "Use this folder")]
        return [("A", "Open / choose"), ("X", "Up one folder"), ("Y", "All files" if self.archives_only
                                                                else "Archives only")]

    def activate(self, i: int) -> None:
        if not (0 <= i < len(self.rows)):
            return
        r = self.rows[i]
        if r["dir"]:
            self.go(r["path"])
        else:
            self.close()
            self.on_pick(r["path"])

    def handle_action(self, a: str) -> None:
        n = len(self.rows)
        if a == inp.B:
            self.close()
        elif a == inp.UP:
            self.sel = max(0, self.sel - 1)
        elif a == inp.DOWN:
            self.sel = min(max(0, n - 1), self.sel + 1)
        elif a in (inp.LB, inp.PGUP):
            self.sel = max(0, self.sel - 6)
        elif a in (inp.RB, inp.PGDN):
            self.sel = min(max(0, n - 1), self.sel + 6)
        elif a == inp.A:
            self.activate(self.sel)
        elif a in (inp.X, inp.LEFT):
            self.up()
        elif a == inp.Y:
            if self.pick_dir:
                self.choose_here()
            else:
                self.toggle_filter()

    def on_drag(self, dx, dy) -> None:
        self.scroll -= dy

    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        self.draw_header(surf, self.title, "Open the game's folder, then choose it" if self.pick_dir
                         else "Choose a .zip, .7z or .rar archive")
        bar_y = TOP + 12
        x = 32
        for label, fn in (("Up", self.up), ("Downloads", lambda: self.go(os.path.expanduser("~/Downloads"))),
                          ("Home", lambda: self.go(os.path.expanduser("~")))):
            w = gfx.text_size(label, 17, True)[0] + 36
            r = pygame.Rect(x, bar_y, w, 44)
            gfx.button(surf, r, label, self.t, size=17)
            self.add_hit(r, fn)
            x = r.right + 10
        right = W - 40
        if self.pick_dir:
            cw = gfx.text_size("Use this folder", 17, True)[0] + 40
            cb = pygame.Rect(W - 32 - cw, bar_y, cw, 44)
            gfx.button(surf, cb, "Use this folder", self.t, primary=True, size=17)
            self.add_hit(cb, self.choose_here)
            right = cb.x - 12
        gfx.text(surf, self.path, (x + 8, bar_y + 22), 16, gfx.DIM, anchor="midleft", max_w=right - x - 8)
        area = pygame.Rect(32, bar_y + 58, W - 78, BOTTOM - bar_y - 70)
        if not self.rows:
            msg = self.error or ("No folders here - use this folder, or go up (X)." if self.pick_dir else "No archives here - open another folder (X goes up)." if self.archives_only
                                 else "This folder is empty.")
            gfx.text(surf, msg, (area.centerx, area.centery), 20, gfx.ERR if self.error else gfx.DIM,
                     anchor="center", max_w=area.w - 80)
            return
        pitch = self.ROW + 8
        self.sel = max(0, min(self.sel, len(self.rows) - 1))
        top = self.sel * pitch
        if getattr(self, "_seen", None) != (self.sel, self.path):
            self._seen = (self.sel, self.path)
            if top < self.scroll:
                self.scroll = top
            elif top + self.ROW > self.scroll + area.h:
                self.scroll = top + self.ROW - area.h
        self.scroll = max(0.0, min(self.scroll, max(0, len(self.rows) * pitch - 8 - area.h)))
        clip = gfx.get_clip(surf)
        gfx.set_clip(surf, area.inflate(10, 10))
        for i, r_ in enumerate(self.rows):
            r = pygame.Rect(area.x, area.y + i * pitch - int(self.scroll), area.w, self.ROW)
            if r.bottom < area.y - 10 or r.top > area.bottom + 10:
                continue
            gfx.card(surf, r, i == self.sel, 12)
            if r_["dir"]:
                gfx.rrect(surf, gfx.ACCENT_DIM, (r.x + 20, r.centery - 14, 38, 28), 6)
                gfx.rrect(surf, gfx.ACCENT, (r.x + 20, r.centery - 18, 18, 8), 3)
                gfx.text(surf, r_["name"], (r.x + 76, r.centery), 20, bold=True, anchor="midleft", max_w=r.w - 200)
                gfx.text(surf, ">", (r.right - 28, r.centery), 24, gfx.FAINT, anchor="center")
            else:
                gfx.rrect(surf, gfx.PANEL_HI, (r.x + 20, r.centery - 16, 34, 32), 6)
                ext = os.path.splitext(r_["name"])[1][1:].upper()[:4]
                gfx.text(surf, ext, (r.x + 37, r.centery), 12, gfx.ACCENT, bold=True, anchor="center")
                gfx.text(surf, r_["name"], (r.x + 76, r.y + 10), 19, bold=True, max_w=r.w - 330)
                gfx.text(surf, time.strftime("%Y-%m-%d %H:%M", time.localtime(r_["mtime"])), (r.x + 76, r.y + 38),
                         14, gfx.DIM)
                gfx.text(surf, human_size(r_["size"]), (r.right - 170, r.centery), 16, gfx.DIM, anchor="midright")
                b = pygame.Rect(r.right - 16 - 130, r.centery - 22, 130, 44)
                gfx.button(surf, b, "Install", self.t, primary=True, size=17)
                self.add_hit(b, (lambda k=i: self.activate(k)))
            self.add_hit(r.clip(area), (lambda k=i: (setattr(self, "sel", k), self.activate(k))
                                        if self.rows[k]["dir"] else setattr(self, "sel", k)))
        gfx.set_clip(surf, clip)
        gfx.scrollbar(surf, area, self.scroll, len(self.rows) * pitch - 8, area.h, gap=8)


class UpdateInstalledScreen(Screen):
    """Gaming Mode: a new process cannot be started under Steam's control, so after an update the app closes on
    purpose. This tells the user so (instead of a window that just vanishes) and counts down to the exit."""

    overlay = True
    TITLE = "Update installed!"
    TEXT = "Update installed! DeckNxMods will now close \u2014 please launch it again from Steam."
    SECONDS = 3.0

    def __init__(self, app, seconds: float | None = None):
        super().__init__(app)
        self.left = self.SECONDS if seconds is None else float(seconds)
        self.closing = False

    def hints(self):
        return [("A", "Close App")]

    def close_app(self) -> None:
        if self.closing:
            return
        self.closing = True
        log.info("Closing after the update (Gaming Mode): the user starts the new version from Steam")
        self.app.quit()

    def update(self, dt: float) -> None:
        if self.app.stack and self.app.stack[-1] is not self:
            return
        self.left -= dt
        if self.left <= 0:
            self.close_app()

    def handle_action(self, a: str) -> None:
        if a in (inp.A, inp.B, inp.START):          # the old files are gone: there is nothing else to do here
            self.close_app()

    def draw(self, surf) -> None:
        shade = pygame.Surface(surf.get_size(), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 200))
        surf.blit(shade, (0, 0))
        card = pygame.Rect(W // 2 - 430, H // 2 - 190, 860, 380)
        gfx.rrect(surf, gfx.PANEL, card, 18)
        gfx.rrect(surf, gfx.ACCENT, card, 18, width=2)
        gfx.text(surf, self.TITLE, (card.centerx, card.y + 34), 34, gfx.OK, bold=True, anchor="midtop")
        rest = self.TEXT.split("! ", 1)[1]
        for i, ln in enumerate(gfx.wrap(rest, 26, card.w - 90, max_lines=3)):
            gfx.text(surf, ln, (card.centerx, card.y + 100 + i * 36), 26, gfx.TEXT, anchor="midtop")
        secs = max(0, int(self.left + 0.999))
        gfx.text(surf, f"Closing in {secs} s...", (card.centerx, card.y + 232), 20, gfx.DIM, anchor="midtop")
        btn = pygame.Rect(card.centerx - 170, card.bottom - 100, 340, 68)
        gfx.button(surf, btn, "Close App", self.t, primary=True, focused=True, size=24)
        self.add_hit(btn, self.close_app)


class BrowserWaitScreen(Screen):
    """Full-screen "Waiting for Browser Download" instructions for Free accounts. It closes by itself (and the app
    switches to the Downloads tab) as soon as the nxm:// link or a file in ~/Downloads is caught."""

    # Gaming Mode (Gamescope): a finger in the external browser mostly clicks, so scrolling is on the right stick.
    CONTROLS = (
        ("Scroll page", "Use Right Joystick (Up/Down) or Right Trackpad"),
        ("Click / Select", "Tap screen with finger or press R2"),
        ("Download", "Tap Mod Manager Download (or Manual Download) -> Slow Download - "
                     "browser will close automatically once download starts."),
    )
    DOWNLOAD_NO_CLOSE = ("Tap Mod Manager Download (or Manual Download) -> Slow Download - "
                         "DeckNxMods will catch the download automatically.")

    def __init__(self, app, game, mod: dict, url: str):
        super().__init__(app)
        self.game, self.mod, self.url = game, mod, url
        self.focus = 0                       # 0 = Bring Browser to Front, 1 = Cancel / Back
        self.started = time.time()

    def hints(self):
        return [("A", "Select"), ("B", "Cancel")]

    def bring_to_front(self) -> None:
        self.app.open_external(self.url)

    def cancel(self) -> None:
        if getattr(self.app, "wait_screen", None) is self:
            self.app.wait_screen = None
        self.close()

    def handle_action(self, a: str) -> None:
        if a in (inp.LEFT, inp.RIGHT, inp.UP, inp.DOWN):
            self.focus = 1 - self.focus
        elif a == inp.A:
            (self.bring_to_front, self.cancel)[self.focus]()
        elif a == inp.B:
            self.cancel()

    def draw(self, surf) -> None:
        surf.fill(gfx.BG)
        gfx.section_title(surf, "Waiting for Browser Download", (W // 2 - 380, 40), 40, max_w=760)
        name = self.mod.get("name") or f"Mod {self.mod.get('mod_id', '')}"
        gfx.text(surf, name, (W // 2, 108), 22, gfx.DIM, anchor="midtop", max_w=900)
        y, x, w = 150, 90, W - 180
        closes = getattr(getattr(self.app, "settings", None), "after_browser", "close") == "close"
        for title, body in self.CONTROLS:
            if title == "Download" and not closes:
                body = self.DOWNLOAD_NO_CLOSE
            lines = gfx.wrap(body, 26, w - 270)
            h = max(88, 30 + len(lines) * 34)
            card = pygame.Rect(x, y, w, h)
            gfx.card(surf, card, False, 14)
            gfx.text(surf, title, (card.x + 28, card.y + 20), 24, gfx.ACCENT, bold=True, max_w=210)
            for i, ln in enumerate(lines):
                gfx.text(surf, ln, (card.x + 250, card.y + 18 + i * 34), 26, gfx.TEXT)
            y += h + 14
        bw = 400
        gap = 28
        x0 = W // 2 - bw - gap // 2
        bring = pygame.Rect(x0, max(y + 10, H - 170), bw, 72)
        cancel = pygame.Rect(x0 + bw + gap, bring.y, bw, 72)
        gfx.button(surf, bring, "Bring Browser to Front", self.t, primary=True, focused=self.focus == 0, size=24)
        gfx.button(surf, cancel, "Cancel / Back", self.t, focused=self.focus == 1, size=24)
        self.add_hit(bring, lambda: (setattr(self, "focus", 0), self.bring_to_front()))
        self.add_hit(cancel, lambda: (setattr(self, "focus", 1), self.cancel()))
        gfx.text(surf, "Watching your Downloads folder and the nxm:// hand-off. Press the STEAM button to come back "
                       "to DeckNxMods at any time.", (W // 2, bring.bottom + 22), 18, gfx.FAINT, anchor="midtop",
                 max_w=W - 120)
        self.draw_footer(surf)
