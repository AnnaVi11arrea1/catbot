"""
Catbot's job scout — a daily hunt for entry-level tech work.

Every morning at 8 (or on startup if the last hunt is 20h+ old) the server
pulls REAL, DATED listings from job feeds (job_sources.py: Dice, Remotive,
RemoteOK, Himalayas, Jobicy) for Anna's target roles, plus a small DuckDuckGo
sweep for apprenticeships / opportunity programs (women, low-income, and
minority folks in tech) that never show up on job boards. Results become cards in
jobs.json that the Jobs tab (web/jobs.html) renders: search, highlight ⭐,
delete ✕. Deleting remembers the URL so the same listing never comes back.

An optional LLM pass (whatever provider is available — usually free local
llama) enriches cards with organization / location / position type; if it
fails, the raw search-result card still stands. The hunt never depends on a
model behaving.
"""
import asyncio
import hashlib
import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path

logger = logging.getLogger("catbot.jobs")

ROOT = Path(__file__).parent
OWNER_JOBS_FILE = ROOT / "jobs.json"

import userdata


def jobs_file() -> Path:
    """This user's jobs.json (Anna's at the repo root; guests' under users/)."""
    f = userdata.path(OWNER_JOBS_FILE, "jobs.json")
    f.parent.mkdir(parents=True, exist_ok=True)
    return f

import job_sources

# DuckDuckGo is only used for PROGRAMS now (apprenticeships, fellowships,
# grants) — real jobs come from the dated feeds in job_sources.py.
SEARCH_QUERIES = [
    "software developer apprenticeship united states {year} apply",
    "web developer apprenticeship program USA {year} paid",
    "entry level programmer no experience remote {year}",
    "tech apprenticeship for women {year} apply",
    "coding program for minorities underrepresented in tech {year} paid",
    "paid tech training program low income {year} stipend",
    "women in tech scholarship grant program developers {year}",
]
MAX_NEW_PER_RUN = 80   # a hunt adds at most this many cards

# Aggregator front doors that aren't a specific listing — still useful, but
# labeled so the UI can show them as "job board" rather than one position.
BOARD_HOSTS = ("linkedin.com", "indeed.com", "glassdoor.com", "ziprecruiter.com",
               "monster.com", "simplyhired.com", "builtin.com", "dice.com")

TYPE_RULES = [
    ("apprenticeship", r"apprentice"),
    ("internship", r"\bintern(ship)?s?\b"),
    ("program", r"\b(bootcamp|training program|fellowship|cohort|academy)\b"),
    ("grant", r"\b(grant|scholarship|stipend|financial aid)\b"),
    ("job", r"\b(job|hiring|career|position|opening|developer|engineer)\b"),
]


def _classify_type(text: str) -> str:
    low = text.lower()
    for jtype, pat in TYPE_RULES:
        if re.search(pat, low):
            return jtype
    return "job"


def _classify_mode(text: str) -> str:
    low = text.lower()
    if "hybrid" in low:
        return "hybrid"
    if re.search(r"\bremote\b|work from home|wfh", low):
        return "remote"
    return ""


def _job_id(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:12]


def _load() -> dict:
    try:
        data = json.loads(jobs_file().read_text(encoding="utf-8"))
        data.setdefault("meta", {})
        data.setdefault("jobs", [])
        data.setdefault("deleted_urls", [])
        return data
    except Exception:
        return {"meta": {}, "jobs": [], "deleted_urls": []}


def _save(data: dict) -> None:
    jobs_file().write_text(json.dumps(data, indent=1, ensure_ascii=False),
                         encoding="utf-8")


MAX_RETURNED = 250   # cards the API hands the UI (highlighted always make it)
MAX_AGE_DAYS = 30    # listings this stale are auto-deleted (⭐ ones are kept)


def _age_key(job: dict) -> str:
    """How old a listing is: its POSTED date when the source gave one, else
    the day Catbot found it (undated program pages)."""
    return job.get("posted") or job.get("date_found", "")


def _fresh(job: dict, cutoff: str) -> bool:
    """Keep a job if it's recent enough or Anna starred it."""
    return bool(job.get("highlighted")) or _age_key(job) >= cutoff


def _age_cutoff() -> str:
    from datetime import timedelta
    return (datetime.now() - timedelta(days=MAX_AGE_DAYS)).strftime("%Y-%m-%d")


def load_jobs() -> dict:
    """Public read used by the API. Highlighted first, then newest —
    age-filtered and capped at MAX_RETURNED so the tab never drowns."""
    data = _load()
    cutoff = _age_cutoff()
    data["jobs"] = [j for j in data["jobs"] if _fresh(j, cutoff)]
    # newest within each highlight group
    data["jobs"].sort(key=_age_key, reverse=True)
    data["jobs"].sort(key=lambda j: not j.get("highlighted"))
    data["jobs"] = data["jobs"][:MAX_RETURNED]
    return data


