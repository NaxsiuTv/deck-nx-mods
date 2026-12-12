"""Screen base class (header with touch Back button, slim footer, kinetic scrolling), dialogs, on-screen keyboard."""
from __future__ import annotations

import math
import shutil
import subprocess
import time

import pygame

from .. import config
from . import gfx
from . import input as inp
from .gfx import W, H, HEADER_H, FOOTER_H

TAP_SLOP = 14
MAX_FOOTER_HINTS = 3


class Screen:
    overlay = False

    def __init__(self, app):
        self.app = app
        self.hits: list[tuple[pygame.Rect, object]] = []
        self._down_pos = None
        self._dragging = False
        self._last_pos = None
        self._vel = 0.0
        self._fling = 0.0
        self._last_t = 0.0
        self.t = 0.0

    # ------------------------------------------------------------ lifecycle
    def on_enter(self) -> None: ...
    def on_resume(self) -> None: ...
    def update(self, dt: float) -> None: ...
    def draw(self, surf) -> None: ...
    def handle_action(self, action: str) -> None: ...
    def handle_text(self, text: str) -> None: ...
    def handle_key(self, ev) -> None: ...
    def on_drag(self, dx: float, dy: float) -> None: ...

    def hints(self) -> list[tuple[str, str]]:
        return [("A", "Select"), ("B", "Back")]

    def close(self) -> None:
        self.app.pop(self)

    def go_back(self) -> None:
        """What the on-screen Back button does (same as pressing B)."""
        self.handle_action(inp.B)

    # ------------------------------------------------------------- pointer
    def add_hit(self, rect, fn) -> None:
        self.hits.append((pygame.Rect(rect), fn))

    def pointer_down(self, pos) -> None:
        self._down_pos = self._last_pos = pos
        self._dragging = False
        self._fling = 0.0
        self._vel = 0.0
        self._last_t = time.time()

    def pointer_move(self, pos) -> None:
        if self._down_pos is None:
            return
        if not self._dragging and (abs(pos[0] - self._down_pos[0]) > TAP_SLOP or
                                   abs(pos[1] - self._down_pos[1]) > TAP_SLOP):
            self._dragging = True
        if self._dragging:
            sp = getattr(self.app.settings, "touch_speed", 1.0)
            dx, dy = (pos[0] - self._last_pos[0]) * sp, (pos[1] - self._last_pos[1]) * sp
            self.on_drag(dx, dy)
            now = time.time()
            dt = max(1e-3, now - self._last_t)
            self._vel = 0.6 * self._vel + 0.4 * (dy / dt)
            self._last_t = now
        self._last_pos = pos

    def pointer_up(self, pos) -> None:
        if self._down_pos is not None:
            if not self._dragging:
                self.on_tap(pos)
            elif abs(self._vel) > 250 and time.time() - self._last_t < 0.09:
                self._fling = max(-3500.0, min(3500.0, self._vel))
        self._down_pos = None
        self._dragging = False

    def fling_update(self, dt: float) -> None:
        """Kinetic scrolling after a finger flick."""
        if abs(self._fling) > 30:
            self.on_drag(0, self._fling * dt)
            self._fling *= math.exp(-3.5 * dt)
        else:
            self._fling = 0.0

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

    def draw_header(self, surf, title: str, subtitle: str = "", right: str = "",
                    back_label: str = "<- Back") -> None:
        gfx.rrect(surf, gfx.BG2, (0, 0, W, HEADER_H), 0)
        gfx.line(surf, gfx.LINE, (0, HEADER_H - 1), (W, HEADER_H - 1))
        back = pygame.Rect(16, (HEADER_H - gfx.BTN_H) // 2, 132 if back_label != "<- Back" else 118, gfx.BTN_H)
        gfx.rrect(surf, gfx.PANEL_HI, back, 12)
        gfx.rrect(surf, gfx.LINE, back, 12, width=1)
        gfx.text(surf, back_label, back.center, 20, gfx.TEXT, bold=True, anchor="center")
        self.add_hit(back.inflate(8, 8), self.go_back)
        x = back.right + 20
        if subtitle:
            gfx.text(surf, title, (x, 8), 28, gfx.TEXT, bold=True, max_w=W - x - 440)
            gfx.text(surf, subtitle, (x, 46), 16, gfx.DIM, max_w=W - x - 440)
        else:
            gfx.text(surf, title, (x, HEADER_H // 2), 28, gfx.TEXT, bold=True, anchor="midleft", max_w=W - x - 440)
        if right:
            gfx.text(surf, right, (W - 28, HEADER_H // 2), 18, gfx.DIM, anchor="midright", max_w=400)

    def footer_hints(self) -> list[tuple[str, str]]:
        return self.hints()[:MAX_FOOTER_HINTS]

    def draw_footer(self, surf) -> None:
        y = H - FOOTER_H
        gfx.rrect(surf, gfx.BG2, (0, y, W, FOOTER_H), 0)
        gfx.line(surf, gfx.LINE, (0, y), (W, y))
        cy = y + FOOTER_H // 2
        hints = self.footer_hints() if getattr(self.app.settings, "show_hints", True) else []
        pills = []
        total = 0
        for btn, label in hints:
            gw = 30 if btn in gfx.BTN_COLORS else max(44, gfx.text_size(btn, 15, True)[0] + 20)
            pw = 14 + gw + 10 + gfx.text_size(label, 19, True)[0] + 18
            pills.append((btn, label, gw, pw))
            total += pw + 12
        status = self.app.status_line()
        room = W - 48 - total - 24
        if status and room > 140:
            gfx.text(surf, status, (24, cy), 17, gfx.DIM, anchor="midleft", max_w=room)
        x = W - 24
        for btn, label, gw, pw in reversed(pills):
            r = pygame.Rect(x - pw, cy - gfx.BTN_H // 2, pw, gfx.BTN_H)
            gfx.rrect(surf, gfx.PANEL, r, 12)
            gfx.rrect(surf, gfx.LINE, r, 12, width=1)
            gfx.button_glyph(surf, btn, (r.x + 14 + gw // 2, cy), 30)
            gfx.text(surf, label, (r.x + 14 + gw + 10, cy), 19, gfx.TEXT, bold=True, anchor="midleft")
            self.add_hit(r, (lambda b=btn: self.handle_action(_GLYPH_ACTION.get(b, b))))
            x = r.x - 12


_GLYPH_ACTION = {"A": inp.A, "B": inp.B, "X": inp.X, "Y": inp.Y, "LB": inp.LB, "RB": inp.RB,
                 "LB/RB": inp.RB, "START": inp.START,
                 "VIEW": inp.SELECT, "MENU": inp.START}


# ======================================================================= dialogs
class MenuDialog(Screen):
    """Modal list of options. items: [(label, callback|None)] - callback runs after closing."""
    overlay = True

    def __init__(self, app, title: str, items: list, message: str = "", selected: int = 0,
                 on_cancel=None, width: int = 640):
        super().__init__(app)
        self.title = title
        self.items = items
        self.message = message
        self.sel = max(0, min(selected, len(items) - 1))
        self.on_cancel = on_cancel
        self.width = width
        self.scroll = 0

    def hints(self):
        return [("A", "Select"), ("B", "Cancel")]

    def _choose(self, i: int) -> None:
        self.close()
        cb = self.items[i][1]
        if cb:
            cb()

    def cancel(self) -> None:
        self.close()
        if self.on_cancel:
            self.on_cancel()

    def handle_action(self, a: str) -> None:
        if a == inp.UP:
            self.sel = (self.sel - 1) % len(self.items)
        elif a == inp.DOWN:
            self.sel = (self.sel + 1) % len(self.items)
        elif a == inp.A:
            self._choose(self.sel)
        elif a == inp.B:
            self.cancel()

    def draw(self, surf) -> None:
        gfx.alpha_fill(surf, (0, 0, 0), (0, 0, W, H), 185)
        self.add_hit((0, 0, W, H), self.cancel)           # tap outside = cancel
        msg_lines = gfx.wrap(self.message, 19, self.width - 64) if self.message else []
        row_h = 56
        visible = min(len(self.items), 8)
        h = 92 + len(msg_lines) * 26 + (16 if msg_lines else 0) + visible * (row_h + 8) + 28
        h = min(h, H - 40)
        box = pygame.Rect(0, 0, self.width, h)
        box.center = (W // 2, H // 2)
        gfx.card(surf, box, False, 16)
        self.add_hit(box, lambda: None)
        gfx.section_title(surf, self.title, (box.x + 28, box.y + 24), 26, max_w=box.w - 64)
        y = box.y + 76
        for ln in msg_lines:
            gfx.text(surf, ln, (box.x + 32, y), 19, gfx.DIM)
            y += 26
        if msg_lines:
            y += 14
        if self.sel < self.scroll:
            self.scroll = self.sel
        if self.sel >= self.scroll + visible:
            self.scroll = self.sel - visible + 1
        for i in range(self.scroll, min(len(self.items), self.scroll + visible)):
            r = pygame.Rect(box.x + 24, y, box.w - 48 - (14 if len(self.items) > visible else 0), row_h)
            focused = i == self.sel
            primary = focused and (i == 0 or len(self.items) == 1)
            gfx.rrect(surf, gfx.ACCENT if primary else (gfx.PANEL_HI if focused else gfx.BG2), r, 12)
            gfx.rrect(surf, gfx.ACCENT if focused else gfx.LINE, r, 12, width=2 if focused else 1)
            gfx.text(surf, self.items[i][0], (r.x + 22, r.centery), 21, (255, 255, 255) if primary else gfx.TEXT,
                     bold=focused, anchor="midleft", max_w=r.w - 44)
            self.add_hit(r, (lambda k=i: self._choose(k)))
            y += row_h + 8
        if len(self.items) > visible:
            area = pygame.Rect(box.x + 24, box.y + 76, box.w - 48, visible * (row_h + 8))
            gfx.scrollbar(surf, area.move(-8, 0), self.scroll * (row_h + 8), len(self.items) * (row_h + 8),
                          area.h, gap=0)

    def on_drag(self, dx, dy) -> None:
        if abs(dy) > 8 and len(self.items) > 8:
            self.scroll = max(0, min(len(self.items) - 8, self.scroll - (1 if dy > 0 else -1)))


def message(app, title: str, text: str, then=None) -> None:
    app.push(MenuDialog(app, title, [("OK", then)], message=text))


def confirm(app, title: str, text: str, on_yes, yes: str = "Yes", no: str = "No") -> None:
    app.push(MenuDialog(app, title, [(yes, on_yes), (no, None)], message=text, selected=1))


# ================================================================ on-screen keyboard
_ROWS = [
    ("1234567890-=", "!@#$%^&*()_+"),
    ("qwertyuiop[]", "QWERTYUIOP{}"),
    ("asdfghjkl;'/", "ASDFGHJKL:\"?"),
    ("zxcvbnm,.~\\|", "ZXCVBNM<>`^&"),
]
_SPECIAL = [("Shift", "shift", 2), ("Space", "space", 3), ("Delete", "back", 2),
            ("Paste", "paste", 2), ("Done", "done", 3)]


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
    """Gamepad / touch on-screen keyboard. Physical keyboard and Steam's OSK also work."""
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
        return [("A", "Type"), ("MENU", "Done"), ("B", "Cancel")]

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
                    self.app.toast("Clipboard is empty", "warn")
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
        gfx.alpha_fill(surf, (0, 0, 0), (0, 0, W, H), 205)
        box = pygame.Rect(48, 40, W - 96, H - 80)
        gfx.card(surf, box, False, 18)
        back = pygame.Rect(box.x + 20, box.y + 16, 118, gfx.BTN_H)
        gfx.rrect(surf, gfx.PANEL_HI, back, 12)
        gfx.rrect(surf, gfx.LINE, back, 12, width=1)
        gfx.text(surf, "<- Back", back.center, 20, bold=True, anchor="center")
        self.add_hit(back, lambda: self.handle_action(inp.B))
        gfx.section_title(surf, self.title, (back.right + 24, box.y + 22), 26, max_w=box.w - 420)
        if self.secret:
            rv = pygame.Rect(box.right - 20 - 150, box.y + 16, 150, gfx.BTN_H)
            gfx.rrect(surf, gfx.PANEL_HI, rv, 12)
            gfx.rrect(surf, gfx.LINE, rv, 12, width=1)
            gfx.text(surf, "Hide" if self.reveal else "Show", rv.center, 19, bold=True, anchor="center")
            self.add_hit(rv, lambda: setattr(self, "reveal", not self.reveal))
        if self.help_text:
            gfx.text(surf, self.help_text, (box.x + 32, box.y + 80), 16, gfx.DIM, max_w=box.w - 64)
        field = pygame.Rect(box.x + 32, box.y + 108, box.w - 64, 60)
        gfx.rrect(surf, gfx.BG, field, 12)
        gfx.rrect(surf, gfx.ACCENT, field, 12, width=2)
        shown = self.value
        if self.secret and not self.reveal and shown:
            shown = "*" * max(0, len(shown) - 4) + shown[-4:]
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
            gfx.line(surf, gfx.ACCENT, (cx, field.y + 14), (cx, field.bottom - 14), 2)

        unit_w = (box.w - 64 - 11 * 8) / 12
        key_h = 62
        y = field.bottom + 22
        for ri, row in enumerate(self.keys):
            x = box.x + 32
            for ci, (lower, upper, span) in enumerate(row):
                w = unit_w * span + 8 * (span - 1)
                r = pygame.Rect(int(x), y, int(w), key_h)
                focused = ri == self.row and ci == self.col
                special = ri == len(self.keys) - 1
                active = special and upper == "shift" and self.shift
                if special and upper == "done":
                    col = gfx.ACCENT_DIM if focused else gfx.ACCENT
                else:
                    col = gfx.ACCENT_DIM if active else (gfx.PANEL_HI if focused else gfx.BG2)
                gfx.rrect(surf, col, r, 10)
                if not (special and upper == "done"):
                    gfx.rrect(surf, gfx.LINE, r, 10, width=1)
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
            hx = gr.left - 22
