"""
Real job feeds for the Job Scout — every listing comes back with a POSTED
date, so stale listings can be dropped by age (the old DuckDuckGo-only hunt
returned blog posts and job-board home pages with no dates at all).

Sources (all free, no keys):
  * Dice        — public search page; the job list rides in the page's
                  Next.js data. No public API, so this can break if Dice
                  redesigns — failures are logged and skipped, never fatal.
  * Remotive    — https://remotive.com/api/remote-jobs
  * RemoteOK    — https://remoteok.com/api  (their terms: link back — we do,
                  every card opens the RemoteOK listing)
  * Himalayas   — https://himalayas.app/jobs/api/search
  * Jobicy      — https://jobicy.com/api/v2/remote-jobs

Every fetcher returns normalized dicts:
  {title, org, location, mode, url, snippet, description, posted
   (YYYY-MM-DD), source, salary, easy_apply, seniority}
"""
import html
import json
import logging
import re
from datetime import datetime, timezone
from urllib.parse import quote

import httpx

logger = logging.getLogger("catbot.jobs")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
TIMEOUT = 25

# What Anna is aiming for (from her 2026 resumes): IT support / help desk,
# junior full-stack (Rails) dev, developer community / technical writing.
# Overridable per-profile — career.py passes profile["targets"] in.
DEFAULT_TARGETS = [
    "help desk", "IT support", "technical support", "desktop support",
    "junior developer", "junior web developer", "ruby on rails",
    "technical writer", "community manager", "developer advocate",
]

# Titles that are clearly above a junior's reach.
SENIOR_RX = re.compile(
    r"\b(senior|sr\.?|staff|principal|lead|head of|director|vp|vice president|"
    r"chief|architect|manager ii|engineer (ii|iii|iv)|level (3|4)|tier (3|iii))\b",
    re.I)
# "Community manager" is a target even though it says manager.
MANAGER_OK_RX = re.compile(r"community manager", re.I)
# Location strings a US-based remote worker can take.
US_OK_RX = re.compile(r"\b(us|usa|u\.s\.|united states|america|americas|"
                      r"north america|worldwide|anywhere|global|remote)\b", re.I)


# Tag-based feeds (RemoteOK, Jobicy) are loose — "support" brings back nurse
# practitioners. Their titles must look like tech / IT / dev-community work.
RELEVANT_RX = re.compile(
    r"\b(it|help ?desk|service desk|desktop|technical|tech|support engineer|"
    r"support specialist|technician|developer|engineer|programmer|software|"
    r"web|ruby|rails|javascript|python|full[- ]?stack|front[- ]?end|"
    r"back[- ]?end|qa|quality assurance|tester|devrel|developer relations|"
    r"advocate|community|writer|documentation|content|systems|network|"
    r"cyber|security|admin(istrator)?|analyst|data|cloud)\b", re.I)
LOOSE_SOURCES = {"remoteok", "jobicy", "himalayas"}


def too_senior(title: str) -> bool:
    if MANAGER_OK_RX.search(title):
        return bool(re.search(r"\b(senior|sr\.?|director|head of|vp)\b",
                              title, re.I))
    if re.search(r"\bmanager\b", title, re.I):
        return True
    return bool(SENIOR_RX.search(title))


def us_ok(location: str) -> bool:
    return not location.strip() or bool(US_OK_RX.search(location))


def strip_html(text: str) -> str:
    text = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>", "\n", text or "")
    text = re.sub(r"(?i)<li[^>]*>", "• ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def _day(value) -> str:
    """Any of: ISO string, unix seconds (int/str) → YYYY-MM-DD ('' if bad)."""
    if value in (None, ""):
        return ""
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            return datetime.fromtimestamp(int(value), tz=timezone.utc) \
                .strftime("%Y-%m-%d")
        return str(value)[:10] if re.match(r"\d{4}-\d\d-\d\d", str(value)) \
            else ""
    except Exception:
        return ""


def _client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": UA}, timeout=TIMEOUT,
                        follow_redirects=True)


# ---------------------------------------------------------------- Dice ----
def _next_blob(page_html: str) -> str:
    chunks = re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>',
                        page_html, re.S)
    out = []
    for c in chunks:
        try:
            out.append(json.loads('"' + c + '"'))
        except Exception:
            pass
    return "".join(out)


