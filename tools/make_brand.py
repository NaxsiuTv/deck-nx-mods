"""Build the brand derivatives from the three source PNGs in assets/brand/ (dev tool, needs pygame + numpy).

    python tools/make_brand.py

Nothing is ever stretched: logos are only copied 1:1 or scaled DOWN (smooth). Wide / tall canvases get the dark
textured background extended by mirror-tiling a text-free strip of the source, and the artwork is pasted on with a
feathered edge so no seam is visible. Outputs (all but hero.png): decknxmods/data/brand/*.png (shipped with the app) and
docs/banner.png (README).
"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
import numpy as np  # noqa: E402
import pygame  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "assets", "brand")
OUT = os.path.join(ROOT, "decknxmods", "data", "brand")
DOCS = os.path.join(ROOT, "docs")


def load(name: str) -> np.ndarray:
    s = pygame.image.load(os.path.join(SRC, name + ".png"))
    return np.transpose(pygame.surfarray.array3d(s), (1, 0, 2)).astype(np.float32)   # (h, w, 3)


def save(arr: np.ndarray, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    a = np.clip(arr, 0, 255).astype(np.uint8)
    if a.shape[2] == 4:
        s = pygame.image.frombuffer(a.tobytes(), (a.shape[1], a.shape[0]), "RGBA")
    else:
        s = pygame.image.frombuffer(a.tobytes(), (a.shape[1], a.shape[0]), "RGB")
    pygame.image.save(s, path)
    print(os.path.relpath(path, ROOT), f"{a.shape[1]}x{a.shape[0]}")


def mirror_tile(patch: np.ndarray, w: int, h: int) -> np.ndarray:
    ph, pw = patch.shape[:2]
    row = np.concatenate([patch, patch[:, ::-1]], axis=1)
    tile = np.concatenate([row, row[::-1]], axis=0)
    ry, rx = -(-h // tile.shape[0]), -(-w // tile.shape[1])
    return np.tile(tile, (ry, rx, 1))[:h, :w]


def background(src: np.ndarray, w: int, h: int) -> np.ndarray:
    return mirror_tile(src[:110, :], w, h)            # the top strip is plain texture in all three sources


def paste(canvas: np.ndarray, art: np.ndarray, cx: int, cy: int, feather: int = 28) -> None:
    """Paste `art` centred on (cx, cy) with feathered edges, 1:1."""
    ah, aw = art.shape[:2]
    x0, y0 = cx - aw // 2, cy - ah // 2
    ramp = lambda n: np.clip(np.minimum(np.arange(n) + 1, np.arange(n)[::-1] + 1) / feather, 0, 1)   # noqa: E731
    mask = (ramp(ah)[:, None] * ramp(aw)[None, :])[..., None]
    sx0, sy0 = max(0, -x0), max(0, -y0)
    dx0, dy0 = max(0, x0), max(0, y0)
    ww = min(aw - sx0, canvas.shape[1] - dx0)
    hh = min(ah - sy0, canvas.shape[0] - dy0)
    if ww <= 0 or hh <= 0:
        return
    m = mask[sy0:sy0 + hh, sx0:sx0 + ww]
    dst = canvas[dy0:dy0 + hh, dx0:dx0 + ww]
    canvas[dy0:dy0 + hh, dx0:dx0 + ww] = dst * (1 - m) + art[sy0:sy0 + hh, sx0:sx0 + ww] * m


def scale_down(arr: np.ndarray, size: int) -> np.ndarray:
    ch = arr.shape[2]
    fmt = "RGBA" if ch == 4 else "RGB"
    a = np.clip(arr, 0, 255).astype(np.uint8)
    s = pygame.image.frombuffer(a.tobytes(), (a.shape[1], a.shape[0]), fmt)
    k = size / max(a.shape[:2])
    s = pygame.transform.smoothscale(s, (round(a.shape[1] * k), round(a.shape[0] * k)))
    return np.transpose(pygame.surfarray.pixels3d(s) if ch == 3 else
                        np.dstack([pygame.surfarray.pixels3d(s), pygame.surfarray.pixels_alpha(s)]),
                        (1, 0, 2)).astype(np.float32)


def cutout(src: np.ndarray, pad: int = 40) -> np.ndarray:
    """Neon on transparent: keep the glowing strokes, drop the dark texture. Cropped to the artwork + padding."""
    bg = np.median(src[:100].reshape(-1, 3), axis=0)
    p = np.clip(src - bg - 14, 0, None)
    peak = np.maximum(p[..., 0], p[..., 1])           # neon is red/magenta; the texture noise is blue
    a = np.clip(peak / max(1.0, peak.max()), 0, 1)
    rgb = np.where(a[..., None] > 0.004, p / np.maximum(a[..., None], 0.004), 0)
    a = np.where(a < 0.012, 0, a)                      # drop the faintest texture speckle
    rgb = np.clip(rgb, 0, 255)
    ys, xs = np.where(a > 0.4)
    y0, y1, x0, x1 = max(0, ys.min() - pad), ys.max() + pad, max(0, xs.min() - pad), xs.max() + pad
    out = np.dstack([rgb, a * 255])[y0:y1 + 1, x0:x1 + 1]
    return out


def main() -> int:
    pygame.init()
    dn, word, both = load("DNXM"), load("DECKNXMODS"), load("DNXMDECKNXMODS")

    save(scale_down(dn, 256), os.path.join(OUT, "icon.png"))                      # app / Steam / desktop icon (keeps ~10% padding)
    save(scale_down(dn, 64), os.path.join(OUT, "icon-64.png"))                    # window icon

    cover = background(both, 600, 900)                                             # Steam portrait 600x900
    paste(cover, both, 300, 450)
    save(cover, os.path.join(OUT, "cover.png"))

    header = background(both, 920, 430)                                            # Steam header 920x430
    paste(header, both[35:465], 460, 215)
    save(header, os.path.join(OUT, "header.png"))

    # hero.png is NOT generated: it is the hand-made 1920x620 artwork (synthwave grid + Steam Deck outline) and must
    # never be overwritten by this script. Edit decknxmods/data/brand/hero.png directly.

    logo = cutout(both)                                                            # transparent logo, native size
    save(logo, os.path.join(OUT, "logo.png"))
    save(cutout(word, 24), os.path.join(OUT, "wordmark.png"))                       # in-app header wordmark

    banner = background(both, 1280, 400)                                           # README banner
    paste(banner, both[50:450], 640, 200)
    save(banner, os.path.join(DOCS, "banner.png"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
