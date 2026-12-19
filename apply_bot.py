"""
apply_bot.py <app_id> — fill (and, where safe, submit) ONE application that
Anna already approved in the Jobs tab preview.

Runs as its own process with a VISIBLE browser window (Playwright Chromium
with a persistent profile in career/browser_profile, so logins Anna makes in
it — Dice, LinkedIn, Workday accounts — stick between runs).

Reports progress ONLY through career/runs/<app_id>.json; the server folds
that into apps.json (career._merge_runs). Never writes apps.json itself.

Outcomes:
  submitted  — simple ATS form (Greenhouse/Lever/Ashby/Workable), every
               required field filled, no captcha, submit clicked, and a
               confirmation was seen. Screenshot saved as proof.
  needs_you  — anything else. The window STAYS OPEN on the half-filled form
               with a note of what's missing; Anna finishes and clicks
               "I submitted it" in the Jobs tab.
  failed     — couldn't even load the listing.

Hard rules: never clicks submit on Dice / LinkedIn / Indeed (their terms
forbid automated applying and they ban accounts); never ticks consent /
certification boxes on Anna's behalf; never guesses an answer it wasn't
given (work authorization comes from her profile, or it's left for her).
"""
import json
import os
import re
import sys
import time
import traceback
from pathlib import Path
from urllib.parse import urljoin

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))
import career  # noqa: E402

APP_ID = sys.argv[1] if len(sys.argv) > 1 else ""
RUN_FILE = career.run_dir() / f"{APP_ID}.json"
PROFILE_DIR = career.career_dir() / "browser_profile"
_seq = int(time.time() * 1000)

ATS = [("greenhouse", r"greenhouse\.io"), ("lever", r"lever\.co"),
       ("ashby", r"ashbyhq\.com"), ("workable", r"workable\.com"),
       ("smartrecruiters", r"smartrecruiters\.com"),
       ("bamboohr", r"bamboohr\.com"), ("workday", r"myworkdayjobs\.com"),
       ("icims", r"icims\.com"), ("jazzhr", r"applytojob\.com"),
       ("breezy", r"breezy\.hr"), ("recruitee", r"recruitee\.com")]
AUTO_SUBMIT = {"greenhouse", "lever", "ashby", "workable"}
NO_BOTS = re.compile(r"(^|\.)(dice|linkedin|indeed)\.com$")
BOARDS = re.compile(r"(^|\.)(remotive|remoteok|himalayas\.app|jobicy|dice)\b")

CONFIRM_RX = re.compile(
    r"thank(s| you) for (applying|your (application|interest))|application "
    r"(has been |was )?(received|submitted)|we('ve| have) received your "
    r"application|successfully (submitted|applied)|you('ve| have) applied",
    re.I)


def report(status: str, detail: str = "", **extra) -> None:
    global _seq
    _seq += 1
    data = {"seq": _seq, "status": status, "detail": detail} | extra
    RUN_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def host_of(url: str) -> str:
    return re.sub(r"^https?://", "", url or "").split("/")[0].lower() \
        .removeprefix("www.")


def ats_of(url: str) -> str:
    h = host_of(url)
    return next((name for name, rx in ATS if re.search(rx, h)), "")


# Field label → profile value. First match wins; order matters.
def field_rules(p: dict, app: dict) -> list[tuple[str, str]]:
    c = p["contact"]
    loc = ", ".join(x for x in (c.get("city"), c.get("state")) if x)
    return [
        (r"first\s*name|given name|preferred (first )?name", c.get("first_name", "")),
        (r"last\s*name|family name|surname", c.get("last_name", "")),
        (r"^(full )?name\b|\bfull name|your name|legal name", career.full_name(p)),
        (r"e-?mail", c.get("email", "")),
        (r"phone|mobile|cell", c.get("phone", "")),
        (r"linkedin", c.get("linkedin", "")),
        (r"github", c.get("github", "")),
        (r"portfolio|personal (web)?site|website|other (link|url)|url",
         c.get("portfolio") or c.get("website", "")),
        (r"\bcity\b|location|where are you (based|located)", loc),
        (r"\bstate\b|province", c.get("state", "")),
        (r"cover letter|why (are you|do you want)|additional information",
         app.get("cover_letter", "")),
    ]


