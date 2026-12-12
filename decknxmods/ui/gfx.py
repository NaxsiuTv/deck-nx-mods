"""Theme, fonts, text cache, drawing helpers and an async image cache."""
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

W, H = 1280, 800          # Steam Deck native resolution; SCALED handles other screens
HEADER_H = 72
FOOTER_H = 52

# Colour palette (dark, Big Picture-like)
BG = (14, 20, 27)
BG2 = (20, 29, 39)
PANEL = (27, 40, 56)
PANEL_HI = (36, 54, 75)
LINE = (49, 67, 89)
ACCENT = (26, 159, 255)
ACCENT_DIM = (19, 96, 153)
TEXT = (230, 237, 243)
DIM = (139, 152, 165)
FAINT = (90, 104, 120)
OK = (89, 191, 64)
WARN = (240, 173, 78)
ERR = (226, 84, 76)
BTN_COLORS = {"A": (89, 191, 64), "B": (226, 84, 76), "X": (26, 159, 255), "Y": (240, 196, 25)}

_FONT_CANDIDATES = "notosans,notosansdisplay,dejavusans,liberationsans,freesans,arial,segoeui"
_fonts: dict[tuple[int, bool], pygame.font.Font] = {}


def font(size: int, bold: bool = False) -> pygame.font.Font:
    key = (size, bold)
    f = _fonts.get(key)
    if f is None:
        bundled = config.data_path("fonts", "NotoSans-Bold.ttf" if bold else "NotoSans-Regular.ttf")
        path = bundled if os.path.isfile(bundled) else None
        if path is None:
            try:
                path = pygame.font.match_font(_FONT_CANDIDATES, bold=bold)
            except Exception:  # noqa: BLE001 - fontconfig quirks
                path = None
        try:
            f = pygame.font.Font(path, size)
        except Exception:  # noqa: BLE001
            f = pygame.font.Font(None, size)
        if bold and path is None:
            f.set_bold(True)
        _fonts[key] = f
    return f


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
        s = font(size, bold).render(text, True, color)
        self.items[key] = s
        if len(self.items) > self.limit:
            self.items.popitem(last=False)
        return s


_text_cache = _TextCache()


def text(surf, s: str, pos, size: int = 20, color=TEXT, bold: bool = False, anchor: str = "topleft",
         max_w: int | None = None) -> pygame.Rect:
    if max_w is not None:
        s = ellipsize(s, size, max_w, bold)
    img = _text_cache.get(s, size, color, bold)
    r = img.get_rect(**{anchor: pos})
    surf.blit(img, r)
    return r


def text_size(s: str, size: int, bold: bool = False) -> tuple[int, int]:
    return font(size, bold).size(s)


def ellipsize(s: str, size: int, max_w: int, bold: bool = False) -> str:
    f = font(size, bold)
    if f.size(s)[0] <= max_w:
        return s
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if f.size(s[:mid] + "…")[0] <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return s[:lo].rstrip() + "…"


def wrap(s: str, size: int, max_w: int, bold: bool = False, max_lines: int | None = None) -> list[str]:
    f = font(size, bold)
    lines: list[str] = []
    for para in s.split("\n"):
        if not para.strip():
            lines.append("")
            continue
        cur = ""
        for word in para.split(" "):
            cand = word if not cur else cur + " " + word
            if f.size(cand)[0] <= max_w:
                cur = cand
                continue
            if cur:
                lines.append(cur)
            while f.size(word)[0] > max_w and len(word) > 1:  # very long tokens (URLs)
                cut = len(word)
                while cut > 1 and f.size(word[:cut])[0] > max_w:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            cur = word
        lines.append(cur)
    if max_lines is not None and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = ellipsize(lines[-1] + " …", size, max_w, bold)
    return lines


def rrect(surf, color, rect, radius: int = 10, width: int = 0) -> None:
    pygame.draw.rect(surf, color, rect, width=width, border_radius=radius)


def focus_ring(surf, rect, t: float, radius: int = 12) -> None:
    pulse = 0.5 + 0.5 * math.sin(t * 5)
    col = tuple(int(ACCENT[i] * (0.75 + 0.25 * pulse)) for i in range(3))
    r = pygame.Rect(rect).inflate(8, 8)
    pygame.draw.rect(surf, col, r, width=3, border_radius=radius + 4)


def alpha_fill(surf, color, rect, alpha: int, radius: int = 0) -> None:
    r = pygame.Rect(rect)
    tmp = pygame.Surface(r.size, pygame.SRCALPHA)
    pygame.draw.rect(tmp, (*color[:3], alpha), tmp.get_rect(), border_radius=radius)
    surf.blit(tmp, r.topleft)


def button_glyph(surf, label: str, center, size: int = 30) -> pygame.Rect:
    """Draw a controller button glyph (A/B/X/Y circle, LB/RB/≡/⧉ pill)."""
    cx, cy = center
    if label in BTN_COLORS:
        r = pygame.Rect(0, 0, size, size)
        r.center = (cx, cy)
        pygame.draw.circle(surf, BTN_COLORS[label], r.center, size // 2)
        text(surf, label, r.center, int(size * 0.6), BG, bold=True, anchor="center")
        return r
    w = max(size + 10, text_size(label, int(size * 0.5), True)[0] + 16)
    r = pygame.Rect(0, 0, w, size - 4)
    r.center = (cx, cy)
    rrect(surf, (200, 208, 216), r, radius=(size - 4) // 2)
    text(surf, label, r.center, int(size * 0.5), BG, bold=True, anchor="center")
    return r


def spinner(surf, center, t: float, radius: int = 18, color=ACCENT) -> None:
    for i in range(10):
        a = t * 6 + i * (2 * math.pi / 10)
        alpha = int(255 * (i + 1) / 10)
        x = center[0] + math.cos(a) * radius
        y = center[1] + math.sin(a) * radius
        c = tuple(int(color[k] * alpha / 255 + BG[k] * (1 - alpha / 255)) for k in range(3))
        pygame.draw.circle(surf, c, (int(x), int(y)), 4)


def progress_bar(surf, rect, value: float, color=ACCENT) -> None:
    r = pygame.Rect(rect)
    rrect(surf, BG, r, radius=r.h // 2)
    if value > 0:
        fill = r.copy()
        fill.w = max(r.h, int(r.w * min(1.0, value)))
        rrect(surf, color, fill, radius=r.h // 2)


def vgradient(size, top, bottom) -> pygame.Surface:
    w, h = size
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
        if not src:
            return None
        key = (src, size, cover)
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
    pygame.draw.rect(mask, (255, 255, 255, 255), mask.get_rect(), border_radius=radius)
    out = img.copy().convert_alpha() if pygame.display.get_surface() else img.copy()
    out.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
    return out
