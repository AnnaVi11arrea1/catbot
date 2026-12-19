"""
Catbot's sweepstakes scout — a daily hunt for free sweepstakes and giveaways.

Every morning at 6 the server sweeps a curated list of KNOWN, reputable
sweepstakes sites (aggregators like Sweeties Sweeps plus big-brand hubs like
HGTV) via the same free `ddgs` search path the job scout uses. Nothing
outside ALLOWED_HOSTS is ever kept. Results become cards in sweeps.json that
the Sweeps tab (web/sweeps.html) renders with ✅ approve / ✕ deny buttons.

Entry flow:
  * When an entry profile is configured (CATBOT_SWEEPS_* in .env) and
    CATBOT_SWEEPS_AUTO=1, Catbot tries to enter new finds automatically —
    but ONLY pages with a plain, captcha-free entry form he can fill with
    the profile. Successful entries flip to "entered" and fire a desktop
    toast + email (notify_out.py).
  * Anything he can't safely enter stays a "pending" card with the details
    (prize, host, deadline when known, and WHY auto-entry wasn't possible)
    so Anna can decide. ✅ approve retries auto-entry; if that's impossible
    the card flips to "manual" with an open-and-enter link. ✕ deny deletes
    it and remembers the URL + title so it never comes back.

Housekeeping: no repeats (URL and normalized-title dedupe), at most
MAX_NEW_PER_RUN finds per hunt, and every card auto-deletes 30 days after
it was found.

Honest limits: most sweepstakes protect entry with captchas, logins, or
JS-only forms — those are exactly the ones auto-entry refuses to touch, and
some sponsors' rules disallow automated entry at all. Expect most cards to
be "pending"/"manual"; the auto path is for the simple form ones.
"""
import asyncio
import hashlib
import json
import logging
import os
import re
from datetime import datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

import notify_out
import users

logger = logging.getLogger("catbot.sweeps")

ROOT = Path(__file__).parent
# per user (users.py): owner at the repo root, guests in users/<slug>/
SWEEPS_FILE = users.upath("sweeps.json")

# The ONLY places a card may come from — well-known aggregators that vet
# their listings, plus major-brand sweepstakes hubs. A result whose final
# hostname isn't under one of these is dropped on the floor.
ALLOWED_HOSTS = {
    "sweetiessweeps.com":       "Sweeties Sweeps",
    "online-sweepstakes.com":   "Online-Sweepstakes",
    "sweepstakesadvantage.com": "Sweepstakes Advantage",
    "contestgirl.com":          "Contestgirl",
    "infinitesweeps.com":       "InfiniteSweeps",
    "sweepstakesfanatics.com":  "Sweepstakes Fanatics",
    "pch.com":                  "Publishers Clearing House",
    "hgtv.com":                 "HGTV",
    "foodnetwork.com":          "Food Network",
    "travelchannel.com":        "Travel Channel",
    "bhg.com":                  "Better Homes & Gardens",
    "southernliving.com":       "Southern Living",
    "realsimple.com":           "Real Simple",
    "goodhousekeeping.com":     "Good Housekeeping",
    "womansday.com":            "Woman's Day",
    "countryliving.com":        "Country Living",
    "delish.com":               "Delish",
    "tasteofhome.com":          "Taste of Home",
}

MAX_RETURNED = 100      # cards the API hands the UI per request
MAX_NEW_PER_RUN = 100   # finds kept per daily hunt
MAX_AGE_DAYS = 30       # every card auto-deletes this many days after found
RE_SWEEPY = re.compile(r"sweepstake|giveaway|contest|\bwin\b|\bprize", re.I)


def _auto_enabled() -> bool:
    return os.getenv("CATBOT_SWEEPS_AUTO", "1").split("#")[0] \
        .strip().lower() not in ("0", "off", "no", "false")


def _max_auto_tries() -> int:
    try:
        return int(os.getenv("CATBOT_SWEEPS_MAX_AUTO", "20"))
    except ValueError:
        return 20


# ---------------- storage ----------------

def _sweep_id(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:12]


def _host(url: str) -> str:
    return re.sub(r"^www\.", "", (urlparse(url).hostname or "").lower())


def _allowed_host(url: str) -> str | None:
    """The ALLOWED_HOSTS key this URL belongs to, or None."""
    h = _host(url)
    for known in ALLOWED_HOSTS:
        if h == known or h.endswith("." + known):
            return known
    return None


