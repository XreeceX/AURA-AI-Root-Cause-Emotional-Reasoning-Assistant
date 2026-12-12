"""Opt-in web lookups: places (OpenStreetMap) and jobs (Remotive, Arbeitnow).

What leaves the machine: only the search words and a place name, to one of three fixed
hosts, with a generic User-Agent. Nothing from your profile or memory. Safeguards:
  * disabled unless AURA_WEB_LOOKUPS_ENABLED=true
  * https only, fixed host allow-list, response size cap, short timeout
  * a query that trips the privacy router is refused, not sent
  * every request is written to the audit log
  * results keep short factual fields only (no free-text descriptions), because
    web content is untrusted and could carry instructions aimed at the model
  * polite use: >= 1.1 s between OpenStreetMap calls, 10 minute result cache
"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Tuple

from ..core import audit, gate
from ..core.profile import load_profile, private_topics
from ..settings import settings

ALLOWED_HOSTS = {"nominatim.openstreetmap.org", "remotive.com", "www.arbeitnow.com"}
MAX_BYTES = 2_000_000
TIMEOUT = 15
CACHE_SECONDS = 600
USER_AGENT = "AURA-personal-assistant/1.0 (local, single user)"

_cache: Dict[str, Tuple[float, Any]] = {}
_last_osm_call = 0.0


class LookupError_(RuntimeError):
    pass


def enabled() -> bool:
    return bool(settings.web_lookups_enabled)


def _ensure(query: str) -> None:
    if not enabled():
        raise LookupError_("Web lookups are turned off. To allow them, set AURA_WEB_LOOKUPS_ENABLED=true in .env. "
                           "That sends only your search words (never your data) to openstreetmap.org, remotive.com and arbeitnow.com.")
    if not query.strip():
        raise LookupError_("empty search")
    d = gate.classify(query, private_topics(load_profile()))  # search words go to a third party: full check
    if d.route == "local":
        raise LookupError_("That search looks private, so it was not sent to any website.")


def _get_json(url: str, params: Dict[str, str]) -> Any:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
        raise LookupError_(f"blocked: {parsed.hostname} is not an allowed lookup host")
    full = url + "?" + urllib.parse.urlencode(params)
    key = full
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    global _last_osm_call
    if parsed.hostname == "nominatim.openstreetmap.org":
        wait = 1.1 - (time.time() - _last_osm_call)
        if wait > 0:
            time.sleep(wait)
        _last_osm_call = time.time()
    audit.log("web_lookup", host=parsed.hostname, query=params.get("q") or params.get("search") or "")
    req = urllib.request.Request(full, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            raw = r.read(MAX_BYTES + 1)
    except (urllib.error.URLError, OSError) as e:
        raise LookupError_(f"lookup failed ({e})") from None
    if len(raw) > MAX_BYTES:
        raise LookupError_("lookup response was too large")
    try:
        data = json.loads(raw)
    except ValueError:
        raise LookupError_("lookup returned something that was not JSON") from None
    _cache[key] = (time.time(), data)
    return data


def _short(value: Any, n: int = 160) -> str:
    return " ".join(str(value or "").split())[:n]


def search_places(query: str, near: str = "", limit: int = 5) -> List[Dict[str, str]]:
    _ensure(query)
    text = f"{query} {near}".strip()
    data = _get_json("https://nominatim.openstreetmap.org/search",
                     {"q": text, "format": "jsonv2", "limit": str(max(1, min(limit, 10))), "addressdetails": "0"})
    return [{"name": _short(p.get("name") or p.get("display_name", "").split(",")[0], 100),
             "address": _short(p.get("display_name"), 200), "type": _short(p.get("type"), 40),
             "map": f"https://www.openstreetmap.org/?mlat={p.get('lat')}&mlon={p.get('lon')}#map=18/{p.get('lat')}/{p.get('lon')}"}
            for p in data if isinstance(p, dict)][:limit]


def search_jobs(query: str, location: str = "", limit: int = 5) -> List[Dict[str, str]]:
    _ensure(query)
    limit = max(1, min(limit, 10))
    out: List[Dict[str, str]] = []
    remote = _get_json("https://remotive.com/api/remote-jobs", {"search": query, "limit": str(limit)})
    for j in (remote.get("jobs") or []) if isinstance(remote, dict) else []:
        out.append({"title": _short(j.get("title"), 120), "company": _short(j.get("company_name"), 80),
                    "location": _short(j.get("candidate_required_location") or "Remote", 80),
                    "salary": _short(j.get("salary"), 60), "url": _short(j.get("url"), 300), "source": "remotive.com"})
    words = [w for w in query.lower().split() if len(w) > 2]
    board = _get_json("https://www.arbeitnow.com/api/job-board-api", {"search": query})
    for j in (board.get("data") or []) if isinstance(board, dict) else []:
        title = str(j.get("title", ""))
        if words and not any(w in title.lower() or w in " ".join(j.get("tags") or []).lower() for w in words):
            continue
        if location and location.lower() not in str(j.get("location", "")).lower() and not j.get("remote"):
            continue
        out.append({"title": _short(title, 120), "company": _short(j.get("company_name"), 80),
                    "location": _short(j.get("location"), 80), "salary": "", "url": _short(j.get("url"), 300),
                    "source": "arbeitnow.com"})
    return out[:limit * 2]
