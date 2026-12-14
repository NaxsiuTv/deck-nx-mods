"""Theme, resolution-independent drawing helpers, fonts, text cache and an async image cache.

All layout code works in a fixed *logical* 1280x800 space.  Every helper in this module converts
logical coordinates to physical pixels with ``SCALE`` (window width / 1280) and renders fonts and
shapes directly at the native resolution, so nothing is ever stretched.
"""
from __future__ import annotations

import hashlib
import io
import math
import os
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import pygame

from .. import config

W, H = 1280, 800          # logical layout size (Steam Deck native); SCALE maps it to the real window
HEADER_H = 76
FOOTER_H = 64
BTN_H = 48                # minimum touch target height
SCALE = 1.0

# ---- Theme: black / graphite with a magenta accent
BG = (13, 15, 18)             # #0d0f12
BG2 = (17, 19, 23)            # header / footer
PANEL = (24, 27, 32)          # #181b20 cards
PANEL_HI = (33, 37, 44)       # focused / hovered card
LINE = (42, 47, 56)           # #2a2f38 subtle border
ACCENT = (217, 38, 169)       # #d926a9
ACCENT_DIM = (176, 28, 136)   # #b01c88 hover / active
ACCENT_SOFT = (74, 24, 66)    # tinted background for selected rows
TEXT = (232, 234, 238)
DIM = (150, 156, 168)
FAINT = (96, 102, 114)
OK = (84, 190, 110)
WARN = (240, 173, 78)
ERR = (226, 84, 76)
GLYPH_FILL = (255, 255, 255)      # SteamOS Gaming Mode glyphs: pure white with dark cut-out letters
GLYPH_INK = (15, 23, 42)          # #0F172A
GLYPH_SS = 4                      # glyphs are drawn at 4x and smooth-scaled down
BTN_COLORS = {"A": GLYPH_FILL, "B": GLYPH_FILL, "X": GLYPH_FILL, "Y": GLYPH_FILL}   # round face buttons


def set_scale(s: float) -> None:
    global SCALE
    s = max(0.4, float(s))
    if abs(s - SCALE) > 1e-6:
        SCALE = s
        _fonts.clear()
        _text_cache.items.clear()
        _glyph_cache.clear()


def S(v: float) -> int:
    return int(round(v * SCALE))


def R(rect) -> pygame.Rect:
    """Logical rect -> physical rect (edges are rounded, so neighbours never leave gaps)."""
    r = pygame.Rect(rect)
    x0, y0 = round(r.x * SCALE), round(r.y * SCALE)
    x1, y1 = round(r.right * SCALE), round(r.bottom * SCALE)
    return pygame.Rect(x0, y0, max(0, x1 - x0), max(0, y1 - y0))


def P(pos) -> tuple[int, int]:
    return int(round(pos[0] * SCALE)), int(round(pos[1] * SCALE))


def to_logical(pos) -> tuple[int, int]:
    return int(pos[0] / SCALE), int(pos[1] / SCALE)


_FONT_CANDIDATES = "notosans,notosansdisplay,dejavusans,liberationsans,freesans,arial,segoeui"
_fonts: dict[tuple[int, bool], pygame.font.Font] = {}


def font(size: int, bold: bool = False) -> pygame.font.Font:
    key = (size, bold)
    f = _fonts.get(key)
    if f is None:
        px = max(6, S(size))
        bundled = config.data_path("fonts", "NotoSans-Bold.ttf" if bold else "NotoSans-Regular.ttf")
        path = bundled if os.path.isfile(bundled) else None
        if path is None:
            try:
                path = pygame.font.match_font(_FONT_CANDIDATES, bold=bold)
            except Exception:  # noqa: BLE001 - fontconfig quirks
                path = None
        try:
            f = pygame.font.Font(path, px)
        except Exception:  # noqa: BLE001
            f = pygame.font.Font(None, px)
        if bold and path is None:
            f.set_bold(True)
        _fonts[key] = f
    return f


