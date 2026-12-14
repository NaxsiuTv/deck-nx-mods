"""File logging and diagnostic reports (secrets are always redacted)."""
from __future__ import annotations

import logging
import os
import platform
import re
import sys
import time
from logging.handlers import RotatingFileHandler

from . import APP_NAME, __version__, config

_logger = logging.getLogger("decknxmods")
_secrets: set[str] = set()
LOG_FILE = os.path.join(config.LOG_DIR, "decknxmods.log")


def register_secret(value: str) -> None:
    if value and len(value) >= 8:
        _secrets.add(value)


_identities: set[str] = set()


def secrets() -> list[str]:
    return list(_secrets)


def identities() -> list[str]:
    return list(_identities)


def register_identity(value: str) -> None:
    """Names (e.g. the Nexus account name) that must not appear in exported reports."""
    if value and len(value) >= 3:
        _identities.add(value)


def redact(text: str) -> str:
    for s in _secrets:
        text = text.replace(s, "***")
    for n in _identities:
        text = text.replace(n, "<account>")
    home = os.path.expanduser("~")
    if home and home not in ("/", "~"):
        text = text.replace(home, "~")
    try:
        import getpass
        user = getpass.getuser()
        if user:
            text = text.replace(f"/run/media/{user}", "/run/media/<user>").replace(f"/media/{user}", "/media/<user>")
    except Exception:  # noqa: BLE001
        pass
    text = re.sub(r"(?i)(apikey|api_key|token|key)(\s*[=:]\s*)[A-Za-z0-9_\-+/=.]{16,}", r"\1\2***", text)
    return re.sub(r"(?i)(ghp_|gho_|github_pat_)[A-Za-z0-9_]+", "***", text)


class _RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = ()
        return True


def setup() -> None:
    if _logger.handlers:
        return
    os.makedirs(config.LOG_DIR, exist_ok=True)
    h = RotatingFileHandler(LOG_FILE, maxBytes=512 * 1024, backupCount=2, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    h.addFilter(_RedactFilter())
    _logger.addHandler(h)
    _logger.setLevel(logging.INFO)
    _logger.propagate = False
    prev = sys.excepthook

    def hook(et, ev, tb):
        _logger.error("Unhandled exception", exc_info=(et, ev, tb))
        prev(et, ev, tb)

    sys.excepthook = hook
    _logger.info("%s %s started (python %s, %s)", APP_NAME, __version__, platform.python_version(),
                 platform.platform())


def info(msg: str, *a) -> None:
    _logger.info(msg, *a)


def warning(msg: str, *a) -> None:
    _logger.warning(msg, *a)


def error(msg: str, *a) -> None:
    _logger.error(msg, *a)


def exception(msg: str, *a) -> None:
    _logger.exception(msg, *a)


def tail(n: int = 60) -> list[str]:
    try:
        with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return []
    return [redact(ln) for ln in lines[-n:]]


def diagnostics(app=None, log_lines: int = 60) -> str:
    """Plain-text diagnostic report. API keys, tokens, account name and home path are redacted."""
    out = [f"{APP_NAME} {__version__} - diagnostic report",
           f"Date: {time.strftime('%Y-%m-%d %H:%M:%S')}",
           f"System: {platform.platform()} | Python {platform.python_version()}",
           f"Mode: {'packaged build' if getattr(sys, 'frozen', False) else 'from source'}",
           f"Data: {config.DATA_DIR}", f"Config: {config.CONFIG_DIR}"]
    if app is not None:
        s = app.settings
        register_identity(s.nexus_user)
        out += ["", "[Settings]",
                f"API key: {'set' if s.api_key else 'not set'} | account: "
                f"{('Premium' if s.nexus_premium else 'Free') if s.nexus_user else 'not verified'}",
                f"Adult filter: {s.adult_mode} (Nexus profile: {s.nexus_adult})",
                f"Parallel downloads: {s.parallel_downloads} | download-ahead: {s.download_ahead} | "
                f"unpack-ahead: {s.unpack_ahead}",
                f"Mod language: {s.mod_language or 'any'} | bandwidth limit: {s.bandwidth_kb or 'none'} KB/s | "
                f"disk safety: {s.min_free_gb} GB",
                f"Controllers: {app.inputs.pad_count} | window scale: {__import__('decknxmods.ui.gfx', fromlist=['x']).SCALE:.2f}",
                f"Steam libraries: {', '.join(app.library_paths()) or 'none'}"]
        out.append("")
        out.append("[Games]")
        for g in app.games:
            gd = g.game_dir(s.extra_library_paths)
            mods = app.mods.list(g)
            en = sum(1 for m in mods if m.enabled)
            out.append(f"{g.name} (AppID {g.steam_appid}, {g.nexus_domain}): "
                       f"{gd or 'NOT FOUND'} | mods {en}/{len(mods)} enabled"
                       f"{' | VANILLA' if app.mods.is_vanilla(g) else ''}")
        tasks = app.downloads.tasks[-8:]
        if tasks:
            out += ["", "[Recent tasks]"]
            out += [f"{t.name}: {t.state} {t.error}".strip() for t in tasks]
    out += ["", f"[Log - last {log_lines} lines]"] + (tail(log_lines) or ["(empty)"])
    return redact("\n".join(out))


def export_report(app, directory: str | None = None) -> str:
    directory = directory or os.path.expanduser("~/Downloads")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"DeckNxMods-report-{time.strftime('%Y%m%d-%H%M%S')}.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(diagnostics(app, 400))
    return path
