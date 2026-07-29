r"""
Wake-word training exercise for Catbot.

Run it, say "catbot" when prompted (6 rounds), and it records what the
speech recognizer ACTUALLY hears through your mic — then saves those
variants to catbot_wake_variants.json, which Catbot's ears load at startup.
After training, restart Catbot (start_catbot.bat) and your personal
manglings all count as his name.

    venv\Scripts\python.exe wake_training.py
"""
import json
import queue
import time
from pathlib import Path

import sounddevice as sd
import vosk

ROOT = Path(__file__).parent
VARIANTS_FILE = ROOT / "catbot_wake_variants.json"
SAMPLE_RATE = 16000
ROUNDS = 6

vosk.SetLogLevel(-1)
print("Loading ears...")
model = vosk.Model(str(ROOT / "models" / "vosk-model-en-us-0.22"))

existing = []
if VARIANTS_FILE.exists():
    try:
        existing = json.loads(VARIANTS_FILE.read_text())
    except Exception:
        pass

learned: list[str] = []
print(f"\n=== Catbot wake-word training ===")
print(f"When prompted, say 'CATBOT' clearly (just his name).")
print(f"{ROUNDS} rounds, from wherever you normally sit.\n")

for round_no in range(1, ROUNDS + 1):
    rec = vosk.KaldiRecognizer(model, SAMPLE_RATE)
    q: "queue.Queue[bytes]" = queue.Queue()

    def cb(indata, frames, t, status):
        q.put(bytes(indata))

    input(f"Round {round_no}/{ROUNDS} — press Enter, then say CATBOT... ")
    heard = ""
    with sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=4000,
                           dtype="int16", channels=1, callback=cb):
        deadline = time.time() + 4.0
        while time.time() < deadline:
            try:
                data = q.get(timeout=0.5)
            except queue.Empty:
                continue
            if rec.AcceptWaveform(data):
                break
        heard = json.loads(rec.FinalResult()).get("text", "").strip().lower()

    if not heard:
        print("   ...heard nothing. Try closer/louder.\n")
        continue
    print(f"   heard: '{heard}'")
    # keep short utterances only — that's a name attempt, not a sentence
    if len(heard.split()) <= 3 and heard not in ("the", "a", "uh"):
        learned.append(heard)
        print("   saved as a wake variant.\n")
    else:
        print("   too long to be just his name — skipped.\n")

merged = sorted(set(existing) | set(learned))
VARIANTS_FILE.write_text(json.dumps(merged, indent=2))
print("=== Done! ===")
print(f"Wake variants now known ({len(merged)}): {', '.join(merged)}")
print("\nRestart Catbot (start_catbot.bat) and all of these wake him up.")
