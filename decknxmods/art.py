"""Brand artwork: icon, Steam library art and the in-app wordmark.

The images are produced from the source PNGs in assets/brand/ by tools/make_brand.py and ship in
decknxmods/data/brand/. This module only copies them where Steam / the desktop entry expect them.
"""
from __future__ import annotations

import os
import shutil

from . import config

# exported name -> file in decknxmods/data/brand
EXPORTS = ("icon.png", "cover.png", "header.png", "hero.png", "logo.png")


def brand_path(name: str) -> str:
    return config.data_path("brand", name)


def export_art(out_dir: str) -> dict[str, str]:
    os.makedirs(out_dir, exist_ok=True)
    out = {}
    for name in EXPORTS:
        dst = os.path.join(out_dir, name)
        shutil.copyfile(brand_path(name), dst)
        out[name] = dst
    return out
