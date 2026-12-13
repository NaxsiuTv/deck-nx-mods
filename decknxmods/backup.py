"""Export / import of the DeckNxMods configuration (settings, game profiles, mod registries, mod profiles)."""
from __future__ import annotations

import json
import os
import time
import zipfile

from . import APP_NAME, __version__, config

SECRET_KEYS = ("api_key", "github_token")
MANIFEST = "backup.json"


def _sources() -> list[tuple[str, str]]:
    """(arcname prefix, folder) pairs that are saved. Staged mod files are NOT included (they can be huge)."""
    return [("config", config.CONFIG_DIR), ("installed", config.INSTALLED_DIR)]


def default_name(dest_dir: str | None = None) -> str:
    return os.path.join(dest_dir or os.path.expanduser("~/Downloads"),
                        f"{APP_NAME}-backup-{time.strftime('%Y-%m-%d')}.zip")


def export_backup(dest: str | None = None, include_secrets: bool = False) -> str:
    """Write the zip and return its path. API key / token are left out unless include_secrets."""
    dest = dest or default_name()
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    count = 0
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for prefix, folder in _sources():
            for root, dirs, files in os.walk(folder):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for fn in files:
                    full = os.path.join(root, fn)
                    arc = prefix + "/" + os.path.relpath(full, folder).replace(os.sep, "/")
                    if arc == "config/settings.json" and not include_secrets:
                        try:
                            raw = json.load(open(full, encoding="utf-8"))
                        except (OSError, ValueError):
                            raw = {}
                        for k in SECRET_KEYS:
                            if k in raw:
                                raw[k] = ""
                        z.writestr(arc, json.dumps(raw, indent=2))
                    elif fn.endswith((".json", ".txt")) and not fn.startswith("queue"):
                        z.write(full, arc)
                    else:
                        continue
                    count += 1
        z.writestr(MANIFEST, json.dumps({"app": APP_NAME, "version": __version__, "files": count,
                                         "secrets_included": include_secrets,
                                         "created": time.strftime("%Y-%m-%d %H:%M:%S")}, indent=2))
    try:
        os.chmod(dest, 0o600)
    except OSError:
        pass
    return dest


def inspect(path: str) -> dict:
    """Manifest of a backup; raises ValueError if it is not a DeckNxMods backup."""
    try:
        with zipfile.ZipFile(path) as z:
            return json.loads(z.read(MANIFEST).decode("utf-8"))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as e:
        raise ValueError("This is not a DeckNxMods backup file.") from e


def import_backup(path: str, keep_current_secrets: bool = True) -> int:
    """Restore a backup over the current configuration. Returns the number of files restored."""
    inspect(path)
    keep = {}
    if keep_current_secrets:
        cur = config.read_json(config.SETTINGS_FILE, {})
        keep = {k: cur.get(k, "") for k in SECRET_KEYS if isinstance(cur, dict)}
    targets = dict(_sources())
    n = 0
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            prefix, _, rel = info.filename.partition("/")
            if info.is_dir() or prefix not in targets or not rel:
                continue
            base = os.path.abspath(targets[prefix])
            dest = os.path.abspath(os.path.join(base, *rel.split("/")))
            if os.path.commonpath([base, dest]) != base:           # never write outside the app folders
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with z.open(info) as src, open(dest, "wb") as out:
                out.write(src.read())
            n += 1
    if keep:
        cur = config.read_json(config.SETTINGS_FILE, {})
        cur = cur if isinstance(cur, dict) else {}
        for k, v in keep.items():
            if v or not cur.get(k):
                cur[k] = v if v else cur.get(k, "")
        config.atomic_write_json(config.SETTINGS_FILE, cur, private=True)
    return n
