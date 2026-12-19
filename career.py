"""
Catbot's career desk — the half of the Job Scout that APPLIES.

Flow (Anna stays in charge of every submission):
  1. Résumé library: Anna uploads several résumés (PDF). Text is extracted
     and kept beside her profile + free-form "knowledge" notes — together
     that's the knowledge lake Catbot drafts from. Cover letters she uploads
     are kept as writing samples (her voice), not as résumés.
  2. Daily picks: after each hunt Catbot ranks fresh listings (heuristic
     prescore → LLM fit check on the best dozen) and drafts up to
     `daily_limit` (5) applications: fit score + reasons, the best résumé
     (or a tailored one on request), and a cover letter.
  3. Preview: the Jobs tab shows each draft — job description, why it fits,
     résumé, cover letter — all editable. Nothing is sent until Anna clicks
     Approve.
  4. Apply: an approved application goes to apply_bot.py (Playwright, a
     visible browser window). On simple ATS forms (Greenhouse / Lever /
     Ashby / Workable) it fills + submits and screenshots the confirmation.
     Anything it can't finish (Dice/LinkedIn/Indeed Easy Apply — their terms
     forbid bots — captchas, custom required questions, account walls) is
     left OPEN in the browser for Anna with a "needs you" note.
  5. Work-search log: every submitted / self-applied application lands in a
     log Anna can export as CSV for her Illinois (IDES) work-search record.

Everything personal lives in career/ (gitignored). Each signed-in user has
their own: the paths below resolve per user (see users.py), so the owner's
stay in career/ and a guest's live in users/<slug>/career/.
"""
import asyncio
import base64
import csv
import hashlib
import io
import json
import logging
import re
import shutil
import threading
from datetime import datetime, timedelta
from pathlib import Path

import job_sources
import users

logger = logging.getLogger("catbot.career")

ROOT = Path(__file__).parent
# per-user paths (users.UserPath): resolved for whoever is signed in, and
# directories are created on first use
DIR = users.upath("career", is_dir=True)
RESUME_DIR = users.upath("career/resumes", is_dir=True)
DRAFT_DIR = users.upath("career/drafts", is_dir=True)
RUN_DIR = users.upath("career/runs", is_dir=True)
SHOT_DIR = users.upath("career/shots", is_dir=True)
SENT_DIR = users.upath("career/sent", is_dir=True)   # frozen copy of what went out, per app
PROFILE_FILE = users.upath("career/profile.json")
RESUMES_FILE = users.upath("career/resumes.json")
APPS_FILE = users.upath("career/apps.json")

_lock = threading.RLock()

DEFAULT_PROFILE = {
    "contact": {"first_name": "", "last_name": "", "email": "", "phone": "",
                "city": "", "state": "", "linkedin": "", "github": "",
                "website": "", "portfolio": ""},
    "targets": list(job_sources.DEFAULT_TARGETS),
    "min_pay": "",
    "open_to": "full-time, part-time, contract",
    # "yes" / "no" / "" (blank = never answered → the bot hands the question
    # back to Anna instead of guessing)
    "work_auth": {"authorized_us": "", "needs_sponsorship": ""},
    "knowledge": "",
    "daily_limit": 5,
}

# statuses an application moves through
LIVE = ("approved", "applying", "waiting_click", "in_tab", "submitted", "needs_you",
        "manual")
SENT = ("submitted", "manual")


# ------------------------------------------------------------ storage ----
def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False),
                   encoding="utf-8")
    tmp.replace(path)


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


# ------------------------------------------------------------ profile ----
def load_profile() -> dict:
    p = _read(PROFILE_FILE, {})
    out = json.loads(json.dumps(DEFAULT_PROFILE))
    for k, v in p.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def save_profile(update: dict) -> dict:
    with _lock:
        p = load_profile()
        for k in DEFAULT_PROFILE:
            if k not in update:
                continue
            v = update[k]
            if isinstance(DEFAULT_PROFILE[k], dict) and isinstance(v, dict):
                p[k].update({kk: str(vv)[:300] for kk, vv in v.items()
                             if kk in DEFAULT_PROFILE[k]})
            elif k == "targets":
                if isinstance(v, str):
                    v = [t.strip() for t in re.split(r"[,\n]", v)]
                p[k] = [str(t)[:60] for t in v if str(t).strip()][:20]
            elif k == "daily_limit":
                p[k] = max(1, min(10, int(v or 5)))
            else:
                p[k] = str(v)[:20000]
        _write(PROFILE_FILE, p)
        return p


def full_name(p: dict | None = None) -> str:
    c = (p or load_profile())["contact"]
    return f"{c.get('first_name', '')} {c.get('last_name', '')}".strip()


def who(p: dict | None = None) -> str:
    """First name for prompts: the profile's, else the signed-in user's."""
    c = (p or load_profile())["contact"]
    return (c.get("first_name") or "").strip() or users.current().first_name


def seeker(p: dict | None = None) -> dict:
    """Who the AI prompts are about. The owner's prompts read exactly as they
    always have; a guest's come from their own profile (neutral pronouns,
    their own city, their own daily limit)."""
    p = p or load_profile()
    c = p.get("contact", {})
    limit = int(p.get("daily_limit", 5) or 5)
    if users.is_owner():
        return {"name": full_name(p) or "Anna", "first": "Anna", "FIRST": "ANNA",
                "her": "her", "HER": "HER", "she": "she", "she_s": "she's",
                "place": "the Chicago area", "limit": limit,
                "desc": "a junior tech worker"}
    first = (c.get("first_name") or "").strip() or users.current().first_name
    place = ", ".join(x for x in (c.get("city", "").strip(), c.get("state", "").strip()) if x)
    return {"name": full_name(p) or first or "the candidate",
            "first": first or "the candidate", "FIRST": (first or "the candidate").upper(),
            "her": "their", "HER": "THEIR", "she": "they", "she_s": "they're",
            "place": place, "limit": limit, "desc": "a job seeker"}


