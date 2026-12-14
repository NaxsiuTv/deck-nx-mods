"""Watch ~/Downloads after "Download from Mod Page" so a *Manual Download* in the browser is not lost.

New .zip/.7z/.rar archives that appear (and have stopped growing) are moved into DeckNxMods' own downloads folder
and offered for one-click installation.
"""
from __future__ import annotations

import os
import shutil
import time

ARCHIVE_EXT = (".zip", ".7z", ".rar")
PARTIAL_EXT = (".part", ".crdownload", ".tmp", ".download", ".opdownload", ".partial")
WATCH_SECONDS = 600            # how long we keep looking after the browser was opened
SETTLE_SECONDS = 1.5           # a file must be this old and unchanged between two polls


def downloads_folder() -> str:
    return os.path.expanduser("~/Downloads")


def is_archive(name: str) -> bool:
    low = name.lower()
    return low.endswith(ARCHIVE_EXT) and not low.endswith(PARTIAL_EXT) and not name.startswith(".")


def unique_path(folder: str, name: str) -> str:
    base, ext = os.path.splitext(name)
    path, i = os.path.join(folder, name), 1
    while os.path.exists(path):
        path = os.path.join(folder, f"{base} ({i}){ext}")
        i += 1
    return path


class DownloadWatcher:
    def __init__(self, folder: str, dest: str, game, mod: dict, seconds: float = WATCH_SECONDS, now=time.time):
        self.folder, self.dest, self.game, self.mod = folder, dest, game, dict(mod)
        self._now = now
        self.until = now() + seconds
        self._seen: dict[str, tuple[int, float]] = {}      # name -> (size, mtime) of files that were already there
        self._pending: dict[str, int] = {}                 # candidate name -> size at the previous poll
        for name, size, mtime in self._scan():
            self._seen[name] = (size, mtime)

    def _scan(self):
        try:
            names = os.listdir(self.folder)
        except OSError:
            return
        for n in names:
            if not is_archive(n):
                continue
            p = os.path.join(self.folder, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            if os.path.isfile(p):
                yield n, st.st_size, st.st_mtime

    @property
    def expired(self) -> bool:
        return self._now() > self.until

    def extend(self, seconds: float = WATCH_SECONDS) -> None:
        self.until = self._now() + seconds

    def poll(self) -> list[str]:
        """Archives that appeared since the start and are complete: moved to ``dest``; returns their new paths."""
        moved: list[str] = []
        now = self._now()
        for name, size, mtime in self._scan():
            if self._seen.get(name) == (size, mtime):
                continue                                    # was there before (or already handled)
            if size <= 0 or now - mtime < SETTLE_SECONDS or self._pending.get(name) != size:
                self._pending[name] = size                  # still growing / first sighting: look again next time
                continue
            src = os.path.join(self.folder, name)
            try:
                os.makedirs(self.dest, exist_ok=True)
                dst = unique_path(self.dest, name)
                shutil.move(src, dst)
            except OSError:
                continue
            self._pending.pop(name, None)
            moved.append(dst)
        return moved
