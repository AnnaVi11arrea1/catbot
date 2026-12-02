# Catbot ✨

<img width="388" height="438" alt="Screenshot 2026-07-24 200148" src="https://github.com/user-attachments/assets/0613a656-c8b5-4ba8-8c14-9df4ce9b5f9c" />


A galactic robot cat you can talk to from any device — and a harness that
lets you switch between (or combine) all of your AI models.

## What Catbot can do

- **Hands-free voice from any device on your WiFi** — open the chat page and
  just say **“Catbot Engage.”** From then on every question you speak is
  answered aloud — no mouse, no keyboard — until you say **“Catbot Sleep.”**
  (First visit per device: one tap to grant the microphone.) 🎤 is
  push-to-talk for a single question; 🌙 switches voice off entirely.
  **His ears stay on while he talks**: interrupt him mid-sentence and he
  stops, hears you out, and pivots to what you said (he filters out the
  echo of his own voice; `CATBOT_BARGE_IN=0` restores the old
  mic-muted-while-speaking behavior).
- **🎁 Sweepstakes scout** — every morning at 6 Catbot hunts a curated list
  of known, reputable sweepstakes sites for free giveaways (up to 100 per
  hunt, never a repeat). The **/sweeps** tab shows each find as a card —
  prize, host, deadline when known — with **✅ approve** / **✕ deny**. With
  an entry profile in `.env` (`CATBOT_SWEEPS_*`) he auto-enters the simple,
  captcha-free entry forms and fires a **desktop toast + email**
  (`CATBOT_SMTP_*`) for every confirmed entry; anything he can't safely
  enter says why on the card so you can enter it yourself. Cards
  auto-delete after 30 days. *(Heads-up: most sweeps hide entry behind
  captchas or sponsor logins — those always land as enter-it-yourself
  cards, and some sponsors' rules prohibit automated entries.)*
- **Model harness** — pick Ollama (free, local, works now), Claude,
  ChatGPT/OpenAI, or Gemini per message. A `custom` slot accepts any
  OpenAI-compatible endpoint (Groq, GitHub Models, Azure, LM Studio…).
  *Microsoft Copilot has no public API, so it can't be wired in directly.*
- **🪐 Council mode** — one question goes to *every* configured model at
  once; a judge model compares the answers (agreements, differences, errors,
  strongest answer) and the whole session is saved to Obsidian.
- **Shared brain in Obsidian** — `Dream Map/Catbot/Shared Memory.md` is
  injected into every model's context. Any model can write to it with a
  `REMEMBER: <fact>` line, so what one model learns, they all know.
- **Knows your network** 🛰 — ask *"what's on my network?"*, *"is anything
  unsafe?"*, *"what is 192.168.1.42?"* or *"what's new since last time?"* and
  Catbot runs a real scan and answers in plain language. He uses the **Net Map
  Desktop** scanner (the `peeky_port` project) rather than guessing, so he and
  the Net Map app always see the same network. Read-only — this does *not*
  need the Catbot terminal open. See **Network awareness** below.
- **Skills** — toggleable prompt-packs in `skills/`. Ships with
  **doc-chart-generator**: ask for a report/chart/dashboard and Catbot
  publishes real files — Markdown+Mermaid into Obsidian, or self-contained
  HTML/CSS/JS pages served at `/published/…`.
- **Desktop pet with his own ears and voice** — a chunky Pusheen-style Catbot
  floats over your desktop, bobs, blinks — and you can *talk to him directly*.
  He listens through your mic (Vosk, fully offline), thinks with whichever
  brain `VOICE_PROVIDER` names, and answers aloud with **Kokoro** (local) or
  an optional **ElevenLabs** voice. Say **“Catbot Engage”** to start a conversation,
  **“Catbot Sleep”** to end it. The status pill under him shows his state
  (😴 / 👂 / 💭 / 🗣), his antenna changes color to match, and his mouth
  moves when he talks. Right-click him to switch Kokoro voices
  (af_heart, af_bella, af_nicole is whispery, bf_emma is British…) or choose
  the custom ElevenLabs voice after setting `ELEVENLABS_API_KEY` in `.env`.
  You can also toggle voice off. Double-click still opens the full chat page.

## Start everything

Double-click **`start_catbot.bat`** — it launches the desktop pet and the
server together. Or by hand:

```
venv\Scripts\python.exe server.py            # the brain
venv\Scripts\pythonw.exe catbot_ears.py      # voice (ears + Kokoro speech)
pet-electron\node_modules\electron\dist\electron.exe pet-electron
                                             # transparent 3D Cyber-Feline pet
venv\Scripts\pythonw.exe catbot_pet3d.py     # (porthole-style 3D pet fallback)
venv\Scripts\pythonw.exe catbot_pet.py       # (classic 2D pet, still works)
```

**To stop everything:** click the pet's tray icon → **Quit Catbot**, or run
**`stop_catbot.bat`**. Either one tears down the whole stack — server, voice
ears, and pet — with no leftovers. (Catbot runs as several processes, and on
Windows the venv launcher spawns the real interpreter as a child, so a plain
"kill the window" used to orphan the worker that held the port. `stop_catbot.ps1`
now finds every Catbot process by command line **and** by port owner and
tree-kills each, so nothing is left floating. `start_catbot.bat` runs it first
too, so relaunching never piles up duplicates.)

## The 3D Cyber-Feline Unit (Prototype-V6)

Catbot's high-resolution 3D form — a fluffy purple cyber-kitten with a
chrome cybernetic front leg, spinal armor plating, glowing LED data paths,
a belly power core, and galaxy eyes. Fully procedural Three.js
(`web/catbot3d.html`, vendored libs in `web/vendor/` — works offline).

* **Full experience:** https://localhost:8800/catbot3d.html (also linked
  from the chat header). Orbit/zoom, click the cat to pet him (purr +
  hearts), double-click for the lightsaber, 💥 smash spawns a rock to slice.
