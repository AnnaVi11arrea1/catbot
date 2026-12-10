"""
Export Catbot's documentation + embedded codebase to the Obsidian vault.

Creates <vault>/Catbot/Build & Usage/ with:
    00 — Start Here            index + quick links
    01 — Architecture          how Catbot is built, component by component
    02 — User Manual           every command, button, and trick
    03 — Experiments To Try    ready-to-paste changes for before/after test runs
    04 — Learning & Reasoning  how he learns from every interaction
    05 — Speech Recognition    how he hears you + how to train him on your voice
    (06 — Discord (Zoobotz) is hand-written; this script only links it)
    Codebase/                  every source file embedded as markdown

Re-run any time:  venv\\Scripts\\python.exe export_to_obsidian.py
(the Codebase notes are regenerated from the live files, so they never drift)
"""
import os
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).parent
load_dotenv(ROOT / ".env")

VAULT = Path(os.getenv("OBSIDIAN_VAULT", ""))
DEST = VAULT / "Catbot" / "Build & Usage"
CODE = DEST / "Codebase"

FILES = [
    ("server.py", "python", "FastAPI brain: chat, learning/reflection, council, agent tasks, skills, publishing"),
    ("catbot_discord.py", "python", "Zoobotz Discord connector: locked-down zoo persona, no tools (see 06 — Discord)"),
    ("providers.py", "python", "Model adapters: Ollama, Anthropic, OpenAI, Gemini, custom"),
    ("obsidian_store.py", "python", "Shared memory + transcripts + publishing into this very vault"),
    ("youtube_watch.py", "python", "Live-watch: detect when a YouTube channel goes live (no API key)"),
    ("catbot_voice.py", "python", "The voice engine: Vosk ears + Kokoro voice + command routing"),
    ("catbot_ears.py", "python", "Standalone voice daemon (runs the engine for the Electron pet)"),
    ("wake_training.py", "python", "Teach him how YOUR voice says his name (see 05 — Speech Recognition)"),
    ("mic_check.py", "python", "Live mic level meter + Vosk partials — first stop when he mishears"),
    ("catbot_pet.py", "python", "Classic 2D pet: tkinter drawing, poses, look editor, tray"),
    ("catbot_pet3d.py", "python", "Porthole 3D pet: pywebview window (fallback for the Electron pet)"),
    ("pet-electron/main.js", "javascript", "Transparent 3D pet shell: window, tray, right-click menu, full-stack quit"),
    ("pet-electron/preload.js", "javascript", "Pet window drag + chat bridge (page ↔ Electron IPC)"),
    ("web/catbot3d.html", "html", "The 3D Cyber-Feline Unit: procedural Three.js cat, fur, animations, saber"),
    ("web/terminal.html", "html", "Catbot's dedicated terminal window: live feed, tiers, themes"),
    ("web/index.html", "html", "Browser chat app (voice, council, skills UI)"),
    ("web/monitor.html", "html", "Monitor dashboard: subagents, providers, pet state, live watch"),
    ("skills/doc-chart-generator.md", "markdown", "The document/chart generation skill"),
    ("terminal_audit.log", "text", "Audit trail: every terminal command run/refused/blocked"),
    ("start_catbot.bat", "batch", "Launcher: clears stale instances, starts server + ears + pet"),
    ("stop_catbot.bat", "batch", "One-click full stop"),
    ("stop_catbot.ps1", "powershell", "Authoritative teardown: tree-kills every Catbot process, frees all ports"),
    (".env.example", "ini", "Configuration template"),
    ("requirements.txt", "text", "Python dependencies"),
    ("test_run.py", "python", "Benchmark script for before/after test runs"),
    ("export_to_obsidian.py", "python", "This exporter"),
]

STAMP = datetime.now().strftime("%Y-%m-%d %H:%M")


def note(name: str, body: str):
    path = DEST / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    print(f"  wrote {path.relative_to(VAULT)}")


def export_code():
    CODE.mkdir(parents=True, exist_ok=True)
    toc = [f"# Codebase\n\n*Snapshot exported {STAMP} — regenerate with "
           f"`export_to_obsidian.py` after changes.*\n"]
    for rel, lang, desc in FILES:
        src = ROOT / rel
        if not src.exists():
            continue
        text = src.read_text(encoding="utf-8")
        slug = rel.replace("/", " — ")
        toc.append(f"- [[{slug}]] — {desc}")
        body = (f"# {rel}\n\n*{desc}*\n"
                f"*Exported {STAMP} · {len(text.splitlines())} lines · "
                f"lives at `Codestuff/catbot/{rel}`*\n\n"
                f"`````{lang}\n{text}\n`````\n")
        (CODE / f"{slug}.md").write_text(body, encoding="utf-8")
        print(f"  embedded {rel}")
    (CODE / "Codebase.md").write_text("\n".join(toc) + "\n", encoding="utf-8")


