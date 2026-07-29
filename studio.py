"""
Catbot's art studio — bridges voice commands to Anna's local generators:
FLUX (flux-image-gen) for images, Wan 2.2 (video-gen) for silent video.

The GPU only fits one heavy job, so the studio enforces a queue of one and
evicts any loaded Ollama models before rendering (they reload on demand a
few seconds after the render finishes — Catbot's brain naps while he paints).
"""
import asyncio
import difflib
import logging
import os
import re
import subprocess
import time
from pathlib import Path

logger = logging.getLogger("catbot.studio")

ROOT = Path(__file__).parent
CODESTUFF = ROOT.parent
FLUX = CODESTUFF / "flux-image-gen"
VIDEO = CODESTUFF / "video-gen"
PYTHON = FLUX / "venv" / "Scripts" / "python.exe"
LORA_DIR = FLUX / "training" / "output"
PAINTING_DIRS = [FLUX / "training" / "data", FLUX / "outputs"]

STYLE_TRIGGER = "EVERFLUO style"

# queue of one: task id of the running job, or None
busy: dict = {"job": None}


def find_painting(name: str) -> Path | None:
    """Fuzzy-match a spoken painting name against Anna's training images
    and previous FLUX outputs ('animate my rainbow zebra painting')."""
    candidates: dict[str, Path] = {}
    for d in PAINTING_DIRS:
        if d.exists():
            for p in d.iterdir():
                if p.suffix.lower() in (".png", ".jpg", ".jpeg"):
                    candidates[p.stem.lower().replace("_", " ").replace("-", " ")] = p
    if not candidates:
        return None
    hits = difflib.get_close_matches(name.lower().strip(), list(candidates), n=1, cutoff=0.4)
    return candidates[hits[0]] if hits else None


def _unload_ollama() -> None:
    """Evict loaded Ollama models so the render gets the whole GPU."""
    try:
        out = subprocess.run(["ollama", "ps"], capture_output=True, text=True,
                             timeout=15).stdout
        for line in out.splitlines()[1:]:
            parts = line.split()
            if parts:
                subprocess.run(["ollama", "stop", parts[0]],
                               capture_output=True, timeout=60)
                logger.info(f"Studio: unloaded ollama model {parts[0]}")
    except Exception:
        logger.exception("ollama unload failed (continuing anyway)")


def plan(kind: str, prompt: str, image: Path | None,
         my_style: bool, full_scale: bool) -> tuple[list[str], str, str]:
    """Build the generator command line. Returns (args, cwd, spoken_eta)."""
    if kind == "image":
        if my_style and STYLE_TRIGGER.lower() not in prompt.lower():
            prompt = f"{STYLE_TRIGGER} painting of {prompt}"
        args = [str(PYTHON), str(FLUX / "generate.py"), "--prompt", prompt]
        if my_style:
            args += ["--model", "dev", "--lora", str(LORA_DIR)]
            return args, str(FLUX), "a minute or two"
        return args, str(FLUX), "under a minute"

    args = [str(PYTHON), str(VIDEO / "generate_video.py"), "--prompt", prompt]
    if image is not None:
        args += ["--image", str(image)]
    if full_scale:
        return args, str(VIDEO), "half an hour or so"
    # draft settings: the voice-request sweet spot
    args += ["--frames", "49", "--width", "832", "--height", "480", "--steps", "30"]
    return args, str(VIDEO), "five to ten minutes"


async def run_job(task: dict, kind: str, prompt: str, image: Path | None,
                  my_style: bool, full_scale: bool) -> None:
    """Run one render and update the shared task dict (announced by the
    voice's task poll loop like any other mission)."""
    try:
        _unload_ollama()
        args, cwd, _ = plan(kind, prompt, image, my_style, full_scale)
        env = {**os.environ, "HF_HUB_DISABLE_SYMLINKS": "1"}
        logger.info(f"Studio job {task['id']}: {' '.join(args[2:])}")
        proc = await asyncio.create_subprocess_exec(
            *args, cwd=cwd, env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out_b, err_b = await proc.communicate()
        out = out_b.decode(errors="replace")

        m = re.search(r"->\s*(.+?\.(?:png|mp4))", out)
        if proc.returncode != 0 or not m:
            tail = err_b.decode(errors="replace").strip().splitlines()
            raise RuntimeError(tail[-1][:200] if tail else f"exit {proc.returncode}")

        path = m.group(1).strip()
        try:
            os.startfile(path)  # pop the result on screen
        except Exception:
            pass
        noun = "masterpiece" if kind == "image" else "moving picture"
        task.update(status="done", finished_ts=time.time(),
                    summary=f"Your {noun} is ready! I put it on your screen.")
        task["output"] = path
        logger.info(f"Studio job {task['id']} done: {path}")
    except Exception as e:
        logger.exception(f"Studio job {task['id']} failed")
        task.update(status="failed", finished_ts=time.time(), error=str(e)[:500],
                    summary=f"The studio hit a snag: {e}")
    finally:
        busy["job"] = None