* **Desktop pet:** `pet-electron/` — a truly transparent, frameless,
  always-on-top Electron window: the cat floats directly on the desktop.
  Drag to move, tray icon for chat/hide/quit, click the status pill to
  open chat. Voice runs separately in `catbot_ears.py` (both are started
  by `start_catbot.bat`). Fallback: `catbot_pet3d.py` renders the same cat
  in an opaque rounded "porthole" via pywebview/WebView2, with voice
  built in.
* **Stays in sync:** the 🎨 Customize editor's colors/sliders/hats
  (`catbot_look.json`, served at `/api/look`) restyle the 3D cat live, and
  the voice engine's state (asleep/listening/thinking/speaking) drives his
  eyes, mouth, and power-core glow via `/api/monitor`.
* The server also opens a plain-HTTP twin on `127.0.0.1:8801` just for the
  pet window (the embedded browser refuses the self-signed HTTPS cert).

### Blender appearance editing

Open `art\catbot-appearance.blend` for an independent, editable snapshot of
the current cat and saved look. Textures are packed into the file; the
intermediate model is `art\catbot-current.glb`.

The body, head, front limbs, hind haunches/paws, armor, and tail segments
have named objects. Hide the **Fur Shells - Hide for Modeling** collection
while editing the underlying meshes. The hindquarters are still the
original rounded haunches and separate paws: no skeleton, skin weights,
or walking animation has been added.

This is an authoring copy, not the desktop pet's live asset. Blender edits
do not update `web\catbot3d.html`; using a redesigned/rigged model in the
pet will require an export and runtime-loading integration. Procedural
animation, scene effects, and environment reflections are not included,
so Blender's preview lighting can differ from the pet.

#### Kitten donor rig (local reference)

**For installed Blender 5.2:** run
`art\reference\Open-Kitten-Modern.bat`. This opens
`kitten-modern-5.2.blend`, a fresh scene imported from the user's
`kitten-transfer.glb`. It retains the weighted 167-bone skeleton and three
animation actions, without the incompatible legacy particle data. Direct
bone posing works, but glTF does not retain the original IK constraints,
drivers, or custom controller shapes; those controls need rebuilding.
The incompatible native files, their old launcher, and the portable Blender
copies have been removed. Keep using the modern launcher above rather than
downloading the legacy native kitten again.

Select the armature and switch to **Pose Mode** for direct bone posing;
select the skinned `kitten body` mesh and use **Edit Mode** for shaping.
The donor has not been merged into Catbot.