# ------------------------------------------------------------ résumés ----
def clean_pdf_text(text: str) -> str:
    """PDFs exported from Illustrator leak glyph ids (/gid00012) and broken
    ligatures (/f_i, /T_h). Make the text readable for the model."""
    text = re.sub(r"(/gid\d{5})+", " ", text)
    text = re.sub(r"/([A-Za-z])_([a-z])", r"\1\2", text)   # /f_i → fi, /T_h → Th
    text = text.replace("ﬀ", "ff").replace("ﬁ", "fi").replace("ﬂ", "fl")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    return clean_pdf_text("\n".join((pg.extract_text() or "")
                                    for pg in reader.pages))


def _focus(text: str) -> list[str]:
    low = text.lower()
    tags = []
    if re.search(r"help ?desk|it support|active directory|tickets|technician", low):
        tags.append("IT support")
    if re.search(r"rails|ruby|javascript|full ?stack|developer", low):
        tags.append("developer")
    if re.search(r"community|technical writ|followers|content", low):
        tags.append("community / writing")
    return tags


def load_resumes() -> list[dict]:
    return _read(RESUMES_FILE, [])


def resumes_public() -> list[dict]:
    return [{k: v for k, v in r.items() if k != "text"} |
            {"chars": len(r.get("text", ""))} for r in load_resumes()]


def add_resume(filename: str, data: bytes, kind: str = "",
               modified: str = "") -> dict:
    if not data.startswith(b"%PDF"):
        raise ValueError("only PDF résumés are supported")
    text = _pdf_text(data)
    digest = hashlib.sha1(data).hexdigest()[:10]
    with _lock:
        items = load_resumes()
        if any(r["sha"] == digest for r in items):
            raise ValueError(f"{filename} is already in the library")
        if not kind:
            kind = "cover" if re.search(r"cover", filename, re.I) else "resume"
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", filename)[-80:]
        rid = digest
        (RESUME_DIR / f"{rid}-{safe}").write_bytes(data)
        item = {"id": rid, "sha": digest, "name": Path(filename).stem,
                "file": f"{rid}-{safe}", "kind": kind,
                "uploaded": _now(), "modified": modified or _today(),
                "focus": _focus(text), "text": text}
        items.append(item)
        _write(RESUMES_FILE, items)
        return {k: v for k, v in item.items() if k != "text"}


def delete_resume(rid: str) -> bool:
    with _lock:
        items = load_resumes()
        hit = next((r for r in items if r["id"] == rid), None)
        if not hit:
            return False
        (RESUME_DIR / hit["file"]).unlink(missing_ok=True)
        _write(RESUMES_FILE, [r for r in items if r["id"] != rid])
        return True


def import_folder(folder: str, since: str = "2026-01-01") -> dict:
    """Pull every PDF in `folder` (recursive) modified on/after `since`."""
    added, skipped = [], []
    for f in sorted(Path(folder).rglob("*.pdf")):
        mod = datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d")
        if mod < since:
            continue
        try:
            add_resume(f.name, f.read_bytes(), modified=mod)
            added.append(f.name)
        except Exception as e:
            skipped.append(f"{f.name}: {e}")
    return {"added": added, "skipped": skipped}


def resume_path(rid: str) -> Path | None:
    r = next((r for r in load_resumes() if r["id"] == rid), None)
    return RESUME_DIR / r["file"] if r else None


def _newest_resume() -> dict | None:
    rs = [r for r in load_resumes() if r["kind"] == "resume"]
    return max(rs, key=lambda r: r.get("modified", "")) if rs else None


def knowledge_lake(max_chars: int = 9000) -> str:
    """Everything Catbot may draw facts from: profile notes + every résumé
    (newest first, so newer wording wins) + cover letters as voice samples."""
    p = load_profile()
    parts = []
    if p.get("knowledge", "").strip():
        parts.append(f"{who(p).upper()}'S OWN NOTES (most current, always true):\n"
                     + p["knowledge"].strip())
    rs = sorted(load_resumes(), key=lambda r: r.get("modified", ""),
                reverse=True)
    for r in rs:
        label = "COVER LETTER SAMPLE" if r["kind"] == "cover" else "RÉSUMÉ"
        parts.append(f"{label} '{r['name']}' ({r.get('modified', '')}):\n"
                     + r["text"])
    return "\n\n".join(parts)[:max_chars]


# --------------------------------------------------------- applications --
def load_apps() -> list[dict]:
    with _lock:
        apps = _read(APPS_FILE, [])
        if _merge_runs(apps):
            _write(APPS_FILE, apps)
        return apps


def _save_apps(apps: list[dict]) -> None:
    _write(APPS_FILE, apps)


def _merge_runs(apps: list[dict]) -> bool:
    """apply_bot.py reports through career/runs/<id>.json (it never writes
    apps.json itself — one writer, no races). Fold reports in."""
    changed = False
    for a in apps:
        f = RUN_DIR / f"{a['id']}.json"
        if not f.exists():
            continue
        r = _read(f, None)
        if not r or r.get("seq", 0) <= a.get("run_seq", 0):
            continue
        a["run_seq"] = r.get("seq", 0)
        for k in ("status", "detail", "ats", "final_url", "screenshot",
                  "form_shot", "missing"):
            if k in r:
                a[k] = r[k]
        if r.get("status") == "submitted" and not a.get("submitted_at"):
            a["submitted_at"] = _now()
            a["method"] = f"Online application ({r.get('ats') or 'company site'}) — submitted by Catbot"
        changed = True
    return changed