START_HERE = f"""# 🐱🤖 Catbot — Start Here

*Exported {STAMP}*

Catbot is a voice-activated, multi-model AI companion: a floating desktop
pet with local ears (Vosk) and a local voice (Kokoro), a browser chat app
for phone/PC/Mac, a harness across Ollama/Claude/GPT/Gemini, background
agent missions, and a shared brain in this very vault (`Catbot/Shared Memory`).

## The map

- [[01 — Architecture]] — how it's built, and why each piece exists
- [[02 — User Manual]] — every command, button, and trick
- [[03 — Experiments To Try]] — ready-made changes with before/after testing
- [[04 — Learning & Reasoning]] — how Catbot learns from every interaction
- [[05 — Speech Recognition & Hearing]] — how he hears you, and how to train
  him on your voice
- [[06 — Discord (Zoobotz)]] — Catbot on the Zoobotz Discord server: setup,
  safety, kill switch, bot registration
- [[Codebase/Codebase|Codebase]] — the full source, embedded and searchable

## Before/after test runs (the 60-second version)

1. Run the benchmark: `venv\\Scripts\\python.exe test_run.py`
   → writes a report into `Catbot/Test Runs/` with your current numbers
2. Make ONE change (pick from [[03 — Experiments To Try]])
3. Restart what you changed (server and/or pet), run `test_run.py` again
4. The new report shows **deltas vs the previous run** — keep or revert

## Where everything lives

| Thing | Place |
| --- | --- |
| Project code | `C:\\Users\\Anna\\Desktop\\Codestuff\\catbot` |
| Chat (any device) | https://192.168.1.7:8800 · QR on your Desktop |
| Shared memory | [[../Shared Memory\\|Catbot/Shared Memory]] |
| Missions output | `Catbot/Published/` and `Catbot/Council/` |
| Benchmarks | `Catbot/Test Runs/` |
| Config | `catbot/.env` |
| Pet troubleshooting | `catbot/pet.log` |
"""

