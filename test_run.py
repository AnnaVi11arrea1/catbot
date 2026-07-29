"""
Catbot Test Run — measure him, change him, measure again.

Benchmarks the live system and writes a report note into the vault at
Catbot/Test Runs/, with automatic deltas vs the previous run:

    - brain latency per available provider (voice-style chat)
    - Kokoro voice: model load + time to synthesize the first sentence
    - ears: wake-phrase detection + word accuracy (Kokoro speaks, Vosk hears)
    - config snapshot (models, voice, ear model) so runs are comparable

Usage:
    venv\\Scripts\\python.exe test_run.py            (label prompted)
    venv\\Scripts\\python.exe test_run.py "baseline"
    venv\\Scripts\\python.exe test_run.py "exp2 lgraph ears" --skip-ears

Run once BEFORE a change and once AFTER — the second note shows the deltas.
"""
import os
import sys
import json
import time
from datetime import datetime
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).parent
load_dotenv(ROOT / ".env")

VAULT = Path(os.getenv("OBSIDIAN_VAULT", ""))
RUNS_DIR = VAULT / "Catbot" / "Test Runs"
METRICS_LOG = RUNS_DIR / ".metrics.jsonl"
BASE = f"https://localhost:{os.getenv('CATBOT_PORT', '8800')}"

WAKE_PHRASES = ["Catbot engage", "Catbot wake up",
                "Catbot engage, what time is it?"]
DICTATION = "please add bananas and cat food to my shopping list for tuesday"


def bench_brains() -> dict:
    """Voice-style chat latency per available provider."""
    out = {}
    try:
        status = httpx.get(f"{BASE}/api/status", verify=False, timeout=10).json()
    except Exception as e:
        print(f"  server unreachable: {e}")
        return {"_error": "server unreachable — start server.py first"}
    for name, info in status["providers"].items():
        if not info.get("available"):
            continue
        print(f"  asking {name}…", flush=True)
        t0 = time.time()
        try:
            r = httpx.post(f"{BASE}/api/chat", verify=False, timeout=180, json={
                "message": "Reply with exactly the word: meow",
                "provider": name, "voice": True})
            data = r.json()
            ok = "reply" in data
            out[name] = {"seconds": round(time.time() - t0, 2),
                         "ok": ok,
                         "model": data.get("model", info.get("default_model"))}
        except Exception as e:
            out[name] = {"seconds": None, "ok": False, "error": str(e)[:80]}
    return out


def bench_voice() -> dict:
    """Kokoro: load time + first-sentence synthesis time (no playback)."""
    from kokoro_onnx import Kokoro
    t0 = time.time()
    k = Kokoro(str(ROOT / "models" / "kokoro-v1.0.onnx"),
               str(ROOT / "models" / "voices-v1.0.bin"))
    load_s = time.time() - t0
    voice = os.getenv("CATBOT_VOICE", "af_heart")
    speed = float(os.getenv("CATBOT_VOICE_SPEED", "1.05"))
    t0 = time.time()
    samples, sr = k.create("Nya! Here is your answer.", voice=voice,
                           speed=speed, lang="en-us")
    synth_s = time.time() - t0
    return {"kokoro_load_s": round(load_s, 2),
            "first_sentence_synth_s": round(synth_s, 2),
            "voice": voice, "speed": speed, "_kokoro": k}


