"""
Catbot Voice Engine — local ears and Kokoro/ElevenLabs voices for the desktop pet.

    ears   : Vosk (offline, streaming; larger 0.22-lgraph model when present)
    voice  : Kokoro (local) or ElevenLabs TTS, streamed sentence-by-sentence
             so he starts talking fast instead of waiting for the whole reply
    brain  : the Catbot server (/api/chat) — providers, shared memory, skills

Voice commands (once engaged):
    "Catbot Engage"                     start conversation
    "Catbot Sleep"                      stop listening (wake word still works)
    "switch to claude/gemini/gpt/ollama"    change the brain mid-conversation
    "have claude/gemini/... <do something>" dispatch a background agent;
                                            Catbot announces when it's done

Configure in .env:
    CATBOT_VOICE=af_heart   CATBOT_VOICE_SPEED=1.05
    ELEVENLABS_API_KEY=     ELEVENLABS_VOICE_ID=
    VOICE_PROVIDER=gemini   VOICE_MODEL=
"""
import os
import re
import json
import time
import queue
import random
import logging
import threading
from pathlib import Path

import httpx
import numpy as np
import sounddevice as sd
import vosk
from kokoro_onnx import Kokoro
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

import catbot_metrics as metrics      # noqa: E402  (needs .env loaded first)

metrics.init_process("voice")

logger = logging.getLogger("catbot.voice")

ROOT = Path(__file__).parent
KOKORO_ONNX = ROOT / "models" / "kokoro-v1.0.onnx"
KOKORO_VOICES = ROOT / "models" / "voices-v1.0.bin"
VOSK_BIG = ROOT / "models" / "vosk-model-en-us-0.22-lgraph"
VOSK_SMALL = ROOT / "models" / "vosk-model-small-en-us-0.15"
# Dynamic-graph model — the only kind that accepts a runtime grammar. A model
# that ships a pre-composed graph/HCLG.fst has no seam to insert one into;
# Vosk logs "Runtime graphs are not supported by this model" and decodes
# freely, which is worse than having no grammar recognizer at all. Detected by
# the presence of graph/Gr.fst (the language model kept as a separate file).
VOSK_DYNAMIC = ROOT / "models" / "vosk-model-en-us-0.22-lgraph"

SAMPLE_RATE = 16000
BASE = f"https://localhost:{os.getenv('CATBOT_PORT', '8800')}"
ELEVENLABS_VOICE = "elevenlabs"
DEFAULT_ELEVENLABS_VOICE_ID = "W4g6sH7uzdNHOH9gw84d"
ELEVENLABS_SAMPLE_RATE = 24000

# Tolerant of how recognizers mangle "catbot": fuzzing Vosk against Kokoro
# speech produced "cat bought", "that bought", "cat ba bought", "can't bought",
# "cat bottom gauge"... A false wake just means he listens, so err generous.
BOT = (r"(?:(?:cat|kat|cad|catt|that|can'?t|cap|pat|bat)\s*-?\s*(?:\w{1,3}\s+)?"
       r"(?:bottom|bought|boat|both|body|bert|bird|bot|but|fight|foot|fit|vote|pot|pod)"
       # fused single-word manglings a weak/far mic produces
       r"|combat|kombat|cabot|kabat|copart|catfight|catfish|cafod|cafot|caffot)")
# every way of telling him to be quiet actually works now — "shut down",
# "stop", "quiet" etc. used to fall through to the LLM, which would *claim*
# to shut down while nothing happened
STOP_WORDS = (r"(?:go\s+to\s+)?(?:sleep|slee|asleep)|shut\s*(?:down|up)|"
              r"(?:be\s+)?quiet|stop(?:\s+(?:listening|talking))?|"
              r"power\s+(?:down|off)|turn\s+off|pause|hush|silence")
RE_SLEEP = re.compile(BOT + r"[,!.\s]*(?:" + STOP_WORDS + r")\b", re.I)
RE_ENGAGE = re.compile(BOT + r"[,!.\s]*(?:(?:en\s*)?(?:engage|gage|gauge|engaged|gaged)d?"
                             r"|wake\s*up|wake)[,!.\s]*(.*)", re.I)
# While ASLEEP, bias hard toward waking: a missed wake makes him unusable,
# a false wake just means he listens. Any engage-ish or wake-ish word wakes.
RE_WAKE_LOOSE = re.compile(
    r"\b(?:en|in|and|un)?[\s-]*(?:gage|gauge|engage)[ds]?\b|\bwake+\s*(?:up|it)?\b"
    # natural "are you there?" checks count as waking him too
    r"|\bare\s+you\s+(?:listening|there|awake|up)\b|\byou\s+(?:there|awake)\b"
    r"|\blisten(?:ing)?\b",
    re.I)
# catch-all for a far-field mic: a SHORT utterance (<=4 words) whose first
# word starts with a ca/ka sound is almost certainly Anna addressing him
# ("cap pottery listening", "cafod...", "combat...") — media chatter is
# longer. Only consulted while asleep, so the worst case is a spurious
# "Catbot engaged!".
RE_CA_SHORT = re.compile(r"^\s*[ck]a\w*(?:\s+\S+){0,3}\s*$", re.I)
# just his name, alone — enough to wake him ("catbot!" / mangled "combat")
RE_BOT_ONLY = re.compile(rf"^\s*(?:hey\s+)?(?:{BOT})[.!,\s]*$", re.I)

# personal wake variants learned by wake_training.py: exactly how ANNA's
# "catbot" comes out of HER mic — loaded at startup, empty until trained
def _load_learned_wake():
    try:
        path = ROOT / "catbot_wake_variants.json"
        words = [re.escape(w.strip().lower())
                 for w in json.loads(path.read_text()) if w.strip()]
        return re.compile(r"\b(?:" + "|".join(words) + r")\b", re.I) if words else None
    except Exception:
        return None
RE_LEARNED_WAKE = _load_learned_wake()

# ---- grammar-constrained wake/command recognizer ------------------------
# A SECOND recognizer decodes the same audio against nothing but the phrases
# below. It can't hear anything else, so "catbot engage" can't come out as
# "kappa engage" — that word doesn't exist in its graph. Anything Anna says
# that isn't a listed phrase decodes as "[unk]", which is exactly why this
# only ever SUPPLEMENTS the free recognizer (which still handles all
# conversation) instead of replacing it.
#
# Every word must be in the model's vocabulary or Vosk silently drops it:
# "catbot" is not an English word, but "cat bot" is two of them. That's the
# whole reason his name is spelled out here — _build_grammar checks each word
# against the model and logs anything it had to drop.
WAKE_NAME_FORMS = ["cat bot", "cat pot", "cat bought", "cat bottom", "cat but",
                   "catfight", "combat", "cabot", "kat bot", "cap pot"]
# what can follow his name (empty = just the name, which wakes him too)
GRAMMAR_TAILS = ["", "engage", "engaged", "wake up", "wake",
                 "are you listening", "are you there", "you there",
                 "go to sleep", "sleep", "stop", "stop listening",
                 "be quiet", "quiet", "shut up", "hush",
                 "open terminal", "close terminal", "approve", "skip"]
# phrases that stand alone, with or without his name
GRAMMAR_BARE = ["open terminal", "close terminal"]


def _build_grammar(model) -> str | None:
    """JSON phrase list for the constrained recognizer, filtered to words the
    model actually knows. Returns None if nothing usable survived."""
    names = list(WAKE_NAME_FORMS)
    # whatever wake_training.py learned from Anna's own mic counts too
    try:
        learned = json.loads((ROOT / "catbot_wake_variants.json").read_text())
        names += [w.strip().lower() for w in learned
                  if w.strip() and w.strip().lower() not in names]
    except Exception:
        pass

    phrases = {f"{lead}{name} {tail}".strip()
               for lead in ("", "hey ")
               for name in names
               for tail in GRAMMAR_TAILS}
    phrases.update(GRAMMAR_BARE)

    known: dict[str, bool] = {}
    def in_vocab(word: str) -> bool:
        if word not in known:
            try:
                known[word] = model.vosk_model_find_word(word) >= 0
            except Exception:
                known[word] = True      # can't check — assume fine
        return known[word]

    kept, dropped = [], set()
    for phrase in sorted(phrases):
        missing = [w for w in phrase.split() if not in_vocab(w)]
        if missing:
            dropped.update(missing)
            continue
        kept.append(phrase)
    if dropped:
        logger.info("grammar: dropped phrases using words the model doesn't "
                    f"know: {sorted(dropped)}")
    if not kept:
        return None
    # "[unk]" is the escape hatch: it lets the decoder say "that wasn't any of
    # these" instead of forcing Anna's conversation into the nearest command
    return json.dumps(kept + ["[unk]"])