def set_highlight(job_id: str, on: bool) -> bool:
    data = _load()
    for j in data["jobs"]:
        if j["id"] == job_id:
            j["highlighted"] = bool(on)
            _save(data)
            return True
    return False


def delete_job(job_id: str) -> bool:
    data = _load()
    keep = [j for j in data["jobs"] if j["id"] != job_id]
    dropped = next((j for j in data["jobs"] if j["id"] == job_id), None)
    if dropped is None:
        return False
    data["jobs"] = keep
    # remember the URL so tomorrow's hunt doesn't resurrect it
    if dropped.get("url") and dropped["url"] not in data["deleted_urls"]:
        data["deleted_urls"].append(dropped["url"])
        data["deleted_urls"] = data["deleted_urls"][-500:]
    _save(data)
    return True


def forget_url(url: str) -> None:
    """Tombstone a URL without a stored listing (it may have expired already),
    so the hunt never brings it back."""
    if not url:
        return
    data = _load()
    if url not in data["deleted_urls"]:
        data["deleted_urls"] = (data["deleted_urls"] + [url])[-500:]
        _save(data)


def import_jobs(jobs: list[dict], source: str = "extension") -> int:
    """Accept jobs from Anna's Job Seeker browser extension (its cloud-sync
    payload shape: title/company/location/url/...). Returns how many were new."""
    data = _load()
    known = {j["url"] for j in data["jobs"]} | set(data["deleted_urls"])
    added = 0
    for j in jobs:
        url = (j.get("url") or "").strip()
        title = (j.get("title") or "").strip()
        if not url or not title or url in known:
            continue
        text = f"{title} {j.get('company', '')} {j.get('location', '')}"
        data["jobs"].append({
            "id": _job_id(url), "title": title,
            "org": j.get("company", ""), "location": j.get("location", ""),
            "type": _classify_type(text), "mode": _classify_mode(
                f"{text} {j.get('description', '')[:400]}"),
            "url": url, "snippet": (j.get("description") or "")[:300],
            "contact": "", "query": f"(from {source})",
            "date_found": datetime.now().strftime("%Y-%m-%d"),
            "posted": "", "highlighted": False, "board": False,
        })
        known.add(url)
        added += 1
    if added:
        _save(data)
    return added


def _search_sync(query: str, max_results: int = 8) -> list[dict]:
    from ddgs import DDGS
    return list(DDGS().text(query, max_results=max_results))


async def _enrich(cards: list[dict], chat) -> None:
    """Best-effort LLM pass to fill org/location and fix the type. Any
    failure leaves the heuristic card untouched."""
    if chat is None or not cards:
        return
    batch = [{"i": i, "title": c["title"], "snippet": c["snippet"][:200]}
             for i, c in enumerate(cards[:30])]
    prompt = (
        "These are web search results for entry-level programming jobs and "
        "programs. For each item, extract what the title/snippet actually "
        "says. Reply with ONLY a JSON array, one object per item:\n"
        '[{"i": 0, "org": "<company or organization, or \'\'>", '
        '"location": "<city/state/country or \'\' >", '
        '"type": "<job|apprenticeship|internship|program|grant>"}]\n'
        "No prose, no markdown fence, just the array.\n\n"
        f"{json.dumps(batch, ensure_ascii=False)}")
    try:
        reply = await asyncio.wait_for(
            chat([{"role": "user", "content": prompt}]), timeout=120)
        m = re.search(r"\[.*\]", reply, re.DOTALL)
        for row in json.loads(m.group(0)) if m else []:
            i = row.get("i")
            if isinstance(i, int) and 0 <= i < len(cards):
                if row.get("org"):
                    cards[i]["org"] = str(row["org"])[:80]
                if row.get("location"):
                    cards[i]["location"] = str(row["location"])[:80]
                if row.get("type") in ("job", "apprenticeship", "internship",
                                       "program", "grant"):
                    cards[i]["type"] = row["type"]
    except Exception as e:
        logger.warning(f"job enrichment skipped: {e}")


def update_job(job_id: str, **fields) -> None:
    data = _load()
    for j in data["jobs"]:
        if j["id"] == job_id:
            j.update(fields)
            _save(data)
            return


