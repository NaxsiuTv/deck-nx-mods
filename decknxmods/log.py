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


def redact(text: str) -> str:
    for s in _secrets:
        text = text.replace(s, "***")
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
    """Plain-text diagnostic report. Never includes the API key or tokens."""
    out = [f"{APP_NAME} {__version__} – raport diagnostyczny",
           f"Data: {time.strftime('%Y-%m-%d %H:%M:%S')}",
           f"System: {platform.platform()} · Python {platform.python_version()}",
           f"Tryb: {'zbudowana paczka' if getattr(sys, 'frozen', False) else 'ze źródeł'}",
           f"Dane: {config.DATA_DIR}", f"Konfiguracja: {config.CONFIG_DIR}"]
    if app is not None:
        s = app.settings
        out += ["", "[Ustawienia]",
                f"Klucz API: {'ustawiony' if s.api_key else 'brak'} · konto: {s.nexus_user or '-'} · "
                f"{'Premium' if s.nexus_premium else 'Free'}",
                f"Filtr 18+: {s.adult_mode} (profil Nexus: {s.nexus_adult})",
                f"Pobieranie równoległe: {s.parallel_downloads} · unpack-ahead: {s.unpack_ahead} · "
                f"język: {s.mod_language or 'dowolny'} · limit: {s.bandwidth_kb or 'brak'} KB/s · "
                f"min. wolne miejsce: {s.min_free_gb} GB",
                f"Biblioteki Steam: {', '.join(app.library_paths()) or 'brak'}"]
        out.append("")
        out.append("[Gry]")
        for g in app.games:
            gd = g.game_dir(s.extra_library_paths)
            mods = app.mods.list(g)
            en = sum(1 for m in mods if m.enabled)
            out.append(f"{g.name} (AppID {g.steam_appid}, {g.nexus_domain}): "
                       f"{gd or 'NIE ZNALEZIONO'} · mody {en}/{len(mods)} aktywne"
                       f"{' · VANILLA' if app.mods.is_vanilla(g) else ''}")
        tasks = app.downloads.tasks[-8:]
        if tasks:
            out += ["", "[Ostatnie zadania]"]
            out += [f"{t.name}: {t.state} {t.error}".strip() for t in tasks]
    out += ["", f"[Log – ostatnie {log_lines} linii]"] + (tail(log_lines) or ["(pusty)"])
    return redact("\n".join(out))


def export_report(app, directory: str | None = None) -> str:
    directory = directory or os.path.expanduser("~/Downloads")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"DeckNxMods-report-{time.strftime('%Y%m%d-%H%M%S')}.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(diagnostics(app, 400))
    return path