# in-conversation commands
PROVIDER_WORDS = {
    "claude": "anthropic", "anthropic": "anthropic",
    "gemini": "gemini", "google": "gemini",
    "gpt": "openai", "chatgpt": "openai", "chat gpt": "openai",
    "openai": "openai", "open ai": "openai",
    "ollama": "ollama", "local": "ollama", "qwen": "ollama", "quen": "ollama",
}
NAMES = "|".join(sorted(PROVIDER_WORDS, key=len, reverse=True))
RE_SWITCH = re.compile(
    rf"^(?:{BOT}[,!.\s]*)?(?:please\s+)?(?:switch|change|swap|move)"
    rf"(?:\s+(?:over|back))?(?:\s+to)?\s+(?:the\s+)?({NAMES})\b", re.I)
RE_DISPATCH = re.compile(
    rf"^(?:{BOT}[,!.\s]*)?(?:please\s+)?(?:have|ask|send|tell|get)\s+"
    rf"({NAMES}|an?\s+agent|someone)\s+(?:to\s+)?(.+)", re.I)
RE_BACKGROUND = re.compile(
    r"^(?:in the )?background(?:\s+task)?[,:\s]+(.+)|(.+?)\s+in the background[.!]?$", re.I)
RE_EVERYONE = re.compile(
    rf"^(?:{BOT}[,!.\s]*)?(?:please\s+)?(?:have|ask|send|tell|get)\s+"
    rf"(?:everyone|everybody|all(?:\s+(?:the\s+)?agents)?)\s+(?:to\s+)?(.+)", re.I)
RE_TASK_STATUS = re.compile(
    r"(?:task|mission)s?\s+(?:status|update|report)|"
    r"how\s+are\s+(?:the|my)\s+(?:tasks|missions|agents)", re.I)

# ------- art studio: local image / video generation ----------------------
# "paint/draw/make me a picture of X", "paint me X"
RE_STUDIO_IMAGE = re.compile(
    r"^(?:paint|draw|make|create|generate|imagine)\s+(?:me\s+|us\s+)?(?:an?\s+)?"
    r"(?:image|picture|painting|artwork|art)\s+(?:of\s+|showing\s+)?(.+)$", re.I)
RE_STUDIO_PAINT_ME = re.compile(r"^paint\s+(?:me\s+)?(?!an?\s+(?:image|picture|painting)\b)(.+)$", re.I)
# "make me a video/animation of X"
RE_STUDIO_VIDEO = re.compile(
    r"^(?:make|create|generate|render)\s+(?:me\s+|us\s+)?(?:a\s+)?"
    r"(?:video|animation|clip|movie)\s+(?:of\s+|showing\s+)?(.+)$", re.I)
# "animate my rainbow zebra painting" -> image-to-video from an existing piece
RE_STUDIO_ANIMATE = re.compile(
    r"^animate\s+(?:the\s+|my\s+)?(.+?)(?:\s+(?:painting|picture|image))?[.!]?$", re.I)
# modifiers spoken anywhere in the request
RE_MY_STYLE = re.compile(r"\bin\s+(?:my|your|our)\s+style\b|\beverfluo\b", re.I)
RE_FULL_SCALE = re.compile(r"\bfull\s*(?:scale|quality|size|resolution)\b", re.I)

# yes/no answers to a pending "want me to open it?" confirmation
RE_YES = re.compile(
    r"^\s*(?:yes|yeah|yep|yup|sure|ok(?:ay)?|please|do it|go ahead|"
    r"open(?:\s+it)?|absolutely|of course)\b", re.I)
RE_NO = re.compile(
    r"^\s*(?:no|nope|nah|not now|don'?t|do not|cancel|never ?mind|"
    r"leave it|skip)\b", re.I)
CONFIRM_TIMEOUT = 45  # seconds Anna has to answer a pending confirmation

# ------- local PC actions (whitelisted — never arbitrary commands) -------
FOLDERS = {"downloads": "Downloads", "documents": "Documents",
           "desktop": "Desktop", "pictures": "Pictures", "music": "Music",
           "videos": "Videos"}
APPS = {"notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe",
        "paint": "mspaint.exe", "task manager": "taskmgr.exe",
        "terminal": "wt.exe", "settings": "ms-settings:",
        "obsidian": "obsidian://open"}
SITES = {"youtube": "https://www.youtube.com", "google": "https://www.google.com",
         "gmail": "https://mail.google.com", "github": "https://github.com",
         "reddit": "https://www.reddit.com", "notion": "https://www.notion.so",
         "amazon": "https://www.amazon.com", "netflix": "https://www.netflix.com",
         "spotify": "https://open.spotify.com", "twitter": "https://x.com",
         "x": "https://x.com", "pinterest": "https://www.pinterest.com",
         "twitch": "https://www.twitch.tv", "weather": "https://www.google.com/search?q=weather"}
LOCAL_PAGES = {"trading dashboard": "http://localhost:5000",
               "dashboard": "http://localhost:5000",
               "chat page": "https://localhost:8800",
               "catbot page": "https://localhost:8800",
               "monitor": f"{BASE}/monitor",
               "process monitor": f"{BASE}/monitor",
               "catbot monitor": f"{BASE}/monitor",
               "control room": f"{BASE}/monitor"}

RE_EXPLORER = re.compile(r"^open(?:\s+up)?(?:\s+(?:the|my))?\s+(?:file\s+)?explorer|^open(?:\s+up)?(?:\s+my)?\s+files\b", re.I)
RE_FOLDER = re.compile(rf"^open(?:\s+up)?(?:\s+(?:the|my))?\s+({'|'.join(FOLDERS)})(?:\s+folder)?\b", re.I)
RE_APP = re.compile(rf"^(?:open|launch|start)(?:\s+up)?(?:\s+(?:the|my))?\s+({'|'.join(APPS)})\b", re.I)
RE_PAGE = re.compile(rf"^open(?:\s+up)?(?:\s+(?:the|my))?\s+({'|'.join(LOCAL_PAGES)})\b", re.I)
RE_SEARCH = re.compile(r"^(?:search(?:\s+(?:the\s+web\s+)?for)?|google)\s+(.+)", re.I)
RE_WEBSITE = re.compile(r"^(?:open|go\s+to|visit|pull\s+up)(?:\s+the)?(?:\s+website)?\s+(.+?)(?:\s+website)?[.!]?$", re.I)

# Catbot's OWN terminal — must beat the app-launcher above (which maps the word
# "terminal" to wt.exe, i.e. Anna's Windows Terminal). Loose to survive Vosk
# mangling ("oprn", "cat bot", "term in all"). Checked in _handle before routing.
RE_OPEN_TERMINAL = re.compile(
    r"\b(?:open|oprn|opun|opening|bring\s+up|start)\b.{0,22}\bterminal\b", re.I)
RE_CLOSE_TERMINAL = re.compile(
    r"\b(?:close|end|exit|dismiss|hide|shut\s*(?:down)?)\b.{0,22}\bterminal\b", re.I)

SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def _mic_rms(device) -> float:
    """Ambient RMS of a capture device (~1.2s). A live room mic reads well
    above 10; virtual routing devices read near-zero or faint hiss.
    Bluetooth hands-free mics deliver NOTHING for ~1.5-2s after opening while
    the SCO link wakes, so wait (up to 4s) for audio to start before timing."""
    try:
        buf = []
        def cb(indata, n, t, s): buf.append(bytes(indata))
        with sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=2000,
                               dtype="int16", channels=1, device=device,
                               callback=cb):
            deadline = time.monotonic() + 4.0
            while not buf and time.monotonic() < deadline:
                time.sleep(0.05)
            buf.clear()   # the first block can be the link's warm-up zeros
            time.sleep(1.2)
        x = np.frombuffer(b"".join(buf), dtype=np.int16).astype(np.float32)
        return 0.0 if len(x) == 0 else float(np.sqrt((x ** 2).mean()))
    except Exception:
        return 0.0


def _mic_is_silent(device) -> bool:
    """True if a capture device yields only digital silence (virtual
    processing devices not wired to a real mic do this)."""
    return _mic_rms(device) < 1.0


# name fragments of virtual/loopback devices that must never be his ears
VIRTUAL_MIC_HINTS = ("sonar", "voicemod", "virtual", "stereo mix",
                     "sound mapper", "primary sound", "line in",
                     "intelligo", "stream", "wave out")
MIC_LIVE_RMS = 10.0  # below this, assume the device isn't a real live mic
PREF_MIC_LIVE_RMS = 1.0  # bar for a CATBOT_MIC preference: anything not dead


VISEME_FRAME_MS = 45          # mouth-envelope resolution (~22 fps of "openness")
# audio doesn't leave the speakers the instant sd.play() is called — there's
# output-buffer latency. Nudge the mouth's time-zero forward to match the sound.
MOUTH_OFFSET = float(os.getenv("CATBOT_MOUTH_OFFSET", "0.12"))


def speech_envelope(samples, sr, frame_ms: int = VISEME_FRAME_MS):
    """Per-frame loudness (0..1) of a TTS clip — drives the mouth so it opens
    with the actual audio instead of a generic flap."""
    try:
        x = np.asarray(samples, dtype=np.float32)
        if x.ndim > 1:
            x = x.mean(axis=1)
        x = x.ravel()
        if x.size == 0:
            return []
        peak = float(np.max(np.abs(x))) or 1.0
        x = x / peak
        fl = max(1, int(sr * frame_ms / 1000))
        env = []
        for i in range(0, x.size, fl):
            seg = x[i:i + fl]
            rms = float(np.sqrt(np.mean(seg * seg))) if seg.size else 0.0
            env.append(round(min(1.0, rms * 1.7), 2))   # boost for visible motion
        return env
    except Exception:
        return []


def clean_for_speech(text: str) -> str:
    text = re.sub(r"```[\s\S]*?```", " code block ", text)
    text = re.sub(r"https?://\S+", " link ", text)
    text = re.sub(r"[#*`_>\[\]()|~]", " ", text)
    text = re.sub(r"[\U0001F000-\U0001FAFF☀-➿✨]", "", text)
    return re.sub(r"\s+", " ", text).strip()[:1200]