ARCHITECTURE = f"""# 01 — Architecture

*How Catbot is built. Exported {STAMP}.*

## The one-paragraph version

A FastAPI **server** (`server.py`) is the single brain-stem: every surface —
browser page, desktop pet, phone — talks to it over HTTPS on port 8800 (plus a
localhost-only HTTP twin on 8801 for embedded browser windows). It routes
chats to whichever **provider** you pick (`providers.py`), injects the
**shared memory** note from this vault into every prompt (`obsidian_store.py`),
**learns from every exchange** (REMEMBER capture + a background reflection
loop — see [[04 — Learning & Reasoning]]), runs **background agent missions**,
and turns `catbot-publish` blocks into real files. The **desktop pet** is now
the 3D **Cyber-Feline Unit** (`web/catbot3d.html` rendered by the transparent
Electron shell in `pet-electron/`); the offline **voice engine**
(`catbot_voice.py`, hosted by `catbot_ears.py`) hears you with Vosk, routes
commands, and answers aloud with Kokoro.

## Components

### server.py — the brain-stem
- `/api/chat` — persona + shared memory + active skills + history → provider;
  extracts `REMEMBER:` lines into shared memory; `voice: true` adds the
  spoken style (1–3 sentences, no markdown, hard 4-sentence cap)
- `/api/council` — same prompt to every available model in parallel, judge
  model compares, session saved to `Catbot/Council/`
- `/api/task` + `/api/tasks` — background agent missions (in-memory registry;
  finished output persists to `Catbot/Published/`)
- HTTPS via self-signed cert in `certs/` — required for phone microphones

### providers.py — the harness
Uniform `chat(messages, model)` across Ollama (local), Anthropic, OpenAI,
Gemini, and any OpenAI-compatible endpoint. Notable scars:
- qwen3 leaks reasoning into content even with `think: false` → thinking is
  stripped defensively
- Gemini 2.5+ "thinks" silently (10s+ latency) → `thinkingBudget: 0`
- `gemini-flash-latest` = quality tier (slow free tier);
  `gemini-flash-lite-latest` = the 0.7s conversation tier

### catbot_voice.py — ears and voice
- **Ears**: Vosk `en-us-0.22` (1.8GB, best accuracy), 1.5s pause tolerance,
  system-default mic + a boot-time silence check (a virtual "noise-canceling"
  device once made him deaf — it captured pure digital silence)
- **Wake/sleep**: "Catbot Engage" / "Catbot Wake Up" to wake; catbot +
  sleep/stop/shut down/quiet/pause to sleep. Wake matching is deliberately
  loose while asleep (missed wake = unusable; false wake = harmless). The
  mangling lists came from closed-loop fuzzing: Kokoro *speaks* the phrase,
  Vosk transcribes it, the regex must match ("cat bought engage",
  "cat bottom gauge", "cat bert wake up"…)
- **Voice**: Kokoro TTS streamed sentence-by-sentence → first audio ~0.4s
  after the reply. Mic is muted while he speaks (else he'd chat with himself)
  — which is why the **click-pause on the pet is the only mid-speech stop**
- **Intents** (all regex, all unit-tested): model switching, agent dispatch
  ("have claude…", "have everyone…"), whitelisted PC actions (explorer,
  folders, apps, sites, search), mission status

### web/catbot3d.html + pet-electron/ — the 3D body
The Cyber-Feline Unit (Prototype-V6): a fully procedural Three.js kitten —
shell-based fur (dense follicle alpha maps, alphaTest ramp for tapered hair
tips, long guard hairs on the tail), galaxy eyes, chrome cybernetic left
foreleg, spinal armor plating, LED data paths, belly power core. Animated:
breathing, blinking, ear twitches, pointer-tracking eyes, spring-lagged
whisker bounce, tail swish, lightsaber + rock-smash. It renders in three
places from ONE file: the browser (`/catbot3d.html`, orbit + zoom), the
transparent Electron pet (`?pet=1&clear=1` — floats right on the desktop,
drag to move, right-click menu, tray icon), and the pywebview porthole
fallback (`catbot_pet3d.py`). Look sync: the 🎨 editor's `catbot_look.json`
is served at `/api/look` and re-styles the 3D cat live; voice state from
`/api/monitor` drives his eyes, mouth, and power-core color.

### The Catbot Terminal (gated shell + dedicated window)
Genuine command execution behind an explicit, revocable permission, with a
**three-tier** policy in `classify_command`:
- **deny** (`TERMINAL_DENY`) — catastrophic/irreversible; never runs.
- **admin** (`TERMINAL_ADMIN`) — installs, file/registry/service mutation,
  `git push`… held as `terminal_state["pending"]` until Anna approves
  (`/api/terminal/approve`, or "catbot approve" detected in `/api/chat`).
- **else** — basic commands + data viewing; run right away while open.

State (`terminal_state`) defaults CLOSED and is never persisted. `catbot open
terminal` / `catbot close terminal` / approve / deny are **control words in
code** in `/api/chat` before the LLM. Models run commands via ` ```catbot-run `
blocks (`handle_run_blocks` → `run_command`); the dedicated window, browser
panel, and voice all hit the same gated path. A **live feed** (`terminal_state
["feed"]`, seq-numbered) is polled by `web/terminal.html` — Catbot's own
purple/neon/black window (opened as its own always-on-top Electron BrowserWindow
by a watcher in `pet-electron/main.js` that mirrors the gate). Themes persist
via `/api/terminal/theme`. Guards: inactivity auto-close, per-command timeout,
output cap, full audit log, and live open/closed + pending state injected into
the system prompt. **Lesson reused:** a control that matters must be code, not
the LLM's discretion.

### Lifecycle — start_catbot.bat / stop_catbot.ps1
Catbot is several cooperating processes, and the venv's python.exe is a
redirector that spawns the real interpreter as a child — so naive kills used
to orphan workers. `stop_catbot.ps1` is the single source of truth for
shutdown: it finds every Catbot process by command line AND by port owner
(8800/8801/8807/8808) and tree-kills each. The pet's "Quit Catbot" and
window-close run it synchronously (minus Electron) before exiting themselves;
`start_catbot.bat` runs it first so restarts never stack duplicates.

### catbot_pet.py — the classic 2D body (retired, still works)
Transparent tkinter window, 20 fps canvas, awake/asleep poses, and the
🎨 look editor (fur/eye colors, width/height, ear height/width, pupils, hats
— persisted in `catbot_look.json`, which the 3D cat now also reads). Run it
any time with `pythonw catbot_pet.py`.

## Lessons that cost real debugging time

1. **"Shut down" wasn't a command** — it fell through to the LLM, which
   *roleplayed* shutting down. If a control word matters, it must be code.
2. **Virtual audio devices lie** — they open fine and stream silence forever.
3. **Reasoning models spend your token budget thinking** — cap output and
   they truncate mid-thought; give budget or disable thinking.
4. **Fuzz the wake word with TTS→STT closed loop** — cheaper than guessing
   what recognizers hear, and it produces a regression test.
5. **Windowless processes need file logs** — a deaf pet with no console is
   undebuggable.
"""

