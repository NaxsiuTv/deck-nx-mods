"""Nexus Mods API client.

* GraphQL v2 (public): browsing, search, mod details, file lists.
* REST v1 (personal API key): key validation, trending, tracked mods, download links.
"""
from __future__ import annotations

import html
import re
import threading
import time

import requests

from . import APP_NAME, __version__, log

V1 = "https://api.nexusmods.com/v1"
V2 = "https://api.nexusmods.com/v2/graphql"
RATE_LOW = 5            # remaining requests at which we start slowing down
RATE_SLOW_DELAY = 1.0   # seconds between requests while the quota is nearly used up
RATE_BLOCK_SECONDS = 60  # pause after the quota hit zero / HTTP 429 when Nexus gives no Retry-After
TIMEOUT = 20

SORTS = {
    "downloads": "Most downloaded",
    "endorsements": "Highest rated",
    "createdAt": "Newest",
    "updatedAt": "Recently updated",
    "name": "Name (A-Z)",
}

MOD_FIELDS = """modId name summary author version adultContent downloads endorsements
thumbnailUrl thumbnailLargeUrl pictureUrl updatedAt createdAt uploader { name } game { id domainName }"""


STOP_WORDS = {"the", "a", "an", "of", "and", "for", "to", "in", "on", "by", "with"}