# Characters that have no width (or draw as a "missing glyph" box) - pygame raises "Text has zero width" for a string
# made only of them, which used to abort the whole frame. Mod descriptions from Nexus contain them now and then.
_INVISIBLE = {ord(c): None for c in
              "\u200b\u200c\u200d\u200e\u200f\u2060\u2061\u2062\u2063\u2064\ufeff\u00ad\u034f\u180e\u202a\u202b\u202c"
              "\u202d\u202e\u2066\u2067\u2068\u2069\r\n\t\x00\x0b\x0c\ufffc"}


def printable(s) -> str:
    """``s`` without zero-width / control characters (never raises, accepts None and non-str)."""
    return ("" if s is None else str(s)).translate(_INVISIBLE)


def safe_render(f, s, color) -> pygame.Surface:
    """font.render that cannot fail the frame: empty, whitespace-only and zero-width strings give a blank surface."""
    clean = printable(s)
    try:
        if clean:
            return f.render(clean, True, color)
    except pygame.error:
        pass
    blank = pygame.Surface((max(1, f.size(clean)[0] if clean else 1), max(1, f.get_height())), pygame.SRCALPHA)
    return blank


class _TextCache:
    def __init__(self, limit: int = 1500):
        self.limit = limit
        self.items: OrderedDict = OrderedDict()

    def get(self, text: str, size: int, color, bold: bool) -> pygame.Surface:
        key = (text, size, tuple(color), bold)
        s = self.items.get(key)
        if s is not None:
            self.items.move_to_end(key)
            return s
        s = safe_render(font(size, bold), text, color)
        self.items[key] = s
        if len(self.items) > self.limit:
            self.items.popitem(last=False)
        return s


_text_cache = _TextCache()


def _lw(f, s: str) -> float:
    """Logical width of ``s`` in font ``f``."""
    return f.size(s)[0] / SCALE


def text(surf, s: str, pos, size: int = 20, color=TEXT, bold: bool = False, anchor: str = "topleft",
         max_w: int | None = None) -> pygame.Rect:
    """Draw text; returns the logical rect it covers."""
    if max_w is not None:
        s = ellipsize(s, size, max_w, bold)
    img = _text_cache.get(s, size, color, bold)
    r = img.get_rect(**{anchor: P(pos)})
    surf.blit(img, r)
    return pygame.Rect(int(r.x / SCALE), int(r.y / SCALE), math.ceil(r.w / SCALE), math.ceil(r.h / SCALE))


def text_size(s: str, size: int, bold: bool = False) -> tuple[int, int]:
    w, h = font(size, bold).size(printable(s))
    return math.ceil(w / SCALE), math.ceil(h / SCALE)


def ellipsize(s: str, size: int, max_w: int, bold: bool = False) -> str:
    s = printable(s)
    f = font(size, bold)
    if _lw(f, s) <= max_w:
        return s
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _lw(f, s[:mid] + "...") <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return s[:lo].rstrip() + "..."


def printable_keep_newlines(s) -> str:
    """printable() but keeping line breaks (\\n); \\r is dropped, tabs become spaces."""
    s = ("" if s is None else str(s)).replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    return "\n".join(printable(p) for p in s.split("\n"))


def wrap(s: str, size: int, max_w: int, bold: bool = False, max_lines: int | None = None) -> list[str]:
    f = font(size, bold)
    lines: list[str] = []
    for para in printable_keep_newlines(s).split("\n"):
        if not para.strip():
            lines.append("")
            continue
        cur = ""
        for word in para.split(" "):
            cand = word if not cur else cur + " " + word
            if _lw(f, cand) <= max_w:
                cur = cand
                continue
            if cur:
                lines.append(cur)
            while _lw(f, word) > max_w and len(word) > 1:  # very long tokens (URLs)
                cut = len(word)
                while cut > 1 and _lw(f, word[:cut]) > max_w:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            cur = word
        lines.append(cur)
    if max_lines is not None and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = ellipsize(lines[-1] + " ...", size, max_w, bold)
    return lines


# --------------------------------------------------------------------- shapes
def rrect(surf, color, rect, radius: int = 10, width: int = 0) -> None:
    pygame.draw.rect(surf, color, R(rect), width=(max(1, S(width)) if width else 0), border_radius=S(radius))


