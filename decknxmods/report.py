"""Error reports: a scrubbed text report, copied to the clipboard, saved to a file and pre-filled into a GitHub issue.

Nothing here talks to the network: the user's browser opens the GitHub "new issue" form and the user presses Submit.
Everything that leaves the app first goes through :func:`sanitize_log_for_report`.
"""
from __future__ import annotations

import os
import platform
import re
import sys
import time
from urllib.parse import quote

from . import APP_NAME, __version__, config, log

ISSUES_URL = "https://github.com/NaxsiuTv/deck-nx-mods/issues/new"
URL_LIMIT = 3800               # browsers / GitHub choke on much longer URLs
LOG_LINES = 100
REPORT_FILE = "DeckNxMods-error-report.txt"

_HEADERS = re.compile(
    r"(?i)\b(x-api-key|api[_-]?key|apikey|authorization|proxy-authorization|set-cookie|cookie|access[_-]?token|"
    r"auth[_-]?token|token|secret|passwd|password)\b(['\"]?\s*[:=]\s*['\"]?)(?:(?:Bearer|Basic|token)\s+)?[^\s'\",;&]+")
_PREFIXED = re.compile(r"(?i)\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
                       r"\bxox[abprs]-[A-Za-z0-9-]{10,}")
_LONG = re.compile(r"(?<![A-Za-z0-9+/_\-.])[A-Za-z0-9+/_\-]{32,}={0,2}(?![A-Za-z0-9+/_\-=])")
_NXM_PARAMS = re.compile(r"(?i)([?&;])(key|expires|user_id)=(?!\[REDACTED\])[^&\s\"'<>)\]]*")
_USERDATA = re.compile(r"(?i)\buserdata([\\/]+)\d+")
_STEAM64 = re.compile(r"\b7656119\d{10}\b")
_HOME_POSIX = re.compile(r"/(?:var/)?home/[^/\s\"'<>:;,)\]]+/?")
_HOME_MAC = re.compile(r"/Users/[^/\s\"'<>:;,)\]]+/?")
_HOME_WIN = re.compile(r"(?i)[A-Za-z]:[\\/]+Users[\\/]+[^\\/\"'<>:|;,\r\n]+(?:[\\/]+|(?=[\"'<>:|;,\r\n]|$))")


def _looks_like_key(m: "re.Match") -> str:
    s = m.group(0)
    core = s.rstrip("=")
    if (any(c.isdigit() for c in core) and any(c.islower() for c in core) and any(c.isupper() for c in core)
            and core.count("/") <= 2 and not core.startswith("/")):
        return "[REDACTED_KEY]"
    return s


def sanitize_log_for_report(text: str) -> str:
    """Remove everything private from ``text`` before it is copied, saved or put into a URL:

    API keys / tokens (the current key and anything key-like, ``apikey:`` / ``Authorization:`` values) become
    ``[REDACTED_KEY]``; ``key`` / ``expires`` / ``user_id`` of nxm:// and download links become ``[REDACTED]``;
    ``/home/<user>/`` and ``C:\\Users\\<user>\\`` become ``~/``; ``userdata/<id>/`` becomes
    ``userdata/[REDACTED_ID]/``; the Nexus account name becomes ``<account>``."""
    text = "" if text is None else str(text)
    for secret in sorted(log.secrets(), key=len, reverse=True):
        text = text.replace(secret, "[REDACTED_KEY]")
    text = _HEADERS.sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED_KEY]", text)
    text = _PREFIXED.sub("[REDACTED_KEY]", text)
    text = _NXM_PARAMS.sub(lambda m: f"{m.group(1)}{m.group(2)}=[REDACTED]", text)
    text = _USERDATA.sub("userdata/[REDACTED_ID]", text)
    text = _STEAM64.sub("[REDACTED_ID]", text)
    text = _LONG.sub(_looks_like_key, text)
    text = _HOME_WIN.sub("~/", text)
    text = _HOME_POSIX.sub("~/", text)
    text = _HOME_MAC.sub("~/", text)
    for name in log.identities():
        text = text.replace(name, "<account>")
    home = os.path.expanduser("~")
    if home and home not in ("/", "~", "\\"):
        text = text.replace(home.replace("\\", "/"), "~").replace(home, "~")
    return text


def system_name() -> str:
    try:
        with open("/etc/os-release", encoding="utf-8") as fh:
            for ln in fh:
                if ln.startswith("PRETTY_NAME="):
                    return ln.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return platform.platform()


def build_report(error: str = "", lines: int = LOG_LINES) -> str:
    """The full, sanitized report: versions, the error message and the last log lines."""
    head = [f"{APP_NAME} {__version__} - error report",
            f"Date: {time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"System: {system_name()} | Python {platform.python_version()}",
            f"Mode: {'packaged build' if getattr(sys, 'frozen', False) else 'from source'}",
            "", "[Error]", (error or "(no error message recorded)").strip(), "",
            f"[Log - last {lines} lines]"]
    body = log.tail(lines) or ["(empty)"]
    return sanitize_log_for_report("\n".join(head + body))


def issue_url(title: str, report: str, saved_to: str = "", copied: bool = True, limit: int = URL_LIMIT) -> str:
    """Pre-filled GitHub "new issue" URL no longer than ``limit`` characters (the oldest log lines are cut first)."""
    title = sanitize_log_for_report(title).replace("\n", " ").strip()[:120] or "Error report"
    where = []
    if copied:
        where.append("the full sanitized log is in your clipboard - press Ctrl+V / Paste to add it here")
    if saved_to:
        where.append(f"it is also saved to {sanitize_log_for_report(saved_to)}")
    note = ("_Describe what you were doing when the error happened._\n\n"
            + (("Note: " + "; ".join(where) + ".\n\n") if where else ""))
    lines = report.splitlines()

    def make(n_lines: int) -> str:
        kept = lines[-n_lines:] if n_lines else []
        cut = "(older lines cut - see the full report)\n" if n_lines < len(lines) else ""
        body = note + "```\n" + cut + "\n".join(kept) + "\n```\n"
        return f"{ISSUES_URL}?title={quote(title, safe='')}&body={quote(body, safe='')}"

    n = len(lines)
    url = make(n)
    while len(url) > limit and n > 0:
        n = max(0, n - max(1, n // 8))
        url = make(n)
    return url[:limit] if len(url) > limit else url


def save_report(text: str, directory: str | None = None) -> str:
    directory = directory or os.path.expanduser("~/Downloads")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, REPORT_FILE)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def prepare(error: str, copy, directory: str | None = None) -> dict:
    """Build, clipboard-copy (``copy(text) -> bool``) and save the report; returns text/path/copied/url."""
    text = build_report(error)
    copied = bool(copy(text))
    try:
        path = save_report(text, directory)
    except OSError:
        path = ""
    title = "Error report: " + ((error or "").strip().splitlines() or ["unexpected error"])[0]
    return {"text": text, "path": path, "copied": copied,
            "url": issue_url(title, text, saved_to=path.replace(os.path.expanduser("~"), "~") if path else "",
                             copied=copied)}