def search_tokens(text: str) -> list[str]:
    """'Sana - The Healing Sign' -> ['sana', 'the', 'healing', 'sign'] (lowercase words, punctuation dropped)."""
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def mod_matches(mod: dict, tokens: list[str]) -> bool:
    """Every typed word appears (as a substring) in the mod's name or summary, in any order."""
    hay = " ".join(search_tokens((mod.get("name") or "") + " " + (mod.get("summary") or "")))
    return all(t in hay for t in tokens)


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
            "created": n.get("createdAt") or "",
            "uploader": (n.get("uploader") or {}).get("name") or "",
            "picture_large": n.get("thumbnailLargeUrl") or "",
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
        "created": n.get("created_time") or "",
        "uploader": n.get("uploaded_by") or "",
        "picture_large": "",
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
        self._blocked_until = 0.0            # time.monotonic() until which we do not call Nexus
        self._blocked_what = ""

    # ------------------------------------------------------------ rate limits
    @staticmethod
    def _int(value) -> int | None:
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return None

    def _rate_check(self) -> None:
        """Call before every request: refuse while paused, slow down when the quota is nearly gone."""
        left = self._blocked_until - time.monotonic()
        if left > 0:
            raise NexusError(f"Nexus Mods {self._blocked_what or 'rate'} limit reached. "
                             f"Wait about {int(left) + 1} s and try again.", 429)
        remaining = [v for v in (self._int(self.rate_hourly), self._int(self.rate_daily)) if v is not None]
        if remaining and min(remaining) < RATE_LOW:
            time.sleep(RATE_SLOW_DELAY)

    def _rate_note(self, r) -> None:
        """Call after every response: remember the remaining quota and pause when it is used up or on a 429."""
        h = r.headers
        self.rate_daily = h.get("X-RL-Daily-Remaining", self.rate_daily)
        self.rate_hourly = h.get("X-RL-Hourly-Remaining", self.rate_hourly)
        hourly, daily = self._int(h.get("X-RL-Hourly-Remaining")), self._int(h.get("X-RL-Daily-Remaining"))
        if r.status_code == 429 or hourly == 0 or daily == 0:
            wait = self._int(h.get("Retry-After")) or RATE_BLOCK_SECONDS
            self._blocked_until = time.monotonic() + max(1, wait)
            self._blocked_what = "daily" if daily == 0 else "hourly" if hourly == 0 else "request"
            log.warning("Nexus rate limit (%s): pausing requests for %s s", self._blocked_what, wait)

    # ---------------------------------------------------------------- v1 REST
    def _v1(self, path: str, params: dict | None = None):
        if not self.api_key:
            raise NexusError("No Nexus Mods API key - set it in Settings.")
        self._rate_check()
        try:
            r = self.session.get(V1 + path, params=params, timeout=TIMEOUT,
                                 headers={"apikey": self.api_key})
        except requests.RequestException as e:
            raise NexusError(f"Network error: {e}") from e
        self._rate_note(r)
        if r.status_code == 200:
            return r.json()
        try:
            msg = r.json().get("message") or r.text
        except ValueError:
            msg = r.text
        if r.status_code == 401:
            raise NexusError("Invalid API key.", 401)
        if r.status_code == 403 and "download_link" in path:
            raise PremiumRequired(
                "Direct downloads need a Premium account. Use the \"Mod Manager Download\" "
                "button on the mod page (nxm:// link), or install a file you downloaded in a browser.", 403)
        if r.status_code == 429:
            raise NexusError("Nexus Mods rate limit reached. Try again later.", 429)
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
        self._rate_check()
        try:
            r = self.session.post(V2, json={"query": query, "variables": variables or {}},
                                  timeout=TIMEOUT, headers=headers)
        except requests.RequestException as e:
            raise NexusError(f"Network error: {e}") from e
        self._rate_note(r)
        if r.status_code == 401 and self.api_key:
            # Retry anonymously – browsing does not need the key.
            r = self.session.post(V2, json={"query": query, "variables": variables or {}},
                                  timeout=TIMEOUT, headers={"Content-Type": "application/json"})
            self._rate_note(r)
        if r.status_code == 429:
            raise NexusError("Nexus Mods rate limit reached. Try again later.", 429)
        try:
            payload = r.json()
        except ValueError:
            raise NexusError(f"Nexus GraphQL {r.status_code}: invalid response", r.status_code)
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
            raise NexusError(f"No game with domain \"{domain}\" was found on Nexus Mods.")
        with self._lock:
            self._game_ids[domain] = int(game["id"])
        return int(game["id"])

    def browse(self, domain: str, sort: str = "downloads", search: str = "",
               show_adult: bool = False, offset: int = 0, count: int = 20,
               language: str = "", extra: dict | None = None) -> tuple[list[dict], int]:
        flt: dict = {"gameDomainName": [{"value": domain}]}
        if language:
            flt["languageName"] = [{"value": language}]
        if search.strip():
            flt["nameStemmed"] = [{"value": search.strip(), "op": "MATCHES"}]
        if extra:
            flt.update(extra)
        if not show_adult:
            flt["adultContent"] = [{"value": False}]
        direction = "ASC" if sort == "name" else "DESC"
        q = """query($f:ModsFilter,$s:[ModsSort!],$o:Int,$c:Int){
                 mods(filter:$f, sort:$s, offset:$o, count:$c){ totalCount nodes { %s } } }""" % MOD_FIELDS
        data = self._gql(q, {"f": flt, "s": [{sort: {"direction": direction}}], "o": offset, "c": count})
        mods = data.get("mods") or {}
        return [_norm_mod(n) for n in mods.get("nodes") or []], int(mods.get("totalCount") or 0)

    def search_mods(self, domain: str, text: str, sort: str = "downloads", show_adult: bool = False,
                    offset: int = 0, count: int = 24, language: str = "", scan_pages: int = 8) -> tuple[list[dict], int]:
        """Find mods by (part of) their name: punctuation and word order do not matter.

        Tries the GraphQL name index (stemmed words), a WILDCARD name filter and the description index; if all of
        them come back empty or fail, scans several pages of the game's mods locally and keeps the ones whose
        name or summary contains every typed word."""
        toks = search_tokens(text)
        if not toks:
            return self.browse(domain, sort, "", show_adult, offset, count, language)
        core = [t for t in toks if t not in STOP_WORDS] or toks
        attempts: list[tuple[str, dict]] = [("nameStemmed", {"nameStemmed": [{"value": " ".join(toks), "op": "MATCHES"}]})]
        if core != toks:
            attempts.append(("core", {"nameStemmed": [{"value": " ".join(core), "op": "MATCHES"}]}))
        attempts.append(("wildcard", {"name": [{"value": "*" + "*".join(core) + "*", "op": "WILDCARD"}]}))
        attempts.append(("description", {"description": [{"value": " ".join(core), "op": "MATCHES"}]}))
        for i, (label, extra) in enumerate(attempts):
            try:
                mods, total = self.browse(domain, sort, "", show_adult, offset, count, language, extra=extra)
            except NexusError as e:
                log.warning("mod search (%s) failed: %s", label, e)
                continue
            if label == "description":                       # the description index is loose: keep real matches
                mods = [m for m in mods if mod_matches(m, core)]
                total = len(mods)
            if mods:
                return mods, total
        if offset:                                           # the local scan returns everything at once
            return [], 0
        found: list[dict] = []
        for page in range(scan_pages):
            try:
                mods, total = self.browse(domain, sort, "", show_adult, page * 100, 100, language)
            except NexusError as e:
                log.warning("local mod scan failed: %s", e)
                break
            found += [m for m in mods if mod_matches(m, core)]
            if not mods or (page + 1) * 100 >= total:
                break
        return found[:count * 3], len(found)

    def mod(self, domain: str, mod_id: int, game_id: int | None = None, quiet: bool = False) -> dict | None:
        try:
            gid = game_id or self.game_id(domain)
            q = "query($m:ID!,$g:ID!){ mod(modId:$m, gameId:$g){ %s description } }" % MOD_FIELDS
            data = self._gql(q, {"m": mod_id, "g": gid})
            node = data.get("mod")
            if not node:
                raise NexusError(f"Mod #{mod_id} does not exist or is hidden.")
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

    # ------------------------------------------------------------ collections
    def collection(self, slug: str, domain: str | None = None, adult: bool = True) -> dict:
        """One collection with its latest published revision and the mods it contains."""
        q = """query($s:String!,$d:String,$a:Boolean){ collection(slug:$s, domainName:$d, viewAdultContent:$a){
                 %s description updatedAt createdAt
                 latestPublishedRevision{ id revisionNumber modCount totalSize downloadLink installationInfo adultContent
                   modFiles{ fileId version optional updatePolicy
                     file{ modId name version sizeInBytes mod{ name author uploader{ name } thumbnailUrl pictureUrl } } } }
               } }""" % COLLECTION_FIELDS
        data = self._gql(q, {"s": slug, "d": domain, "a": adult})
        node = data.get("collection")
        if not node:
            raise NexusError(f"Collection \"{slug}\" was not found.")
        return _norm_collection(node, full=True)

    def collections(self, domain: str, sort: str = "downloads", search: str = "", show_adult: bool = False,
                    offset: int = 0, count: int = 20) -> tuple[list[dict], int]:
        flt: dict = {"gameDomain": [{"value": domain}]}
        if search.strip():
            flt["generalSearch"] = [{"value": search.strip()}]
        if not show_adult:
            flt["adultContent"] = [{"value": False}]
        q = """query($f:CollectionsSearchFilter,$s:[CollectionsSearchSort!],$o:Int,$c:Int){
                 collectionsV2(filter:$f, sort:$s, offset:$o, count:$c, viewUserBlockedContent:false){
                   totalCount nodes{ %s latestPublishedRevision{ revisionNumber modCount totalSize } } } }""" % COLLECTION_FIELDS
        data = self._gql(q, {"f": flt, "s": [{COLLECTION_SORTS.get(sort, "downloads"): {"direction": "DESC"}}],
                             "o": offset, "c": count})
        page = data.get("collectionsV2") or {}
        return [_norm_collection(n) for n in page.get("nodes") or []], int(page.get("totalCount") or 0)

    def collection_bugs(self, slug: str, domain: str | None = None, status: str = "open",
                        count: int = 30) -> tuple[list[dict], int]:
        q = """query($s:String!,$d:String,$st:BugReportStatus!,$n:Int){ collection(slug:$s, domainName:$d, viewAdultContent:true){
                 bugReports(status:$st, first:$n){ totalCount nodes{ id title status closureReason collectionRevisionNumber
                   createdAt updatedAt description reporter{ name }
                   commentThread{ comments(first:1){ totalCount } } } } } }"""
        data = self._gql(q, {"s": slug, "d": domain, "st": status, "n": count})
        conn = ((data.get("collection") or {}).get("bugReports")) or {}
        out = []
        for b in conn.get("nodes") or []:
            comments = (((b.get("commentThread") or {}).get("comments")) or {}).get("totalCount") or 0
            out.append(bug_dict(title=b.get("title"), status=b.get("status"), reason=b.get("closureReason"),
                                version=f"rev {b.get('collectionRevisionNumber')}" if b.get("collectionRevisionNumber") else "",
                                replies=int(comments), last=b.get("updatedAt") or b.get("createdAt") or "",
                                created=b.get("createdAt") or "", author=(b.get("reporter") or {}).get("name") or "",
                                text=b.get("description") or ""))
        return out, int(conn.get("totalCount") or 0)

    def collection_manifest(self, revision_link: str) -> dict:
        """collection.json of a revision (mods with FOMOD choices). Needs a personal API key."""
        if not self.api_key:
            raise NexusError("The collection manifest needs your Nexus Mods API key.")
        url = revision_link if revision_link.startswith("http") else "https://api.nexusmods.com" + revision_link
        try:
            r = self.session.get(url, timeout=TIMEOUT, headers={"apikey": self.api_key})
        except requests.RequestException as e:
            raise NexusError(f"Network error: {e}") from e
        if r.status_code in (401, 403):
            raise NexusError("Nexus refused the manifest request (check your API key).", r.status_code)
        if r.status_code != 200:
            raise NexusError(f"Manifest request failed ({r.status_code}).", r.status_code)
        try:
            payload = r.json()
        except ValueError:
            raise NexusError("Invalid manifest response.")
        links = payload.get("download_links") if isinstance(payload, dict) else payload
        for item in links or []:
            uri = item.get("URI") or item.get("uri") or item.get("url") if isinstance(item, dict) else item
            if uri:
                return {"uri": uri}
        raise NexusError("Nexus returned no manifest download link.")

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
        """Nexus mod requirements ("this mod needs ...") for several mods."""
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
                raise NexusError(f"Download failed (HTTP {r.status_code}).", r.status_code)
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            tmp = dest + ".part"
            with open(tmp, "wb") as fh:
                for chunk in r.iter_content(chunk_size=256 * 1024):
                    if cancel is not None and cancel.is_set():
                        raise NexusError("Cancelled.")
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