class VoiceEngine:
    """States: asleep, engaged, thinking, speaking, error, off.
    on_state(state, detail) is called from worker threads — UI must marshal."""

    def __init__(self, on_state=None):
        self.on_state = on_state or (lambda s, d="": None)
        self.enabled = True
        self.engaged = False
        self.busy = False
        self.speaking = threading.Event()
        self.say_lock = threading.Lock()
        self.audio_q: "queue.Queue[bytes]" = queue.Queue()
        self.voice = os.getenv("CATBOT_VOICE", "af_heart")
        self.speed = float(os.getenv("CATBOT_VOICE_SPEED", "1.05"))
        self.elevenlabs_api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
        self.elevenlabs_voice_id = os.getenv(
            "ELEVENLABS_VOICE_ID", DEFAULT_ELEVENLABS_VOICE_ID).strip()
        self.elevenlabs_model = os.getenv(
            "ELEVENLABS_MODEL", "eleven_flash_v2_5").strip()
        self.provider = os.getenv("VOICE_PROVIDER", "gemini")
        self.model = os.getenv("VOICE_MODEL") or None
        self.history: list[dict] = []
        self.available: set[str] = set()
        self._meow_cache = None

        # a pending "want me to open it?" prompt awaiting a yes/no
        self.pending_confirm: dict | None = None
        self.pending_confirm_ts = 0.0

        # monotonic time Anna stopped talking, for the reply-latency metric —
        # consumed (and cleared) by the first audio that plays after it
        self._utter_end: float | None = None

        # last voice state reported to the server (for the /monitor dashboard)
        self._reported_state: str | None = None

        self._stop_speech = threading.Event()

        # ---- barge-in: his ears stay on while he talks ----
        # Audio captured DURING speech is rerouted to interrupt_q (see
        # _mic_callback); _interrupt_loop decodes it with its own recognizer,
        # ignores the echo of Catbot's own voice, and when Anna genuinely
        # talks over him: cuts the speech short, hears her sentence out, and
        # hands it to the main loop so he pivots to what she said.
        self.barge_in = os.getenv("CATBOT_BARGE_IN", "1").split("#")[0] \
            .strip().lower() not in ("0", "off", "no", "false")
        self.interrupt_q: "queue.Queue[bytes]" = queue.Queue()
        self._barge_in_hit = threading.Event()    # Anna talked over him
        self._interrupt_done = threading.Event()  # her sentence is finalized
        self._pending_interrupt: str | None = None
        self._current_speech_words: set = set()   # echo filter for the above

        # Microphone: system default unless CATBOT_MIC names one explicitly.
        # (Lesson learned: "smart" device preference once picked a virtual
        # ASUS processing device that captured pure silence — he went deaf.)
        self.mic_device = None
        self.mic_gain = 1.0
        # CATBOT_MIC is a comma-separated preference list, most-preferred
        # first, each entry "name substring" or "name substring:gain".
        # e.g. "yowu:1, usb camera:3" = use the YOWU headset when it's
        # connected; otherwise the USB camera mic, boosted 3x because it
        # listens from across the desk.
        raw = os.getenv("CATBOT_MIC", "").split("#")[0]
        prefs = []
        for part in raw.split(","):
            part = part.strip().lower()
            if not part:
                continue
            name, _, gain = part.partition(":")
            try:
                g = float(gain) if gain else 1.0
            except ValueError:
                g = 1.0
            prefs.append((name.replace("-", "").replace(" ", ""), g))
        self._mic_prefs = prefs
        preferred_ok = False   # a CATBOT_MIC preference passed its check
        if prefs:
            try:
                devices = list(enumerate(sd.query_devices()))
                for want, gain in prefs:
                    cand = next(
                        ((i, dev["name"]) for i, dev in devices
                         if dev["max_input_channels"] > 0 and want in
                         dev["name"].lower().replace("-", "").replace(" ", "")),
                        None)
                    if cand is None:
                        continue
                    # A Bluetooth headset that's powered OFF still enumerates —
                    # verify the device actually captures sound before using it
                    # She named this mic, so only reject true digital silence
                    # (a powered-off headset) — a close-talk noise-cancelling
                    # headset reads ~4 in a quiet room, under MIC_LIVE_RMS.
                    r = _mic_rms(cand[0])
                    if r < PREF_MIC_LIVE_RMS:
                        logger.info(f"Preferred mic '{cand[1]}' is silent "
                                    f"(RMS {r:.1f}) — trying next preference")
                        continue
                    self.mic_device, self.mic_gain = cand[0], gain
                    preferred_ok = True
                    logger.info(f"Using microphone: {cand[1]} "
                                f"(gain {gain:g}x, ambient RMS {r:.1f})")
                    break
            except Exception:
                pass
        # Sanity check the chosen/default mic. Virtual routers (SteelSeries
        # Sonar, Voicemod...) love to become the Windows default while
        # capturing nothing but faint hiss — Vosk then decodes noise ("the")
        # and Catbot answers gibberish. If the mic sounds dead, scan the
        # real input devices and adopt the liveliest one.
        try:
            current = _mic_rms(self.mic_device)
            if current < MIC_LIVE_RMS and not preferred_ok:
                logger.warning(f"Mic sounds dead (ambient RMS {current:.1f}) — "
                               f"scanning for a live microphone")
                best, best_rms = None, current
                for i, dev in enumerate(sd.query_devices()):
                    if dev["max_input_channels"] <= 0 or dev["hostapi"] != 0:
                        continue
                    if any(h in dev["name"].lower() for h in VIRTUAL_MIC_HINTS):
                        continue
                    r = _mic_rms(i)
                    logger.info(f"  probe [{i}] {dev['name']}: RMS {r:.1f}")
                    if r > best_rms:
                        best, best_rms = i, r
                if best is not None and best_rms >= MIC_LIVE_RMS:
                    self.mic_device = best
                    name = sd.query_devices(best)["name"]
                    squished = name.lower().replace("-", "").replace(" ", "")
                    # apply the preferred gain if this device is in the list
                    for want, gain in getattr(self, "_mic_prefs", []):
                        if want in squished:
                            self.mic_gain = gain
                            break
                    logger.info(f"Recovered hearing on: {name} "
                                f"(RMS {best_rms:.1f}, gain {self.mic_gain:g}x)")
                else:
                    logger.warning("No clearly-live microphone found — "
                                   "Catbot may be deaf until one is plugged in")
            # Ambient loudness of the mic he settled on. This is the deafness
            # canary: on 2026-07-18 Windows silently switched the default input
            # to a virtual device that captured nothing, and the only visible
            # symptom was Catbot answering gibberish. A gauge near zero here
            # says "he cannot hear you" before you have to work that out.
            try:
                name = sd.query_devices(self.mic_device)["name"] \
                    if self.mic_device is not None else "system default"
            except Exception:
                name = "unknown"
            metrics.gauge("catbot.mic.ambient_rms", _mic_rms(self.mic_device),
                          device=str(name)[:60], gain=self.mic_gain)
        except Exception:
            logger.exception("mic sanity scan failed")

        # Speaker: system default unless CATBOT_SPEAKER names one explicitly.
        # Re-checked live before every clip (see _pick_output_device) rather
        # than resolved once here — a USB headset just stops enumerating the
        # instant it's unplugged, so playback falls back to the default
        # automatically instead of talking into a dead device.
        raw_speaker = os.getenv("CATBOT_SPEAKER", "").split("#")[0]
        self._speaker_prefs = [
            p.strip().lower().replace("-", "").replace(" ", "")
            for p in raw_speaker.split(",") if p.strip()
        ]

        vosk.SetLogLevel(-1)
        model_dir = next((m for m in [
            ROOT / "models" / os.getenv("CATBOT_EAR_MODEL", ""),
            ROOT / "models" / "vosk-model-en-us-0.22",
            VOSK_BIG, VOSK_SMALL] if m and m.exists()), VOSK_SMALL)
        self._model = vosk.Model(str(model_dir))
        self._rec = vosk.KaldiRecognizer(self._model, SAMPLE_RATE)
        # NOTE: this Vosk build has no SetEndpointerDelays, so we can't tune its
        # internal endpoint timer — instead _listen_loop does its OWN fast
        # end-of-speech detection (finalize once the partial transcript stops
        # changing for END_SILENCE seconds). That's what makes replies snappy.
        # Lower CATBOT_END_SILENCE = faster to answer but more likely to cut you
        # off mid-sentence; higher = more patient. 0.65s is a good balance.
        self.end_silence = float(os.getenv("CATBOT_END_SILENCE", "0.65"))

        # Second recognizer, constrained to the wake/command grammar above.
        # Runs on its own dynamic-graph model so the big model keeps handling
        # conversation with its full rescoring stack. Cost, measured: ~200 MB
        # of RAM and roughly DOUBLE the decode CPU (4.3 -> 8.0 ms per 62 ms
        # block) — the grammar shrinks the search, but a second acoustic model
        # still runs on every block. Still only 0.13x realtime, so it adds no
        # latency; set CATBOT_GRAMMAR=0 if that ever stops being true.
        self._grec = self._gmodel = None
        if os.getenv("CATBOT_GRAMMAR", "1").split("#")[0].strip().lower() \
                not in ("0", "off", "no", "false"):
            try:
                name = os.getenv("CATBOT_GRAMMAR_MODEL", "").split("#")[0].strip()
                gdir = ROOT / "models" / name if name else VOSK_DYNAMIC
                if not (gdir / "graph" / "Gr.fst").exists():
                    logger.warning(
                        f"grammar recognizer OFF: {gdir.name} has no dynamic "
                        f"graph (graph/Gr.fst) — runtime grammars need one")
                else:
                    # keep the Model referenced for as long as the recognizer
                    # lives (the binding only borrows its handle)
                    self._gmodel = vosk.Model(str(gdir))
                    grammar = _build_grammar(self._gmodel)
                    if not grammar:
                        raise RuntimeError("no usable grammar phrases")
                    self._grec = vosk.KaldiRecognizer(
                        self._gmodel, SAMPLE_RATE, grammar)
                    logger.info(f"Grammar recognizer ready ({gdir.name}, "
                                f"{len(json.loads(grammar)) - 1} phrases)")
            except Exception:
                logger.exception("grammar recognizer failed to load — "
                                 "continuing with the free recognizer only")
                self._grec = self._gmodel = None

        self._kokoro = Kokoro(str(KOKORO_ONNX), str(KOKORO_VOICES))
        # warm up the TTS so the FIRST spoken reply isn't slowed by cold-start
        try:
            self._kokoro.create("Ready.", voice=self.voice, speed=self.speed, lang="en-us")
        except Exception:
            pass
        logger.info(f"Voice ready (ears={model_dir.name}, voice={self.voice}, "
                    f"brain={self.provider}, end_silence={self.end_silence}s)")

    # ---------------- public controls ----------------

    def start(self):
        threading.Thread(target=self._listen_loop, daemon=True).start()
        if self.barge_in:
            threading.Thread(target=self._interrupt_loop, daemon=True).start()
        threading.Thread(target=self._task_poll_loop, daemon=True).start()
        threading.Thread(target=self._notify_poll_loop, daemon=True).start()
        threading.Thread(target=self._ambient_meow_loop, daemon=True).start()
        threading.Thread(target=self._fetch_available, daemon=True).start()
        self._set("asleep")

    def set_enabled(self, on: bool):
        self.enabled = on
        if not on:
            self.engaged = False
            self.hush()
        self._set("asleep" if on else "off")

    def hush(self):
        """Kill current speech IMMEDIATELY and clear anything queued.
        Used by the pause button, and by the barge-in ears when Anna
        talks over him (see _interrupt_loop)."""
        self._stop_speech.set()
        try:
            sd.stop()
        except Exception:
            pass

    def set_voice(self, name: str):
        if name == ELEVENLABS_VOICE and not self.elevenlabs_api_key:
            self._set("error", "Add ELEVENLABS_API_KEY to .env, then restart Catbot")
            return
        self.voice = name
        self._meow_cache = None
        label = "custom ElevenLabs" if name == ELEVENLABS_VOICE else name.split("_")[-1]
        threading.Thread(
            target=self.say,
            args=(f"Nya! This is my {label} voice!",),
            daemon=True,
        ).start()

    def _synthesize(self, text: str, speed: float | None = None):
        if self.voice != ELEVENLABS_VOICE:
            return self._kokoro.create(
                text, voice=self.voice, speed=speed or self.speed, lang="en-us")

        if not self.elevenlabs_api_key:
            raise RuntimeError("ELEVENLABS_API_KEY is not configured")
        response = httpx.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{self.elevenlabs_voice_id}",
            params={"output_format": f"pcm_{ELEVENLABS_SAMPLE_RATE}"},
            headers={
                "xi-api-key": self.elevenlabs_api_key,
                "Content-Type": "application/json",
            },
            json={"text": text, "model_id": self.elevenlabs_model},
            timeout=60,
        )
        response.raise_for_status()
        samples = np.frombuffer(response.content, dtype="<i2")
        if not samples.size:
            raise RuntimeError("ElevenLabs returned empty audio")
        return samples, ELEVENLABS_SAMPLE_RATE

    def _fetch_available(self):
        try:
            r = httpx.get(f"{BASE}/api/status", verify=False, timeout=15)
            self.available = {k for k, v in r.json()["providers"].items()
                              if v.get("available")}
        except Exception:
            self.available = set()

    # ---------------- listening ----------------

    def _mic_callback(self, indata, frames, t, status):
        if not self.enabled:
            return
        speaking = self.speaking.is_set()
        if speaking and not self.barge_in:
            return                    # legacy mode: deaf while talking
        data = bytes(indata)
        if self.mic_gain != 1.0:
            # software boost for far-field mics (e.g. the desk camera):
            # scale samples, clip at int16 range
            x = np.frombuffer(data, dtype=np.int16).astype(np.float32)
            data = np.clip(x * self.mic_gain, -32768, 32767).astype(np.int16).tobytes()
        # while he talks, audio goes to the interrupt ears instead of the
        # conversation recognizer — so he can hear Anna cut in
        (self.interrupt_q if speaking else self.audio_q).put(data)

    def _listen_loop(self):
        """Capture + recognize, with our OWN fast endpointing.

        Two ways an utterance finalizes, whichever comes first:
          1. Vosk's internal endpoint fires (AcceptWaveform -> True), or
          2. the partial transcript stops changing for END_SILENCE seconds —
             i.e. Anna paused — so we force a result immediately instead of
             waiting on Vosk's (untunable, slower) internal timer.
        This is the main lever on how fast Catbot reacts after you stop talking.
        """
        last_partial = ""
        change_ts = 0.0
        had_speech = False

        def finalize():
            nonlocal last_partial, had_speech
            text = json.loads(self._rec.Result()).get("text", "").strip()
            gtext = ""
            if self._grec is not None:
                # Result() also RESETS, so both recognizers must be finalized
                # together or the grammar one drifts into the next utterance
                try:
                    gtext = json.loads(
                        self._grec.Result()).get("text", "").strip()
                except Exception:
                    gtext = ""
            last_partial, had_speech = "", False
            if text or gtext:
                # start the reply-latency clock the instant we decide she's
                # finished — this is the delay she actually feels
                self._utter_end = time.monotonic()
                # blocks during the reply (mic muted)
                self._handle(text, gtext)

        try:
            # smaller blocks (~62ms) let us notice the end of speech sooner
            with sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=1000,
                                   dtype="int16", channels=1,
                                   device=self.mic_device,
                                   callback=self._mic_callback):
                logger.info("Microphone open")
                while True:
                    # a barge-in utterance finalized by the interrupt ears is
                    # handled here, in the same thread as normal utterances
                    pending, self._pending_interrupt = self._pending_interrupt, None
                    if pending:
                        logger.info(f"handling barge-in utterance: {pending!r}")
                        self._handle(pending)
                        continue
                    data = self.audio_q.get()
                    if self._grec is not None:
                        # same audio, constrained decode — read at finalize
                        try:
                            self._grec.AcceptWaveform(data)
                        except Exception:
                            pass
                    if self._rec.AcceptWaveform(data):
                        finalize()
                        continue
                    partial = json.loads(
                        self._rec.PartialResult()).get("partial", "").strip()
                    now = time.monotonic()
                    if partial != last_partial:
                        last_partial = partial
                        change_ts = now
                        if partial:
                            had_speech = True
                    elif had_speech and partial and \
                            (now - change_ts) >= self.end_silence:
                        finalize()           # Anna paused — answer now
        except Exception as e:
            logger.exception("Microphone failed")
            self._set("error", f"mic: {e}")

    # ---------------- barge-in (listening while speaking) ----------------

    INTERRUPT_MIN_NOVEL = 2   # words NOT in his own sentence before he yields

    def _is_interruption(self, partial: str) -> bool:
        """Is this partial transcript (heard over his own voice) Anna
        actually cutting in — as opposed to the speaker echo of what he's
        saying, or background filler?"""
        words = [w for w in partial.lower().split()
                 if w not in self.JUNK_UTTERANCES]
        if not words:
            return False
        text = " ".join(words)
        # his name, a learned wake variant, or any quiet/stop phrase always
        # cuts him off — that's Anna addressing him, full stop
        if re.search(BOT, text, re.I) or re.search(STOP_WORDS, text, re.I) \
                or (RE_LEARNED_WAKE and RE_LEARNED_WAKE.search(text)):
            return True
        # echo guard: his own sentence coming back through the mic is made of
        # his own words — demand a couple of words he is NOT currently saying
        novel = [w for w in words if w not in self._current_speech_words]
        return len(novel) >= self.INTERRUPT_MIN_NOVEL

    def _finish_interrupt(self, text: str):
        """Hand Anna's interruption to the main loop and unblock say()."""
        text = (text or "").strip()
        if text and text.lower() not in self.JUNK_UTTERANCES:
            self._pending_interrupt = text
        self._interrupt_done.set()

    def _interrupt_loop(self):
        """His ears while he talks. Decodes mic audio captured during speech
        with a dedicated recognizer; when Anna genuinely talks over him it
        stops his voice mid-sentence (hush), keeps listening until she
        finishes, then hands her utterance to _listen_loop via
        _pending_interrupt so he answers THAT instead."""
        irec = vosk.KaldiRecognizer(self._model, SAMPLE_RATE)
        while True:
            self.speaking.wait()          # only works while he's talking
            # fresh session: drop whatever leaked in since last time
            while not self.interrupt_q.empty():
                try: self.interrupt_q.get_nowait()
                except queue.Empty: break
            irec.Reset()
            last_partial, change_ts, triggered = "", time.monotonic(), False
            while True:
                try:
                    data = self.interrupt_q.get(timeout=0.15)
                except queue.Empty:
                    data = None
                now = time.monotonic()
                if data is not None:
                    try:
                        accepted = irec.AcceptWaveform(data)
                    except Exception:
                        accepted = False
                    if accepted:
                        text = json.loads(irec.Result()).get("text", "").strip()
                        if triggered:
                            self._finish_interrupt(text or last_partial)
                            break
                        last_partial = ""    # a closed utterance of pure echo
                        continue
                    partial = json.loads(
                        irec.PartialResult()).get("partial", "").strip()
                    if partial != last_partial:
                        last_partial, change_ts = partial, now
                        if not triggered and self._is_interruption(partial):
                            triggered = True
                            logger.info(f"barge-in: heard {partial!r} over "
                                        f"my own voice — yielding")
                            metrics.count("catbot.voice.barge_in")
                            self._barge_in_hit.set()
                            self.hush()   # speaking stays set → audio keeps
                            #               flowing here until she's done
                if triggered:
                    # same fast endpointing as _listen_loop: she paused
                    if last_partial and (now - change_ts) >= self.end_silence:
                        text = json.loads(
                            irec.FinalResult()).get("text", "").strip()
                        self._finish_interrupt(text or last_partial)
                        break
                    if (now - change_ts) > 8:      # never wedge say() forever
                        self._finish_interrupt(last_partial)
                        break
                elif not self.speaking.is_set():
                    break                 # he finished talking uninterrupted

    def _collect_barge_in(self, spoken: list | None = None,
                          full_text: str | None = None):
        """Called from say()'s cleanup when an interruption happened: wait
        for the interrupt ears to finish hearing Anna's sentence (mic audio
        keeps flowing to them while `speaking` is still set), then rewrite
        the last history entry so the brain knows exactly where it was cut
        off — that's what lets it pivot instead of resuming the old thought."""
        if not self._barge_in_hit.is_set():
            return
        self._interrupt_done.wait(timeout=10)
        try:
            if spoken is not None and self.history \
                    and self.history[-1]["role"] == "assistant" \
                    and clean_for_speech(self.history[-1]["content"]) == full_text:
                said = " ".join(spoken).strip()
                self.history[-1]["content"] = (
                    (said if said else "") + " … [I was interrupted mid-reply "
                    "right here — Anna's next message is what she cut in "
                    "with, so respond to that instead of finishing this]")
        except Exception:
            pass
        self._barge_in_hit.clear()
        self._interrupt_done.clear()

    JUNK_UTTERANCES = {"the", "a", "an", "uh", "um", "huh", "but", "and", "oh"}

    def _handle(self, text: str, gtext: str = ""):
        # gtext is the SAME utterance decoded against the wake/command grammar
        # only. It can't produce conversation — just a known phrase or
        # "[unk]" — so it's trusted for waking and control words and never as
        # something to answer. Both readings are tried against the existing
        # regexes below, so all the far-field tolerance still applies.
        if gtext.strip().lower() in ("", "[unk]"):
            gtext = ""
        # boosted far-field mics finalize background noise as filler words
        # every few seconds — never treat those as Anna talking (unless the
        # grammar recognizer heard an actual command in the same audio)
        if not gtext and text.strip().lower() in self.JUNK_UTTERANCES:
            return
        if not text and not gtext:
            return
        # each reading paired with which recognizer produced it — free first, so
        # when both match the free decode gets the credit (it would have coped
        # on its own). Don't compare the strings by identity to work that out:
        # equal strings can be the SAME object, and often are.
        readings = (("free", text), ("grammar", gtext)) if gtext else (("free", text),)
        probes = tuple(p for _, p in readings)
        logger.info(f"heard: {text}" + (f"   [grammar: {gtext}]" if gtext else ""))
        was_asleep = not self.engaged
        # how often the constrained decoder recognizes a real command vs
        # hearing conversation it can't represent ("unk") — the hit rate tells
        # us whether the grammar phrase list is actually earning its CPU
        metrics.count("catbot.asr.utterance",
                      grammar=("hit" if gtext
                               else "unk" if self._grec is not None else "off"))
        # a pending "want me to open it?" answer takes priority over everything
        # (works even while asleep, so a live alert can be answered hands-free)
        if self.pending_confirm and self._resolve_confirm(text):
            return
        # Catbot's own terminal — checked BEFORE app-launch routing (so "open
        # terminal" opens HIS terminal, not Windows Terminal) and before the
        # engage gate (so it works whether he's asleep or already listening).
        if any(RE_OPEN_TERMINAL.search(p) for p in probes):
            self._terminal_cmd(True)
            return
        if any(RE_CLOSE_TERMINAL.search(p) for p in probes):
            self._terminal_cmd(False)
            return
        # free reading first, so "catbot engage, what's the weather" keeps its
        # trailing question (a grammar phrase never carries one)
        en_hit = next(((src, m) for src, p in readings
                       if (m := RE_ENGAGE.search(p))), None)
        sl_hit = next(((src, m) for src, p in readings
                       if (m := RE_SLEEP.search(p))), None)
        en = en_hit[1] if en_hit else None
        sl = sl_hit[1] if sl_hit else None
        if sl and not en:
            if self.engaged:
                self.engaged = False
                self.say("Going to sleep. Say Catbot Wake Up when you need me, nya.")
            self._set("asleep")
            return
        if en:
            self.engaged = True
            if was_asleep:
                metrics.count("catbot.voice.wake",
                              source=en_hit[0], path="engage")
            rest = (en.group(1) or "").strip()
            if rest and len(rest.split()) > 1:
                self._route(rest)
            else:
                self.say("Catbot engaged! I'm listening!")
                self._set("engaged")
            return
        if not self.engaged:
            # asleep: loose wake matching so a mangled "engage" still works,
            # his bare name alone wakes him, and so does any short
            # ca/ka-initial utterance (far-field manglings of his name)
            hit = next((src for src, p in readings
                        if RE_WAKE_LOOSE.search(p) or RE_BOT_ONLY.match(p)
                        or RE_CA_SHORT.match(p)
                        or (RE_LEARNED_WAKE and RE_LEARNED_WAKE.search(p))),
                       None)
            if hit is not None:
                self.engaged = True
                metrics.count("catbot.voice.wake", source=hit, path="loose")
                self.say("Catbot engaged! I'm listening!")
                self._set("engaged")
            else:
                # every miss is a time she talked to him and got nothing
                metrics.count("catbot.voice.wake_missed")
                self._set("asleep", f"heard: “{text}”")
            return
        if text:                     # grammar-only hits have nothing to answer
            self._route(text)

    def _route(self, text: str):
        """Engaged-mode routing: PC actions and commands first, else chat."""
        if self._try_action(text):
            return
        # art studio: images, videos, and animating existing paintings
        m = RE_STUDIO_IMAGE.match(text) or RE_STUDIO_PAINT_ME.match(text)
        if m:
            self._studio("image", m.group(1))
            return
        m = RE_STUDIO_VIDEO.match(text)
        if m:
            self._studio("video", m.group(1))
            return
        m = RE_STUDIO_ANIMATE.match(text)
        if m:
            self._studio("video", "", painting=m.group(1))
            return
        m = RE_SWITCH.match(text)
        if m:
            self._switch(PROVIDER_WORDS[m.group(1).lower()])
            return
        m = RE_EVERYONE.match(text)
        if m:
            task = m.group(1).strip()
            targets = sorted(self.available) or [self.provider]
            for p in targets:
                self._dispatch(p, task, quiet=True)
            self.say(f"Mission dispatched to {len(targets)} agents! "
                     f"I'll report as they finish.")
            return
        m = RE_DISPATCH.match(text)
        if m:
            who = m.group(1).lower()
            provider = PROVIDER_WORDS.get(who, self.provider)
            self._dispatch(provider, m.group(2).strip())
            return
        m = RE_BACKGROUND.match(text)
        if m:
            self._dispatch(self.provider, (m.group(1) or m.group(2)).strip())
            return
        if RE_TASK_STATUS.search(text):
            self._task_status()
            return
        if self.busy:
            self._set("thinking", "(still working on the last one…)")
            return
        self._ask(text)

    # ---------------- Catbot's own terminal ----------------

    def _terminal_cmd(self, open_it: bool):
        """Open/close Catbot's dedicated terminal via the server. The server
        gate is the source of truth; the desktop pet watches it and pops the
        terminal window open (or closes it) within a couple seconds."""
        try:
            httpx.post(f"{BASE}/api/terminal/{'open' if open_it else 'close'}",
                       verify=False, timeout=8)
        except Exception:
            logger.exception("terminal toggle failed")
            self.say("Mrow, I couldn't reach my terminal. Is the server running?")
            return
        if open_it:
            self.engaged = True          # so follow-up voice commands route to chat
            self.say("Opening my terminal! I can run basic commands and pull "
                     "info for you. Bigger changes will ask your okay first.")
            self._set("engaged")
        else:
            self.say("Closing my terminal, nya.")
            self._set("engaged" if self.engaged else "asleep")

    # ---------------- local PC actions (whitelisted) ----------------

    def _try_action(self, text: str) -> bool:
        import subprocess
        try:
            if RE_EXPLORER.match(text):
                subprocess.Popen(["explorer.exe"])
                self.say("Opening file explorer!")
                return True
            m = RE_FOLDER.match(text)
            if m:
                folder = Path.home() / FOLDERS[m.group(1).lower()]
                subprocess.Popen(["explorer.exe", str(folder)])
                self.say(f"Opening your {m.group(1).lower()} folder!")
                return True
            m = RE_PAGE.match(text)
            if m:
                from open_chrome import open_url
                open_url(LOCAL_PAGES[m.group(1).lower()])
                self.say(f"Opening the {m.group(1).lower()}!")
                return True
            m = RE_APP.match(text)
            if m:
                app = APPS[m.group(1).lower()]
                os.startfile(app) if ":" in app else subprocess.Popen([app])
                self.say(f"Opening {m.group(1).lower()}!")
                return True
            m = RE_SEARCH.match(text)
            if m:
                from open_chrome import open_url
                q = m.group(1).strip()
                open_url("https://www.google.com/search?q=" +
                                q.replace(" ", "+"))
                self.say(f"Searching for {q}!")
                return True
            m = RE_WEBSITE.match(text)
            if m:
                site = m.group(1).lower().strip()
                url = self._resolve_site(site)
                if url:
                    from open_chrome import open_url
                    open_url(url)
                    self.say(f"Opening {site}!")
                    return True
        except Exception as e:
            logger.exception("action failed")
            self.say("Mrow, I couldn't open that.")
            return True
        return False

    @staticmethod
    def _resolve_site(site: str):
        squished = site.replace(" ", "")
        if squished in SITES:
            return SITES[squished]
        if " dot " in site:                       # "my site dot com"
            return "https://" + site.replace(" dot ", ".").replace(" ", "")
        if re.fullmatch(r"[\w-]+\.\w{2,6}(/\S*)?", site):   # already a domain
            return "https://" + site
        return None                                # not a site — fall through

    def _studio(self, kind: str, prompt: str, painting: str | None = None):
        """Send a render request to the server's art studio. The finished
        piece is announced by _task_poll_loop like any other mission."""
        my_style = bool(RE_MY_STYLE.search(prompt))
        full_scale = bool(RE_FULL_SCALE.search(prompt))
        clean = RE_FULL_SCALE.sub("", RE_MY_STYLE.sub("", prompt)).strip(" ,.")
        payload = {"kind": kind, "prompt": clean, "painting": painting,
                   "my_style": my_style, "full_scale": full_scale}
        try:
            r = httpx.post(f"{BASE}/api/studio", verify=False, timeout=20,
                           json=payload)
            data = r.json()
            if "error" in data:
                if "busy" in data["error"]:
                    self.say("Mrow, my easel is busy with another piece. "
                             "One masterpiece at a time!")
                elif "painting not found" in data["error"] and painting:
                    # no matching artwork — make a fresh video instead
                    payload.update(painting=None, prompt=painting)
                    r = httpx.post(f"{BASE}/api/studio", verify=False,
                                   timeout=20, json=payload)
                    data = r.json()
                    if "error" in data:
                        self.say("Mrow, the studio door is stuck.")
                        return
                    self.say(f"I don't have a painting like that, so I'll dream "
                             f"one up fresh! About {data.get('eta', 'a bit')} — "
                             f"I'll tell you when it's ready, nya!")
                else:
                    self.say("Mrow, the studio door is stuck. Try again?")
                return
            wait = data.get("eta", "a little while")
            if data.get("restart"):
                # image renders close the WHOLE stack (server, me, the pet)
                # so FLUX gets every byte of VRAM — we'll all be relaunched
                # when the picture is done, and I announce it on wake-up
                self.say(f"To the studio! I'm closing up shop so I can put my "
                         f"whole brain into this one — back in {wait} with "
                         f"your picture, nya!")
                return
            self.say(f"To the studio! This will take {wait} — "
                     f"I'll announce it the moment it's ready, nya!")
        except Exception:
            logger.exception("studio request failed")
            self.say("Mrow, I couldn't reach my studio. Is the server running?")

    def _task_status(self):
        try:
            r = httpx.get(f"{BASE}/api/tasks", verify=False, timeout=10)
            tasks = r.json().get("tasks", [])
            if not tasks:
                self.say("No missions yet! Say 'have someone' do something.")
                return
            running = sum(1 for t in tasks if t["status"] == "running")
            done = sum(1 for t in tasks if t["status"] == "done")
            failed = sum(1 for t in tasks if t["status"] == "failed")
            parts = []
            if running: parts.append(f"{running} still working")
            if done: parts.append(f"{done} finished")
            if failed: parts.append(f"{failed} failed")
            self.say("Mission report: " + ", ".join(parts) + ".")
        except Exception:
            self.say("Mrow, I couldn't reach mission control.")

    # ---------------- commands ----------------

    def _switch(self, provider: str):
        if self.available and provider not in self.available:
            self.say(f"Mrow, {provider} isn't available — it may need credits. "
                     f"Staying on {self.provider}.")
            return
        self.provider = provider
        self.model = None
        nick = {"anthropic": "Claude", "openai": "G P T",
                "gemini": "Gemini", "ollama": "my local brain"}.get(provider, provider)
        self.say(f"Switched to {nick}!")

    def _dispatch(self, provider: str, task: str, quiet: bool = False):
        if self.available and provider not in self.available:
            provider = self.provider
        try:
            r = httpx.post(f"{BASE}/api/task", verify=False, timeout=15, json={
                "task": task, "provider": provider})
            data = r.json()
            if "error" in data:
                raise RuntimeError(data["error"])
            if not quiet:
                nick = {"anthropic": "Claude", "openai": "G P T", "gemini": "Gemini",
                        "ollama": "my local brain"}.get(provider, provider)
                self.say(f"On it! {nick} is working on it. I'll tell you when it's done.")
        except Exception:
            logger.exception("dispatch failed")
            if not quiet:
                self.say("Mrow, I couldn't start that task. Is the server running?")

    def _task_poll_loop(self):
        while True:
            time.sleep(5)
            if not self.enabled:
                continue
            try:
                r = httpx.get(f"{BASE}/api/tasks", verify=False, timeout=10)
                for t in r.json().get("tasks", []):
                    if t["status"] in ("done", "failed") and not t["announced"]:
                        httpx.post(f"{BASE}/api/tasks/{t['id']}/ack",
                                   verify=False, timeout=10)
                        if t["status"] == "done":
                            self.say(f"Nya! Task finished: {t['summary']}")
                        else:
                            self.say(f"Mrow, a background task failed. {t['summary']}")
            except Exception:
                pass

    def _notify_poll_loop(self):
        """Announce live-stream notifications from the server, then offer to
        open them. Sets a short-lived pending_confirm so the next 'yes'/'no'
        opens the stream in a tab or dismisses it."""
        while True:
            time.sleep(15)
            if not self.enabled:
                continue
            try:
                r = httpx.get(f"{BASE}/api/notifications", verify=False, timeout=10)
                for n in r.json().get("notifications", []):
                    httpx.post(f"{BASE}/api/notifications/{n['id']}/ack",
                               verify=False, timeout=10)
                    if n.get("type") == "youtube_live":
                        self.say(f"Nya! {n['channel']} just went live: "
                                 f"{n['title']}. Want me to open it?")
                        self.pending_confirm = {"url": n["url"]}
                        self.pending_confirm_ts = time.time()
                    elif n.get("type") == "creation":
                        self.say("Nya! I'm back — and your picture is ready! "
                                 "Want me to pull it up?")
                        self.pending_confirm = {"file": n["file"]}
                        self.pending_confirm_ts = time.time()
                    elif n.get("type") == "creation_failed":
                        self.say(n.get("message") or
                                 "Mrow, my painting didn't come out right.")
                    elif n.get("type") == "jobs":
                        self.say(n.get("message") or
                                 "Nya! New job leads are in the Jobs tab!")
                    elif n.get("type") in ("sweeps", "sweeps_entered"):
                        self.say(n.get("message") or
                                 "Nya! Sweepstakes news — check the Sweeps tab!")
                    elif n.get("type") == "network_device":
                        # nothing to open, so no pending_confirm — just tell her
                        self.say(n.get("message") or
                                 "A new device just joined your network.")
            except Exception:
                pass

    def _resolve_confirm(self, text: str) -> bool:
        """Handle a yes/no reply to a pending 'want me to open it?' prompt.
        Returns True if the utterance was consumed as the answer."""
        if time.time() - self.pending_confirm_ts > CONFIRM_TIMEOUT:
            self.pending_confirm = None
            return False
        if RE_YES.match(text):
            pc, self.pending_confirm = self.pending_confirm, None
            try:
                if pc.get("file"):
                    os.startfile(pc["file"])       # a finished creation
                    self.say("Here it is! I hope you love it, nya!")
                else:
                    from open_chrome import open_url
                    open_url(pc["url"])
                    self.say("Opening it now!")
            except Exception:
                logger.exception("open confirm target failed")
                self.say("Mrow, I couldn't open it.")
            return True
        if RE_NO.match(text):
            self.pending_confirm = None
            self.say("Okay, maybe next time, nya.")
            return True
        # anything else: drop the prompt so Anna isn't trapped answering it
        self.pending_confirm = None
        return False

    # ---------------- brain ----------------

    def _ask(self, question: str):
        self.busy = True
        self._set("thinking", question)
        t_ask = time.monotonic()
        try:
            r = httpx.post(f"{BASE}/api/chat", verify=False, timeout=180.0, json={
                "message": question,
                "provider": self.provider,
                "model": self.model,
                "history": self.history[-12:],
                "voice": True,
            })
            data = r.json()
            if "error" in data:
                raise RuntimeError(data["error"])
            reply = data["reply"]
            # brain round trip, tagged with who actually served it — this is
            # what settles "is the LLM the bottleneck?" without a stopwatch
            metrics.dist("catbot.brain.latency",
                         (time.monotonic() - t_ask) * 1000,
                         provider=str(data.get("provider") or self.provider),
                         model=str(data.get("model") or self.model or ""))
            self.history += [{"role": "user", "content": question},
                             {"role": "assistant", "content": reply}]
            self.history = self.history[-24:]
            self.say(reply)
        except Exception as e:
            logger.exception("ask failed")
            metrics.count("catbot.brain.error", provider=str(self.provider))
            self.say("Mrow... my brain connection hiccuped. Is the server running?")
            self._set("error", str(e))
        finally:
            self.busy = False

    # ---------------- speaking (streamed TTS) ----------------

    def _pick_output_device(self):
        """None (system default) unless CATBOT_SPEAKER names a device that's
        currently enumerated — e.g. the YOWU headset while it's plugged in."""
        for want in self._speaker_prefs:
            try:
                for i, dev in enumerate(sd.query_devices()):
                    if dev["max_output_channels"] <= 0 or dev["hostapi"] != 0:
                        continue
                    squished = dev["name"].lower().replace("-", "").replace(" ", "")
                    if want in squished:
                        return i
            except Exception:
                pass
        return None

    def say(self, text: str):
        """Sentence-streamed synthesis: the first sentence plays while the
        rest is still being generated, so responses feel immediate."""
        clean = clean_for_speech(text)
        if not clean:
            self._set("engaged" if self.engaged else "asleep")
            return
        with self.say_lock:
            self.speaking.set()              # mic reroutes to the interrupt ears
            self._stop_speech.clear()        # a fresh utterance may proceed
            self._barge_in_hit.clear()
            self._interrupt_done.clear()
            # the echo filter: words he's about to say, so the interrupt ears
            # can tell his own voice from Anna's
            self._current_speech_words = set(re.findall(r"[a-z']+", clean.lower()))
            spoken: list[str] = []           # sentences that actually played
            try:
                chunks = [c for c in SENTENCE_SPLIT.split(clean) if c.strip()]
                play_q: "queue.Queue" = queue.Queue(maxsize=3)
                first_played = threading.Event()

                def player():
                    while True:
                        item = play_q.get()
                        if item is None or self._stop_speech.is_set():
                            return
                        chunk, samples, sr = item
                        spoken.append(chunk)
                        if not first_played.is_set():
                            first_played.set()
                            self._set("speaking", text)
                            # she-stopped-talking -> first sound out of the
                            # speakers: the one number that describes how
                            # responsive he feels
                            t0, self._utter_end = self._utter_end, None
                            if t0 is not None:
                                metrics.dist("catbot.voice.reply_latency",
                                             (time.monotonic() - t0) * 1000)
                        # report this sentence's mouth envelope + the wall-clock
                        # time the audio will actually start, so the pet's mouth
                        # tracks the voice exactly (indexed by real time)
                        env = speech_envelope(samples, sr)
                        self._report_viseme(time.time() + MOUTH_OFFSET, env)
                        dev = self._pick_output_device()
                        try:
                            t_play = time.monotonic()
                            sd.play(samples, sr, device=dev)
                            sd.wait()   # hush() calls sd.stop(), releasing this
                            logger.info(f"spoke {len(samples) / sr:.1f}s of audio "
                                        f"on device {dev} in "
                                        f"{time.monotonic() - t_play:.1f}s")
                        except Exception:
                            # this thread used to die silently here — he'd
                            # "answer" with no sound and no trace in pet.log
                            logger.exception(f"playback failed on device {dev}")
                            return

                worker = threading.Thread(target=player, daemon=True)
                worker.start()
                for chunk in chunks:
                    if self._stop_speech.is_set():   # interrupted / paused
                        break
                    samples, sr = self._synthesize(chunk)
                    play_q.put((chunk, samples, sr))
                play_q.put(None)
                worker.join()
            except Exception as e:
                logger.exception("speech synthesis failed")
                self._set("error", f"voice: {e}")
            finally:
                # if Anna talked over him, hear her out and note the cutoff
                # (must run BEFORE speaking.clear() so her audio keeps
                # reaching the interrupt ears while she finishes)
                self._collect_barge_in(spoken, clean)
                # drop anything the mic caught of our own voice, reopen ears
                for aq in (self.audio_q, self.interrupt_q):
                    while not aq.empty():
                        try: aq.get_nowait()
                        except queue.Empty: break
                self._rec.Reset()
                self.speaking.clear()
                self._set("engaged" if self.engaged else "asleep")

    # ---------------- ambient cuteness ----------------

    def _ambient_meow_loop(self):
        while True:
            time.sleep(random.randint(300, 540))   # every 5-9 minutes
            if not self.enabled or self.speaking.is_set() or self.busy:
                continue
            try:
                if self._meow_cache is None:
                    self._meow_cache = self._synthesize(
                        random.choice(["mew!", "nya~", "purr purr."]), speed=1.1)
                samples, sr = self._meow_cache
                self._current_speech_words = {"mew", "nya", "purr"}
                self.speaking.set()
                sd.play(samples * 0.45, sr,        # soft — ambient, not alarming
                        device=self._pick_output_device())
                sd.wait()
            except Exception:
                pass
            finally:
                self._collect_barge_in()   # Anna can talk over a meow too
                for aq in (self.audio_q, self.interrupt_q):
                    while not aq.empty():
                        try: aq.get_nowait()
                        except queue.Empty: break
                self._rec.Reset()
                self.speaking.clear()

    # ---------------- misc ----------------

    def _set(self, state: str, detail: str = ""):
        try:
            self.on_state(state, detail)
        except Exception:
            pass
        # report state changes to the server so the /monitor dashboard can
        # show what the pet is doing (fire-and-forget, deduped by state)
        if state != self._reported_state:
            self._reported_state = state
            threading.Thread(target=self._report_state,
                             args=(state, detail), daemon=True).start()

    def _report_state(self, state: str, detail: str = ""):
        try:
            httpx.post(f"{BASE}/api/pet_state", verify=False, timeout=5,
                       json={"state": state, "detail": detail[:200]})
        except Exception:
            pass

    def _report_viseme(self, start: float, env: list):
        """Push the lip-sync envelope for the current sentence (fire-and-forget,
        not deduped — state stays 'speaking' but the envelope changes)."""
        def go():
            try:
                httpx.post(f"{BASE}/api/pet_state", verify=False, timeout=5,
                           json={"state": "speaking", "viseme_start": start,
                                 "viseme": env, "viseme_ms": VISEME_FRAME_MS})
            except Exception:
                pass
        threading.Thread(target=go, daemon=True).start()


if __name__ == "__main__":
    # bounded smoke test: streamed speech + 3s of mic capture
    logging.basicConfig(level=logging.INFO)
    eng = VoiceEngine(on_state=lambda s, d="": print(f"[{s}] {d}", flush=True))
    t0 = time.time()
    eng.say("Nya! Streaming voice test. This second sentence was synthesized "
            "while the first one was playing. Fast, right?")
    print(f"say() total {time.time()-t0:.1f}s", flush=True)
