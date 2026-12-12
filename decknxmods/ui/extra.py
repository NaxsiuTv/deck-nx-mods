"""Variant / FOMOD pickers, installed-mod inspector and problem report screens."""
from __future__ import annotations

import os
import time

import pygame

from .. import APP_NAME, log
from ..nexus import files_pl, human_size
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
        pygame.draw.circle(surf, col, r.center, r.w // 2, 3)
        if checked:
            pygame.draw.circle(surf, col, r.center, r.w // 2 - 6)
    else:
        gfx.rrect(surf, col, r, 6, width=3)
        if checked:
            gfx.rrect(surf, col, r.inflate(-10, -10), 3)


class _ChoiceBase(Screen):
    def __init__(self, app, task):
        super().__init__(app)
        self.task = task

    def finish(self, selection) -> None:
        self.app.downloads.provide_choice(self.task, selection)
        self.close()

    def ask_cancel(self) -> None:
        confirm(self.app, "Anulować instalację?", "Mod nie zostanie zainstalowany.",
                lambda: self.finish(None), yes="Anuluj instalację", no="Wróć")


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
        return [("A", "Zaznacz"), ("X", "Zainstaluj" if last else "Dalej"), ("Y", "Wstecz"), ("B", "Anuluj")]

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
        self.draw_header(surf, w.cfg.name or "Instalator moda (FOMOD)",
                         f"Krok {idx}: {st.name or 'Opcje'}", "Wybierz opcje instalacji")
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
        clip = surf.get_clip()
        surf.set_clip(left.inflate(10, 10))
        y = left.y - int(self.scroll)
        focused_plugin = None
        for i, (kind, gi, pi) in enumerate(rows):
            h = heights[i]
            if kind == "group":
                g = st.groups[gi]
                hint = {"SelectExactlyOne": "wybierz jedną", "SelectAtMostOne": "wybierz maks. jedną",
                        "SelectAtLeastOne": "wybierz co najmniej jedną", "SelectAll": "wszystkie wymagane",
                        "SelectAny": "dowolne"}.get(g.gtype, "")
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
                    tag = {"Recommended": "zalecane", "Required": "wymagane", "NotUsable": "niedostępne",
                           "CouldBeUsable": "może nie działać"}.get(typ, "")
                    if tag:
                        gfx.text(surf, tag, (r.right - 16, r.y + 12), 15, gfx.WARN if typ == "CouldBeUsable"
                                 else gfx.DIM, anchor="topright")
                    first = pl.description.strip().split("\n")[0] if pl.description else ""
                    gfx.text(surf, first, (r.x + 62, r.y + 36), 15, gfx.DIM, max_w=r.w - 80)
                    self.add_hit(r.clip(left), (lambda k=i: self._tap_row(k)))
            y += h + (4 if kind == "plugin" else 0)
        surf.set_clip(clip)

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
                    surf.blit(img, img.get_rect(center=ir.center))
                cy = ir.bottom + 12
            gfx.text(surf, focused_plugin.name, (inner.x, cy), 21, bold=True, max_w=inner.w)
            cy += 34
            for ln in gfx.wrap(focused_plugin.description or "Brak opisu.", 17, inner.w, max_lines=(inner.bottom - cy) // 24):
                gfx.text(surf, ln, (inner.x, cy), 17, gfx.TEXT)
                cy += 24
        # bottom bar: step buttons
        by = BOTTOM - 56
        last = not w.has_next()
        nb = pygame.Rect(W - 32 - 200, by, 200, 46)
        gfx.rrect(surf, gfx.ACCENT, nb, 12)
        gfx.text(surf, "Zainstaluj" if last else "Dalej", nb.center, 20, gfx.BG, bold=True, anchor="center")
        self.add_hit(nb, self.next_step)
        if w.history:
            bb = pygame.Rect(nb.x - 16 - 160, by, 160, 46)
            gfx.rrect(surf, gfx.PANEL_HI, bb, 12)
            gfx.text(surf, "Wstecz", bb.center, 20, gfx.TEXT, bold=True, anchor="center")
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

    def hints(self):
        return [("A", "Zaznacz"), ("X", "Zainstaluj"), ("B", "Anuluj")]

    def go(self) -> None:
        if not self.selection.chosen:
            self.app.toast("Wybierz co najmniej jeden wariant", "warn")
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
        self.draw_header(surf, self.task.name, "To archiwum zawiera kilka wariantów – wybierz, które zainstalować",
                         f"{len(self.selection.chosen)} z {len(self.vs.variants)} wybrane")
        area = pygame.Rect(120, TOP + 20, W - 240, BOTTOM - TOP - 90)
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
            sample = ", ".join(os.path.basename(f) for f in v.files[:3]) + ("…" if len(v.files) > 3 else "")
            gfx.text(surf, sample, (r.x + 72, r.y + 44), 15, gfx.DIM, max_w=r.w - 260)
            gfx.text(surf, f"{files_pl(len(v.files))} · {human_size(v.size)}", (r.right - 20, r.centery), 16,
                     gfx.DIM, anchor="midright")
            self.add_hit(r, (lambda k=i: self._tap(k)))
        if self.vs.common:
            gfx.text(surf, f"+ {len(self.vs.common)} wspólnych plików zostanie zainstalowanych zawsze",
                     (area.x, area.bottom + 8), 16, gfx.DIM)
        bb = pygame.Rect(W - 32 - 220, BOTTOM - 56, 220, 46)
        gfx.rrect(surf, gfx.ACCENT, bb, 12)
        gfx.text(surf, "Zainstaluj", bb.center, 20, gfx.BG, bold=True, anchor="center")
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
        h = [("A", "Wyłącz" if m and m.enabled else "Włącz"), ("X", "Odinstaluj")]
        if m and m.mod_id:
            h.append(("Y", "Strona Nexus"))
        return h + [("B", "Wstecz")]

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
                self.app.toast(f"Usunięto: {m.name}", "ok")
                self.close()
            run_async(self.app, lambda: self.app.mods.uninstall(self.game, m.key), done)

        confirm(self.app, "Odinstalować mod?", f"„{m.name}” zostanie usunięty z gry i z dysku.", go, yes="Odinstaluj")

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
        self.draw_header(surf, m.name, f"{self.game.name} · {'ręcznie dodany' if m.external else 'zainstalowany'}",
                         "Włączony" if m.enabled else "Wyłączony")
        left = pygame.Rect(32, TOP + 20, 420, BOTTOM - TOP - 36)
        gfx.rrect(surf, gfx.PANEL, left, 14)
        thumb = self.app.images.get(m.thumbnail, (left.w - 32, int((left.w - 32) * 9 / 16))) if m.thumbnail else None
        y = left.y + 16
        if thumb:
            surf.blit(gfx.rounded_image(thumb, 10), (left.x + 16, y))
            y += thumb.get_height() + 14
        size = self.app.mods.mod_size(self.game, m)
        info = [("Wersja", m.version or "—"), ("Plik", m.file_name or "—"), ("Rozmiar", human_size(size)),
                ("Pliki", str(len(m.files))),
                ("Zainstalowano", time.strftime("%Y-%m-%d %H:%M", time.localtime(m.installed_at)) if m.installed_at else "—")]
        if m.mod_id:
            info.append(("Nexus", f"#{m.mod_id}"))
        if m.options:
            info.append(("Opcje", ", ".join(m.options)))
        for k, v in info:
            gfx.text(surf, k, (left.x + 20, y), 16, gfx.DIM)
            lines = gfx.wrap(v, 17, left.w - 160, max_lines=3)
            for i, ln in enumerate(lines):
                gfx.text(surf, ln, (left.x + 150, y + i * 22), 17)
            y += max(1, len(lines)) * 22 + 8
        sw = pygame.Rect(left.x + 20, left.bottom - 66, left.w - 40, 46)
        gfx.rrect(surf, gfx.OK if m.enabled else gfx.PANEL_HI, sw, 12)
        gfx.text(surf, "Włączony – stuknij, aby wyłączyć" if m.enabled else "Wyłączony – stuknij, aby włączyć",
                 sw.center, 18, gfx.BG if m.enabled else gfx.TEXT, bold=True, anchor="center")
        self.add_hit(sw, self.toggle)

        right = pygame.Rect(left.right + 24, left.y, W - left.right - 56, left.h)
        gfx.rrect(surf, gfx.PANEL, right, 14)
        gfx.text(surf, "Pliki moda", (right.x + 22, right.y + 14), 20, bold=True)
        inner = pygame.Rect(right.x + 22, right.y + 54, right.w - 44, right.h - 70)
        lh = 26
        files = sorted(m.files)
        self.scroll = max(0.0, min(self.scroll, max(0, len(files) * lh - inner.h)))
        clip = surf.get_clip()
        surf.set_clip(inner)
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
        surf.set_clip(clip)


# ======================================================================= report
class ReportScreen(Screen):
    def __init__(self, app):
        super().__init__(app)
        self.text = log.diagnostics(app, 80)
        self.lines = None
        self.scroll = 0.0

    def hints(self):
        return [("A", "Eksportuj do ~/Downloads"), ("X", "Odśwież"), ("B", "Wstecz")]

    def export(self) -> None:
        try:
            path = log.export_report(self.app)
            message(self.app, "Raport zapisany", f"{path}\n\nDołącz ten plik do zgłoszenia problemu. "
                                                 "Klucz API i tokeny są ukryte w raporcie.")
        except OSError as e:
            self.app.toast(f"Nie udało się zapisać: {e}", "error")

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
        self.draw_header(surf, "Zgłoś problem", "Raport diagnostyczny i ostatnie wpisy logu (bez klucza API)")
        area = pygame.Rect(32, TOP + 16, W - 64, BOTTOM - TOP - 80)
        gfx.rrect(surf, gfx.PANEL, area, 12)
        inner = area.inflate(-28, -24)
        if self.lines is None:
            self.lines = gfx.wrap(self.text, 15, inner.w)
        lh = 20
        self.scroll = max(0.0, min(self.scroll, max(0, len(self.lines) * lh - inner.h)))
        first = int(self.scroll // lh)
        clip = surf.get_clip()
        surf.set_clip(inner)
        for i in range(first, min(len(self.lines), first + inner.h // lh + 2)):
            ln = self.lines[i]
            col = gfx.ACCENT if ln.startswith("[") else gfx.ERR if " ERROR " in ln else gfx.WARN if " WARNING " in ln \
                else gfx.TEXT
            gfx.text(surf, ln, (inner.x, inner.y + i * lh - int(self.scroll)), 15, col)
        surf.set_clip(clip)
        bw = 330
        eb = pygame.Rect(W - 32 - bw, BOTTOM - 54, bw, 44)
        gfx.rrect(surf, gfx.ACCENT, eb, 12)
        gfx.text(surf, "Eksportuj do ~/Downloads", eb.center, 18, gfx.BG, bold=True, anchor="center")
        self.add_hit(eb, self.export)
        gfx.text(surf, f"{APP_NAME} · logi: {log.LOG_FILE}", (32, BOTTOM - 32), 14, gfx.FAINT,
                 anchor="midleft", max_w=W - bw - 100)