def get_app(app_id: str) -> dict | None:
    return next((a for a in load_apps() if a["id"] == app_id), None)


def update_app(app_id: str, **fields) -> dict | None:
    with _lock:
        apps = load_apps()
        for a in apps:
            if a["id"] == app_id:
                a.update(fields)
                _save_apps(apps)
                return a
    return None


# a pick can be deleted (job gone, not worth it) unless it was sent — the
# work-search log must keep those — or the bot is working on it right now
UNDELETABLE = ("approved", "applying") + SENT


def delete_app(app_id: str) -> dict | None:
    """Remove a pick and its drafts. Returns the removed app (for its URL)."""
    with _lock:
        apps = load_apps()
        a = next((x for x in apps if x["id"] == app_id), None)
        if a is None:
            return None
        _save_apps([x for x in apps if x["id"] != app_id])
    for f in [RUN_DIR / f"{app_id}.json", *DRAFT_DIR.glob(f"{app_id}*")]:
        f.unlink(missing_ok=True)
    shutil.rmtree(SENT_DIR / app_id, ignore_errors=True)
    return a


def approved_today(apps: list[dict] | None = None) -> int:
    apps = apps if apps is not None else load_apps()
    t = _today()
    return sum(1 for a in apps if a.get("status") in LIVE
               and (a.get("approved_at") or "")[:10] == t)


def apps_public(days: int = 45) -> list[dict]:
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    out = []
    for a in load_apps():
        if a.get("created", "") < cutoff and a.get("status") not in SENT:
            continue
        b = dict(a)
        b["job"] = dict(a.get("job", {}))
        if a.get("status") in SENT:
            b["resume_label"] = resume_label(a)
        out.append(b)
    out.sort(key=lambda a: a.get("created", ""), reverse=True)
    return out


# ------------------------------------------------------------- scoring ---
JUNIOR_RX = re.compile(r"\b(junior|jr\.?|entry|associate|apprentice|intern|"
                       r"tier ?1|level ?1|l1|i)\b", re.I)
YEARS_RX = re.compile(r"(\d{1,2})\s*\+?\s*(?:-\s*\d+\s*)?years?", re.I)


def prescore(job: dict, targets: list[str]) -> int:
    title = job.get("title", "").lower()
    desc = (job.get("description") or job.get("snippet") or "").lower()
    s = 0
    def has(phrase: str, text: str) -> bool:      # whole words: "ai" ≠ "maintain"
        return bool(re.search(r"\b" + re.escape(phrase) + r"\b", text))
    for t in targets:
        t = t.lower().strip()
        if not t:
            continue
        if has(t, title):
            s += 35
        elif all(has(w, title) for w in t.split()):
            s += 25
        elif has(t, desc):
            s += 6
    if JUNIOR_RX.search(title):
        s += 15
    years = [int(m.group(1)) for m in YEARS_RX.finditer(desc[:4000])]
    if years:
        need = min(years)
        s += 12 if need <= 2 else (0 if need <= 3 else -25)
    try:
        age = (datetime.now() - datetime.strptime(job.get("posted") or
                                                  job.get("date_found", ""),
                                                  "%Y-%m-%d")).days
        s += 10 if age <= 3 else (4 if age <= 10 else 0)
    except ValueError:
        pass
    if job.get("type") in ("program", "grant") or job.get("board"):
        s -= 40
    if re.search(r"clearance|ts/sci|secret clearance", desc):
        s -= 20
    return s


def _json_obj(text: str):
    m = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def _resume_menu() -> str:
    lines = []
    for r in load_resumes():
        if r["kind"] != "resume":
            continue
        lines.append(f'- id "{r["id"]}": {r["name"]} (updated {r["modified"]}; '
                     f'leans {", ".join(r["focus"]) or "general"}) — '
                     + re.sub(r"\s+", " ", r["text"])[:350])
    return "\n".join(lines)