_ZERO_WIDTH = re.compile("[\u200b-\u200f\u2060-\u2064\ufeff\u00ad\u202a-\u202e\u2066-\u2069\x00]")


def clean_text(text: str) -> str:
    return _ZERO_WIDTH.sub("", _EMOJI.sub("", html.unescape(text or ""))).strip()


def strip_markup(text: str) -> str:
    """Turn Nexus BBCode/HTML descriptions into plain readable text."""
    if not text:
        return ""
    t = _ZERO_WIDTH.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    t = _HTML_BR.sub("\n", t)
    t = re.sub(r"\n\s*\n(\s*\n)+", "\n\n", t)
    t = _IMG.sub("", t)
    t = _YT.sub("[video]", t)
    t = _URL.sub(lambda m: m.group(2), t)
    t = re.sub(r"\[\*\]", "- ", t)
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


COLLECTION_FIELDS = """slug name summary endorsements totalDownloads adultContent updatedAt
user{ name } game{ domainName name id } tileImage{ url thumbnailUrl(size:med) }"""
COLLECTION_SORT_LABELS = {"downloads": "Most downloaded", "endorsements": "Most endorsed", "rating": "Top rated",
                          "createdAt": "Newest", "updatedAt": "Recently updated"}
COLLECTION_SORTS = {"downloads": "downloads", "endorsements": "endorsements", "createdAt": "createdAt",
                    "updatedAt": "updatedAt", "rating": "rating"}
