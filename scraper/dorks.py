"""ATS discovery by Boolean "dork" search.

Idea (the LinkedIn post this came from): many companies publish jobs only on their ATS (Lever, Greenhouse, Ashby,
Workable ...). A web search such as

    site:jobs.lever.co ("Strategy Manager" OR "Chief of Staff") ("Bangalore" OR "Bengaluru")

lists companies that are hiring for the role in the place. We do NOT use the search hits as jobs (a snippet has no
description, pay or experience). We use them to find COMPANIES: every hit URL is turned into an ATS tenant with
`sources.ats_from_url`, new tenants go onto the auto-watchlist, and from then on the scan reads the whole portal
through the ATS's own API like any other watchlist company.

Search providers (free first). Google itself is not usable: its Custom Search JSON API is closed to new customers and
ends on 1 Jan 2027, and scraping google.com from GitHub's servers gets CAPTCHAs.
    ddgs   no key. Metasearch library (DuckDuckGo / Brave / Bing ...). Default.
    brave  needs BRAVE_API_KEY (repo secret). Optional, steadier from cloud IPs.
A failing provider never stops the scan: errors go to health.json and the scan carries on with the portals it knows.
"""
from __future__ import annotations

import itertools
import os
import re
import time
from datetime import date

import requests

from . import sources as src

# ---------------------------------------------------------------------------------- query building
# the post's "site:" targets that we have a connector for (the scan can read these portals)
DEFAULT_SITES = ["jobs.lever.co", "boards.greenhouse.io", "job-boards.greenhouse.io", "jobs.ashbyhq.com",
                 "apply.workable.com", "jobs.smartrecruiters.com", "recruitee.com", "darwinbox.in", "keka.com/careers"]


def _or_group(terms: list[str]) -> str:
    # straight quotes only: curly quotes pasted from Notes / Word silently break the query
    return "(" + " OR ".join('"%s"' % t.replace('"', "").strip() for t in terms if t.strip()) + ")"


def build_queries(cfg: dict) -> list[str]:
    """site:X (roles OR ...) (places OR ...) for every site x role group x location group.
    Ordered so that neighbouring queries differ in site, which means a rotating slice of the list covers every ATS."""
    sites = cfg.get("sites") or DEFAULT_SITES
    roles = cfg.get("role_groups") or []
    places = cfg.get("location_groups") or []
    out = []
    for role, place in itertools.product(roles, places):
        for site in sites:
            out.append(f"site:{site} {_or_group(role)} {_or_group(place)}")
    return out


def pick_slice(queries: list[str], cursor: int, n: int) -> tuple[list[str], int]:
    """n queries starting at cursor (wrapping); returns them and the next cursor. Every query gets its turn."""
    if not queries or n <= 0:
        return [], cursor
    cursor %= len(queries)
    n = min(n, len(queries))
    picked = [queries[(cursor + i) % len(queries)] for i in range(n)]
    return picked, (cursor + n) % len(queries)


# ---------------------------------------------------------------------------------- search providers
class SearchError(RuntimeError):
    pass


def search_ddgs(query: str, n: int, timelimit: str | None) -> list[dict]:
    try:
        from ddgs import DDGS
    except ImportError as e:                                    # keep the scan alive if the package is missing
        raise SearchError("ddgs is not installed (pip install ddgs)") from e
    try:
        rows = DDGS().text(query, region="in-en", timelimit=timelimit, max_results=n)
    except Exception as e:
        raise SearchError(f"{type(e).__name__}: {str(e)[:200]}") from e
    return [{"url": r.get("href") or "", "title": r.get("title") or "", "snippet": r.get("body") or ""} for r in rows or []]