Source: Blendkit Community's **kitten**, asset base ID
`67f55944-a088-48de-8a60-6132547cbf75`. It uses the
[Blendkit Royalty Free license](https://www.blendkit.com/docs/licenses/),
not CC0. Modification is permitted, but the model must not be resold as a
standalone asset, even modified. Keep the donor files local; `art/reference/`
is excluded from Git, and distribution of any derived Catbot assets needs
to respect the license.

Then open:

| Device | URL |
| --- | --- |
| This PC | https://localhost:8800 |
| Phone / MacBook (same WiFi) | https://192.168.1.7:8800 |

**First visit on each device:** the certificate is self-signed, so the
browser will warn you — tap *Advanced → Proceed*. That HTTPS step is what
makes the microphone work away from localhost. (If your PC's IP changes,
check it with `ipconfig`.)

## Adding cloud models

Edit `.env` and paste keys — each provider lights up automatically:

```
ANTHROPIC_API_KEY=sk-ant-…      https://console.anthropic.com
OPENAI_API_KEY=sk-…             https://platform.openai.com
GEMINI_API_KEY=…                https://aistudio.google.com/apikey (free tier)
```

Restart the server after editing.

## The Obsidian folder

```
Dream Map/Catbot/
├── Shared Memory.md    ← the cross-model brain (edit it yourself anytime!)
├── Council/            ← saved multi-model comparisons
├── Conversations/      ← daily chat transcripts
└── Published/          ← documents generated by the doc/chart skill
```

## Network awareness

Catbot can see the home LAN through the **Net Map Desktop** project
(`../peeky_port`). Build it once — after that it just works:

```
cd ..\peeky_port
.\mvnw -DskipTests compile
```

Then ask him anything about the network. Under the hood he emits a
` ```catbot-net ` block, the server runs the scanner, and the results come back
so he answers from real data:

| Ask | Command he runs |
| --- | --- |
| "What's on my network?" | `devices` |
| "Is anything unsafe?" | `risks` |
| "What is 192.168.1.42?" | `investigate 192.168.1.42` |
| "Anything new since last time?" | `history` |
| Full picture | `scan` (`scan --save` archives a snapshot) |

Turn on the **network-watch** skill for a proper audit — it teaches him how to
read a scan honestly (what it can and can't know) and which findings actually
matter versus which are normal home-network noise.

### Watching for new devices

Set `CATBOT_NET_WATCH_MIN=30` in `.env` and Catbot sweeps the network every 30
minutes. When a device he has **never seen before** joins, the desktop pet says
so out loud — and offers to investigate it if it won't identify itself.

- The **first sweep only records a baseline**, so he doesn't announce your whole
  house on day one. Known devices are remembered by MAC (falling back to IP) in
  `catbot_net_known.json` and persist across restarts.
- A device **leaving is never announced**, and a known device coming back isn't
  either — phones and laptops come and go all day. Only genuinely new hardware.
- Your own PC's adapters, including Hyper-V/WSL virtual ones, are ignored.
- Delete `catbot_net_known.json` to start the baseline over.
- Each sweep is a real ~30 second scan, so keep the interval at 30–60 minutes.

### The monitor page

`https://localhost:8800/monitor` has a **Network** panel: watcher status, device
and finding counts, and any new devices it has announced. The **Scan now**
button runs a scan on demand and shows the findings per device — no model
involved, so it's the fastest way to see exactly what the scanner found.

Notes:

- **Read-only, and separate from the terminal.** These five commands are the
  only things it can run — the request is whitelisted in `netmap.py`, not
  passed to a shell — so no permission gate is needed. Only `scan --save`
  writes anything, into the same local archive folder Net Map's History tab uses.
- **A cold scan takes ~30 seconds** (it sweeps the whole `/24`). The result is
  cached for 5 minutes, so follow-up questions answer instantly. Voice replies
  will feel like a long pause on that first question.
- **Spot-check the model's summary against the numbers.** The scan data is
  accurate, but summarising it is the model's job and local models vary. In
  testing, `gemma3:4b` reported the device counts and unknown-device caveat
  correctly; `qwen3:30b` answered very tersely and claimed the Wi-Fi was
  "WPA2 protected" when the scan had explicitly reported Wi-Fi security as
  unreadable. Ask "what did the scan actually say?" if an answer sounds too
  confident — or use `POST /api/net` and read the raw JSON yourself.
- `history` only knows about scans that were archived — ask him to save one to
  start a baseline.
- Direct API, no model involved: `POST /api/net {"command": "risks"}` and
  `GET /api/net/status`.

## Adding your own skills

Drop a `something.md` into `skills/` — first `> quoted` line is the
description shown in the UI. Its full text is added to the system prompt
when toggled on. That's the whole API.

## Notes & limits

- Voice recognition uses the browser's engine: best on Chrome/Edge
  (desktop + Android) and Safari 17+ (iPhone/Mac). Speech output works
  everywhere.
- **Cutest voice: use Edge.** Catbot picks the sweetest voice installed —
  Edge has "Ana," a natural child voice that fits him perfectly; Chrome and
  Safari fall back to the friendliest female voice available.
- Hands-free listening works while the tab is open (it can be in the
  background, but browsers may pause the mic to save battery, especially
  on phones with the screen off).
- qwen3:30b is thorough but takes ~1–2 min per answer on this PC. For a
  snappier voice-chat feel, switch the model dropdown to `gemma3:4b` or
  `llama3.2` — or add a cloud key.
- The server is LAN-only by default. Don't port-forward it; if you want
  Catbot away from home, use Tailscale (free) so it stays private.