MANUAL = f"""# 02 — User Manual

*Everything Catbot responds to. Exported {STAMP}.*

## Waking and sleeping

| Say | Effect |
| --- | --- |
| **"Catbot Engage"** / **"Catbot Wake Up"** | starts a conversation — then just talk |
| **"Catbot Sleep"** (or stop / shut down / be quiet / pause) | back to his bed |
| *click the pet* | instant hush + pause (the only mid-speech stop) |

While asleep he wakes on any "engage"-ish or "wake up"-ish word — deliberate,
so a mangled wake still works. While engaged, every utterance is a question.

## In-conversation commands

| Say | Effect |
| --- | --- |
| "switch to claude / gemini / gpt / ollama" | change the brain mid-chat |
| "have claude *research X*" | background mission; announces when done |
| "have everyone *write a haiku*" | same mission to ALL available models |
| "*do X* in the background" | mission on the current brain |
| "mission status" | spoken report of running/done/failed |
| "open file explorer / my downloads folder" | opens it |
| "open notepad / calculator / paint / task manager / obsidian" | opens it |
| "open youtube / gmail / github / …" | opens the site |
| "search for *fluffy space cats*" | Google search |
| "open the trading dashboard / chat page" | your local pages |

Mission results land in `Catbot/Published/`. The PC actions above are a fixed
whitelist. For anything beyond them, see the Catbot Terminal below.

## Catbot Terminal — his own window for running commands

Catbot has a **dedicated terminal window** — its own purple/neon/black panel,
deliberately unlike your normal shells so you never mix them up. It's how he
runs commands and pulls info for you while you're busy, and lets you *watch the
exact commands he uses* so you can learn them.

**Opening / closing (voice or type):**

| Say or type | Effect |
| --- | --- |
| **"catbot open terminal"** | grants permission — his terminal window appears |
| **"catbot close terminal"** | revokes it — the window closes |
| Pet tray → **🖥 Catbot terminal** | reopen the window if you hid it |

When it opens, his window pops up (bottom-left) and shows a **live feed**: every
command, who asked for it (voice / chat / you typed it), the output, and the
exit code. You can also type commands right into it.

**Two permission tiers — this is the important part:**
- **Basic commands + data viewing run freely.** Listing files, reading logs
  (e.g. checking the trading bot's logs are saving), git status, checking
  processes — Catbot just does them.
- **Administrative changes need your OK.** Installing packages, deleting/moving
  files, stopping services, registry edits, `git push` — these appear as a
  **⚠ Needs your OK** banner with **Approve** / **Skip**. Approve by clicking,
  or by saying **"catbot approve"** / **"catbot skip"**.
- **Truly destructive commands are always refused** (format, diskpart,
  shutdown, disk writes, fork bombs…), even after you approve.

**Colors:** click **🎨 theme** in his terminal for presets (Purple Neon,
Matrix Neon, Cyber Blue, Hot Magenta) or pick custom colors — it's saved.

**Safety recap:** closed by default and on every restart · opened only by your
explicit phrase (matched in code, not the model's choice) · auto-closes after
20 min idle · every command logged to `catbot/terminal_audit.log`. Commands run
in the project folder by default (`CATBOT_TERMINAL_CWD`).

There's also a compact **🖥 Terminal** panel in the browser chat page for the
same thing when you're not at the pet.

## The pet (3D Cyber-Feline Unit)

- **Status pill**: 😴 asleep · 👂 listening · 💭 thinking · 🗣 speaking —
  click the pill to open the chat
- **Power core + face** mirror the state: asleep = closed eyes + drifting z's,
  speaking = mouth moves, core color changes with mood
- **Drag anywhere** to move him around the desktop
- **Click** = pet him (purr + hearts + happy squint)
- **Double-click** = lightsaber on/off
- **Right-click** = menu: open chat · pet · lightsaber · smash a rock ·
  hide pet · reload · quit Catbot (stops everything)
- **Tray icon**: open chat, show/hide pet, quit
- **🎨 Customize** (run `pythonw catbot_pet.py` → right-click → Customize):
  fur + eye colors, size, ear shape, pupils, hats — the 3D cat restyles
  live within ~3 seconds of each slider move
- Full orbit-around-him version: https://localhost:8800/catbot3d.html

## Browser / phone / Mac

- PC: https://localhost:8800 · Phone/Mac: **https://192.168.1.7:8800**
  (QR code: "Catbot Phone QR.png" on your Desktop)
- First visit per device: accept the certificate warning, allow the mic once
- **Add to Home Screen** (phone) / **File → Add to Dock** (Mac Safari) —
  installs Catbot as an app with his face as the icon
- 🪐 Council mode: every model answers, a judge compares, saved to the vault
- 📊 skill chips load skills; 🧠 shows shared memory
- Teach all models a fact: just tell Catbot — or edit `Catbot/Shared Memory`

## Daily start / stop

- **Start**: double-click **`start_catbot.bat`** — it clears any stale
  instance, then launches server + voice ears + the 3D pet together.
- **Stop**: right-click the pet → **Quit Catbot (stops everything)**, or run
  **`stop_catbot.bat`**. Both take down the whole stack — no orphans.
- Add API keys in `.env` (Gemini works today; Claude/GPT need billing credit).

## When something's wrong

| Symptom | Check |
| --- | --- |
| Pet deaf | `catbot/pet.log` — look for "Microphone open"; pill says ⏸? click him |
| No reply | is `server.py` running? (start_catbot.bat starts both) |
| Provider error | key/billing in that provider's console; check /api/status |
| Phone mic dead | must use the **https://** address and accept the cert |
"""