LABEL_JS = """el => {
  const t = [];
  const add = s => { if (s) t.push(String(s).trim()); };
  if (el.id) { try { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
               if (l) add(l.innerText); } catch (e) {} }
  const wrap = el.closest('label'); if (wrap) add(wrap.innerText);
  add(el.getAttribute('aria-label')); add(el.placeholder);
  const lb = el.getAttribute('aria-labelledby');
  if (lb) lb.split(/\\s+/).forEach(i => { const n = document.getElementById(i); if (n) add(n.innerText); });
  const box = el.closest('fieldset, .field, .application-question, [class*="field"], [class*="question"], li, .form-group');
  if (box) { const h = box.querySelector('legend, label, .application-label, [class*="label"]'); if (h) add(h.innerText); }
  add(el.name); add(el.id);
  const label = t.join(' | ').slice(0, 300);
  const required = !!(el.required || el.getAttribute('aria-required') === 'true'
                      || /\\*/.test(t.slice(0, 3).join(' ')));
  const r = el.getBoundingClientRect();
  return {label, required, type: (el.type || el.tagName).toLowerCase(),
          tag: el.tagName.toLowerCase(), name: el.name || '',
          value: el.type === 'file' ? (el.files.length ? 'x' : '') :
                 (el.type === 'checkbox' || el.type === 'radio') ? (el.checked ? 'x' : '') : el.value,
          visible: r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden'};
}"""


def fields(page):
    out = []
    for el in page.locator("input, textarea, select").all():
        try:
            info = el.evaluate(LABEL_JS)
        except Exception:
            continue
        if info["type"] in ("hidden", "submit", "button", "search", "image"):
            continue
        if not info["visible"] and info["type"] != "file":
            continue
        out.append((el, info))
    return out


def choose_option(el, want_yes: bool) -> bool:
    """Pick Yes/No in a <select>."""
    opts = el.evaluate("s => [...s.options].map(o => o.text)")
    rx = r"^\s*yes\b" if want_yes else r"^\s*no\b"
    for o in opts:
        if re.search(rx, o, re.I):
            el.select_option(label=o)
            return True
    return False


def answer_radio_group(page, info, el, want_yes: bool) -> bool:
    name = info["name"]
    if not name:
        return False
    for r in page.locator(f'input[type="radio"][name="{name}"]').all():
        lab = r.evaluate(LABEL_JS)["label"]
        val = (r.get_attribute("value") or "")
        if re.search(r"\byes\b" if want_yes else r"\bno\b", f"{val} {lab}", re.I):
            r.check()
            return True
    return False


def fill_form(page, p: dict, app: dict, resume: Path, cover_pdf) -> list[str]:
    """Fill what we can. Returns labels of REQUIRED fields still empty."""
    rules = field_rules(p, app)
    auth = p.get("work_auth", {})
    done_radio = set()
    resume_set = False
    for el, info in fields(page):
        label = info["label"].lower()
        try:
            if info["type"] == "file":
                if info["value"]:
                    continue
                if re.search(r"cover", label):
                    if cover_pdf:
                        el.set_input_files(str(cover_pdf))
                elif not resume_set:
                    # the résumé input — labeled résumé/CV, or the first
                    # unlabeled file input (almost always the résumé)
                    el.set_input_files(str(resume))
                    resume_set = True
                continue
            # work authorization / sponsorship — only from Anna's profile
            q_auth = re.search(r"(legally )?authori[sz]ed to work|eligible to work|work authori[sz]ation", label)
            q_spon = re.search(r"sponsor", label)
            if q_auth or q_spon:
                ans = auth.get("needs_sponsorship" if q_spon else "authorized_us", "")
                if ans not in ("yes", "no"):
                    continue
                if info["tag"] == "select":
                    choose_option(el, ans == "yes")
                elif info["type"] == "radio" and info["name"] not in done_radio:
                    answer_radio_group(page, info, el, ans == "yes")
                    done_radio.add(info["name"])
                continue
            if info["type"] in ("checkbox", "radio") or info["tag"] == "select":
                continue        # consent boxes, EEO, custom choices → Anna
            if info["value"]:
                continue
            for rx, value in rules:
                if value and re.search(rx, label):
                    el.fill(value)
                    break
        except Exception as e:
            print(f"fill skipped for {label[:60]}: {e}")

    missing, seen_groups = [], set()
    page.wait_for_timeout(600)
    for el, info in fields(page):
        if not info["required"]:
            continue
        if info["type"] == "radio":
            if info["name"] in seen_groups:
                continue
            seen_groups.add(info["name"])
            checked = page.locator(f'input[type="radio"][name="{info["name"]}"]:checked').count() \
                if info["name"] else 0
            if checked:
                continue
        elif info["value"]:
            continue
        lab = re.split(r"\s*\|\s*", info["label"])[0][:80] or info["name"]
        if lab and lab not in missing:
            missing.append(lab)
    return missing