COLLECTION_RE = re.compile(r"nexusmods\.com/(?:games/)?([a-z0-9_]+)/collections/([a-z0-9]+)", re.I)
SLUG_RE = re.compile(r"^[a-z0-9]{4,12}$", re.I)


def parse_collection_ref(text: str) -> tuple[str | None, str | None]:
    """A collection link (or just its slug) -> (slug, game domain or None)."""
    t = (text or "").strip()
    m = COLLECTION_RE.search(t)
    if m:
        return m.group(2).lower(), m.group(1).lower()
    m = re.search(r"/collections/([a-z0-9]+)", t, re.I)
    if m:
        return m.group(1).lower(), None
    if SLUG_RE.match(t):
        return t.lower(), None
    return None, None


def bug_dict(title="", status="", reason="", version="", replies=0, last="", created="", author="", text="") -> dict:
    st = (status or "").lower()
    if st == "closed":
        label = {"fixed": "Fixed", "not_a_bug": "Not a bug", "wont_fix": "Won't fix",
                 "duplicate": "Duplicate", "cannot_reproduce": "Can't reproduce"}.get((reason or "").lower(),
                                                                                         (reason or "Closed").replace("_", " ").capitalize())
    else:
        label = "Open"
    return {"title": clean_text(title) or "(untitled)", "status": label, "closed": st == "closed",
            "version": version, "replies": replies, "last": last, "created": created,
            "author": author, "text": strip_markup(text or "")}