async def _fit(job: dict, chat) -> dict:
    """LLM fit check. Falls back to a heuristic verdict on any failure."""
    resumes = [r for r in load_resumes() if r["kind"] == "resume"]
    newest = _newest_resume()
    fallback = {"fit": max(0, min(100, 40 + prescore(job, load_profile()["targets"]) // 2)),
                "why": "Matched on title keywords (AI fit check unavailable).",
                "concerns": "", "resume": newest["id"] if newest else ""}
    if chat is None or not resumes:
        return fallback
    w = seeker()
    prompt = (
        f"You are screening a job for {w['first']}, {w['desc']} looking for a "
        f"REMOTE role. Judge honestly whether {w['first']} is qualified and whether it "
        f"is worth one of {w['her']} {w['limit']} daily applications.\n\n"
        f"WHAT CATBOT KNOWS ABOUT {w['FIRST']}:\n{knowledge_lake(5000)}\n\n"
        f"{w['HER']} RÉSUMÉS:\n{_resume_menu()}\n\n"
        f"JOB: {job['title']} at {job.get('org') or 'unknown company'} "
        f"({job.get('location') or 'remote'}; {job.get('employment', '')}; "
        f"{job.get('salary', '')})\n"
        f"DESCRIPTION:\n{(job.get('description') or job.get('snippet', ''))[:3500]}\n\n"
        "Reply with ONLY this JSON (no prose, no fence):\n"
        '{"fit": <0-100, where 70+ means ' + w['first'] + ' meets most real requirements>, '
        '"why": "<one or two sentences in plain words, addressed to ' + w['first'] + '>", '
        '"concerns": "<missing requirements or red flags, or empty>", '
        '"resume": "<id of the best résumé for this job>"}')
    try:
        reply = await asyncio.wait_for(
            chat([{"role": "user", "content": prompt}]), timeout=150)
        o = _json_obj(reply)
        if not o:
            return fallback
        ids = {r["id"] for r in resumes}
        return {"fit": max(0, min(100, int(o.get("fit", 0)))),
                "why": str(o.get("why", ""))[:500],
                "concerns": str(o.get("concerns", ""))[:400],
                "resume": o.get("resume") if o.get("resume") in ids
                else fallback["resume"]}
    except Exception as e:
        logger.warning(f"fit check failed for {job.get('title')}: {e}")
        return fallback


def _strip_preamble(text: str) -> str:
    text = re.sub(r"(?is)^\s*(here('| i)s|sure|certainly)[^\n]*\n+", "", text)
    text = re.sub(r"(?s)^```\w*\n|\n```\s*$", "", text.strip())
    return text.strip()


async def draft_cover_letter(job: dict, resume_id: str, chat) -> str:
    if chat is None:
        return ""
    p = load_profile()
    r = next((x for x in load_resumes() if x["id"] == resume_id), None)
    samples = [x["text"] for x in load_resumes() if x["kind"] == "cover"][:1]
    w = seeker(p)
    where = (f"- Mention {w['she_s']} in {w['place']} and open to remote.\n"
             if w["place"] else "- Mention being open to remote.\n")
    prompt = (
        f"Write a cover letter for {w['name']} applying to "
        f"\"{job['title']}\" at {job.get('org') or 'this company'}.\n\n"
        "RULES — follow exactly:\n"
        f"- Use ONLY facts found in {w['HER']} material below. Never invent employers, "
        "numbers, degrees, tools, or years. The JOB DESCRIPTION lists what "
        "THEY want — a tool or system named only there (e.g. a specific OS, "
        "ticketing product, cloud service) must NOT be described as "
        f"something {w['first']} has used. If it's missing, say {w['she_s']} eager to learn "
        "it, or just leave it out.\n"
        "- 200–300 words, 3–4 short paragraphs, warm and direct, first person, "
        "no clichés ('I am writing to express my interest', 'perfect fit').\n"
        f"- Connect 2–3 of {w['her']} real experiences to the job's actual duties.\n"
        + where +
        f"- Start with 'Dear {job.get('org') or 'Hiring'} Team,' and end with "
        f"'Thank you,\\n{w['name']}'.\n"
        "- Output ONLY the letter.\n\n"
        f"JOB DESCRIPTION:\n{(job.get('description') or job.get('snippet', ''))[:3500]}\n\n"
        f"{w['HER']} RÉSUMÉ FOR THIS JOB:\n{(r or {}).get('text', '')[:4000]}\n\n"
        f"{w['HER']} OWN NOTES:\n{p.get('knowledge', '')[:2000]}\n\n"
        + (f"A PAST COVER LETTER OF {'HERS' if w['her'] == 'her' else 'THEIRS'} (match this voice, don't copy it):\n"
           f"{samples[0][:2500]}\n" if samples else ""))
    try:
        reply = await asyncio.wait_for(
            chat([{"role": "user", "content": prompt}]), timeout=240)
        return _strip_preamble(reply)[:5000]
    except Exception as e:
        logger.warning(f"cover letter draft failed: {e}")
        return ""


async def fact_check(text: str, chat, exclude: str = "") -> list[str]:
    """Second pass: list claims in a draft that Anna's material doesn't
    back up. Small local models copy requirements from the job ad into the
    letter as if she had them — this catches that so the preview can flag
    it before anything is sent. Returns [] when clean or on failure."""
    # Two steps, because an 8B model is bad at JUDGING support (it flagged
    # true facts) but good at EXTRACTING items: (1) the model lists the
    # concrete things the draft says she has/did; (2) plain code checks each
    # item's key words against her material. Deterministic where it counts.
    if chat is None or not text.strip():
        return []
    prompt = (
        "From the DRAFT below, list every CONCRETE item it claims as the "
        "writer's own experience or credentials: software, operating "
        "systems, products, tools, programming languages, platforms, "
        "certifications, degrees, employers, schools, and numbers/durations "
        "(e.g. '5-20 tickets', 'two years'). Copy each item's wording from "
        "the draft, short (1-4 words). Skip soft skills and things the writer "
        "only says they WANT to learn or that the company does.\n"
        'Reply with ONLY JSON: {"items": ["...", "..."]}\n\n'
        f"DRAFT:\n{text[:4000]}")
    try:
        reply = await asyncio.wait_for(
            chat([{"role": "user", "content": prompt}]), timeout=150)
        items = [str(x) for x in ((_json_obj(reply) or {}).get("items") or [])]
    except Exception as e:
        logger.warning(f"fact check failed: {e}")
        return []
    return unsupported_items(items, knowledge_lake(60000), exclude)


async def draft_checked_letter(job: dict, resume_id: str, chat) -> tuple[str, list]:
    """Draft → fact-check → if anything is unsupported, one repair pass that
    removes those claims → re-check. Returns (letter, remaining flags)."""
    title = f"{job.get('title', '')} {job.get('org', '')}"
    status["step"] = f"writing cover letter: {job.get('title', '')[:40]}"
    letter = await draft_cover_letter(job, resume_id, chat)
    status["step"] = f"fact-checking: {job.get('title', '')[:40]}"
    flags = await fact_check(letter, chat, title)
    if not flags or chat is None:
        return letter, flags
    status["step"] = f"fixing {len(flags)} unverified claim(s)"
    prompt = (
        "Revise this cover letter. These items are NOT true of the writer and "
        f"must be removed: {json.dumps(flags, ensure_ascii=False)}.\n"
        "Delete or rewrite each sentence that claims them — you may say the "
        "writer is eager to learn a tool, but never that they've used it. "
        "Keep everything else, the same voice, greeting and sign-off. Output "
        f"ONLY the revised letter.\n\nLETTER:\n{letter}")
    try:
        fixed = _strip_preamble(await asyncio.wait_for(
            chat([{"role": "user", "content": prompt}]), timeout=240))
    except Exception as e:
        logger.warning(f"letter repair failed: {e}")
        return letter, flags
    if len(fixed) < 400:              # repair went sideways — keep original
        return letter, flags
    return fixed, await fact_check(fixed, chat, title)


_STOP = set("a an the and or of in on for with to my i i'm i’ve ive using via "
            "experience years year skills skill knowledge daily day per".split())
_NUMWORDS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
             "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10"}


def _norm_words(s: str) -> list[str]:
    s = s.lower().replace("’", "'")
    s = re.sub(r"(?<=\d),(?=\d{3})", "", s)        # 45,000 → 45000
    s = re.sub(r"\b(\d+)x\b", r"\1", s)              # 3x → 3
    words = re.findall(r"[a-z0-9+#.]+", s)
    out = []
    for w in words:
        w = w.strip(".")
        w = _NUMWORDS.get(w, w)
        if not w or w in _STOP:
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]                      # tickets → ticket
        out.append(w)
    return out


