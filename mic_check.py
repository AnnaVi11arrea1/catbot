"""
Live microphone check for Catbot's ears.

    venv\Scripts\python.exe mic_check.py           <- default mic
    venv\Scripts\python.exe mic_check.py 3         <- specific device number

Shows a live volume bar plus what Vosk actually hears. If the bar doesn't
jump when you talk, Catbot can't hear you on that device either.
Ctrl+C to quit.
"""
import json
import sys
import queue

import numpy as np
import sounddevice as sd
import vosk

SAMPLE_RATE = 16000
device = int(sys.argv[1]) if len(sys.argv) > 1 else None

print("Input devices:")
for i, d in enumerate(sd.query_devices()):
    if d["max_input_channels"] > 0 and d["hostapi"] == 0:
        mark = "  <-- testing this one" if i == device else ""
        print(f"  [{i}] {d['name']}{mark}")
name = sd.query_devices(device, kind="input")["name"]
print(f"\nListening on: {name}")
print("Talk normally — the bar should hit the ### zone when you speak.\n")

vosk.SetLogLevel(-1)
model = vosk.Model(str(__import__("pathlib").Path(__file__).parent / "models" / "vosk-model-en-us-0.22"))
rec = vosk.KaldiRecognizer(model, SAMPLE_RATE)

q: "queue.Queue[bytes]" = queue.Queue()

def cb(indata, frames, t, status):
    q.put(bytes(indata))

with sd.RawInputStream(samplerate=SAMPLE_RATE, blocksize=4000, dtype="int16",
                       channels=1, device=device, callback=cb):
    last_partial = ""
    while True:
        data = q.get()
        x = np.frombuffer(data, dtype=np.int16).astype(np.float64)
        rms = float(np.sqrt(np.mean(x ** 2)))
        bar = "#" * min(50, int(rms / 20))
        if rec.AcceptWaveform(data):
            text = json.loads(rec.Result()).get("text", "")
            if text:
                print(f"\n>>> HEARD: {text}\n")
                last_partial = ""
        else:
            partial = json.loads(rec.PartialResult()).get("partial", "")
            if partial != last_partial:
                last_partial = partial
        print(f"\rlevel {rms:6.0f} |{bar:<50s}| {last_partial[:40]:<40s}", end="")