EXPERIMENTS = f"""# 03 — Experiments To Try

*Ready-to-paste changes for before/after test runs. Exported {STAMP}.*

**The loop:** run `venv\\Scripts\\python.exe test_run.py` (baseline) → make ONE
change below → restart server and/or pet → run `test_run.py` again → the new
report in `Catbot/Test Runs/` shows deltas. Keep it or revert it.

---

## Exp 1 — Snappier voice brain vs smarter voice brain
**What**: voice chats use `gemini-flash-lite` (0.7s, lighter). Try the full
flash tier for smarter spoken answers at the cost of seconds.
**Change** (in `.env`, then restart server + pet):
```ini
VOICE_MODEL=gemini-flash-latest      # smarter, 7–17s
VOICE_MODEL=gemini-flash-lite-latest # current: fast
```
**Measure**: `chat gemini` latency in the test run; your own patience.

## Exp 2 — Ear model: accuracy vs load time
**What**: the 1.8GB ears are accurate but load ~18s. The 128MB `lgraph` loads
in ~2s with decent accuracy.
**Change** (in `.env`, then restart pet):
```ini
CATBOT_EAR_MODEL=vosk-model-en-us-0.22-lgraph   # fast boot
CATBOT_EAR_MODEL=                                # current: big model
```
**Measure**: "wake detection" and "STT word accuracy" rows in the test run.

## Exp 3 — How fast he answers after you stop talking
**What**: Catbot finalizes your sentence once your speech pauses for
`CATBOT_END_SILENCE` seconds (custom endpointing in `catbot_voice.py` —
the old `SetEndpointerDelays` didn't exist in this Vosk build and silently
did nothing). LOWER = snappier; too low cuts you off mid-sentence.
**Change** (in `.env`, restart the voice daemon / `catbot_ears.py`):
```ini
CATBOT_END_SILENCE=0.5    # very snappy
CATBOT_END_SILENCE=0.65   # current — good balance
CATBOT_END_SILENCE=0.9    # patient (for slower/longer questions)
```
**Measure**: time from when you stop talking to his first word; whether he
ever cuts you off. This is the single biggest lever on the "awkward delay".

## Exp 4 — Instant wake chirp instead of a spoken ack
**What**: waking costs a full TTS sentence (~2s). A pre-cached chirp is instant.
**Change** (in `catbot_voice.py`, in `_handle`, both wake branches):
```python
self.say("Catbot engaged! I'm listening!")   # before
self.say("Nya!")                             # after — near-instant
```
**Measure**: wake-to-listening feel; no benchmark row, trust your ears.

## Exp 5 — Deeper conversation memory
**What**: he remembers the last 12 exchanges in a voice session. More context,
slightly slower + costlier prompts.
**Change** (in `catbot_voice.py`, in `_ask`):
```python
"history": self.history[-12:],   # before
"history": self.history[-24:],   # after
```
Also raise `self.history = self.history[-24:]` → `[-48:]`.
**Measure**: chat latency rows; whether he remembers earlier topics.

## Exp 6 — A different soul (voice + speed)
**Change** (in `.env`, restart pet — or audition live via right-click menu):
```ini
CATBOT_VOICE=af_nicole        # whispery
CATBOT_VOICE_SPEED=0.95       # calmer pace
```
**Measure**: kokoro synth-time row changes slightly per voice; mostly vibes.

## Exp 7 — Council judge quality
**What**: council judge defaults to your selected provider. Once Claude has
credits, judging is where a strong model shines.
**Change**: in the browser, set the provider dropdown to `anthropic` before
running a council. **Measure**: read two council notes side by side.

---

*Rule of thumb: one variable per test run, and name what you changed when
`test_run.py` asks — the report files become your lab notebook.*
"""