def _norm_collection(n: dict, full: bool = False) -> dict:
    rev = n.get("latestPublishedRevision") or {}
    game = n.get("game") or {}
    img = n.get("tileImage") or {}
    out = {
        "slug": n.get("slug") or "",
        "name": clean_text(n.get("name")),
        "summary": clean_text(n.get("summary")),
        "author": (n.get("user") or {}).get("name") or "",
        "endorsements": int(n.get("endorsements") or 0),
        "downloads": int(n.get("totalDownloads") or 0),
        "adult": bool(n.get("adultContent")),
        "updated": n.get("updatedAt") or "",
        "domain": game.get("domainName") or "",
        "game_name": game.get("name") or "",
        "thumbnail": img.get("thumbnailUrl") or img.get("url") or "",
        "image": img.get("url") or "",
        "revision": int(rev.get("revisionNumber") or 0),
        "mod_count": int(rev.get("modCount") or 0),
        "size": int(rev.get("totalSize") or 0),
    }
    if full:
        out["description"] = strip_markup(n.get("description") or "")
        out["install_info"] = strip_markup(rev.get("installationInfo") or "")
        out["download_link"] = rev.get("downloadLink") or ""
        mods = []
        for mf in rev.get("modFiles") or []:
            f = mf.get("file") or {}
            m = f.get("mod") or {}
            mods.append({
                "mod_id": int(f.get("modId") or 0), "file_id": int(mf.get("fileId") or 0),
                "name": clean_text(m.get("name") or f.get("name")), "file_name": clean_text(f.get("name")),
                "version": mf.get("version") or f.get("version") or "", "optional": bool(mf.get("optional")),
                "size": int(f.get("sizeInBytes") or 0), "author": m.get("author") or (m.get("uploader") or {}).get("name") or "",
                "thumbnail": m.get("thumbnailUrl") or m.get("pictureUrl") or "", "choices": None,
            })
        out["mods"] = mods
    return out


_IMG_BB = re.compile(r"\[img(?:=[^\]]*)?\]\s*(https?://[^\s\[\]]+?)\s*\[/img\]", re.I)
_IMG_HTML = re.compile(r"<img[^>]+src=[\"']?(https?://[^\"'\s>]+)", re.I)
_IMG_JUNK = re.compile(r"patreon|paypal|ko-?fi|donat|buymeacoffee|button|logo|badge|emoji|smil|divider|separator|"
                       r"line[-_.]|banner-?small|shields\.io|icon|signature", re.I)
_IMG_EXT = re.compile(r"\.(?:jpe?g|png|webp|gif)(?:\?.*)?$", re.I)


def gallery_urls(mod: dict, limit: int = 24) -> list[str]:
    """Pictures for the gallery: the mod's main image, then every image used in its description.

    The public Nexus API has no per-mod image list, so screenshots the author embedded in the
    description are the closest thing to a gallery.
    """
    urls: list[str] = []

    seen: set[str] = set()

    def add(u: str) -> None:
        u = (u or "").strip()
        base = u.rsplit("/", 1)[-1].split("?")[0].lower()
        if u.startswith("http") and u not in urls and base not in seen:
            seen.add(base)
            urls.append(u)

    add(mod.get("picture_large") or "")
    add(mod.get("picture") or mod.get("thumbnail") or "")
    raw = mod.get("description") or ""
    for rx in (_IMG_BB, _IMG_HTML):
        for m in rx.finditer(raw):
            u = html.unescape(m.group(1))
            if _IMG_JUNK.search(u):
                continue                               # donation buttons, logos, dividers, emoji
            if _IMG_EXT.search(u) or "nexusmods" in u or "imgur" in u or "staticdelivery" in u:
                add(u)
    return urls[:limit]


def vtag(version) -> str:
    """'1.2' -> 'v1.2' (but 'v1.2' stays 'v1.2')."""
    v = str(version or "").strip()
    return v if not v or v[:1] in "vV" else "v" + v


def fmt_date(value) -> str:
    """ISO timestamp / unix time -> '2026-05-17'."""
    if not value:
        return "-"
    if isinstance(value, (int, float)):
        import datetime
        return datetime.datetime.fromtimestamp(value, datetime.timezone.utc).strftime("%Y-%m-%d")
    return str(value)[:10]


def human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


def files_pl(n: int) -> str:
    return "1 file" if n == 1 else f"{n} files"


def human_count(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 10_000:
        return f"{n // 1000}k"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)
