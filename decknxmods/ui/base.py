"""Screen base class (header with touch Back button, slim footer, kinetic scrolling), dialogs, text input (Steam keyboard)."""
from __future__ import annotations

import math
import shutil
import subprocess
import time

import pygame

from .. import config, osk
from . import gfx
from . import input as inp
from .gfx import W, H, HEADER_H, FOOTER_H

WORDMARK_H = 42      # visible height of the home header wordmark (it is never scaled above its source size)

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

    def on_focus_gain(self) -> None:
        """The app window got focus back (for example after Steam's on-screen keyboard closed)."""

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

    def on_stick(self, amount: float) -> None:
        """Right stick: amount is deflection * seconds (positive = down); scrolls like a finger drag."""
        self.on_drag(0, -amount * 1100)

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
                    back_label: str = "<- Back", brand: bool = False) -> None:
        gfx.rrect(surf, gfx.BG2, (0, 0, W, HEADER_H), 0)
        gfx.line(surf, gfx.LINE, (0, HEADER_H - 1), (W, HEADER_H - 1))
        bw = {"<": 64, "<- Back": 118}.get(back_label, 92 if len(back_label) <= 4 else 132)
        back = pygame.Rect(16, (HEADER_H - gfx.BTN_H) // 2, bw, gfx.BTN_H)
        gfx.rrect(surf, gfx.PANEL_HI, back, 12)
        gfx.rrect(surf, gfx.LINE, back, 12, width=1)
        gfx.text(surf, back_label, back.center, 26 if back_label == "<" else 20, gfx.TEXT, bold=True, anchor="center")
        self.add_hit(back.inflate(8, 8), self.go_back)
        x = back.right + 20
        mark = gfx.brand_ink("wordmark.png", WORDMARK_H) if brand else None
        if mark is not None:                                                   # DECKNXMODS neon wordmark, centred
            surf.blit(mark, mark.get_rect(center=(W // 2, HEADER_H // 2)))
        elif subtitle:
            gfx.text(surf, title, (x, 8), 28, gfx.TEXT, bold=True, max_w=W - x - 440)
            gfx.text(surf, subtitle, (x, 46), 16, gfx.DIM, max_w=W - x - 440)
        else:
            gfx.text(surf, title, (x, HEADER_H // 2), 28, gfx.TEXT, bold=True, anchor="midleft", max_w=W - x - 440)
        if right:
            gfx.text(surf, right, (W - 28, HEADER_H // 2), 18, gfx.DIM, anchor="midright", max_w=400)

    def footer_hints(self) -> list[tuple[str, str]]:
        return self.hints()[:MAX_FOOTER_HINTS]

    @staticmethod
    def footer_layout(hints, width: int = W):
        """[(btn, label, glyph_w, pill_w, font, pad, gap)] and total width; shrinks the pills until they fit.

        Pill = pad + glyph + gap + label ink + pad, so the label is centred between glyph and edge.
        """
        for fs, k in ((19, 1.0), (17, 0.7), (15, 0.5)):
            pills, total = [], 0
            pad, gap = int(round(14 * k)), int(round(10 * k))
            for btn, label in hints:
                gw = 30 if btn in gfx.BTN_COLORS else max(44, gfx.text_size(btn, 15, True)[0] + 20)
                pw = pad + gw + gap + gfx.ink_size(label, fs, True)[0] + pad
                pills.append((btn, label, gw, pw, fs, pad, gap))
                total += pw + 12
            if total <= width - 48:
                break
        return pills, total

    def draw_footer(self, surf) -> None:
        y = H - FOOTER_H
        gfx.rrect(surf, gfx.BG2, (0, y, W, FOOTER_H), 0)
        gfx.line(surf, gfx.LINE, (0, y), (W, y))
        cy = y + FOOTER_H // 2
        hints = self.footer_hints() if getattr(self.app.settings, "show_hints", True) else []
        pills, total = self.footer_layout(hints)
        status = self.app.status_line()
        room = W - 48 - total - 24
        if status and room > 140:
            gfx.text(surf, status, (24, cy), 17, gfx.DIM, anchor="midleft", max_w=room)
        x = W - 24
        for btn, label, gw, pw, fs, pad, gap in reversed(pills):
            r = pygame.Rect(x - pw, cy - gfx.BTN_H // 2, pw, gfx.BTN_H)
            gfx.rrect(surf, gfx.PANEL, r, 12)
            gfx.rrect(surf, gfx.LINE, r, 12, width=1)
            gfx.button_glyph(surf, btn, (r.x + pad + gw // 2, cy), 30)
            gfx.text_ink(surf, label, (r.x + pad + gw + gap, cy), fs, gfx.TEXT, bold=True, anchor="midleft")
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

    VISIBLE = 8

    def _scroll_by(self, rows: int) -> None:
        """Pointer / wheel scrolling: move the window and keep the highlight inside it."""
        top = max(0, len(self.items) - self.VISIBLE)
        self.scroll = max(0, min(top, self.scroll + rows))
        self.sel = max(self.scroll, min(self.scroll + self.VISIBLE - 1, self.sel))

    def handle_action(self, a: str) -> None:
        if a == inp.UP:
            self.sel = (self.sel - 1) % len(self.items)
        elif a == inp.DOWN:
            self.sel = (self.sel + 1) % len(self.items)
        elif a in (inp.LB, inp.PGUP):
            self._scroll_by(-self.VISIBLE)
        elif a in (inp.RB, inp.PGDN):
            self._scroll_by(self.VISIBLE)
        elif a == inp.A:
            self._choose(self.sel)
        elif a == inp.B:
            self.cancel()

    def draw(self, surf) -> None:
        gfx.alpha_fill(surf, (0, 0, 0), (0, 0, W, H), 185)
        self.add_hit((0, 0, W, H), self.cancel)           # tap outside = cancel
        msg_lines = gfx.wrap(self.message, 19, self.width - 64) if self.message else []
        row_h = 56
        visible = min(len(self.items), self.VISIBLE)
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
        if len(self.items) <= self.VISIBLE:
            return
        self._acc = getattr(self, "_acc", 0.0) - dy          # pixels -> rows (wheel gives 70 per notch)
        rows = int(self._acc / 64)
        if rows:
            self._acc -= rows * 64
            self._scroll_by(rows)


def message(app, title: str, text: str, then=None) -> None:
    app.push(MenuDialog(app, title, [("OK", then)], message=text))


def confirm(app, title: str, text: str, on_yes, yes: str = "Yes", no: str = "No") -> None:
    app.push(MenuDialog(app, title, [(yes, on_yes), (no, None)], message=text, selected=1))


# ================================================================ text input (Steam keyboard)
def write_clipboard(text: str) -> bool:
    """Copy text to the system clipboard (pygame scrap first, then wl-copy / xclip / xsel)."""
    try:
        if not pygame.scrap.get_init():
            pygame.scrap.init()
        put = getattr(pygame.scrap, "put_text", None)
        if put:
            put(text)
            return True
    except Exception:  # noqa: BLE001
        pass
    for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "-ib"]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text.encode("utf-8"), timeout=3, env=config.clean_env(), check=True)
                return True
            except Exception:  # noqa: BLE001
                continue
    return False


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




class TextInputDialog(Screen):
    """Text entry that uses Steam's native keyboard in Gaming Mode and the physical keyboard elsewhere.

    The dialog only shows the field and a few buttons at the top of the screen, so Steam's keyboard
    (which covers the lower half) never hides it. Typed text arrives as `TEXTINPUT` / `KEYDOWN`.
    """
    overlay = True
    BUTTONS = ("keyboard", "paste", "clear", "done")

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
        self.focus = 3                              # "done"
        self._auto_open = osk.gaming_mode()
        self._field = pygame.Rect(0, 0, 1, 1)
        self.buttons = [b for b in self.BUTTONS if b != "keyboard" or osk.available()]
        self._btn_rects: list[tuple[pygame.Rect, str, int]] = []
        self._eat_up = False

    # Touch while Steam's keyboard is open: the release event can be swallowed by the overlay, so the
    # buttons act on finger-down (and the text field never blocks them).
    def pointer_down(self, pos) -> None:
        for r, name, k in self._btn_rects:
            if r.collidepoint(pos):
                self.focus = k
                self._eat_up = True
                self._down_pos = None
                self._activate(name)
                return
        self._eat_up = False
        super().pointer_down(pos)

    def pointer_up(self, pos) -> None:
        if self._eat_up:
            self._eat_up = False
            return
        super().pointer_up(pos)

    def on_focus_gain(self) -> None:
        """Steam's keyboard closed: the controller drives the buttons again, text input stays armed."""
        self.focus = len(self.buttons) - 1
        self._eat_up = False
        try:
            pygame.key.start_text_input()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------ lifecycle
    def on_enter(self) -> None:
        self.app.inputs.text_mode = True
        try:
            pygame.key.start_text_input()
            pygame.key.set_repeat(380, 35)            # holding Backspace keeps deleting
        except Exception:  # noqa: BLE001
            pass

    def close(self) -> None:
        self.app.inputs.text_mode = False
        try:
            pygame.key.stop_text_input()
            pygame.key.set_repeat(0)
        except Exception:  # noqa: BLE001
            pass
        if osk.gaming_mode():
            osk.close_keyboard()
        super().close()

    def hints(self):
        return [("A", "Keyboard"), ("MENU", "Done"), ("B", "Cancel")]

    # -------------------------------------------------------------- actions
    def open_keyboard(self) -> None:
        if osk.gaming_mode() or osk.available():
            if not osk.open_keyboard():
                self.app.toast("Could not open the Steam keyboard", "warn")

    def _insert(self, s: str) -> None:
        self.value = (self.value + s)[: self.max_len]

    def _finish(self) -> None:
        self.close()
        self.on_done(self.value)

    def _activate(self, name: str) -> None:
        if name == "keyboard":
            self.open_keyboard()
        elif name == "paste":
            clip = read_clipboard().strip()
            if clip:
                self._insert(clip)
            else:
                self.app.toast("Clipboard is empty", "warn")
        elif name == "clear":
            self.value = ""
        elif name == "done":
            self._finish()

    def handle_action(self, a: str) -> None:
        if a == inp.LEFT:
            self.focus = (self.focus - 1) % len(self.buttons)
        elif a == inp.RIGHT:
            self.focus = (self.focus + 1) % len(self.buttons)
        elif a == inp.A:
            self._activate(self.buttons[self.focus])
        elif a == inp.X:
            self.value = self.value[:-1]
        elif a == inp.Y:
            self.open_keyboard()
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
        elif ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._finish()
        elif ev.key == pygame.K_ESCAPE:
            self.close()
        elif ev.key == pygame.K_v and (ev.mod & pygame.KMOD_CTRL):
            self._insert(read_clipboard().strip())

    def update(self, dt: float) -> None:
        if self._auto_open and self.t > 0.35:         # let the dialog appear first, then raise Steam's keyboard
            self._auto_open = False
            self.open_keyboard()

    # ----------------------------------------------------------------- draw
    def _button(self, surf, rect, label, focused, primary=False) -> None:
        gfx.rrect(surf, (gfx.ACCENT_DIM if focused else gfx.ACCENT) if primary
                  else (gfx.PANEL_HI if focused else gfx.BG2), rect, 12)
        if not primary:
            gfx.rrect(surf, gfx.LINE, rect, 12, width=1)
        if focused:
            gfx.focus_ring(surf, rect, self.t, 12)
        gfx.text(surf, label, rect.center, 20, gfx.TEXT, bold=True, anchor="center")

    def draw(self, surf) -> None:
        gfx.alpha_fill(surf, (0, 0, 0), (0, 0, W, H), 190)
        box = pygame.Rect(48, 36, W - 96, 330)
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
        hint = self.help_text or ("Type with the Steam keyboard, or use a physical keyboard."
                                  if osk.gaming_mode() else "Type with your keyboard, or paste.")
        gfx.text(surf, hint, (box.x + 32, box.y + 84), 17, gfx.DIM, max_w=box.w - 64)
        field = pygame.Rect(box.x + 32, box.y + 118, box.w - 64, 64)
        self._field = field
        gfx.rrect(surf, gfx.BG, field, 12)
        gfx.rrect(surf, gfx.ACCENT, field, 12, width=2)
        self.add_hit(field, self.open_keyboard)             # tapping the field raises Steam's keyboard
        if self.value:                                      # one-tap clear inside the field
            xr = pygame.Rect(field.right - 52, field.centery - 20, 40, 40)
            gfx.circle(surf, gfx.PANEL_HI, xr.center, 17)
            gfx.text(surf, "x", xr.center, 22, gfx.TEXT, bold=True, anchor="center")
            self.add_hit(xr.inflate(10, 10), lambda: setattr(self, "value", ""))
        try:
            pygame.key.set_text_input_rect(gfx.R(field))    # hint for the system keyboard placement
        except Exception:  # noqa: BLE001
            pass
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

        labels = {"keyboard": "Steam keyboard", "paste": "Paste", "clear": "Clear", "done": "Done"}
        n = len(self.buttons)
        self._btn_rects = []
        gap = 14
        bw = (box.w - 64 - gap * (n - 1)) // n
        for i, name in enumerate(self.buttons):
            r = pygame.Rect(box.x + 32 + i * (bw + gap), field.bottom + 24, bw, 56)
            self._btn_rects.append((r.inflate(0, 16), name, i))
            self._button(surf, r, labels[name], i == self.focus, primary=(name == "done"))
            self.add_hit(r, (lambda nm=name, k=i: (setattr(self, "focus", k), self._activate(nm))))
        hx = box.right - 28
        for btn, label in reversed(self.hints()):
            lr = gfx.text(surf, label, (hx, box.bottom - 26), 17, gfx.DIM, anchor="midright")
            gw = 26 if btn in gfx.BTN_COLORS else max(36, gfx.text_size(btn, 13, True)[0] + 16)
            gr = gfx.button_glyph(surf, btn, (lr.left - 10 - gw // 2, box.bottom - 26), 26)
            hx = gr.left - 22


KeyboardDialog = TextInputDialog       # older call sites