LEARNING = f"""# 04 — Learning & Reasoning

*How Catbot learns from every interaction. Exported {STAMP}.*

## The loop, in one picture

```
you talk  →  Catbot notices  →  REMEMBER: <fact>  →  Shared Memory.md
                                                        ↓ (injected into
every later prompt ← every model ← every surface  ←  EVERY prompt)
```

Everything below already works — no setup needed.

## 1 · In-the-moment capture (REMEMBER)

Catbot's persona instructs every model to watch for **preferences,
workflows, corrections, decisions, and project facts** and write
`REMEMBER: <fact>` lines. The server strips them from the visible reply and
appends them to `Catbot/Shared Memory.md` in this vault — which is injected
into every subsequent prompt, for **all** models, on **all** devices.

**Verbal feedback is applied on the fly**: say *"I prefer shorter answers"*
or *"don't call me buddy"* mid-conversation — he confirms in a few words,
saves it, and it shapes his very next reply. Corrections work too: *"forget
that"* / *"actually it's X"* stores an explicit correction line.

You can also edit `Shared Memory.md` directly — it's just markdown.

## 2 · Reflection (his own thinking about you)

REMEMBER only catches what a model notices in the moment. Every **10
exchanges** (tunable: `CATBOT_REFLECT_EVERY` in `.env`), a background
reflection pass re-reads the recent transcript against what he already
knows and distills up to 5 new durable lessons — tagged *(reflection)* in
Shared Memory. This is how he learns things you never explicitly told him
to remember: your naming habits, what times you work, which explanations
landed. Watch it happen: the `/api/monitor` payload has a `learning` block
(exchanges until next reflection, lessons learned so far).

## 3 · Private reasoning (THINK)

Models may prefix lines with `THINK:` to reason before answering — plans,
option-weighing, self-checks. These lines are stripped before you see or
hear the reply (they land in the server log). For heavyweight reasoning
there's also 🪐 **Council** (every model answers, a judge compares) and
background **agent missions** ("have claude research X").

## Sharpening him further — the roadmap

Near-term (easy wins, in rough order of payoff):
1. **Memory curation pass** — a weekly reflection that REWRITES Shared
   Memory: merge duplicates, drop stale facts, promote patterns to rules.
   (Today memory only grows and trims oldest-first at 6k chars.)
2. **Feedback intents in the voice engine** — a spoken "catbot, remember…"
   / "catbot, forget…" fast path in `catbot_voice.py` that writes memory
   directly, no LLM in the loop, zero chance of it being missed.
3. **Episodic recall** — search past `Conversations/` transcripts on demand
   ("what did we decide about X last week?") instead of relying on the 6k
   memory window.
4. **Per-skill learned preferences** — let reflection append to skill files
   (e.g. chart style lessons land in the doc-chart skill).

Longer-term:
5. **A real reasoning tier** — route hard questions to a thinking model
   (Claude/GPT reasoning modes) while voice stays on the fast tier; Catbot
   decides which tier a question needs.
6. **Self-testing** — `test_run.py` after reflection: if a learned behavior
   regresses benchmarks, the lesson gets flagged for review.
7. **Vector memory** — embeddings over transcripts + vault for fuzzy recall
   at scale, once flat markdown stops being enough.

*Design principle so far: memory is plain markdown in YOUR vault — readable,
editable, deletable. Keep that property as the system grows.*
"""