def card(surf, rect, focused: bool = False, radius: int = 12) -> None:
    """Dark card with a subtle border; magenta border when focused."""
    rrect(surf, PANEL_HI if focused else PANEL, rect, radius)
    rrect(surf, ACCENT if focused else LINE, rect, radius, width=2 if focused else 1)


def line(surf, color, p1, p2, width: int = 1) -> None:
    pygame.draw.line(surf, color, P(p1), P(p2), max(1, S(width)))


def circle(surf, color, center, radius: int, width: int = 0) -> None:
    pygame.draw.circle(surf, color, P(center), max(1, S(radius)), max(1, S(width)) if width else 0)


def polygon(surf, color, points) -> None:
    pygame.draw.polygon(surf, color, [P(p) for p in points])


def focus_ring(surf, rect, t: float, radius: int = 12) -> None:
    pulse = 0.5 + 0.5 * math.sin(t * 5)
    col = tuple(int(ACCENT[i] * (0.8 + 0.2 * pulse)) for i in range(3))
    r = pygame.Rect(rect).inflate(8, 8)
    pygame.draw.rect(surf, col, R(r), width=max(2, S(3)), border_radius=S(radius + 4))


def alpha_fill(surf, color, rect, alpha: int, radius: int = 0) -> None:
    r = R(rect)
    if r.w <= 0 or r.h <= 0:
        return
    tmp = pygame.Surface(r.size, pygame.SRCALPHA)
    pygame.draw.rect(tmp, (*color[:3], alpha), tmp.get_rect(), border_radius=S(radius))
    surf.blit(tmp, r.topleft)


def section_title(surf, label: str, pos, size: int = 22, max_w: int | None = None) -> pygame.Rect:
    """Magenta vertical marker + bold heading."""
    x, y = pos
    th = text_size(label, size, True)[1]
    rrect(surf, ACCENT, (x, y + 2, 5, th - 4), 2)
    return text(surf, label, (x + 16, y), size, TEXT, bold=True, max_w=max_w)


def button(surf, rect, label: str, t: float = 0.0, primary: bool = False, focused: bool = False,
           size: int = 20, enabled: bool = True) -> None:
    r = pygame.Rect(rect)
    if primary:
        fill = ACCENT_DIM if focused else ACCENT
        rrect(surf, fill, r, 12)
        col = (255, 255, 255)
    else:
        rrect(surf, PANEL_HI if focused else PANEL, r, 12)
        rrect(surf, LINE, r, 12, width=1)
        col = TEXT
    if not enabled:
        col = FAINT
    if focused:
        focus_ring(surf, r, t, 12)
    text(surf, label, r.center, size, col, bold=True, anchor="center", max_w=r.w - 20)


