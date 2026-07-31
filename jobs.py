"""
Catbot's job scout — a daily hunt for entry-level programming work.

Every morning at 8 the server sweeps the live web (DuckDuckGo, same free
`ddgs` path as catbot-search) for entry-level developer jobs, apprenticeships,
and opportunity programs — remote/hybrid first, plus programs specifically
for women, low-income, and minority folks in tech. Results become cards in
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
JOBS_FILE = ROOT / "jobs.json"

# What Catbot hunts for. Year is pinned at call time so listings stay fresh.
SEARCH_QUERIES = [
    "entry level software developer jobs remote {year} apply",
    "junior web developer jobs remote OR hybrid {year}",
    "software developer apprenticeship united states {year} apply",
    "web developer apprenticeship program USA {year} paid",
    "entry level programmer no experience remote {year}",
    "tech apprenticeship for women {year} apply",
    "coding program for minorities underrepresented in tech {year} paid",
    "paid tech training program low income {year} stipend",
    "women in tech scholarship grant program developers {year}",
    "IT support / QA tester entry level remote jobs {year}",
]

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
        data = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
        data.setdefault("meta", {})
        data.setdefault("jobs", [])
        data.setdefault("deleted_urls", [])
        return data
    except Exception:
        return {"meta": {}, "jobs": [], "deleted_urls": []}


def _save(data: dict) -> None:
    JOBS_FILE.write_text(json.dumps(data, indent=1, ensure_ascii=False),
                         encoding="utf-8")


MAX_RETURNED = 100   # cards the API hands the UI (highlighted always make it)
MAX_AGE_DAYS = 60    # listings this stale are auto-deleted (⭐ ones are kept)


def _fresh(job: dict, cutoff: str) -> bool:
    """Keep a job if it's recent enough or Anna starred it."""
    return bool(job.get("highlighted")) or job.get("date_found", "") >= cutoff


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
    data["jobs"].sort(key=lambda j: j.get("date_found", ""), reverse=True)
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


async def run_search(chat=None) -> dict:
    """One full hunt. `chat` is an optional async messages->reply callable
    for the enrichment pass. Returns {"new": n, "total": t}."""
    data = _load()
    known = {j["url"] for j in data["jobs"]} | set(data["deleted_urls"])
    year = datetime.now().year
    new_cards = []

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

    await _enrich(new_cards, chat)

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
    _save(data)
    logger.info(f"Job hunt done: {len(new_cards)} new, "
                f"{len(data['jobs'])} total")
    return {"new": len(new_cards), "total": len(data["jobs"])}