HEARING = f"""# 05 — Speech Recognition & Hearing

*How Catbot hears you, everything that's been tuned to make him understand
you better, and how to train him on YOUR voice. Exported {STAMP}.*

## The chain

```
your voice → mic pick + gain → Vosk model → endpointing → wake/junk filter → routing
```

Almost all of the tuning lives at the two ends — feeding the recognizer
better audio, and forgiving its mistakes afterwards. **The acoustic model
itself is stock Vosk**: nothing has been fine-tuned on Anna's voice. That's
worth knowing before reading the rest — "he understands me better" today
means better microphone handling and more generous matching, not a model
that has learned her.

## 1 · The ears (model tier)

`models/` holds three recognizers. `catbot_voice.py` loads the heaviest one
present as the free recognizer, **and** the lgraph one alongside it for
grammar-constrained wake/command decoding (§5b):

| model | size | status |
| --- | --- | --- |
| `vosk-model-en-us-0.22` | 2.7 GB | **free recognizer** — conversation |
| `vosk-model-en-us-0.22-lgraph` | 204 MB | **grammar recognizer** — wake words + commands |
| `vosk-model-small-en-us-0.15` | 68 MB | last resort |

Override with `CATBOT_EAR_MODEL=<dir name>` in `.env`. Confirm which one is
actually live: `pet.log` logs `Voice ready (ears=… end_silence=…)` on every
start.

Running the full-size model instead of the small one is the single biggest
accuracy win in the whole stack.

## 2 · Clean audio in (where most of the work went)

All of this came out of the 2026-07-18 "deaf Catbot" evening, when Windows'
default input silently became SteelSeries Sonar — a virtual router wired to
nothing. Vosk decoded the hiss as "the" and the LLM gamely answered.

- **Mic preference list with per-mic gain** — `CATBOT_MIC=yowu:1, usb camera:3`.
  First *live* match wins: the cat-ear headset when it's on, otherwise the
  desk camera mic.
- **Liveness check before adoption** — a powered-off Bluetooth headset still
  enumerates in Windows, so every candidate gets a ~1.2 s ambient-RMS probe
  and is skipped below RMS 10.
- **Virtual-device blacklist** — `sonar`, `voicemod`, `virtual`, `stereo mix`,
  `line in`… can never become his ears.
- **Auto-recovery scan** — if the chosen mic sounds dead at startup, he probes
  every real input device and adopts the liveliest, inheriting its preferred
  gain. Logged as `Recovered hearing on: …`.
- **Software gain** — the desk camera mic listens from across the room, so
  samples are multiplied 3x and clipped before Vosk sees them.
- **Self-deafening while talking** — the mic queue is dropped whenever he's
  speaking, so he never transcribes his own Kokoro voice.

## 3 · Forgiving how his name comes out

Boosted far-field audio mangles "catbot" badly, so wake matching is
deliberately generous. A false wake just means he listens; a missed wake
makes him useless.

- A cross-product of manglings — cat/kat/cad/that/can't/cap/pat/bat ×
  bottom/bought/boat/bot/fight/pot/… — plus fused forms *combat*, *cabot*,
  *catfight*, *cafod*.
- His **name alone** wakes him.
- While asleep, **any** engage/wake-ish word, or a natural "are you there?" /
  "are you listening?".
- While asleep, **any short utterance (≤4 words) starting with a ca/ka sound**
  — media chatter is longer, so this is safe.
- **Personally learned variants** from `wake_training.py` (§5a).
- **Junk filter** — a boosted mic finalizes room noise as *the / uh / and*
  every few seconds; those never reach the brain.

## 4 · Knowing when you've stopped talking

Vosk's internal endpointer isn't tunable in this build (`SetEndpointerDelays`
doesn't exist — the old call was failing silently for weeks). The listen
loop does its own: finalize as soon as the partial transcript stops changing
for `CATBOT_END_SILENCE` seconds (0.65), reading audio in ~62 ms blocks so it
notices fast. Lower = snappier replies, higher = less chance of being cut off
mid-sentence.

## 5 · Training him on YOUR voice

### a) Wake-word training — 2 minutes, already built

```
cd C:\\Users\\Anna\\Desktop\\Codestuff\\catbot
venv\\Scripts\\python.exe wake_training.py
```

Six rounds: it prompts, you say **"catbot"**, and it records what Vosk
*actually heard* through your mic. Short results (≤3 words) are saved to
`catbot_wake_variants.json`, which the ears load at startup as an extra wake
pattern. Restart with `start_catbot.bat` afterwards — the ears are a separate
process and won't pick it up otherwise.

Getting the most out of it:
- Sit **where you normally sit**, at your normal volume. The point is to
  capture your room and your mic, not studio diction.
- Spend rounds on *variety*: one clear, one mumbled, one from across the
  room, one mid-sentence ("catbot, are you there").
- Runs **merge** — new variants are added to the old ones, never replace
  them. Run it again any time you move desks or change mics.
- To start clean, delete `catbot_wake_variants.json`.

**Free extra training data:** every finalized utterance is logged to
`pet.log` as `heard: …`. Search it for the times he ignored you, and paste
those manglings straight into `catbot_wake_variants.json` by hand — training
and hand-editing use the same file.

### b) Phrase biasing — BUILT 2026-07-28

Two recognizers now decode every utterance:

| | model | hears |
| --- | --- | --- |
| free | `vosk-model-en-us-0.22` (2.7 GB) | all of English — conversation |
| grammar | `vosk-model-en-us-0.22-lgraph` (204 MB) | 402 wake/command phrases, everything else = `[unk]` |

The grammar recognizer can't produce a word that isn't in its phrase list, so
his name can't be smoothed into a real English word. Both readings are run
through the same wake/command regexes; the grammar reading is **never** used
as something to answer, only to wake him or trigger a control word. Anything
outside the list decodes as `[unk]` and is ignored, so conversation is
untouched.

Measured before/after on synthesized speech:

```
SPOKEN: Catbot, engage.      free -> kappa engage    grammar -> cat bot engage
SPOKEN: Catbot.              free -> cat bite        grammar -> cat bot
SPOKEN: What's the weather?  free -> (correct)       grammar -> [unk]
```

Why it needs its own model: grammars only work on a **dynamic-graph** build
(one shipping `graph/Gr.fst`). The full 0.22 model has a pre-composed
`HCLG.fst`, silently ignores grammars, and logs *"Runtime graphs are not
supported by this model"* — so it stays the free recognizer and lgraph is
loaded alongside it, rather than replacing it and losing the 4-gram + RNN
rescoring that makes conversation accurate.

Costs, measured: ~200 MB RAM and about double the decode CPU (4.3 → 8.0 ms
per 62 ms block, still 0.13x realtime — no added latency).

Phrases are generated in `catbot_voice.py` from his name-manglings x control
words, **plus whatever `wake_training.py` learned**, then filtered against the
model's vocabulary (`vosk_model_find_word`) so an unknown word can't silently
break a phrase. Config: `CATBOT_GRAMMAR=1`, `CATBOT_GRAMMAR_MODEL=…`. Set
`CATBOT_GRAMMAR=0` to fall straight back to the old single-recognizer
behaviour; a missing or non-dynamic model logs a warning and does the same.

**This is also why training (a) still matters:** learned variants are fed
straight into the grammar, so every mangling you teach him becomes a phrase
the constrained decoder actively listens for.

### c) Speaker ID — ignore everyone who isn't you

Vosk ships a speaker model (`vosk-model-spk-0.4`) usable via `SetSpkModel`.
It returns a voice fingerprint per utterance; record yours once and Catbot
can ignore the TV, a podcast, or another person in the room instead of trying
to obey them. Genuinely "tuned to Anna" in a way the wake list isn't.

### d) A different engine — the big jump

`faster-whisper` (small or medium, on the GPU) is dramatically more robust to
far-field, mumbled, and accented speech than Vosk, and its `initial_prompt`
can be primed with Catbot's own vocabulary. Costs roughly +0.3–1 s per
utterance and shares the GPU with the art studio. Biggest possible accuracy
gain, biggest change.

### e) What is NOT worth doing

Fine-tuning the Kaldi acoustic model on Anna's voice: hours of recorded and
transcribed audio, days of work, and Vosk exposes no adaptation API. Skip it
— (b) and (c) get most of the benefit for an afternoon each.

## 6 · When he mishears — triage order

1. `venv\\Scripts\\python.exe mic_check.py` — live level meter + Vosk
   partials. Tells you instantly whether it's the mic or the model.
2. `pet.log` → `Using microphone:` (which device, what gain, what ambient
   RMS) and `heard:` (what he actually decoded).
3. If the device is wrong or silent: check Windows' default input, and
   SteelSeries GG → Sonar → Microphone if Sonar has hijacked it.

## Known trap

The model picker builds its first candidate as `models/` + `CATBOT_EAR_MODEL`.
It works today only because that `.env` line's trailing comment is parsed as
the value, so the path doesn't exist and it falls through correctly. Set
`CATBOT_EAR_MODEL=` to a genuinely empty value and the path resolves to the
`models/` **directory itself**, which does exist — and Vosk gets handed a
folder with no model in it. A `m.name` check in the guard removes the trap.
"""


def main():
    if not VAULT.exists():
        raise SystemExit(f"Vault not found: {VAULT}")
    print(f"Exporting to {DEST}")
    note("00 — Start Here", START_HERE)
    note("01 — Architecture", ARCHITECTURE)
    note("02 — User Manual", MANUAL)
    note("03 — Experiments To Try", EXPERIMENTS)
    note("04 — Learning & Reasoning", LEARNING)
    note("05 — Speech Recognition & Hearing", HEARING)
    export_code()
    print("Done.")


if __name__ == "__main__":
    main()
