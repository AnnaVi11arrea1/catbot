"""
Catbot Ears — the voice engine, standalone.

The transparent Electron pet (pet-electron/) only renders the cat; the ears
and Kokoro voice live here, exactly as they did inside the desktop pets.
The engine reports its state to the server (/api/pet_state), and every
Catbot face — the Electron pet and the browser page — mirrors it via
/api/monitor.

Run without a console window:  pythonw catbot_ears.py
"""
import logging
import os
import socket
import threading
import time
from pathlib import Path

from logging.handlers import RotatingFileHandler

# pet.log holds conversation transcripts, so cap it: 5 MB, one old copy kept.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
    handlers=[RotatingFileHandler(Path(__file__).parent / "pet.log",
                                  maxBytes=5_000_000, backupCount=1,
                                  encoding="utf-8")])
# httpx logs every request at INFO, and the ears poll the server several times a
# second, which was ~90% of pet.log. Its warnings and errors still come through.
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("ears")

SINGLETON_PORT = 8808       # one set of ears — two would fight over the mic
BASE = f"https://localhost:{os.getenv('CATBOT_PORT', '8800')}"


def claim_singleton():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", SINGLETON_PORT))
        s.listen(1)
        return s
    except OSError:
        return None


def _voice_sync_loop(engine):
    """Apply voice changes made in the 3D cat's 🎨 panel. The panel POSTs the
    chosen Kokoro voice to /api/voice; we poll it and call set_voice() on the
    live engine (which announces itself in the new voice)."""
    import httpx
    last = None
    while True:
        try:
            r = httpx.get(f"{BASE}/api/voice", verify=False, timeout=5)
            v = (r.json() or {}).get("voice")
            if v and v != last:
                if last is not None or v != engine.voice:   # skip startup echo
                    engine.set_voice(v)
                    log.info(f"voice switched to {v} (from 🎨 panel)")
                last = v
        except Exception:
            pass       # server down/restarting — try again next tick
        time.sleep(4)


def main():
    lock = claim_singleton()
    if lock is None:
        log.info("catbot ears already running — exiting")
        return
    from catbot_voice import VoiceEngine
    engine = VoiceEngine(on_state=lambda *a, **k: None)
    engine.start()
    threading.Thread(target=_voice_sync_loop, args=(engine,),
                     daemon=True).start()
    log.info("catbot ears running (standalone voice engine)")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