def toggle_switch(surf, rect, on: bool) -> None:
    r = pygame.Rect(rect)
    rrect(surf, ACCENT if on else LINE, r, r.h // 2)
    cx = r.right - r.h // 2 if on else r.x + r.h // 2
    circle(surf, (255, 255, 255) if on else DIM, (cx, r.centery), r.h // 2 - 4)


def slider(surf, rect, index: int, count: int, focused: bool = False) -> list[pygame.Rect]:
    """Discrete slider. Returns the logical hit rect of each step."""
    r = pygame.Rect(rect)
    cy = r.centery
    track = pygame.Rect(r.x + 14, cy - 3, r.w - 28, 6)
    rrect(surf, LINE, track, 3)
    steps = max(1, count - 1)
    xs = [track.x + int(track.w * i / steps) for i in range(count)]
    if count > 1:
        rrect(surf, ACCENT, (track.x, track.y, xs[index] - track.x, track.h), 3)
    for i, x in enumerate(xs):
        circle(surf, ACCENT if i <= index else FAINT, (x, cy), 4)
    circle(surf, (255, 255, 255), (xs[index], cy), 12)
    circle(surf, ACCENT, (xs[index], cy), 12, width=3)
    if focused:
        circle(surf, ACCENT_DIM, (xs[index], cy), 17, width=2)
    half = (xs[1] - xs[0]) // 2 if count > 1 else r.w // 2
    return [pygame.Rect(x - half, r.y, 2 * half, r.h) for x in xs]


def scrollbar(surf, area, offset: float, content: float, view: float, gap: int = 6) -> None:
    """Always-visible scrollbar on the right edge of ``area`` when content overflows."""
    if content <= view + 1:
        return
    a = pygame.Rect(area)
    track = pygame.Rect(a.right + gap, a.y, 8, a.h)
    rrect(surf, LINE, track, 4)
    th = max(40, int(track.h * view / content))
    span = max(1.0, content - view)
    ty = track.y + int((track.h - th) * max(0.0, min(1.0, offset / span)))
    rrect(surf, ACCENT, (track.x, ty, track.w, th), 4)


def get_clip(surf):
    return _PRect(surf.get_clip())


def set_clip(surf, rect) -> None:
    if rect is None:
        surf.set_clip(None)
    elif isinstance(rect, _PRect):
        surf.set_clip(rect)
    else:
        surf.set_clip(R(rect))


class _PRect(pygame.Rect):
    """Marker for a rect already in physical pixels (a saved clip)."""


def blit(surf, img, pos) -> None:
    surf.blit(img, P(pos))


def blit_center(surf, img, center) -> None:
    surf.blit(img, img.get_rect(center=P(center)))


def image_size(img) -> tuple[int, int]:
    return int(img.get_width() / SCALE), int(img.get_height() / SCALE)


def _font_px(px: int, bold: bool) -> pygame.font.Font:
    """Font at an exact physical pixel size (used for supersampled glyphs)."""
    key = ("px", px, bold)
    f = _fonts.get(key)
    if f is None:
        bundled = config.data_path("fonts", "NotoSans-Bold.ttf" if bold else "NotoSans-Regular.ttf")
        path = bundled if os.path.isfile(bundled) else None
        try:
            f = pygame.font.Font(path, max(6, px))
        except Exception:  # noqa: BLE001
            f = pygame.font.Font(None, max(6, px))
        _fonts[key] = f
    return f


def ink_size(s: str, size: int, bold: bool = False) -> tuple[int, int]:
    """Logical size of the visible pixels of `s` (no font side bearings / line gap)."""
    bb = _text_cache.get(s, size, (255, 255, 255), bold).get_bounding_rect()
    return math.ceil(bb.w / SCALE), math.ceil(bb.h / SCALE)


def text_ink(surf, s: str, pos, size: int = 20, color=TEXT, bold: bool = False, anchor: str = "center") -> None:
    """Draw text centred on `pos` by its visible pixels: horizontally by the text, vertically by cap height."""
    img = _text_cache.get(s, size, color, bold)
    bb = img.get_bounding_rect()
    cap = _text_cache.get("H", size, (255, 255, 255), bold).get_bounding_rect()   # same baseline for every label
    px, py = P(pos)
    y = py - cap.centery
    if anchor == "midleft":
        x = px - bb.left
    elif anchor == "midright":
        x = px - bb.right
    else:
        x = px - bb.centerx
    surf.blit(img, (x, y))


_glyph_cache: dict = {}


_BRAND: dict = {}


def brand_image(name: str, height: int):
    """A brand PNG scaled DOWN (smooth) to `height` px, cached; None when the file is missing."""
    key = (name, height)
    if key not in _BRAND:
        img = None
        try:
            from .. import art
            src = pygame.image.load(art.brand_path(name)).convert_alpha()
            if src.get_height() > height:
                k = height / src.get_height()
                src = pygame.transform.smoothscale(src, (max(1, round(src.get_width() * k)), height))
            img = src
        except Exception:  # noqa: BLE001 - cosmetic
            img = None
        _BRAND[key] = img
    return _BRAND[key]


def brand_ink(name: str, ink_h: int):
    """A brand PNG cropped to its visible artwork (transparent margin removed) and scaled to `ink_h` px tall -
    never larger than the source. Cached; None when the file is missing. Centre it by its own size."""
    key = ("ink", name, ink_h)
    if key not in _BRAND:
        img = None
        try:
            from .. import art
            src = pygame.image.load(art.brand_path(name)).convert_alpha()
            box = pygame.mask.from_surface(src, 120).get_bounding_rects()
            if box:
                r = box[0].unionall(box[1:])
                src = src.subsurface(r).copy()
            if src.get_height() != ink_h:
                k = ink_h / src.get_height()
                src = pygame.transform.smoothscale(src, (max(1, round(src.get_width() * k)), ink_h))
            img = src
        except Exception:  # noqa: BLE001 - cosmetic
            img = None
        _BRAND[key] = img
    return _BRAND[key]


def draw_brand_ink(surf, name: str, ink_h: int, center) -> "pygame.Rect | None":
    """Blit a brand image so its visible artwork is `ink_h` LOGICAL px tall and centred on the LOGICAL point `center`.

    Like every other widget it honours SCALE (a window bigger than 1280x800 gets a bigger logo at the same relative
    place). The logical size is below the source's native size on the Deck (scale 1), so nothing is upscaled there."""
    img = brand_ink(name, S(ink_h))
    if img is None:
        return None
    r = img.get_rect(center=P(center))
    surf.blit(img, r)
    return r


def glyph_surface(label: str, size: int = 30) -> pygame.Surface:
    """Controller glyph as an alpha surface in physical pixels, rendered at GLYPH_SS x and smooth-scaled down.

    A/B/X/Y are white discs, everything else (LB, RB, MENU, VIEW, START...) a white pill; the label is a
    dark cut-out centred on its ink bounds.
    """
    key = (label, size, round(SCALE, 3))
    cached = _glyph_cache.get(key)
    if cached is not None:
        return cached
    face = label in BTN_COLORS
    fsize = int(size * (0.6 if face else 0.5))
    if face:
        lw, lh = size, size
    else:
        lw, lh = max(size + 10, text_size(label, fsize, True)[0] + 16), size - 4
    w, h = max(2, S(lw)), max(2, S(lh))
    ss = GLYPH_SS
    big = pygame.Surface((w * ss, h * ss), pygame.SRCALPHA)
    pygame.draw.rect(big, GLYPH_FILL, big.get_rect(), border_radius=min(w, h) * ss // 2)
    txt = safe_render(_font_px(int(round(fsize * SCALE * ss)), True), label, GLYPH_INK)
    bb = txt.get_bounding_rect()
    big.blit(txt, (big.get_width() // 2 - bb.centerx, big.get_height() // 2 - bb.centery))
    img = pygame.transform.smoothscale(big, (w, h))
    if len(_glyph_cache) > 200:
        _glyph_cache.clear()
    _glyph_cache[key] = img
    return img


def button_glyph(surf, label: str, center, size: int = 30) -> pygame.Rect:
    """Controller button glyph (A/B/X/Y disc, LB/RB/MENU pill). Returns the logical rect."""
    img = glyph_surface(label, size)
    surf.blit(img, img.get_rect(center=P(center)))
    lw, lh = (size, size) if label in BTN_COLORS else (max(size + 10, text_size(label, int(size * 0.5), True)[0] + 16),
                                                       size - 4)
    r = pygame.Rect(0, 0, lw, lh)
    r.center = (int(center[0]), int(center[1]))
    return r


def spinner(surf, center, t: float, radius: int = 18, color=ACCENT) -> None:
    for i in range(10):
        a = t * 6 + i * (2 * math.pi / 10)
        alpha = int(255 * (i + 1) / 10)
        x = center[0] + math.cos(a) * radius
        y = center[1] + math.sin(a) * radius
        c = tuple(int(color[k] * alpha / 255 + BG[k] * (1 - alpha / 255)) for k in range(3))
        circle(surf, c, (x, y), 4)


def progress_bar(surf, rect, value: float, color=ACCENT) -> None:
    r = pygame.Rect(rect)
    rrect(surf, BG, r, radius=r.h // 2)
    if value > 0:
        fill = r.copy()
        fill.w = max(r.h, int(r.w * min(1.0, value)))
        rrect(surf, color, fill, radius=r.h // 2)


def vgradient(size, top, bottom) -> pygame.Surface:
    w, h = S(size[0]), S(size[1])
    s = pygame.Surface((w, h))
    for y in range(h):
        k = y / max(1, h - 1)
        pygame.draw.line(s, tuple(int(top[i] + (bottom[i] - top[i]) * k) for i in range(3)), (0, y), (w, y))
    return s


# ---------------------------------------------------------------- image cache
class ImageCache:
    """Loads images from URLs or local files on worker threads; scales on the main thread."""

    def __init__(self, session_getter=None, workers: int = 4):
        self._raw: dict[str, pygame.Surface | None] = {}
        self._pending: set[str] = set()
        self._scaled: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="img")
        self._session_getter = session_getter
        os.makedirs(config.THUMB_CACHE_DIR, exist_ok=True)

    def _cache_path(self, url: str) -> str:
        h = hashlib.sha1(url.encode("utf-8")).hexdigest()
        return os.path.join(config.THUMB_CACHE_DIR, h)

    def _load(self, src: str) -> None:
        surf = None
        try:
            if src.startswith(("http://", "https://")):
                path = self._cache_path(src)
                if os.path.isfile(path):
                    with open(path, "rb") as fh:
                        data = fh.read()
                else:
                    import requests
                    sess = self._session_getter() if self._session_getter else requests
                    r = sess.get(src, timeout=20)
                    r.raise_for_status()
                    data = r.content
                    with open(path + ".tmp", "wb") as fh:
                        fh.write(data)
                    os.replace(path + ".tmp", path)
                ext = os.path.splitext(src.split("?")[0])[1] or ".jpg"
                surf = pygame.image.load(io.BytesIO(data), "x" + ext)
            elif os.path.isfile(src):
                surf = pygame.image.load(src)
        except Exception:  # noqa: BLE001 - broken/unsupported image: show placeholder
            surf = None
        with self._lock:
            self._raw[src] = surf
            self._pending.discard(src)

    def get(self, src: str, size: tuple[int, int], cover: bool = True) -> pygame.Surface | None:
        """Image scaled for a *logical* ``size``; the result is in physical pixels (blit via gfx.blit)."""
        if not src:
            return None
        size = (max(1, S(size[0])), max(1, S(size[1])))
        key = (src, size, cover, SCALE)
        s = self._scaled.get(key)
        if s is not None:
            self._scaled.move_to_end(key)
            return s
        with self._lock:
            if src not in self._raw:
                if src not in self._pending:
                    self._pending.add(src)
                    self._pool.submit(self._load, src)
                return None
            raw = self._raw[src]
        if raw is None:
            return None
        s = _fit(raw, size, cover)
        self._scaled[key] = s
        if len(self._scaled) > 300:
            self._scaled.popitem(last=False)
        return s

    def clear_scaled(self) -> None:
        self._scaled.clear()

    def failed(self, src: str) -> bool:
        """The source was tried and could not be loaded (missing file, 404, not an image)."""
        with self._lock:
            return src in self._raw and self._raw[src] is None

    def is_loading(self, src: str) -> bool:
        with self._lock:
            return src in self._pending


def _fit(img: pygame.Surface, size, cover: bool) -> pygame.Surface:
    tw, th = size
    iw, ih = img.get_size()
    if iw == 0 or ih == 0:
        return pygame.Surface(size)
    scale = max(tw / iw, th / ih) if cover else min(tw / iw, th / ih)
    nw, nh = max(1, int(iw * scale)), max(1, int(ih * scale))
    try:
        scaled = pygame.transform.smoothscale(img.convert_alpha() if pygame.display.get_surface() else img,
                                              (nw, nh))
    except (pygame.error, ValueError):
        scaled = pygame.transform.scale(img, (nw, nh))
    if not cover:
        return scaled
    out = pygame.Surface(size, pygame.SRCALPHA)
    out.blit(scaled, ((tw - nw) // 2, (th - nh) // 2))
    return out


def rounded_image(img: pygame.Surface, radius: int) -> pygame.Surface:
    mask = pygame.Surface(img.get_size(), pygame.SRCALPHA)
    pygame.draw.rect(mask, (255, 255, 255, 255), mask.get_rect(), border_radius=S(radius))
    out = img.copy().convert_alpha() if pygame.display.get_surface() else img.copy()
    out.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
    return out
