"""Screen base class, dialogs and the on-screen keyboard."""
from __future__ import annotations

import shutil
import subprocess

import pygame

from .. import config
from . import gfx
from . import input as inp
from .gfx import W, H, HEADER_H, FOOTER_H

TAP_SLOP = 14


class Screen:
    overlay = False

    def __init__(self, app):
        self.app = app
        self.hits: list[tuple[pygame.Rect, object]] = []
        self._down_pos = None
        self._dragging = False
        self._last_pos = None

    # ------------------------------------------------------------ lifecycle
    def on_enter(self) -> None: ...
    def on_resume(self) -> None: ...
    def update(self, dt: float) -> None: ...
    def draw(self, surf) -> None: ...
    def handle_action(self, action: str) -> None: ...
    def handle_text(self, text: str) -> None: ...
    def handle_key(self, ev) -> None: ...
    def on_drag(self, dx: int, dy: int) -> None: ...

    def hints(self) -> list[tuple[str, str]]:
        return [("A", "Wybierz"), ("B", "Wstecz")]

    def close(self) -> None:
        self.app.pop(self)

    # ------------------------------------------------------------- pointer
    def add_hit(self, rect, fn) -> None:
        self.hits.append((pygame.Rect(rect), fn))

    def pointer_down(self, pos) -> None:
        self._down_pos = self._last_pos = pos
        self._dragging = False

    def pointer_move(self, pos) -> None:
        if self._down_pos is None:
            return
        if not self._dragging and (abs(pos[0] - self._down_pos[0]) > TAP_SLOP or
                                   abs(pos[1] - self._down_pos[1]) > TAP_SLOP):
            self._dragging = True
        if self._dragging:
            self.on_drag(pos[0] - self._last_pos[0], pos[1] - self._last_pos[1])
        self._last_pos = pos

    def pointer_up(self, pos) -> None:
        if self._down_pos is not None and not self._dragging:
            self.on_tap(pos)
        self._down_pos = None
        self._dragging = False

    def on_tap(self, pos) -> None:
        for rect, fn in reversed(self.hits):
            if rect.collidepoint(pos):
                fn()
                return

    def on_wheel(self, dy: int) -> None:
        self.on_drag(0, dy * 70)

    # ------------------------------------------------------------- drawing
    def render(self, surf, t: float) -> None:
        self.t = t
        self.hits = []
        self.draw(surf)
        if not self.overlay:
            self.draw_footer(surf)

    def draw_header(self, surf, title: str, subtitle: str = "", right: str = "") -> None:
        pygame.draw.rect(surf, gfx.BG2, (0, 0, W, HEADER_H))
        pygame.draw.line(surf, gfx.LINE, (0, HEADER_H - 1), (W, HEADER_H - 1))
        gfx.text(surf, title, (32, 14), 30, gfx.TEXT, bold=True, max_w=W - 420)
        if subtitle:
            gfx.text(surf, subtitle, (32, 48), 16, gfx.DIM, max_w=W - 420)
        if right:
            gfx.text(surf, right, (W - 32, HEADER_H // 2), 18, gfx.DIM, anchor="midright", max_w=380)

    def draw_footer(self, surf) -> None:
        y = H - FOOTER_H
        pygame.draw.rect(surf, gfx.BG2, (0, y, W, FOOTER_H))
        pygame.draw.line(surf, gfx.LINE, (0, y), (W, y))
        status = self.app.status_line()
        # measure the hints first; the status text only gets the space that is left
        widths, total = [], 0
        for btn, label in self.hints():
            gw = 30 if btn in gfx.BTN_COLORS else max(40, gfx.text_size(btn, 15, True)[0] + 16)
            widths.append(gw)
            total += gfx.text_size(label, 18)[0] + 10 + gw + 26
        room = W - 24 - total - 24 - 24
        if status and room > 140:
            gfx.text(surf, status, (24, y + FOOTER_H // 2), 17, gfx.DIM, anchor="midleft", max_w=room)
        x = W - 24
        for btn, label in reversed(self.hints()):
            tw = gfx.text_size(label, 18)[0]
            lr = gfx.text(surf, label, (x, y + FOOTER_H // 2), 18, gfx.TEXT, anchor="midright")
            gw = 30 if btn in gfx.BTN_COLORS else max(40, gfx.text_size(btn, 15, True)[0] + 16)
            gr = gfx.button_glyph(surf, btn, (x - tw - 10 - gw // 2, y + FOOTER_H // 2), 30)
            hit = gr.union(lr).inflate(12, 16)
            self.add_hit(hit, (lambda b=btn: self.handle_action(_GLYPH_ACTION.get(b, b))))
            x = gr.left - 26


_GLYPH_ACTION = {"A": inp.A, "B": inp.B, "X": inp.X, "Y": inp.Y, "LB": inp.LB, "RB": inp.RB,
                 "LB/RB": inp.RB, "START": inp.START,
                 "VIEW": inp.SELECT, "MENU": inp.START}


# ======================================================================= dialogs
class MenuDialog(Screen):
    """Modal list of options. items: [(label, callback|None)] – callback runs after closing."""
    overlay = True

    def __init__(self, app, title: str, items: list, message: str = "", selected: int = 0,
                 on_cancel=None, width: int = 620):
        super().__init__(app)
        self.title = title
        self.items = items
        self.message = message
        self.sel = max(0, min(selected, len(items) - 1))
        self.on_cancel = on_cancel
        self.width = width
        self.scroll = 0

    def hints(self):
        return [("A", "Wybierz"), ("B", "Anuluj")]

    def _choose(self, i: int) -> None:
        self.close()
        cb = self.items[i][1]
        if cb:
            cb()

    def handle_action(self, a: str) -> None:
        if a == inp.UP:
            self.sel = (self.sel - 1) % len(self.items)
        elif a == inp.DOWN:
            self.sel = (self.sel + 1) % len(self.items)
        elif a == inp.A:
            self._choose(self.sel)
        elif a == inp.B:
            self.close()
            if self.on_cancel:
                self.on_cancel()

    def draw(self, surf) -> None:
        gfx.alpha_fill(surf, (0, 0, 0), (0, 0, W, H), 170)
        msg_lines = gfx.wrap(self.message, 19, self.width - 64) if self.message else []
        row_h = 54
        visible = min(len(self.items), 8)
        h = 92 + len(msg_lines) * 26 + (16 if msg_lines else 0) + visible * (row_h + 6) + 70
        h = min(h, H - 40)
        box = pygame.Rect(0, 0, self.width, h)
        box.center = (W // 2, H // 2)
        gfx.rrect(surf, gfx.PANEL, box, 16)
        gfx.rrect(surf, gfx.LINE, box, 16, width=2)
        gfx.text(surf, self.title, (box.x + 32, box.y + 26), 26, bold=True, max_w=box.w - 64)
        y = box.y + 72
        for ln in msg_lines:
            gfx.text(surf, ln, (box.x + 32, y), 19, gfx.DIM)
            y += 26
        if msg_lines:
            y += 16
        if self.sel < self.scroll:
            self.scroll = self.sel
        if self.sel >= self.scroll + visible:
            self.scroll = self.sel - visible + 1
        for i in range(self.scroll, min(len(self.items), self.scroll + visible)):
            r = pygame.Rect(box.x + 24, y, box.w - 48, row_h)
            focused = i == self.sel
            gfx.rrect(surf, gfx.PANEL_HI if focused else gfx.BG2, r, 10)
            if focused:
                gfx.focus_ring(surf, r, self.t, 10)
            gfx.text(surf, self.items[i][0], (r.x + 20, r.centery), 21, gfx.TEXT, anchor="midleft",
                     max_w=r.w - 40)
            self.add_hit(r, (lambda k=i: self._choose(k)))
            y += row_h + 6
        hx = box.right - 24
        for btn, label in (("B", "Anuluj"), ("A", "Wybierz")):
            lr = gfx.text(surf, label, (hx, box.bottom - 30), 17, gfx.DIM, anchor="midright")
            gr = gfx.button_glyph(surf, btn, (lr.left - 20, box.bottom - 30), 26)
            self.add_hit(gr.union(lr).inflate(10, 12),
                         (lambda b=btn: self.handle_action(inp.A if b == "A" else inp.B)))
            hx = gr.left - 22


def message(app, title: str, text: str, then=None) -> None:
    app.push(MenuDialog(app, title, [("OK", then)], message=text))


def confirm(app, title: str, text: str, on_yes, yes: str = "Tak", no: str = "Nie") -> None:
    app.push(MenuDialog(app, title, [(yes, on_yes), (no, None)], message=text, selected=1))


# ================================================================ on-screen keyboard
_ROWS = [
    ("1234567890-=", "!@#$%^&*()_+"),
    ("qwertyuiop[]", "QWERTYUIOP{}"),
    ("asdfghjkl;'/", "ASDFGHJKL:\"?"),
    ("zxcvbnm,.~\\|", "ZXCVBNM<>`ąę"),
]
_SPECIAL = [("Shift", "shift", 2), ("Spacja", "space", 4), ("Usuń", "back", 2),
            ("Wklej", "paste", 2), ("Gotowe", "done", 2)]


def read_clipboard() -> str:
    try:
        if not pygame.scrap.get_init():
            pygame.scrap.init()
        get_text = getattr(pygame.scrap, "get_text", None)
        if get_text:
            t = get_text()
            if t:
                return t
        raw = pygame.scrap.get("text/plain;charset=utf-8") or pygame.scrap.get(pygame.SCRAP_TEXT)
        if raw:
            return raw.decode("utf-8", "ignore").rstrip("\x00")
    except Exception:  # noqa: BLE001
        pass
    for cmd in (["wl-paste", "-n"], ["xclip", "-selection", "clipboard", "-o"], ["xsel", "-ob"]):
        if shutil.which(cmd[0]):
            try:
                return subprocess.run(cmd, capture_output=True, timeout=2,
                                      env=config.clean_env()).stdout.decode("utf-8", "ignore")
            except Exception:  # noqa: BLE001
                continue
    return ""


class KeyboardDialog(Screen):
    """Gamepad-friendly on-screen keyboard. Physical keyboard and Steam's OSK also work."""
    overlay = True

    def __init__(self, app, title: str, initial: str, on_done, secret: bool = False,
                 placeholder: str = "", max_len: int = 512, help_text: str = ""):
        super().__init__(app)
        self.title = title
        self.value = initial or ""
        self.on_done = on_done
        self.secret = secret
        self.reveal = False
        self.placeholder = placeholder
        self.help_text = help_text
        self.max_len = max_len
        self.shift = False
        self.row, self.col = 1, 0
        self.keys = self._layout()

    def _layout(self):
        rows = []
        for lower, upper in _ROWS:
            rows.append([(lower[i], upper[i], 1) for i in range(len(lower))])
        rows.append([(label, val, span) for label, val, span in _SPECIAL])
        return rows

    def on_enter(self) -> None:
        self.app.inputs.text_mode = True
        try:
            pygame.key.start_text_input()
        except Exception:  # noqa: BLE001
            pass

    def close(self) -> None:
        self.app.inputs.text_mode = False
        try:
            pygame.key.stop_text_input()
        except Exception:  # noqa: BLE001
            pass
        super().close()

    def hints(self):
        return [("A", "Wpisz"), ("X", "Usuń"), ("Y", "Spacja"), ("LB", "Shift"), ("MENU", "Gotowe"),
                ("B", "Anuluj")]

    def _span_start(self, row: int, idx: int) -> int:
        return sum(k[2] for k in self.keys[row][:idx])

    def _move_vertical(self, d: int) -> None:
        center = self._span_start(self.row, self.col) + self.keys[self.row][self.col][2] / 2
        self.row = (self.row + d) % len(self.keys)
        pos = 0
        for i, k in enumerate(self.keys[self.row]):
            if pos <= center < pos + k[2] or i == len(self.keys[self.row]) - 1:
                self.col = i
                break
            pos += k[2]

    def _press(self, row: int, col: int) -> None:
        lower, upper, span = self.keys[row][col]
        if row == len(self.keys) - 1:
            if upper == "shift":
                self.shift = not self.shift
            elif upper == "space":
                self._insert(" ")
            elif upper == "back":
                self.value = self.value[:-1]
            elif upper == "paste":
                clip = read_clipboard().strip()
                if clip:
                    self._insert(clip)
                else:
                    self.app.toast("Schowek jest pusty", "warn")
            elif upper == "done":
                self._finish()
            return
        self._insert(upper if self.shift else lower)
        if self.shift and lower.isalpha():
            self.shift = False

    def _insert(self, s: str) -> None:
        self.value = (self.value + s)[: self.max_len]

    def _finish(self) -> None:
        self.close()
        self.on_done(self.value)

    def handle_action(self, a: str) -> None:
        if a == inp.UP:
            self._move_vertical(-1)
        elif a == inp.DOWN:
            self._move_vertical(1)
        elif a == inp.LEFT:
            self.col = (self.col - 1) % len(self.keys[self.row])
        elif a == inp.RIGHT:
            self.col = (self.col + 1) % len(self.keys[self.row])
        elif a == inp.A:
            self._press(self.row, self.col)
        elif a == inp.X:
            self.value = self.value[:-1]
        elif a == inp.Y:
            self._insert(" ")
        elif a in (inp.LB, inp.RB):
            self.shift = not self.shift
        elif a == inp.START:
            self._finish()
        elif a == inp.SELECT:
            self.reveal = not self.reveal
        elif a == inp.B:
            self.close()

    def handle_text(self, text: str) -> None:
        self._insert(text)

    def handle_key(self, ev) -> None:
        if ev.key == pygame.K_BACKSPACE:
            self.value = self.value[:-1]
        elif ev.key == pygame.K_v and (ev.mod & pygame.KMOD_CTRL):
            self._insert(read_clipboard().strip())

    def draw(self, surf) -> None:
        gfx.alpha_fill(surf, (0, 0, 0), (0, 0, W, H), 190)
        box = pygame.Rect(60, 70, W - 120, H - 140)
        gfx.rrect(surf, gfx.PANEL, box, 18)
        gfx.text(surf, self.title, (box.x + 32, box.y + 22), 26, bold=True)
        if self.help_text:
            gfx.text(surf, self.help_text, (box.x + 32, box.y + 58), 16, gfx.DIM, max_w=box.w - 64)
        field = pygame.Rect(box.x + 32, box.y + 86, box.w - 64, 58)
        gfx.rrect(surf, gfx.BG, field, 10)
        gfx.rrect(surf, gfx.ACCENT, field, 10, width=2)
        shown = self.value
        if self.secret and not self.reveal and shown:
            shown = "•" * max(0, len(shown) - 4) + shown[-4:]
        if shown:
            img_text = shown
            while gfx.text_size(img_text, 24)[0] > field.w - 40 and len(img_text) > 1:
                img_text = img_text[1:]
            r = gfx.text(surf, img_text, (field.x + 18, field.centery), 24, gfx.TEXT, anchor="midleft")
            cx = r.right + 3
        else:
            gfx.text(surf, self.placeholder, (field.x + 18, field.centery), 22, gfx.FAINT, anchor="midleft")
            cx = field.x + 18
        if int(self.t * 2) % 2 == 0:
            pygame.draw.line(surf, gfx.ACCENT, (cx, field.y + 14), (cx, field.bottom - 14), 2)

        unit_w = (box.w - 64 - 11 * 8) / 12
        key_h = 62
        y = field.bottom + 26
        for ri, row in enumerate(self.keys):
            x = box.x + 32
            for ci, (lower, upper, span) in enumerate(row):
                w = unit_w * span + 8 * (span - 1)
                r = pygame.Rect(int(x), y, int(w), key_h)
                focused = ri == self.row and ci == self.col
                special = ri == len(self.keys) - 1
                active = special and upper == "shift" and self.shift
                col = gfx.ACCENT_DIM if active else (gfx.PANEL_HI if focused else gfx.BG2)
                gfx.rrect(surf, col, r, 10)
                if focused:
                    gfx.focus_ring(surf, r, self.t, 10)
                label = lower if special else (upper if self.shift else lower)
                gfx.text(surf, label, r.center, 24 if not special else 20, gfx.TEXT,
                         bold=not special, anchor="center")
                self.add_hit(r, (lambda a=ri, b=ci: (setattr(self, "row", a), setattr(self, "col", b),
                                                     self._press(a, b))))
                x += w + 8
            y += key_h + 10

        hx = box.right - 28
        for btn, label in reversed(self.hints()):
            lr = gfx.text(surf, label, (hx, box.bottom - 30), 17, gfx.DIM, anchor="midright")
            gw = 26 if btn in gfx.BTN_COLORS else max(36, gfx.text_size(btn, 13, True)[0] + 16)
            gr = gfx.button_glyph(surf, btn, (lr.left - 10 - gw // 2, box.bottom - 30), 26)
            self.add_hit(gr.union(lr).inflate(10, 12),
                         (lambda b=btn: self.handle_action(_GLYPH_ACTION.get(b, b))))
            hx = gr.left - 22
        if self.secret:
            gfx.button_glyph(surf, "VIEW", (box.x + 52, box.bottom - 30), 26)
            r = gfx.text(surf, "Pokaż/ukryj", (box.x + 90, box.bottom - 30), 17, gfx.DIM, anchor="midleft")
            self.add_hit(r.inflate(80, 14).move(-40, 0), lambda: self.handle_action(inp.SELECT))