def search_brave(query: str, n: int, timelimit: str | None) -> list[dict]:
    key = os.environ.get("BRAVE_API_KEY")
    if not key:
        raise SearchError("BRAVE_API_KEY is not set")
    fresh = {"d": "pd", "w": "pw", "m": "pm", "y": "py"}.get(timelimit or "")
    out: list[dict] = []
    for offset in range(0, max(1, (n + 19) // 20)):
        params = {"q": query, "count": 20, "offset": offset, "country": "in"}
        if fresh:
            params["freshness"] = fresh
        r = requests.get("https://api.search.brave.com/res/v1/web/search", params=params, timeout=20,
                         headers={"X-Subscription-Token": key, "Accept": "application/json"})
        if r.status_code != 200:
            raise SearchError(f"Brave HTTP {r.status_code}: {r.text[:120]}")
        rows = (r.json().get("web") or {}).get("results") or []
        out += [{"url": x.get("url", ""), "title": x.get("title", ""), "snippet": x.get("description", "")} for x in rows]
        if len(rows) < 20:
            break
    return out[:n]


PROVIDERS = {"ddgs": search_ddgs, "brave": search_brave}


# ---------------------------------------------------------------------------------- turning hits into companies
def squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def tenant_key(ats: dict) -> str:
    return f"{ats['type']}:{squash(ats.get('tenant', ''))}"


def prettify_slug(slug: str) -> str:
    """'acme-inc' -> 'Acme Inc'; 'acmeindia' -> 'Acmeindia' (we cannot split a run-together slug)."""
    words = [w for w in re.split(r"[-_.\s]+", slug) if w]
    return " ".join(w[:1].upper() + w[1:] for w in words) or slug


_TITLE_PATTERNS = [
    re.compile(r"^Job Application for .+? at (?P<c>.+)$", re.I),       # Greenhouse
    re.compile(r"^(?P<c>[^-|@]+?)\s+-\s+.+$"),                          # Lever: "Acme - Strategy Manager"
    re.compile(r"^.+?\s+@\s+(?P<c>.+)$"),                               # Ashby: "Strategy Manager @ Acme"
    re.compile(r"^.+?\s+at\s+(?P<c>[A-Z][^|]+)$"),
]


def company_from_title(title: str, tenant: str) -> str | None:
    """Best-effort employer name from a result title, trusted only if it resembles the tenant slug."""
    title = (title or "").strip()
    for rx in _TITLE_PATTERNS:
        m = rx.match(title)
        if not m:
            continue
        name = re.split(r"\s+[|·•]\s+|\s+-\s+(?=Jobs|Careers)", m.group("c"))[0].strip(" -|")
        s, t = squash(name), squash(tenant)
        if 2 <= len(name) <= 60 and len(t) >= 3 and (t in s or s in t):
            return name
    return None


def greenhouse_board_name(tenant: str) -> str | None:
    try:
        d = src.get(f"https://boards-api.greenhouse.io/v1/boards/{tenant}").json()
        return (d.get("name") or "").strip() or None
    except Exception:
        return None


def resolve_name(ats: dict, titles: list[str]) -> str:
    tenant = ats["tenant"]
    if ats["type"] == "greenhouse":
        n = greenhouse_board_name(tenant)
        if n:
            return n
    for t in titles:
        n = company_from_title(t, tenant)
        if n:
            return n
    return prettify_slug(tenant)


def extract_tenants(hits: list[dict]) -> dict[str, dict]:
    """hits -> {tenant_key: {"ats": cfg, "titles": [...], "count": n}}. Non-ATS URLs and bare ATS landing pages drop out."""
    found: dict[str, dict] = {}
    for h in hits:
        ats = src.ats_from_url(h.get("url", ""))
        if not ats or not ats.get("tenant"):
            continue
        rec = found.setdefault(tenant_key(ats), {"ats": ats, "titles": [], "count": 0})
        rec["count"] += 1
        if h.get("title") and len(rec["titles"]) < 3:
            rec["titles"].append(h["title"])
    return found


# ---------------------------------------------------------------------------------- the run
def discover(cfg: dict, state: dict, known_keys: set[str], known_names: list[str], today: str,
             provider=None, sleep=None) -> tuple[list[dict], dict, dict]:
    """Run one rotating slice of the dork queries.

    cfg         config `ats_dorks` block
    state       persisted {"cursor": int, "seen": {tenant_key: iso date}}  (mutated copy is returned)
    known_keys  tenant keys already read by the scan (curated / seed / learned / auto)
    known_names company names already in the universe (a tenant equal to one of them is the same company)
    provider    callable(query, n, timelimit) -> [{"url","title","snippet"}]; defaults to the configured one

    Returns (new_companies, new_state, health). new_companies: [{"name","ats","titles","hits"}].
    """
    health = {"provider": cfg.get("provider", "ddgs"), "queries_total": 0, "queries_run": 0, "queries_failed": 0,
              "results": 0, "ats_links": 0, "tenants_found": 0, "skipped_known": 0, "skipped_recent": 0,
              "added": [], "errors": [], "stopped_early": False}
    state = {"cursor": int(state.get("cursor", 0)), "seen": dict(state.get("seen") or {})}
    provider = provider or PROVIDERS.get(cfg.get("provider", "ddgs"))
    if provider is None:
        health["errors"].append(f"unknown provider {cfg.get('provider')!r}")
        return [], state, health

    queries = build_queries(cfg)
    health["queries_total"] = len(queries)
    picked, state["cursor"] = pick_slice(queries, state["cursor"], int(cfg.get("max_queries_per_run", 12)))
    n_results = int(cfg.get("results_per_query", 30))
    timelimit = cfg.get("timelimit", "w") or None

    hits: list[dict] = []
    fails_in_a_row = 0
    for q in picked:
        try:
            rows = provider(q, n_results, timelimit)
            fails_in_a_row = 0
            health["queries_run"] += 1
            health["results"] += len(rows)
            hits += rows
        except Exception as e:
            health["queries_failed"] += 1
            health["errors"] = (health["errors"] + [f"{q[:60]}…: {e}"[:260]])[-3:]
            fails_in_a_row += 1
            if fails_in_a_row >= int(cfg.get("stop_after_failures", 3)):       # rate-limited: don't hammer the engine
                health["stopped_early"] = True
                break
        (sleep or src.nap)(*cfg.get("pause_seconds", [2.0, 5.0]))

    found = extract_tenants(hits)
    health["ats_links"] = sum(r["count"] for r in found.values())
    health["tenants_found"] = len(found)

    name_squash = {squash(n) for n in known_names}
    quiet_until = _days_back(today, int(cfg.get("recheck_days", 60)))
    cap = int(cfg.get("max_new_companies_per_run", 40))
    new: list[dict] = []
    # most-hit tenants first: a company that shows up in several searches is hiring for several of our roles
    for key, rec in sorted(found.items(), key=lambda kv: -kv[1]["count"]):
        ats = rec["ats"]
        if key in known_keys or squash(ats["tenant"]) in name_squash:
            health["skipped_known"] += 1
            continue
        if state["seen"].get(key, "") > quiet_until:
            health["skipped_recent"] += 1
            continue
        if len(new) >= cap:
            break
        name = resolve_name(ats, rec["titles"])
        if squash(name) in name_squash:
            health["skipped_known"] += 1
            continue
        new.append({"name": name, "ats": ats, "titles": rec["titles"], "hits": rec["count"], "key": key})
        state["seen"][key] = today
        health["added"].append(f"{name} ({ats['type']}:{ats['tenant']})")
    health["added"] = health["added"][:50]
    # forget old entries so the file stays small
    keep_from = _days_back(today, 2 * int(cfg.get("recheck_days", 60)))
    state["seen"] = {k: v for k, v in state["seen"].items() if v >= keep_from}
    return new, state, health


def _days_back(today: str, n: int) -> str:
    return date.fromordinal(date.fromisoformat(today).toordinal() - n).isoformat()