def fetch_dice(query: str, days: int = 7) -> list[dict]:
    posted = "SEVEN" if days <= 7 else "THIRTY"
    url = (f"https://www.dice.com/jobs?q={quote(query)}"
           f"&filters.workplaceTypes=Remote&filters.postedDate={posted}")
    with _client() as c:
        blob = _next_blob(c.get(url).text)
    dec = json.JSONDecoder()
    seen = {}
    for m in re.finditer(r'\{"id":"[0-9a-f]{32}","guid":', blob):
        try:
            o, _ = dec.raw_decode(blob, m.start())
        except Exception:
            continue
        if o.get("title") and o.get("detailsPageUrl"):
            seen[o["guid"]] = o
    out = []
    for o in seen.values():
        loc = (o.get("jobLocation") or {}).get("displayName", "") \
            if isinstance(o.get("jobLocation"), dict) else ""
        out.append({
            "title": o["title"], "org": o.get("companyName", ""),
            "location": loc or "Remote (US)", "mode": "remote",
            "url": o["detailsPageUrl"], "snippet": (o.get("summary") or "")[:300],
            "description": "", "posted": _day(o.get("postedDate")),
            "source": "dice", "salary": o.get("salary") or "",
            "easy_apply": bool(o.get("easyApply")),
            "employment": o.get("employmentType", ""), "seniority": "",
        })
    return out


def fetch_dice_description(url: str) -> str:
    """Full description from a Dice job-detail page (used at proposal time,
    not during the hunt — one page per job is too many for a daily sweep)."""
    with _client() as c:
        blob = _next_blob(c.get(url).text)
    m = re.search(r'"description":\s*"((?:[^"\\]|\\.)*)"', blob)
    if not m:
        return ""
    try:
        return strip_html(json.loads('"' + m.group(1) + '"'))
    except Exception:
        return ""


# ------------------------------------------------------------ Remotive ----
def fetch_remotive(query: str) -> list[dict]:
    with _client() as c:
        data = c.get("https://remotive.com/api/remote-jobs",
                     params={"search": query, "limit": 40}).json()
    out = []
    for j in data.get("jobs", []):
        out.append({
            "title": j.get("title", ""), "org": j.get("company_name", ""),
            "location": j.get("candidate_required_location", ""),
            "mode": "remote", "url": j.get("url", ""),
            "snippet": strip_html(j.get("description", ""))[:300],
            "description": strip_html(j.get("description", ""))[:8000],
            "posted": _day(j.get("publication_date")), "source": "remotive",
            "salary": j.get("salary", ""), "easy_apply": False,
            "employment": j.get("job_type", ""), "seniority": "",
        })
    return out


# ------------------------------------------------------------ RemoteOK ----
def fetch_remoteok(tag: str) -> list[dict]:
    with _client() as c:
        data = c.get("https://remoteok.com/api", params={"tag": tag}).json()
    out = []
    for j in data[1:] if isinstance(data, list) else []:
        sal = ""
        if j.get("salary_min"):
            sal = f"${int(j['salary_min']):,}–${int(j.get('salary_max') or 0):,}"
        out.append({
            "title": j.get("position", ""), "org": j.get("company", ""),
            "location": j.get("location", ""), "mode": "remote",
            "url": j.get("url", ""),
            "snippet": strip_html(j.get("description", ""))[:300],
            "description": strip_html(j.get("description", ""))[:8000],
            "posted": _day(j.get("date") or j.get("epoch")),
            "source": "remoteok", "salary": sal, "easy_apply": False,
            "employment": "", "seniority": "",
        })
    return out


# ----------------------------------------------------------- Himalayas ----
HIMALAYAS_LEVELS = ("Entry-level", "Mid-level")   # skip Senior/Manager/Director+


