"""Nexus Mods API client.

* GraphQL v2 (public): browsing, search, mod details, file lists.
* REST v1 (personal API key): key validation, trending, tracked mods, download links.
"""
from __future__ import annotations

import html
import re
import threading

import requests

from . import APP_NAME, __version__

V1 = "https://api.nexusmods.com/v1"
V2 = "https://api.nexusmods.com/v2/graphql"
TIMEOUT = 20

SORTS = {
    "downloads": "Najczęściej pobierane",
    "endorsements": "Najlepiej oceniane",
    "createdAt": "Najnowsze",
    "updatedAt": "Ostatnio zaktualizowane",
    "name": "Nazwa (A-Z)",
}

MOD_FIELDS = """modId name summary author version adultContent downloads endorsements
thumbnailUrl pictureUrl updatedAt createdAt uploader { name } game { id domainName }"""


class NexusError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class PremiumRequired(NexusError):
    pass


def _norm_mod(n: dict) -> dict:
    """Normalise a v1 or v2 mod object to one dict shape used by the UI."""
    if "modId" in n:  # v2
        game = n.get("game") or {}
        return {
            "mod_id": int(n.get("modId") or 0),
            "name": clean_text(n.get("name")),
            "summary": clean_text(n.get("summary")),
            "author": n.get("author") or (n.get("uploader") or {}).get("name") or "",
            "version": n.get("version") or "",
            "adult": bool(n.get("adultContent")),
            "downloads": int(n.get("downloads") or 0),
            "endorsements": int(n.get("endorsements") or 0),
            "thumbnail": n.get("thumbnailUrl") or n.get("pictureUrl") or "",
            "picture": n.get("pictureUrl") or n.get("thumbnailUrl") or "",
            "updated": n.get("updatedAt") or "",
            "game_id": game.get("id"),
            "domain": game.get("domainName"),
            "description": n.get("description") or "",
        }
    return {  # v1
        "mod_id": int(n.get("mod_id") or 0),
        "name": clean_text(n.get("name")),
        "summary": clean_text(n.get("summary")),
        "author": n.get("author") or n.get("uploaded_by") or "",
        "version": n.get("version") or "",
        "adult": bool(n.get("contains_adult_content")),
        "downloads": int(n.get("mod_downloads") or 0),
        "endorsements": int(n.get("endorsement_count") or 0),
        "thumbnail": n.get("picture_url") or "",
        "picture": n.get("picture_url") or "",
        "updated": n.get("updated_time") or "",
        "game_id": n.get("game_id"),
        "domain": n.get("domain_name"),
        "description": n.get("description") or "",
        "available": n.get("available", True),
    }