def bench_ears(kokoro) -> dict:
    """Closed loop: Kokoro speaks, Vosk transcribes. Wake detection + accuracy."""
    import numpy as np
    import vosk
    sys.path.insert(0, str(ROOT))
    from catbot_voice import RE_ENGAGE, RE_WAKE_LOOSE

    vosk.SetLogLevel(-1)
    override = os.getenv("CATBOT_EAR_MODEL", "").split("#")[0].strip()
    model_dir = next((m for m in [
        ROOT / "models" / override if override else None,
        ROOT / "models" / "vosk-model-en-us-0.22",
        ROOT / "models" / "vosk-model-en-us-0.22-lgraph",
        ROOT / "models" / "vosk-model-small-en-us-0.15"] if m and m.exists()))
    t0 = time.time()
    model = vosk.Model(str(model_dir))
    load_s = time.time() - t0

    def hear(text):
        s, sr = kokoro.create(text, voice="af_heart", speed=1.0, lang="en-us")
        x = np.interp(np.arange(0, len(s), sr / 16000), np.arange(len(s)), s)
        r = vosk.KaldiRecognizer(model, 16000)
        r.AcceptWaveform((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
        return json.loads(r.FinalResult())["text"]

    wakes = 0
    for p in WAKE_PHRASES:
        heard = hear(p)
        if RE_ENGAGE.search(heard) or RE_WAKE_LOOSE.search(heard):
            wakes += 1
        print(f"  {p!r} -> {heard!r}")

    heard = hear(DICTATION)
    want, got = DICTATION.lower().split(), heard.lower().split()
    correct = sum(1 for w in want if w in got)
    print(f"  dictation -> {heard!r}")
    return {"ear_model": model_dir.name, "ear_load_s": round(load_s, 2),
            "wake_detected": f"{wakes}/{len(WAKE_PHRASES)}",
            "wake_rate": round(wakes / len(WAKE_PHRASES), 2),
            "dictation_word_acc": round(correct / len(want), 2)}


def previous_metrics():
    try:
        lines = METRICS_LOG.read_text(encoding="utf-8").strip().splitlines()
        return json.loads(lines[-1]) if lines else None
    except Exception:
        return None


def fmt_delta(cur, prev, lower_is_better=True):
    if cur is None or prev is None:
        return ""
    d = cur - prev
    if abs(d) < 0.005:
        return " (=)"
    better = (d < 0) == lower_is_better
    return f" ({'▼' if d < 0 else '▲'}{abs(d):.2f}{' 👍' if better else ' 👎'})"


def main():
    label = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") \
        else input("Label for this run (e.g. 'baseline', 'exp2 lgraph'): ").strip() or "run"
    skip_ears = "--skip-ears" in sys.argv
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    prev = previous_metrics()

    print("== brains ==")
    brains = bench_brains()
    print("== voice ==")
    voice = bench_voice()
    kokoro = voice.pop("_kokoro")
    ears = {}
    if not skip_ears:
        print("== ears (closed loop) ==")
        ears = bench_ears(kokoro)

    stamp = datetime.now().strftime("%Y-%m-%d %H.%M")
    metrics = {"stamp": stamp, "label": label, "brains": brains,
               "voice": voice, "ears": ears,
               "config": {"voice_provider": os.getenv("VOICE_PROVIDER"),
                          "voice_model": os.getenv("VOICE_MODEL"),
                          "ollama_model": os.getenv("OLLAMA_MODEL")}}

    # ------- report note -------
    lines = [f"# Test Run — {label}", f"*{stamp}*", ""]
    if prev:
        lines.append(f"*Compared against previous run: **{prev.get('label')}** "
                     f"({prev.get('stamp')})*\n")
    lines += ["## Brains (spoken-style chat latency)", "",
              "| Provider | Model | Seconds | vs last |", "| --- | --- | --- | --- |"]
    for name, m in brains.items():
        if name.startswith("_"):
            lines.append(f"| ⚠ | {m} | | |")
            continue
        pv = (prev or {}).get("brains", {}).get(name, {}).get("seconds") if prev else None
        d = fmt_delta(m.get("seconds"), pv)
        sec = f"{m['seconds']}s" if m.get("seconds") else f"error: {m.get('error','?')}"
        lines.append(f"| {name} | {m.get('model','')} | {sec} | {d.strip()} |")

    lines += ["", "## Voice (Kokoro)", "",
              "| Metric | Value | vs last |", "| --- | --- | --- |"]
    for key, nice in [("kokoro_load_s", "engine load"),
                      ("first_sentence_synth_s", "first sentence synth")]:
        pv = (prev or {}).get("voice", {}).get(key) if prev else None
        lines.append(f"| {nice} | {voice[key]}s | {fmt_delta(voice[key], pv).strip()} |")
    lines.append(f"| voice / speed | {voice['voice']} @ {voice['speed']} | |")

    if ears:
        lines += ["", "## Ears (Kokoro speaks → Vosk hears)", "",
                  "| Metric | Value | vs last |", "| --- | --- | --- |"]
        for key, nice, lib in [("ear_load_s", "model load", True),
                               ("wake_rate", "wake detection rate", False),
                               ("dictation_word_acc", "dictation word accuracy", False)]:
            pv = (prev or {}).get("ears", {}).get(key) if prev else None
            lines.append(f"| {nice} | {ears[key]} | "
                         f"{fmt_delta(ears[key], pv, lower_is_better=lib).strip()} |")
        lines.append(f"| ear model | {ears['ear_model']} "
                     f"(wake {ears['wake_detected']}) | |")

    lines += ["", "## Config snapshot", "",
              f"- voice brain: `{metrics['config']['voice_provider']}` / "
              f"`{metrics['config']['voice_model'] or 'default'}`",
              f"- ollama model: `{metrics['config']['ollama_model']}`",
              "", "---",
              "*Before/after loop: change ONE thing "
              "([[../Build & Usage/03 — Experiments To Try|experiments list]]), "
              "restart what you changed, run `test_run.py` again.*"]

    path = RUNS_DIR / f"{stamp} — {label}.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    with open(METRICS_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(metrics) + "\n")
    print(f"\nReport written: Catbot/Test Runs/{path.name}")


if __name__ == "__main__":
    main()