def captcha_visible(page) -> bool:
    for f in page.frames:
        u = f.url or ""
        if re.search(r"hcaptcha\.com/captcha|recaptcha/(api2|enterprise)/bframe|challenges\.cloudflare", u):
            try:
                el = f.frame_element()
                box = el.bounding_box()
                if box and box["width"] > 50 and box["height"] > 50:
                    return True
            except Exception:
                return True
    return False


def bot_wall(page) -> bool:
    """A Cloudflare-style 'verify you are human' page. These can loop forever
    in an automated browser, so Catbot hands the job back instead of waiting."""
    try:
        title = (page.title() or "").lower()
        body = page.locator("body").inner_text(timeout=3000)[:2000].lower()
    except Exception:
        return False
    return ("just a moment" in title or "attention required" in title
            or "verify you are human" in body
            or "checking your browser" in body
            or bool(re.search(r"challenges\.cloudflare", page.content()[:20000])))


def hand_back_wall(page) -> None:
    report("needs_you",
           f"{host_of(page.url)} blocks automated browsers (a 'verify you are "
           f"human' loop). Open the listing in your normal browser, apply there, "
           f"then click 'I applied myself'.",
           final_url=page.url, bot_wall=True)


def find_apply(page):
    """On a job-board page, follow the Apply link toward the employer."""
    cands = page.locator("a, button").filter(
        has_text=re.compile(r"\bapply\b", re.I)).all()
    for el in cands:
        try:
            if not el.is_visible():
                continue
            href = el.get_attribute("href") or ""
            if href and not href.startswith("#") and not href.startswith("javascript"):
                return ("href", urljoin(page.url, href))
            return ("click", el)
        except Exception:
            continue
    return (None, None)


def is_board(h: str) -> bool:
    return bool(BOARDS.search(h))


def external_apply_link(page) -> str:
    """A visible, plain <a href> labeled Apply that leaves the board."""
    here = host_of(page.url)
    for el in page.locator("a[href]").filter(
            has_text=re.compile(r"^\s*apply\b|apply (now|for|on|here)", re.I)).all():
        try:
            if not el.is_visible():
                continue
            text = el.inner_text().strip()
            if len(text) > 40:                       # "Meet JobCopilot…" banners
                continue
            href = urljoin(page.url, el.get_attribute("href") or "")
            h = host_of(href)
            if href.startswith("http") and h and h != here and not is_board(h):
                return href
        except Exception:
            continue
    return ""


def wait_for_employer_page(ctx, minutes: int = 15):
    """Wait for Anna's Apply click to open a page OFF the job board (new tab
    or same tab). Returns that page, or None (timeout / window closed)."""
    end = time.time() + minutes * 60
    while time.time() < end:
        try:
            if not ctx.pages:
                return None
            for pg in reversed(ctx.pages):
                h = host_of(pg.url)
                if pg.url.startswith("http") and h and not is_board(h):
                    return pg
            ctx.pages[0].wait_for_timeout(1500)
        except Exception:
            return None
    return None


def wait_for_close(ctx, minutes: int = 45) -> None:
    """needs_you: leave the window for Anna. Exit when she closes it."""
    end = time.time() + minutes * 60
    while time.time() < end:
        try:
            if not ctx.pages:
                return
            ctx.pages[0].wait_for_timeout(2000)
        except Exception:
            return