def unsupported_items(items: list[str], material: str,
                      exclude: str = "") -> list[str]:
    """An item is supported when every significant word of it appears in
    Anna's material (numbers too). Returns the unsupported ones."""
    mat = " ".join(_norm_words(material))
    mat_words = set(mat.split())
    skip = set(_norm_words(exclude))   # the job title / company being applied to
    flagged = []
    for it in items:
        words = _norm_words(it)
        if not words or set(words) <= skip:
            continue
        # numbers must match EXACTLY (a substring match let an inflated
        # "48,000+ followers" pass); words may match inside longer words
        missing = [w for w in words if w not in mat_words and
                   (any(ch.isdigit() for ch in w) or w not in mat)]
        if missing and it not in flagged:
            flagged.append(it[:80])
    return flagged[:10]


async def _ensure_description(job: dict) -> str:
    desc = job.get("description") or ""
    if len(desc) > 400:
        return desc
    try:
        if "dice.com" in job.get("url", ""):
            desc = await asyncio.to_thread(job_sources.fetch_dice_description,
                                           job["url"])
        else:
            import httpx
            def _get():
                with httpx.Client(headers={"User-Agent": job_sources.UA},
                                  timeout=20, follow_redirects=True) as c:
                    return job_sources.strip_html(c.get(job["url"]).text)
            raw = await asyncio.to_thread(_get)
            raw = re.sub(r"(?is)<script.*?</script>|<style.*?</style>", " ", raw)
            desc = raw[:8000]
    except Exception as e:
        logger.info(f"description fetch failed for {job.get('url')}: {e}")
    return desc or job.get("snippet", "")


status = users.per_user(lambda: {"running": False, "step": "", "last": None})


async def propose_daily(jobs_list: list[dict], chat, only_job: str = "") -> dict:
    """Rank fresh listings and draft up to today's remaining slots.
    `only_job` drafts that one listing regardless of rank (the ➕ button)."""
    import jobs as jobs_mod
    if status["running"]:
        return {"error": "already drafting"}
    status.update(running=True, step="ranking listings")
    try:
        p = load_profile()
        limit = int(p.get("daily_limit", 5))
        apps = load_apps()
        taken = {a["id"] for a in apps}
        waiting = sum(1 for a in apps if a.get("status") in ("drafting", "ready"))
        slots = limit - approved_today(apps) - waiting
        if only_job:
            cands = [j for j in jobs_list if j["id"] == only_job]
            if not cands:
                return {"error": "listing not found"}
            if only_job in taken:
                return {"error": "already in your picks"}
            slots = 1
        else:
            if slots <= 0:
                return {"drafted": 0, "note": "today's slots are full"}
            cands = [j for j in jobs_list if j["id"] not in taken
                     and j.get("type") not in ("program", "grant")
                     and not j.get("board")]
            cands.sort(key=lambda j: prescore(j, p["targets"]), reverse=True)
            cands = cands[:12]
        if not any(r["kind"] == "resume" for r in load_resumes()):
            return {"error": "upload at least one résumé first"}

        scored = []
        for i, j in enumerate(cands):
            status["step"] = f"reading listing {i + 1}/{len(cands)}"
            j = dict(j)
            j["description"] = await _ensure_description(j)
            if j["description"] and j["description"] != j.get("snippet"):
                jobs_mod.update_job(j["id"], description=j["description"][:8000])
            status["step"] = f"checking fit {i + 1}/{len(cands)}: {j['title'][:40]}"
            verdict = await _fit(j, chat)
            scored.append((verdict["fit"], j, verdict))
        scored.sort(key=lambda t: t[0], reverse=True)
        picks = scored if only_job else [t for t in scored if t[0] >= 50][:slots]

        drafted = 0
        for fit, j, v in picks:
            status["step"] = f"writing cover letter: {j['title'][:40]}"
            app = {
                "id": j["id"], "created": _now(), "day": _today(),
                "status": "drafting", "fit": fit, "why": v["why"],
                "concerns": v["concerns"], "resume_id": v["resume"],
                "tailored": None, "cover_letter": "", "notes": "",
                "job": {k: j.get(k, "") for k in (
                    "title", "org", "url", "location", "posted", "source",
                    "salary", "easy_apply", "employment", "description")},
            }
            with _lock:
                apps = load_apps()
                apps.append(app)
                _save_apps(apps)
            letter, flags = await draft_checked_letter(j, v["resume"], chat)
            update_app(j["id"], cover_letter=letter, flags=flags, status="ready")
            drafted += 1
        result = {"drafted": drafted, "considered": len(cands)}
        status["last"] = result | {"at": _now()}
        return result
    except Exception as e:
        logger.exception("propose_daily failed")
        return {"error": str(e)[:200]}
    finally:
        status.update(running=False, step="")