def _feed_card(r: dict) -> dict:
    text = f"{r['title']} {r.get('snippet', '')}"
    return {
        "id": _job_id(r["url"]), "title": r["title"], "org": r.get("org", ""),
        "location": r.get("location", ""), "type": _classify_type(r["title"])
        if re.search(r"apprentic|intern", r["title"], re.I) else "job",
        "mode": r.get("mode") or _classify_mode(text), "url": r["url"],
        "snippet": r.get("snippet", ""), "description": r.get("description", ""),
        "contact": "", "query": r.get("query", ""),
        "date_found": datetime.now().strftime("%Y-%m-%d"),
        "posted": r.get("posted", ""), "highlighted": False, "board": False,
        "source": r.get("source", ""), "salary": r.get("salary", ""),
        "easy_apply": bool(r.get("easy_apply")),
        "employment": r.get("employment", ""),
    }


async def run_search(chat=None, targets: list[str] | None = None) -> dict:
    """One full hunt. `chat` is an optional async messages->reply callable
    for the enrichment pass. Returns {"new": n, "total": t}."""
    data = _load()
    known = {j["url"] for j in data["jobs"]} | set(data["deleted_urls"])
    known_titles = {(j["title"].lower(), j.get("org", "").lower())
                    for j in data["jobs"]}
    year = datetime.now().year
    new_cards = []

    # 1) real dated listings from the job feeds (blocking HTTP → thread)
    try:
        rows = await asyncio.to_thread(job_sources.hunt, targets, MAX_AGE_DAYS)
    except Exception as e:
        logger.warning(f"job feeds failed: {e}")
        rows = []
    # newest first within each source, then take turns between sources so
    # the per-run cap doesn't hand every slot to whichever feed is busiest
    by_src: dict[str, list] = {}
    for r in sorted(rows, key=lambda r: r.get("posted", ""), reverse=True):
        by_src.setdefault(r.get("source", ""), []).append(r)
    rows = []
    while any(by_src.values()):
        for lst in by_src.values():
            if lst:
                rows.append(lst.pop(0))
    for r in rows:
        tkey = (r["title"].lower(), (r.get("org") or "").lower())
        if r["url"] in known or tkey in known_titles:
            continue
        new_cards.append(_feed_card(r))
        known.add(r["url"])
        known_titles.add(tkey)
        if len(new_cards) >= MAX_NEW_PER_RUN:
            break
    feed_cards = len(new_cards)

    # 2) opportunity programs via web search (undated → expire 30d after found)

    for template in SEARCH_QUERIES:
        query = template.format(year=year)
        try:
            rows = await asyncio.to_thread(_search_sync, query)
        except Exception as e:
            logger.warning(f"job search failed for '{query}': {e}")
            continue
        for r in rows:
            url = (r.get("href") or "").strip()
            title = re.sub(r"\s+", " ", r.get("title") or "").strip()
            if not url or not title or url in known:
                continue
            snippet = (r.get("body") or "")[:300]
            text = f"{title} {snippet}"
            host = re.sub(r"^www\.", "", re.sub(r"^https?://", "", url)
                          .split("/")[0])
            if any(b in host for b in BOARD_HOSTS) or \
                    re.search(r"flexjobs|indeed|ziprecruiter|glassdoor", host):
                continue   # job-board front doors are noise, the feeds cover jobs
            new_cards.append({
                "id": _job_id(url), "title": title[:140], "org": "",
                "location": "", "type": _classify_type(text),
                "mode": _classify_mode(text), "url": url,
                "snippet": snippet, "contact": "", "query": query,
                "date_found": datetime.now().strftime("%Y-%m-%d"),
                "posted": "", "highlighted": False,
                "board": any(b in host for b in BOARD_HOSTS),
            })
            known.add(url)
        await asyncio.sleep(1.5)   # be polite to the search engine

    await _enrich(new_cards[feed_cards:], chat)   # feeds already have org/location

    # physical prune happens here (daily) — listings older than MAX_AGE_DAYS
    # are gone for good, except the ones Anna starred
    cutoff = _age_cutoff()
    before = len(data["jobs"])
    data["jobs"] = [j for j in data["jobs"] if _fresh(j, cutoff)]
    if before - len(data["jobs"]):
        logger.info(f"Job scout pruned {before - len(data['jobs'])} listing(s) "
                    f"older than {MAX_AGE_DAYS} days")
    data["jobs"] = new_cards + data["jobs"]
    data["jobs"] = data["jobs"][:400]          # keep the file sane
    data["meta"]["last_run"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    data["meta"]["last_new"] = len(new_cards)
    data["meta"]["last_feed_new"] = feed_cards
    _save(data)
    logger.info(f"Job hunt done: {len(new_cards)} new, "
                f"{len(data['jobs'])} total")
    return {"new": len(new_cards), "total": len(data["jobs"])}
