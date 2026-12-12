"""Procedurally drawn icon and Steam library artwork (no binary assets in the repo)."""
from __future__ import annotations

import os

import pygame

ACCENT = (26, 159, 255)
ORANGE = (218, 142, 53)
BG_TOP = (18, 30, 46)
BG_BOTTOM = (8, 12, 18)


def _gradient(size, top=BG_TOP, bottom=BG_BOTTOM) -> pygame.Surface:
    w, h = size
    s = pygame.Surface(size, pygame.SRCALPHA)
    for y in range(h):
        k = y / max(1, h - 1)
        pygame.draw.line(s, tuple(int(top[i] + (bottom[i] - top[i]) * k) for i in range(3)), (0, y), (w, y))
    return s


def _font(size: int) -> pygame.font.Font:
    if not pygame.font.get_init():
        pygame.font.init()
    from . import config
    path = config.data_path("fonts", "NotoSans-Bold.ttf")
    if not os.path.isfile(path):
        path = None
        try:
            path = pygame.font.match_font("notosans,dejavusans,liberationsans,freesans,arial", bold=True)
        except Exception:  # noqa: BLE001
            pass
    f = pygame.font.Font(path, size)
    if path is None:
        f.set_bold(True)
    return f


def _emblem(size: int) -> pygame.Surface:
    """Rounded tile with a stylised D-pad and a download arrow."""
    s = pygame.Surface((size, size), pygame.SRCALPHA)
    r = s.get_rect()
    pygame.draw.rect(s, (24, 40, 60), r, border_radius=size // 5)
    pygame.draw.rect(s, ACCENT, r, width=max(2, size // 32), border_radius=size // 5)
    u = size / 16
    cx, cy = int(size * 0.36), size // 2
    arm, th = int(u * 4.2), int(u * 1.9)
    col = (230, 237, 243)
    pygame.draw.rect(s, col, (cx - th // 2, cy - arm, th, arm * 2), border_radius=int(u * 0.6))
    pygame.draw.rect(s, col, (cx - arm, cy - th // 2, arm * 2, th), border_radius=int(u * 0.6))
    ax = int(size * 0.72)
    shaft_w = int(u * 1.6)
    pygame.draw.rect(s, ORANGE, (ax - shaft_w // 2, int(cy - u * 4), shaft_w, int(u * 4.5)))
    pygame.draw.polygon(s, ORANGE, [(ax - u * 2.6, cy + u * 0.3), (ax + u * 2.6, cy + u * 0.3), (ax, cy + u * 3.4)])
    pygame.draw.rect(s, ORANGE, (int(ax - u * 2.8), int(cy + u * 4.1), int(u * 5.6), int(u * 0.9)),
                     border_radius=int(u * 0.4))
    return s


def _title(surf: pygame.Surface, center, height: int) -> None:
    f = _font(height)
    a = f.render("Deck", True, (230, 237, 243))
    b = f.render("Nx", True, ACCENT)
    c = f.render("Mods", True, (230, 237, 243))
    total = a.get_width() + b.get_width() + c.get_width()
    x = center[0] - total // 2
    y = center[1] - a.get_height() // 2
    for img in (a, b, c):
        surf.blit(img, (x, y))
        x += img.get_width()


def export_art(out_dir: str) -> dict[str, str]:
    if not pygame.get_init():
        pygame.init()
    os.makedirs(out_dir, exist_ok=True)
    files = {}

    icon = _emblem(256)
    files["icon.png"] = icon

    cover = _gradient((600, 900))
    cover.blit(_emblem(300), (150, 220))
    _title(cover, (300, 620), 78)
    f = _font(26)
    sub = f.render("Nexus Mods na Steam Decku", True, (139, 152, 165))
    cover.blit(sub, sub.get_rect(center=(300, 700)))
    files["cover.png"] = cover

    header = _gradient((920, 430))
    header.blit(_emblem(210), (40, 110))
    _title(header, (590, 215), 84)
    files["header.png"] = header

    hero = _gradient((1920, 620), (22, 38, 58), BG_BOTTOM)
    for i in range(12):
        pygame.draw.circle(hero, (26, 159, 255, 18), (1500 + i * 9, 310), 300 - i * 22, width=2)
    files["hero.png"] = hero

    logo = pygame.Surface((900, 260), pygame.SRCALPHA)
    logo.blit(_emblem(200), (20, 30))
    _title(logo, (560, 130), 100)
    files["logo.png"] = logo

    out = {}
    for name, surf in files.items():
        path = os.path.join(out_dir, name)
        pygame.image.save(surf, path)
        out[name] = path
    return out