def fetch_himalayas(query: str) -> list[dict]:
    jobs, seen = [], set()
    with _client() as c:
        for level in HIMALAYAS_LEVELS:
            data = c.get("https://himalayas.app/jobs/api/search",
                         params={"q": query, "country": "United States",
                                 "seniority": level}).json()
            for j in data.get("jobs", []):
                if j.get("guid") not in seen:
                    seen.add(j.get("guid"))
                    jobs.append(j)
    out = []
    for j in jobs:
        sal = ""
        if j.get("minSalary"):
            per = {"hour": "/hr", "hourly": "/hr", "year": "/yr", "annual": "/yr", "yearly": "/yr", "month": "/mo", "monthly": "/mo"}.get(
                (j.get("salaryPeriod") or "").lower(), "")
            sal = (f"{j.get('currency') or '$'} {j['minSalary']}–"
                   f"{j.get('maxSalary') or ''}{per}")
        out.append({
            "title": j.get("title", ""), "org": j.get("companyName", ""),
            "location": ", ".join(j.get("locationRestrictions") or []),
            "mode": "remote",
            "url": j.get("applicationLink") or j.get("guid", ""),
            "snippet": strip_html(j.get("excerpt", ""))[:300],
            "description": strip_html(j.get("description", ""))[:8000],
            "posted": _day(j.get("pubDate")), "source": "himalayas",
            "salary": sal, "easy_apply": False,
            "employment": j.get("employmentType", ""),
            "seniority": ", ".join(j.get("seniority") or []),
        })
    return out


# -------------------------------------------------------------- Jobicy ----
def fetch_jobicy(tag: str) -> list[dict]:
    with _client() as c:
        data = c.get("https://jobicy.com/api/v2/remote-jobs",
                     params={"count": 50, "geo": "usa", "tag": tag}).json()
    out = []
    for j in data.get("jobs", []):
        out.append({
            "title": html.unescape(j.get("jobTitle", "")),
            "org": j.get("companyName", ""), "location": j.get("jobGeo", ""),
            "mode": "remote", "url": j.get("url", ""),
            "snippet": strip_html(j.get("jobExcerpt", ""))[:300],
            "description": strip_html(j.get("jobDescription", ""))[:8000],
            "posted": _day(j.get("pubDate")), "source": "jobicy",
            "salary": "", "easy_apply": False,
            "employment": ", ".join(j.get("jobType") or []),
            "seniority": j.get("jobLevel", ""),
        })
    return out


# ------------------------------------------------------------- the hunt ----
def hunt(targets: list[str] | None = None, max_age_days: int = 30) -> list[dict]:
    """Run every source for every target; return filtered, de-duplicated
    listings (fresh, US-eligible, not obviously senior). Blocking — call via
    asyncio.to_thread."""
    import time
    targets = targets or DEFAULT_TARGETS
    calls = []
    for t in targets:
        calls.append(("dice", fetch_dice, t))
        calls.append(("himalayas", fetch_himalayas, t))
        calls.append(("remotive", fetch_remotive, t))
    # tag-based feeds: a few broad tags cover the targets
    for tag in ("support", "junior", "ruby", "writing"):
        calls.append(("remoteok", fetch_remoteok, tag))
    for tag in ("support", "developer", "writer", "community"):
        calls.append(("jobicy", fetch_jobicy, tag))

    cutoff = datetime.now().toordinal() - max_age_days
    seen, out, stats = set(), [], {}
    for name, fn, arg in calls:
        try:
            rows = fn(arg)
        except Exception as e:
            logger.warning(f"job source {name}('{arg}') failed: {e}")
            stats[name + "_errors"] = stats.get(name + "_errors", 0) + 1
            continue
        for r in rows:
            title = re.sub(r"\s+", " ", r.get("title") or "").strip()
            url = (r.get("url") or "").strip()
            if not title or not url:
                continue
            key = (title.lower(), (r.get("org") or "").lower())
            if url in seen or key in seen:
                continue
            if name in LOOSE_SOURCES and not RELEVANT_RX.search(title):
                continue
            if too_senior(title) or not us_ok(r.get("location", "")):
                continue
            if "senior" in (r.get("seniority") or "").lower():
                continue
            posted = r.get("posted", "")
            if posted:
                try:
                    if datetime.strptime(posted, "%Y-%m-%d").toordinal() < cutoff:
                        continue
                except ValueError:
                    r["posted"] = ""
            r["title"] = title[:160]
            r["query"] = f"{name}: {arg}"
            seen.add(url)
            seen.add(key)
            out.append(r)
            stats[name] = stats.get(name, 0) + 1
        time.sleep(0.8)   # polite pacing between requests
    logger.info(f"job sources: {stats}")
    return out