def _title_key(title: str) -> str:
    """Normalized title for cross-site repeat detection: lowercase, no
    punctuation, no year, no trailing '| Site Name' segment."""
    t = title.split("|")[0].lower()
    t = re.sub(r"\b(19|20)\d\d\b", "", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _load() -> dict:
    try:
        data = json.loads(SWEEPS_FILE.read_text(encoding="utf-8"))
        data.setdefault("meta", {})
        data.setdefault("sweeps", [])
        data.setdefault("deleted_urls", [])
        data.setdefault("seen_keys", [])
        return data
    except Exception:
        return {"meta": {}, "sweeps": [], "deleted_urls": [], "seen_keys": []}


def _save(data: dict) -> None:
    SWEEPS_FILE.write_text(json.dumps(data, indent=1, ensure_ascii=False),
                           encoding="utf-8")


def _age_cutoff() -> str:
    return (datetime.now() - timedelta(days=MAX_AGE_DAYS)).strftime("%Y-%m-%d")


STATUS_ORDER = {"pending": 0, "manual": 1, "entered": 2}


def load_sweeps() -> dict:
    """Public read used by the API: 30-day filtered, pending first, then
    newest, capped at MAX_RETURNED so the tab never drowns."""
    data = _load()
    cutoff = _age_cutoff()
    data["sweeps"] = [s for s in data["sweeps"]
                      if s.get("date_found", "") >= cutoff]
    data["sweeps"].sort(key=lambda s: s.get("date_found", ""), reverse=True)
    data["sweeps"].sort(key=lambda s: STATUS_ORDER.get(s.get("status"), 0))
    data["sweeps"] = data["sweeps"][:MAX_RETURNED]
    return data


def deny_sweep(sweep_id: str) -> bool:
    """✕ on a card: delete it and make sure the same sweep (by URL *and*
    title) never shows up again."""
    data = _load()
    dropped = next((s for s in data["sweeps"] if s["id"] == sweep_id), None)
    if dropped is None:
        return False
    data["sweeps"] = [s for s in data["sweeps"] if s["id"] != sweep_id]
    if dropped.get("url") and dropped["url"] not in data["deleted_urls"]:
        data["deleted_urls"].append(dropped["url"])
        data["deleted_urls"] = data["deleted_urls"][-1000:]
    key = _title_key(dropped.get("title", ""))
    if key and key not in data["seen_keys"]:
        data["seen_keys"].append(key)
        data["seen_keys"] = data["seen_keys"][-1000:]
    _save(data)
    return True


# ---------------- entry profile ----------------

def _profile() -> dict:
    # the CATBOT_SWEEPS_* entry profile in .env is the OWNER's name, email and
    # address. Guests get a blank one, so nothing is ever entered for them
    # (or in her name on their behalf): their cards stay "manual".
    if not users.is_owner():
        g = lambda k: ""  # noqa: E731
    else:
        g = lambda k: os.getenv(k, "").strip()  # noqa: E731
    p = {
        "first_name": g("CATBOT_SWEEPS_FIRST_NAME"),
        "last_name":  g("CATBOT_SWEEPS_LAST_NAME"),
        "email":      g("CATBOT_SWEEPS_EMAIL"),
        "phone":      g("CATBOT_SWEEPS_PHONE"),
        "address":    g("CATBOT_SWEEPS_ADDRESS"),
        "city":       g("CATBOT_SWEEPS_CITY"),
        "state":      g("CATBOT_SWEEPS_STATE"),
        "zip":        g("CATBOT_SWEEPS_ZIP"),
        "dob":        g("CATBOT_SWEEPS_DOB"),
    }
    p["full_name"] = f'{p["first_name"]} {p["last_name"]}'.strip()
    return p


def profile_ready(p: dict | None = None) -> bool:
    p = p or _profile()
    return bool(p["email"] and p["first_name"])


# ---------------- auto-entry (simple forms only) ----------------

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/126.0 Safari/537.36"}
CAPTCHA_MARKERS = ("recaptcha", "h-captcha", "hcaptcha", "cf-turnstile",
                   "turnstile", "captcha")
SUCCESS_MARKERS = ("thank", "thanks", "you're in", "youre in", "entry received",
                   "entry has been", "entered", "confirmed", "good luck",
                   "success")
# field-name/label patterns -> profile keys, first match wins
FIELD_MAP = [
    (re.compile(r"e-?mail", re.I),                    "email"),
    (re.compile(r"first.?name|\bfname\b", re.I),      "first_name"),
    (re.compile(r"last.?name|\blname\b|surname", re.I), "last_name"),
    (re.compile(r"full.?name|your.?name|^name$", re.I), "full_name"),
    (re.compile(r"zip|postal", re.I),                 "zip"),
    (re.compile(r"phone|mobile|\btel\b", re.I),       "phone"),
    (re.compile(r"\bcity\b|town", re.I),              "city"),
    (re.compile(r"\bstate\b|province", re.I),         "state"),
    (re.compile(r"address|street", re.I),             "address"),
    (re.compile(r"birth|\bdob\b", re.I),              "dob"),
]
RE_CONSENT = re.compile(r"agree|terms|rules|consent|\bage\b|18|eligib", re.I)
RE_OPT_OUT = re.compile(r"newsletter|subscribe|marketing|offers|partner", re.I)


class _FormScraper(HTMLParser):
    """Just enough HTML parsing (stdlib only) to see a page's forms:
    action/method, every input/select/textarea with its attrs, and the
    text inside the form (for context words like 'enter to win')."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms: list[dict] = []
        self._cur: dict | None = None

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "form":
            self._cur = {"action": a.get("action", ""),
                         "method": a.get("method", "get").lower(),
                         "attrs_text": " ".join(a.values()),
                         "fields": [], "text": ""}
            self.forms.append(self._cur)
        elif self._cur is not None and tag in ("input", "select", "textarea", "button"):
            self._cur["fields"].append({
                "tag": tag,
                "type": a.get("type", "text" if tag != "button" else "submit").lower(),
                "name": a.get("name", ""),
                "value": a.get("value", ""),
                "hint": " ".join(filter(None, (a.get("name"), a.get("id"),
                                               a.get("placeholder"),
                                               a.get("aria-label")))),
                "required": "required" in a,
            })

    def handle_endtag(self, tag):
        if tag == "form":
            self._cur = None

    def handle_data(self, data):
        if self._cur is not None:
            self._cur["text"] += data[:200]


def _map_field(hint: str) -> str | None:
    for pat, key in FIELD_MAP:
        if pat.search(hint):
            return key
    return None


def _pick_entry_form(forms: list[dict]) -> dict | None:
    """The form we'd trust with the profile: has an email field, no
    password, and looks sweepstakes-shaped (not a site search / login)."""
    for f in forms:
        types = {x["type"] for x in f["fields"]}
        if "password" in types:
            continue
        has_email = any(x["type"] == "email" or _map_field(x["hint"]) == "email"
                        for x in f["fields"] if x["tag"] in ("input", "textarea"))
        if not has_email:
            continue
        context = (f["text"] + " " + f["attrs_text"]).lower()
        if RE_SWEEPY.search(context) or "enter" in context:
            return f
    return None


def attempt_entry(sweep: dict) -> tuple[str, str]:
    """Try to enter `sweep` with the .env profile. Returns (status, reason):
    ("entered", "") on confirmed success, else ("manual", why-not) — never
    guesses, never touches captcha/login/JS-only forms."""
    prof = _profile()
    if not users.is_owner():
        return "manual", "auto-entry isn't set up for your account — open the page to enter"
    if not profile_ready(prof):
        return "manual", ("no entry profile — fill in CATBOT_SWEEPS_* in "
                          ".env to enable auto-entry")
    url = sweep["url"]
    try:
        r = httpx.get(url, headers=UA, follow_redirects=True, timeout=25)
        r.raise_for_status()
    except Exception as e:
        return "manual", f"couldn't load the page ({type(e).__name__})"
    page_low = r.text.lower()
    if any(m in page_low for m in CAPTCHA_MARKERS):
        return "manual", "entry form is captcha-protected"

    scraper = _FormScraper()
    try:
        scraper.feed(r.text)
    except Exception:
        pass
    form = _pick_entry_form(scraper.forms)
    if form is None:
        return "manual", ("no simple entry form on this page — entry likely "
                          "happens on the sponsor's own site (open it to enter)")

    payload: dict[str, str] = {}
    for x in form["fields"]:
        if x["tag"] == "button" or x["type"] in ("submit", "image", "reset",
                                                 "button", "file"):
            continue
        name = x["name"]
        if not name:
            continue
        if x["type"] == "hidden":
            payload[name] = x["value"]
            continue
        if x["type"] in ("checkbox", "radio"):
            if RE_CONSENT.search(x["hint"]) and not RE_OPT_OUT.search(x["hint"]):
                payload[name] = x["value"] or "on"   # yes-I-agree boxes
            elif x["required"]:
                return "manual", (f"form has a required choice "
                                  f"('{name[:40]}') I can't answer for you")
            continue
        key = _map_field(x["hint"])
        val = prof.get(key or "", "")
        if val:
            payload[name] = val
        elif x["required"]:
            return "manual", (f"form requires '{name[:40]}' which isn't in "
                              f"the CATBOT_SWEEPS_* profile")

    action = urljoin(str(r.url), form["action"] or str(r.url))
    # never send the profile off to some unrelated third-party endpoint
    if _allowed_host(action) is None:
        return "manual", "entry form posts to a third-party service"
    try:
        method = form["method"] if form["method"] in ("get", "post") else "post"
        resp = httpx.request(method.upper(), action,
                             data=payload if method == "post" else None,
                             params=payload if method == "get" else None,
                             headers={**UA, "Referer": str(r.url)},
                             follow_redirects=True, timeout=25)
    except Exception as e:
        return "manual", f"submitting the form failed ({type(e).__name__})"
    if resp.status_code < 400 and any(m in resp.text.lower()
                                      for m in SUCCESS_MARKERS):
        return "entered", ""
    return "manual", ("I submitted the form but couldn't confirm the entry "
                      "went through — open the page to double-check")


def _announce_entry(sweep: dict) -> None:
    """Desktop toast + email the moment an entry succeeds."""
    if not users.is_owner():
        return            # the toast + email go to the owner's PC and inbox
    title = sweep.get("title", "a sweepstakes")
    notify_out.desktop_toast("Catbot entered a sweepstakes! 🎁", title)
    notify_out.send_email(
        f"Catbot entered a sweepstakes: {title[:80]}",
        f"Nya! I successfully entered this sweepstakes for you:\n\n"
        f"  {title}\n  {sweep.get('url', '')}\n\n"
        f"Prize: {sweep.get('prize') or 'see the page'}\n"
        f"Ends: {sweep.get('end_date') or 'unknown'}\n"
        f"Entered: {datetime.now():%Y-%m-%d %H:%M}\n\n"
        f"— Catbot 🐾")


def approve_sweep(sweep_id: str) -> dict | None:
    """✅ on a card: try auto-entry right now. Updates the card in place and
    returns it (status becomes 'entered' or 'manual' + reason)."""
    data = _load()
    sweep = next((s for s in data["sweeps"] if s["id"] == sweep_id), None)
    if sweep is None:
        return None
    status, reason = attempt_entry(sweep)
    sweep["status"], sweep["reason"] = status, reason
    if status == "entered":
        sweep["entered_date"] = datetime.now().strftime("%Y-%m-%d")
        _announce_entry(sweep)
    _save(data)
    return sweep


# ---------------- the daily hunt ----------------

def _search_sync(query: str, max_results: int = 12) -> list[dict]:
    from ddgs import DDGS
    return list(DDGS().text(query, max_results=max_results))


async def _enrich(cards: list[dict], chat) -> None:
    """Best-effort LLM pass to pull the prize and end date out of the
    title/snippet. Any failure leaves the card untouched."""
    if chat is None or not cards:
        return
    batch = [{"i": i, "title": c["title"], "snippet": c["snippet"][:200]}
             for i, c in enumerate(cards[:40])]
    prompt = (
        "These are web search results for sweepstakes/giveaways. For each "
        "item, extract what the title/snippet actually says. Reply with ONLY "
        "a JSON array, one object per item:\n"
        '[{"i": 0, "prize": "<the prize, or \'\'>", '
        '"end_date": "<YYYY-MM-DD or \'\' if not stated>"}]\n'
        "No prose, no markdown fence, just the array.\n\n"
        f"{json.dumps(batch, ensure_ascii=False)}")
    try:
        reply = await asyncio.wait_for(
            chat([{"role": "user", "content": prompt}]), timeout=120)
        m = re.search(r"\[.*\]", reply, re.DOTALL)
        for row in json.loads(m.group(0)) if m else []:
            i = row.get("i")
            if isinstance(i, int) and 0 <= i < len(cards):
                if row.get("prize"):
                    cards[i]["prize"] = str(row["prize"])[:120]
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}",
                                str(row.get("end_date", ""))):
                    cards[i]["end_date"] = row["end_date"]
    except Exception as e:
        logger.warning(f"sweeps enrichment skipped: {e}")


async def run_search(chat=None) -> dict:
    """One full hunt: search every allowed host, dedupe, enrich, then try
    auto-entry on the new finds. Returns {"new": n, "entered": [...],
    "total": t}."""
    data = _load()
    known_urls = {s["url"] for s in data["sweeps"]} | set(data["deleted_urls"])
    seen_keys = set(data["seen_keys"]) | \
        {_title_key(s.get("title", "")) for s in data["sweeps"]}
    year = datetime.now().year
    new_cards: list[dict] = []

    for host, label in ALLOWED_HOSTS.items():
        if len(new_cards) >= MAX_NEW_PER_RUN:
            break
        query = f"site:{host} sweepstakes giveaway enter {year}"
        try:
            rows = await asyncio.to_thread(_search_sync, query)
        except Exception as e:
            logger.warning(f"sweeps search failed for '{query}': {e}")
            continue
        for r in rows:
            url = (r.get("href") or "").strip()
            title = re.sub(r"\s+", " ", r.get("title") or "").strip()
            snippet = (r.get("body") or "")[:300]
            if not url or not title:
                continue
            # verified sites only — trust the URL, not the query
            if _allowed_host(url) != host:
                continue
            path = urlparse(url).path.strip("/")
            if not path:                       # a site's front door, not a sweep
                continue
            # topic check on title/snippet/PATH only — the domain itself
            # ("online-sweepstakes.com") must not vouch for a recipe page
            if not RE_SWEEPY.search(f"{title} {snippet} {path}"):
                continue
            key = _title_key(title)
            if url in known_urls or (key and key in seen_keys):
                continue                       # no repeats, ever
            new_cards.append({
                "id": _sweep_id(url), "title": title[:140], "url": url,
                "host": host, "host_label": label, "snippet": snippet,
                "prize": "", "end_date": "", "status": "pending",
                "reason": "", "entered_date": "",
                "date_found": datetime.now().strftime("%Y-%m-%d"),
                "query": query,
            })
            known_urls.add(url)
            seen_keys.add(key)
            if len(new_cards) >= MAX_NEW_PER_RUN:
                break
        await asyncio.sleep(1.5)   # be polite to the search engine

    await _enrich(new_cards, chat)

    # auto-entry: only when Anna configured a profile, only simple forms
    entered: list[dict] = []
    if _auto_enabled() and profile_ready():
        for card in new_cards[:_max_auto_tries()]:
            try:
                status, reason = await asyncio.to_thread(attempt_entry, card)
            except Exception as e:
                status, reason = "manual", f"entry attempt crashed ({e})"
            card["status"], card["reason"] = status, reason
            if status == "entered":
                card["entered_date"] = datetime.now().strftime("%Y-%m-%d")
                entered.append(card)
                await asyncio.to_thread(_announce_entry, card)
            await asyncio.sleep(1.0)
    elif new_cards and _auto_enabled():
        logger.info("sweeps auto-entry skipped — no CATBOT_SWEEPS_* profile")

    # 30-day physical prune, then prepend the fresh finds
    cutoff = _age_cutoff()
    before = len(data["sweeps"])
    data["sweeps"] = [s for s in data["sweeps"]
                      if s.get("date_found", "") >= cutoff]
    if before - len(data["sweeps"]):
        logger.info(f"Sweeps scout pruned {before - len(data['sweeps'])} "
                    f"card(s) older than {MAX_AGE_DAYS} days")
    data["sweeps"] = new_cards + data["sweeps"]
    data["sweeps"] = data["sweeps"][:400]      # keep the file sane
    data["meta"]["last_run"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    data["meta"]["last_new"] = len(new_cards)
    data["meta"]["last_entered"] = len(entered)
    _save(data)
    logger.info(f"Sweeps hunt done: {len(new_cards)} new, "
                f"{len(entered)} auto-entered, {len(data['sweeps'])} total")
    return {"new": len(new_cards),
            "entered": [{"id": c["id"], "title": c["title"], "url": c["url"]}
                        for c in entered],
            "total": len(data["sweeps"])}