# ---------------------------------------------------- tailored résumé ----
TAILOR_HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
@page {{ size: Letter; margin: 0.55in 0.6in; }}
body {{ font-family: 'Segoe UI', Arial, sans-serif; color: #1d1f2b; font-size: 10.3pt; line-height: 1.38; }}
h1 {{ font-size: 22pt; margin: 0; letter-spacing: 1px; color: #3a1f6b; }}
.tag {{ color: #b0217a; font-weight: 600; letter-spacing: 2px; font-size: 9pt; text-transform: uppercase; }}
.contact {{ font-size: 9pt; color: #444; margin: 4px 0 10px; }}
h2 {{ font-size: 10.5pt; text-transform: uppercase; letter-spacing: 2px; color: #3a1f6b;
      border-bottom: 2px solid #19b5c9; padding-bottom: 2px; margin: 12px 0 6px; }}
.role {{ display: flex; justify-content: space-between; font-weight: 600; }}
.org {{ color: #555; font-size: 9.4pt; }}
ul {{ margin: 3px 0 7px 18px; padding: 0; }} li {{ margin: 1px 0; }}
.skills span {{ display: inline-block; border: 1px solid #c9c2e0; border-radius: 9px; padding: 0 7px; margin: 2px 3px 2px 0; font-size: 9pt; }}
</style></head><body>
<h1>{name}</h1><div class="tag">{headline}</div>
<div class="contact">{contact}</div>
<h2>Summary</h2><div>{summary}</div>
<h2>Experience</h2>{experience}
{projects}
<h2>Education & Certifications</h2><ul>{education}</ul>
<h2>Skills</h2><div class="skills">{skills}</div>
</body></html>"""


def _esc(t) -> str:
    import html as _h
    return _h.escape(str(t or ""))


async def draft_tailored_resume(app_id: str, chat) -> dict:
    """Knowledge-lake résumé: the model SELECTS and REORDERS facts from her
    résumés/notes for this job (never invents), then it's rendered to PDF."""
    app = get_app(app_id)
    if not app:
        return {"error": "not found"}
    if chat is None:
        return {"error": "no AI model available"}
    p = load_profile()
    job = app["job"]
    w = seeker(p)
    prompt = (
        f"Build a one-page résumé for {w['first']} tailored to \"{job['title']}\" at "
        f"{job.get('org') or 'this company'}.\n"
        "Use ONLY facts in the material below — reorder them and reword "
        "bullets toward the job's language. NEVER add an employer, date, "
        "degree, number, tool, or skill that isn't in the material (a tool "
        "named only in the job description must not appear). Where résumés "
        "disagree, the NEWEST one wins.\n"
        f"- experience: include EVERY role on {w['her']} newest résumé (usually 4-6), "
        "most relevant to this job first; relevant roles get 3-4 bullets, "
        "others 1-2.\n"
        f"- summary: résumé style, no pronouns, never '{w['first']} is' or '{w['she'].capitalize()}'.\n"
        "- skills: tools and technologies only. Certificates go in education; "
        "awards (DEV challenge wins etc.) go in the summary or projects.\n\n"
        f"JOB DESCRIPTION:\n{job.get('description', '')[:3000]}\n\n"
        f"MATERIAL:\n{knowledge_lake(8000)}\n\n"
        "Reply with ONLY this JSON:\n"
        '{"headline": "<3-5 words, e.g. IT Support · Developer>", '
        '"summary": "<2-3 sentences>", '
        '"experience": [{"role": "", "org": "", "place": "", "dates": "", '
        '"bullets": ["", ""]}], '
        '"projects": [{"name": "", "blurb": ""}], '
        '"education": ["<one line each, include certificates>"], '
        '"skills": ["<12-18 skills, most relevant first>"]}')
    try:
        reply = await asyncio.wait_for(
            chat([{"role": "user", "content": prompt}]), timeout=300)
    except Exception as e:
        return {"error": f"model failed: {e}"}
    o = _json_obj(reply)
    if not o or not o.get("experience"):
        return {"error": "the model didn't return a usable résumé — try again"}
    # the model keeps putting certificates/awards in skills — sort in code
    skills, edu = [], list(o.get("education") or [])
    for s in o.get("skills") or []:
        if re.search(r"certific", str(s), re.I):
            if not any(str(s).lower()[:20] in str(e).lower() for e in edu):
                edu.append(s)
        elif not re.search(r"winner|runner|judge|author|award|trophy", str(s), re.I):
            skills.append(s)
    o["skills"], o["education"] = skills[:16], edu
    c = p["contact"]
    contact = " · ".join(_esc(x) for x in (
        ", ".join(v for v in (c.get("city"), c.get("state")) if v)
        + (" · Open to remote" if c.get("city") else ""),
        c.get("email"), c.get("phone"), c.get("linkedin"), c.get("github"),
        c.get("website")) if x)
    exp = "".join(
        f'<div class="role"><span>{_esc(e.get("role"))}</span>'
        f'<span>{_esc(e.get("dates"))}</span></div>'
        f'<div class="org">{_esc(e.get("org"))}'
        f'{" — " + _esc(e.get("place")) if e.get("place") else ""}</div>'
        f'<ul>{"".join("<li>" + _esc(b) + "</li>" for b in e.get("bullets", [])[:5])}</ul>'
        for e in o.get("experience", [])[:6])
    projects = ""
    if o.get("projects"):
        projects = "<h2>Projects</h2><ul>" + "".join(
            f'<li><b>{_esc(x.get("name"))}</b> — {_esc(x.get("blurb"))}</li>'
            for x in o["projects"][:5]) + "</ul>"
    html_doc = TAILOR_HTML.format(
        name=_esc(full_name(p) or ("Anna Villarreal" if users.is_owner() else "")),
        headline=_esc(o.get("headline", "")), contact=contact,
        summary=_esc(o.get("summary", "")), experience=exp, projects=projects,
        education="".join(f"<li>{_esc(x)}</li>" for x in o.get("education", [])[:6]),
        skills="".join(f"<span>{_esc(x)}</span>" for x in o.get("skills", [])[:20]))
    base = re.sub(r"[^A-Za-z0-9]+", "_", f"{full_name(p) or 'resume'}_{job.get('org') or 'tailored'}")[:60]
    pdf = DRAFT_DIR / f"{app_id}-{base}.pdf"
    (DRAFT_DIR / f"{app_id}.html").write_text(html_doc, encoding="utf-8")
    try:
        await asyncio.to_thread(html_to_pdf, html_doc, pdf, True)
    except Exception as e:
        return {"error": f"PDF render failed: {e}"}
    plain = re.sub(r"<[^>]+>", " ", html_doc.split("<body>", 1)[-1])
    tailored = {"file": pdf.name, "created": _now(),
                "flags": await fact_check(plain, chat)}
    update_app(app_id, tailored=tailored)
    return {"ok": True, "tailored": tailored}


def html_to_pdf(html_doc: str, out: Path, one_page: bool = False) -> None:
    """Render with headless Chromium. one_page: shrink until it fits."""
    from playwright.sync_api import sync_playwright
    from pypdf import PdfReader
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        pg = b.new_page()
        pg.set_content(html_doc, wait_until="load")
        for scale in ((1.0, .94, .88, .82, .76) if one_page else (1.0,)):
            pg.pdf(path=str(out), format="Letter", print_background=True,
                   scale=scale)
            if len(PdfReader(str(out)).pages) == 1:
                break
        b.close()


def cover_letter_pdf(app: dict, out_dir: Path | None = None) -> Path:
    """Some forms want the cover letter as a FILE. Render the saved text."""
    p = load_profile()
    body = "".join(f"<p>{_esc(par)}</p>" for par in
                   re.split(r"\n\s*\n", app.get("cover_letter", "")) if par.strip())
    doc = ("<!doctype html><html><head><meta charset='utf-8'><style>"
           "@page{size:Letter;margin:.9in} body{font-family:'Segoe UI',Arial;"
           "font-size:11pt;line-height:1.5;color:#1d1f2b} p{margin:0 0 12px;"
           "white-space:pre-line} h1{font-size:15pt;color:#3a1f6b;margin:0}"
           ".c{font-size:9.5pt;color:#555;margin-bottom:22px}</style></head><body>"
           f"<h1>{_esc(full_name(p))}</h1><div class='c'>"
           f"{_esc(p['contact'].get('email'))} · {_esc(p['contact'].get('phone'))}"
           f"</div>{body}</body></html>")
    base = re.sub(r"[^A-Za-z0-9]+", "_", f"{full_name(p) or 'cover'}_cover_letter")
    out = (out_dir / f"{base}.pdf") if out_dir else DRAFT_DIR / f"{app['id']}-{base}.pdf"
    html_to_pdf(doc, out)
    return out


def resume_in_use(app: dict) -> Path | None:
    """The résumé file this application sends: the tailored draft if chosen."""
    if app.get("use_tailored") and app.get("tailored"):
        return DRAFT_DIR / app["tailored"]["file"]
    return resume_path(app.get("resume_id", ""))


def resume_label(app: dict) -> str:
    """Human name of the résumé this application used, for the log.
    The name frozen at send time wins; older entries are worked out from
    the library, then from the sent copy's file name."""
    sent = app.get("sent") or {}
    if sent.get("resume_label"):
        return sent["resume_label"]
    lib = next((r for r in load_resumes() if r["id"] == app.get("resume_id")), None)
    base = lib["name"] if lib else ""
    if app.get("use_tailored") and app.get("tailored"):
        return f"Tailored from {base}" if base else "Tailored résumé"
    if base:
        return base
    return Path(sent.get("resume", "")).stem


def snapshot_sent(app_id: str) -> dict | None:
    """Freeze a copy of the résumé + cover letter going out with this
    application into career/sent/<id>/, so the work-search log can link to
    exactly what was sent even if the library résumé is later replaced or the
    draft is redone. Re-running it (a retry, "I submitted it") refreshes the
    copy. Blocking (renders a PDF with Playwright): call via asyncio.to_thread."""
    app = get_app(app_id)
    if not app:
        return None
    out = SENT_DIR / app_id
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    sent = {"at": _now(), "resume": "", "cover": "",
            "cover_letter": app.get("cover_letter", "")}
    src = resume_in_use(app)
    if src and src.is_file():
        name = src.name[len(app_id) + 1:] if src.name.startswith(app_id + "-") else src.name
        shutil.copy2(src, out / name)
        sent["resume"] = name
        sent["resume_label"] = resume_label({**app, "sent": {}})
    if (app.get("cover_letter") or "").strip():
        sent["cover"] = cover_letter_pdf(app, out_dir=out).name
    update_app(app_id, sent=sent)
    return sent


# -------------------------------------------------------- the log (IDES) --
LOG_COLUMNS = ["Date", "Employer", "Employer website / address",
               "Position applied for", "Method of contact", "Contact person",
               "Result", "Résumé used", "Listing link"]


def work_search_log() -> list[dict]:
    rows = []
    for a in load_apps():
        if a.get("status") not in SENT:
            continue
        j = a.get("job", {})
        url = a.get("final_url") or j.get("url", "")
        host = re.sub(r"^https?://(www\.)?", "", url).split("/")[0]
        rows.append({
            "Date": (a.get("submitted_at") or a.get("approved_at") or "")[:10],
            "Employer": j.get("org", ""),
            "Employer website / address": host,
            "Position applied for": j.get("title", ""),
            "Method of contact": a.get("method") or "Online application",
            "Contact person": a.get("contact_person", ""),
            "Result": a.get("result") or "Application submitted — awaiting response",
            "Résumé used": resume_label(a),
            "Listing link": j.get("url", ""),
        })
    rows.sort(key=lambda r: r["Date"], reverse=True)
    return rows


def work_search_csv() -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=LOG_COLUMNS)
    w.writeheader()
    for r in work_search_log():
        w.writerow(r)
    return buf.getvalue()


def decode_upload(data_b64: str) -> bytes:
    if "," in data_b64[:100]:
        data_b64 = data_b64.split(",", 1)[1]
    return base64.b64decode(data_b64)


# ------------------------------------------- Himalayas employer links ----
# Himalayas listings sit behind Cloudflare, which loops forever in Catbot's
# automated browser. Its MCP tool get_apply_link (free account, 50/day,
# signed in via Claude Code's /mcp) returns the EMPLOYER's own application
# URL. Side effect: Himalayas marks the job "applied" in Anna's tracker — so
# this is only called after she approves.
HIMALAYAS_MCP = users.upath("career/himalayas-mcp.json")
APPLY_LINKS = users.upath("career/apply_links.json")
_HIM_RX = re.compile(r"himalayas\.app/companies/([\w-]+)/jobs/([\w-]+)")


def cached_apply_link(job_url: str) -> str:
    """The employer link a past himalayas_apply_link() call saved, or ''.
    Instant (no Claude call) — used when opening a job in Anna's own tab."""
    m = _HIM_RX.search(job_url or "")
    if not m:
        return ""
    try:
        return json.loads(APPLY_LINKS.read_text(encoding="utf-8")).get(f"{m[1]}/{m[2]}", "")
    except Exception:
        return ""


def himalayas_apply_link(job_url: str) -> str:
    """Employer application URL for a Himalayas listing, or '' on failure."""
    import shutil
    import subprocess
    m = _HIM_RX.search(job_url or "")
    if not m:
        return ""
    key = f"{m[1]}/{m[2]}"
    if not users.is_owner():
        # the lookup runs on the OWNER's Claude + Himalayas sign-in and marks
        # the job applied in her tracker — never on someone else's behalf
        return ""
    try:
        cache = json.loads(APPLY_LINKS.read_text(encoding="utf-8"))
    except Exception:
        cache = {}
    if cache.get(key):
        return cache[key]
    HIMALAYAS_MCP.write_text(json.dumps({"mcpServers": {"himalayas": {
        "type": "http", "url": "https://mcp.himalayas.app/mcp"}}}),
        encoding="utf-8")
    cli = shutil.which("claude") or str(Path.home() / ".local/bin/claude.exe")
    prompt = (f'Call get_apply_link with company_slug "{m[1]}" and job_slug '
              f'"{m[2]}". Reply with ONLY a JSON object {{"url": "<the '
              f'application URL exactly as returned>"}} or {{"error": '
              f'"<exact error text>"}}.')
    try:
        r = subprocess.run(
            [cli, "-p", "--model", "sonnet", "--strict-mcp-config",
             "--mcp-config", str(HIMALAYAS_MCP),
             "--allowedTools", "mcp__himalayas__get_apply_link",
             "--tools", "", "--no-session-persistence",
             "--output-format", "text"],
            input=prompt.encode("utf-8"), capture_output=True, timeout=180,
            cwd=str(DIR), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = r.stdout.decode("utf-8", "replace")
        url = json.loads(re.search(r"\{.*\}", out, re.S)[0]).get("url", "")
    except Exception as e:
        logger.warning("himalayas apply link failed for %s: %s", key, e)
        return ""
    # only trust a real off-board http(s) link
    host = re.sub(r"^https?://", "", url).split("/")[0].lower()
    if not url.startswith("http") or not host or "himalayas.app" in host:
        logger.warning("himalayas apply link for %s was not an employer URL: %r", key, url)
        return ""
    cache[key] = url
    APPLY_LINKS.write_text(json.dumps(cache, indent=1), encoding="utf-8")
    return url