class NexusClient:
    def __init__(self, api_key: str = ""):
        self.api_key = api_key.strip()
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": f"{APP_NAME}/{__version__} (SteamOS; Linux x86_64)",
            "Application-Name": APP_NAME,
            "Application-Version": __version__,
            "Accept": "application/json",
        })
        self._game_ids: dict[str, int] = {}
        self._lock = threading.Lock()
        self.rate_daily: str | None = None
        self.rate_hourly: str | None = None

    # ---------------------------------------------------------------- v1 REST
    def _v1(self, path: str, params: dict | None = None):
        if not self.api_key:
            raise NexusError("Brak klucza API Nexus Mods – ustaw go w Ustawieniach.")
        try:
            r = self.session.get(V1 + path, params=params, timeout=TIMEOUT,
                                 headers={"apikey": self.api_key})
        except requests.RequestException as e:
            raise NexusError(f"Błąd sieci: {e}") from e
        self.rate_daily = r.headers.get("X-RL-Daily-Remaining", self.rate_daily)
        self.rate_hourly = r.headers.get("X-RL-Hourly-Remaining", self.rate_hourly)
        if r.status_code == 200:
            return r.json()
        try:
            msg = r.json().get("message") or r.text
        except ValueError:
            msg = r.text
        if r.status_code == 401:
            raise NexusError("Nieprawidłowy klucz API.", 401)
        if r.status_code == 403 and "download_link" in path:
            raise PremiumRequired(
                "Bezpośrednie pobieranie wymaga konta Premium. Użyj przycisku "
                "„Mod Manager Download” na stronie moda (link nxm://).", 403)
        if r.status_code == 429:
            raise NexusError("Przekroczono limit zapytań Nexus Mods. Spróbuj później.", 429)
        raise NexusError(f"Nexus API {r.status_code}: {str(msg)[:200]}", r.status_code)

    def validate(self) -> dict:
        return self._v1("/users/validate.json")

    def trending(self, domain: str) -> list[dict]:
        return [_norm_mod(m) for m in self._v1(f"/games/{domain}/mods/trending.json")
                if m.get("available", True) and m.get("status", "published") == "published"]

    def tracked(self, domain: str) -> list[dict]:
        items = self._v1("/user/tracked_mods.json")
        ids = [int(i["mod_id"]) for i in items if i.get("domain_name") == domain]
        if not ids:
            return []
        game_id = self.game_id(domain)
        q = """query($ids:[CompositeDomainWithIdInput!]!){ legacyModsByDomain(ids:$ids, count:100)
               { nodes { %s } } }""" % MOD_FIELDS
        try:
            data = self._gql(q, {"ids": [{"gameDomain": domain, "modId": i} for i in ids[:100]]})
            return [_norm_mod(n) for n in data["legacyModsByDomain"]["nodes"]]
        except NexusError:
            # Fallback: fetch one by one via v2 `mod` query.
            return [m for m in (self.mod(domain, i, game_id, quiet=True) for i in ids[:40]) if m]

    def download_links(self, domain: str, mod_id: int, file_id: int,
                       key: str | None = None, expires: str | None = None) -> list[dict]:
        params = {"key": key, "expires": expires} if key and expires else None
        return self._v1(f"/games/{domain}/mods/{mod_id}/files/{file_id}/download_link.json", params)

    # ------------------------------------------------------------- v2 GraphQL
    def _gql(self, query: str, variables: dict | None = None) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["apikey"] = self.api_key
        try:
            r = self.session.post(V2, json={"query": query, "variables": variables or {}},
                                  timeout=TIMEOUT, headers=headers)
        except requests.RequestException as e:
            raise NexusError(f"Błąd sieci: {e}") from e
        if r.status_code == 401 and self.api_key:
            # Retry anonymously – browsing does not need the key.
            r = self.session.post(V2, json={"query": query, "variables": variables or {}},
                                  timeout=TIMEOUT, headers={"Content-Type": "application/json"})
        try:
            payload = r.json()
        except ValueError:
            raise NexusError(f"Nexus GraphQL {r.status_code}: niepoprawna odpowiedź", r.status_code)
        if payload.get("errors") and not payload.get("data"):
            raise NexusError("Nexus GraphQL: " + "; ".join(
                e.get("message", "?") for e in payload["errors"])[:300], r.status_code)
        return payload.get("data") or {}

    def game_id(self, domain: str) -> int:
        with self._lock:
            if domain in self._game_ids:
                return self._game_ids[domain]
        data = self._gql("query($d:String){ game(domainName:$d){ id name } }", {"d": domain})
        game = data.get("game")
        if not game:
            raise NexusError(f"Nie znaleziono gry o domenie „{domain}” na Nexus Mods.")
        with self._lock:
            self._game_ids[domain] = int(game["id"])
        return int(game["id"])

    def browse(self, domain: str, sort: str = "downloads", search: str = "",
               show_adult: bool = False, offset: int = 0, count: int = 20,
               language: str = "") -> tuple[list[dict], int]:
        flt: dict = {"gameDomainName": [{"value": domain}]}
        if language:
            flt["languageName"] = [{"value": language}]
        if search.strip():
            flt["nameStemmed"] = [{"value": search.strip(), "op": "MATCHES"}]
        if not show_adult:
            flt["adultContent"] = [{"value": False}]
        direction = "ASC" if sort == "name" else "DESC"
        q = """query($f:ModsFilter,$s:[ModsSort!],$o:Int,$c:Int){
                 mods(filter:$f, sort:$s, offset:$o, count:$c){ totalCount nodes { %s } } }""" % MOD_FIELDS
        data = self._gql(q, {"f": flt, "s": [{sort: {"direction": direction}}], "o": offset, "c": count})
        mods = data.get("mods") or {}
        return [_norm_mod(n) for n in mods.get("nodes") or []], int(mods.get("totalCount") or 0)

    def mod(self, domain: str, mod_id: int, game_id: int | None = None, quiet: bool = False) -> dict | None:
        try:
            gid = game_id or self.game_id(domain)
            q = "query($m:ID!,$g:ID!){ mod(modId:$m, gameId:$g){ %s description } }" % MOD_FIELDS
            data = self._gql(q, {"m": mod_id, "g": gid})
            node = data.get("mod")
            if not node:
                raise NexusError(f"Mod #{mod_id} nie istnieje lub jest ukryty.")
            return _norm_mod(node)
        except NexusError:
            if quiet:
                return None
            raise

    def files(self, domain: str, mod_id: int, game_id: int | None = None) -> list[dict]:
        gid = game_id or self.game_id(domain)
        q = """query($m:ID!,$g:ID!){ modFiles(modId:$m, gameId:$g){
                 fileId name version category sizeInBytes date description primary } }"""
        data = self._gql(q, {"m": mod_id, "g": gid})
        order = {"MAIN": 0, "UPDATE": 1, "OPTIONAL": 2, "MISCELLANEOUS": 3, "OLD_VERSION": 4,
                 "ARCHIVED": 5, "DELETED": 6}
        files = []
        for f in data.get("modFiles") or []:
            files.append({
                "file_id": int(f["fileId"]),
                "name": clean_text(f.get("name")),
                "version": f.get("version") or "",
                "category": (f.get("category") or "MAIN").upper(),
                "size": int(f.get("sizeInBytes") or 0),
                "date": int(f.get("date") or 0),
                "description": strip_markup(f.get("description") or ""),
                "primary": bool(f.get("primary")),
            })
        files.sort(key=lambda f: (order.get(f["category"], 9), not f["primary"], -f["date"]))
        return [f for f in files if f["category"] not in ("ARCHIVED", "DELETED")]

    def preferences(self) -> dict:
        """Account preferences from the Nexus profile (needs a personal API key)."""
        data = self._gql("{ preferences { adult } }")
        return data.get("preferences") or {}

    def files_many(self, domain: str, mod_ids: list[int]) -> dict[int, list[dict]]:
        """File lists of several mods in one GraphQL request."""
        gid = self.game_id(domain)
        out: dict[int, list[dict]] = {}
        ids = [int(i) for i in mod_ids]
        for start in range(0, len(ids), 20):
            chunk = ids[start:start + 20]
            body = " ".join(f"m{i}: modFiles(modId: {i}, gameId: {gid}) "
                            "{ fileId name version category date primary sizeInBytes }" for i in chunk)
            data = self._gql("{ " + body + " }")
            for i in chunk:
                out[i] = [{"file_id": int(f["fileId"]), "name": clean_text(f.get("name")),
                           "version": f.get("version") or "", "category": (f.get("category") or "").upper(),
                           "date": int(f.get("date") or 0), "primary": bool(f.get("primary")),
                           "size": int(f.get("sizeInBytes") or 0)}
                          for f in (data.get(f"m{i}") or [])]
        return out

    def requirements_many(self, domain: str, mod_ids: list[int]) -> dict[int, list[dict]]:
        """Nexus mod requirements ("this mod needs …") for several mods."""
        gid = self.game_id(domain)
        out: dict[int, list[dict]] = {}
        ids = [int(i) for i in mod_ids]
        for start in range(0, len(ids), 15):
            chunk = ids[start:start + 15]
            body = " ".join(f"m{i}: mod(modId: {i}, gameId: {gid}) {{ name modRequirements {{ nexusRequirements "
                            "{ nodes { modId modName gameId url notes externalRequirement } } } } }" for i in chunk)
            data = self._gql("{ " + body + " }")
            for i in chunk:
                node = ((data.get(f"m{i}") or {}).get("modRequirements") or {}).get("nexusRequirements") or {}
                out[i] = [{"mod_id": int(r.get("modId") or 0), "name": clean_text(r.get("modName")),
                           "game_id": r.get("gameId"), "url": r.get("url") or "", "notes": clean_text(r.get("notes")),
                           "external": bool(r.get("externalRequirement"))}
                          for r in node.get("nodes") or []]
        return out

    def download(self, url: str, dest: str, progress=None, cancel: threading.Event | None = None,
                 throttle=None) -> str:
        with self.session.get(url, stream=True, timeout=TIMEOUT) as r:
            if r.status_code != 200:
                raise NexusError(f"Pobieranie nie powiodło się (HTTP {r.status_code}).", r.status_code)
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            tmp = dest + ".part"
            with open(tmp, "wb") as fh:
                for chunk in r.iter_content(chunk_size=256 * 1024):
                    if cancel is not None and cancel.is_set():
                        raise NexusError("Anulowano.")
                    if chunk:
                        fh.write(chunk)
                        done += len(chunk)
                        if throttle:
                            throttle(len(chunk))
                        if progress:
                            progress(done, total)
        import os
        os.replace(tmp, dest)
        return dest