def main() -> None:
    from playwright.sync_api import sync_playwright
    app = career.get_app(APP_ID)
    if not app:
        report("failed", "application not found")
        return
    p = career.load_profile()
    job = app["job"]
    resume = (career.draft_dir() / app["tailored"]["file"]) if app.get("tailored") \
        and app.get("use_tailored") else career.resume_path(app.get("resume_id", ""))
    if not resume or not resume.exists():
        report("needs_you", "No résumé file found for this application — pick one in the preview.")
        return
    report("applying", "opening the listing…")

    start_url = job["url"]
    if "himalayas.app" in host_of(start_url):
        # Cloudflare loops in this browser — ask Himalayas for the employer's
        # own link instead (needs Anna's free Himalayas sign-in via /mcp)
        report("applying", "getting the employer's link from Himalayas…")
        direct = career.himalayas_apply_link(start_url)
        if direct:
            start_url = direct

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            str(PROFILE_DIR), viewport=None,
            headless=os.getenv("CATBOT_APPLY_HEADLESS") == "1",   # tests only
            args=["--start-maximized"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(start_url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2500)
            if bot_wall(page):
                page.wait_for_timeout(6000)          # some checks pass on their own
                if bot_wall(page):
                    hand_back_wall(page)
                    return                           # closes the window

            # Job boards hide the employer link behind JS buttons, bot checks
            # and upsells (verified: Remotive/Jobicy buttons ignore scripted
            # clicks, Himalayas serves a Cloudflare check, Jobicy's "apply"
            # can land on ITS OWN profile form). So: take a plain external
            # link if there is one; otherwise ANNA clicks Apply and Catbot
            # picks up the employer's form the moment it opens. Dice counts
            # as a board here — her click on "Apply" is fine; only Easy Apply
            # (filled inside Dice) is handed off entirely.
            h = host_of(page.url)
            dice_easy = "dice.com" in h and job.get("easy_apply")
            if is_board(h) and not dice_easy:
                target = external_apply_link(page)
                if target:
                    page.goto(target, wait_until="domcontentloaded", timeout=45000)
                    page.wait_for_timeout(2500)
                else:
                    report("waiting_click",
                           "Click the Apply button in the browser window — "
                           "I'll fill in the employer's form as soon as it opens.",
                           final_url=page.url)
                    nxt = wait_for_employer_page(ctx)
                    if nxt is None:
                        report("needs_you",
                               "I didn't see the employer's application open. "
                               "If you applied, mark it as submitted.",
                               final_url=page.url)
                        wait_for_close(ctx)
                        return
                    page = nxt
                    page.wait_for_load_state("domcontentloaded")
                    page.wait_for_timeout(2500)
                    if bot_wall(page):
                        hand_back_wall(page)
                        wait_for_close(ctx, minutes=5)
                        return

            h = host_of(page.url)
            if NO_BOTS.search(h) or is_board(h):
                why = (f"applies inside {h} (Easy Apply / their own form), and "
                       f"they ban bots from applying"
                       if NO_BOTS.search(h) else f"stays on {h}")
                report("needs_you",
                       f"This one {why} — the page is open for you. Upload "
                       f"'{resume.name}' and paste the cover letter from the "
                       f"preview, then mark it submitted.",
                       final_url=page.url, ats=h.split(".")[0])
                wait_for_close(ctx)
                return

            # embedded ATS iframe on a company careers page → open it directly
            if not ats_of(page.url):
                for f in page.frames:
                    if ats_of(f.url):
                        page.goto(f.url, wait_until="domcontentloaded", timeout=45000)
                        page.wait_for_timeout(2000)
                        break
            ats = ats_of(page.url)

            # land on the actual application form
            # compare WITHOUT the query string: ".../apply?lever-source=x" is
            # already the form (checking the raw URL made ".../apply/apply")
            base = page.url.split("?")[0].split("#")[0].rstrip("/")
            if ats == "lever" and not base.endswith("/apply"):
                page.goto(base + "/apply", wait_until="domcontentloaded")
            elif ats == "ashby" and "/application" not in page.url:
                page.goto(page.url.split("?")[0].rstrip("/") + "/application",
                          wait_until="domcontentloaded")
            elif ats in ("greenhouse", "workable", ""):
                kind, target = find_apply(page)
                if kind == "click":
                    try:
                        target.click()
                    except Exception:
                        pass
                elif kind == "href" and host_of(target) == host_of(page.url):
                    page.goto(target, wait_until="domcontentloaded")
            page.wait_for_timeout(2500)

            if not page.locator("input[type=file], input[type=email]").count():
                report("needs_you",
                       "I couldn't find an application form on this page "
                       "(it may need an account or a click I can't see). "
                       "The window is open for you.",
                       final_url=page.url, ats=ats or host_of(page.url))
                wait_for_close(ctx)
                return

            report("applying", f"filling the form ({ats or 'company site'})…",
                   ats=ats, final_url=page.url)
            cover_pdf = None
            if app.get("cover_letter") and page.locator("input[type=file]").count() > 1:
                try:
                    cover_pdf = career.cover_letter_pdf(app)
                except Exception as e:
                    print(f"cover letter pdf failed: {e}")
            missing = fill_form(page, p, app, resume, cover_pdf)
            shot_form = career.shot_dir() / f"{APP_ID}-form.png"
            page.screenshot(path=str(shot_form), full_page=True)

            if os.getenv("CATBOT_APPLY_DRYRUN") == "1":    # tests: never submit
                report("dry_run", f"dry run on {ats or 'company'} form — not submitted",
                       ats=ats, final_url=page.url, missing=missing,
                       form_shot=shot_form.name)
                return

            if ats not in AUTO_SUBMIT:
                report("needs_you",
                       f"Filled what I could on this {ats or 'company'} form — "
                       "it's not one I'm allowed to submit on my own. Check it "
                       "over and hit submit yourself."
                       + (f" Still needed: {', '.join(missing)}." if missing else ""),
                       ats=ats, final_url=page.url, missing=missing,
                       form_shot=shot_form.name)
                wait_for_close(ctx)
                return
            if missing:
                report("needs_you",
                       "Almost done! These required questions need your "
                       f"answer: {', '.join(missing)}. Fill them in the open "
                       "window and submit.",
                       ats=ats, final_url=page.url, missing=missing,
                       form_shot=shot_form.name)
                wait_for_close(ctx)
                return
            if captcha_visible(page):
                report("needs_you", "There's a captcha — solve it and click submit in the open window.",
                       ats=ats, final_url=page.url, form_shot=shot_form.name)
                wait_for_close(ctx)
                return

            submit = page.locator("button[type=submit], input[type=submit], button").filter(
                has_text=re.compile(r"submit|send application|apply", re.I)).last
            if not submit.count():
                submit = page.locator("button[type=submit], input[type=submit]").last
            report("applying", "submitting…", ats=ats, final_url=page.url)
            submit.click()
            ok = False
            for _ in range(20):
                page.wait_for_timeout(1000)
                try:
                    body = page.inner_text("body")[:20000]
                except Exception:
                    body = ""
                if CONFIRM_RX.search(body) or re.search(r"confirm|thank", page.url, re.I):
                    ok = True
                    break
                if captcha_visible(page):
                    break
            shot = career.shot_dir() / f"{APP_ID}.png"
            page.screenshot(path=str(shot), full_page=True)
            if ok:
                report("submitted", "Submitted — confirmation page captured.",
                       ats=ats, final_url=page.url, screenshot=shot.name,
                       form_shot=shot_form.name)
                page.wait_for_timeout(4000)
                ctx.close()
                return
            report("needs_you",
                   "I clicked submit but didn't see a confirmation (maybe a "
                   "captcha or an error popped up). Please check the open window.",
                   ats=ats, final_url=page.url, screenshot=shot.name,
                   form_shot=shot_form.name)
            wait_for_close(ctx)
        except Exception as e:
            traceback.print_exc()
            report("needs_you" if ctx.pages else "failed",
                   f"I hit a snag ({str(e)[:160]}). "
                   + ("The window is open — you can finish by hand." if ctx.pages else ""),
                   final_url=getattr(page, "url", ""))
            wait_for_close(ctx)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        traceback.print_exc()
        report("failed", f"apply bot crashed: {str(e)[:200]}")