# ------------------------------------------------------------------ helpers
_BB_TAG = re.compile(r"\[/?[a-zA-Z*]+(?:=[^\]]*)?\]")
_HTML_BR = re.compile(r"<br\s*/?>", re.I)
_HTML_TAG = re.compile(r"<[^>]+>")
_IMG = re.compile(r"\[img[^\]]*\].*?\[/img\]", re.I | re.S)
_URL = re.compile(r"\[url=([^\]]*)\](.*?)\[/url\]", re.I | re.S)
_YT = re.compile(r"\[youtube\].*?\[/youtube\]", re.I | re.S)
# Emoji / pictographs: typical UI fonts have no glyphs for them (they render as boxes).
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0000FE0F\U0000200D\U00002B00-\U00002BFF]")


def clean_text(text: str) -> str:
    return _EMOJI.sub("", html.unescape(text or "")).strip()


def strip_markup(text: str) -> str:
    """Turn Nexus BBCode/HTML descriptions into plain readable text."""
    if not text:
        return ""
    t = text.replace("\r\n", "\n")
    t = _HTML_BR.sub("\n", t)
    t = re.sub(r"\n\s*\n(\s*\n)+", "\n\n", t)
    t = _IMG.sub("", t)
    t = _YT.sub("[wideo]", t)
    t = _URL.sub(lambda m: m.group(2), t)
    t = re.sub(r"\[\*\]", "• ", t)
    t = _BB_TAG.sub("", t)
    t = _HTML_TAG.sub("", t)
    t = _EMOJI.sub("", html.unescape(html.unescape(t)))
    lines = [ln.rstrip() for ln in t.split("\n")]
    out, blank = [], 0
    for ln in lines:
        if ln.strip():
            out.append(ln.strip())
            blank = 0
        else:
            blank += 1
            if blank == 1 and out:
                out.append("")
    return "\n".join(out).strip()


def human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


def files_pl(n: int) -> str:
    if n == 1:
        return "1 plik"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} pliki"
    return f"{n} plików"


def human_count(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f} mln"
    if n >= 1_000:
        return f"{n / 1_000:.1f} tys."
    return str(n)
