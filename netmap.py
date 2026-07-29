"""
Catbot ↔ Net Map bridge — read-only visibility into Anna's home network.

The peeky_port project (Net Map Desktop) does the actual scanning. It ships a
headless CLI that prints JSON, so Catbot shells out to it rather than
reimplementing discovery in Python — the GUI and Catbot then always agree,
because they run the same scanner.

Two things matter about how this is wired:

*   **The command string comes from a language model**, so it is never handed
    to a shell. Every request is parsed against a strict whitelist of
    subcommands, flags, and (for `investigate`) a validated IPv4 address, then
    passed to `subprocess` as an argument list. A model cannot reach anything
    beyond the five read-only commands below, whatever it emits.
*   **A scan takes ~30 seconds** (it sweeps the whole /24), which is far too
    slow to repeat inside one conversation. Results are cached briefly so
    follow-up questions answer instantly off the same scan.

Only `scan --save` writes anything, and it writes to the same local archive
folder the app's History tab already uses.
"""
import json
import logging
import os
import re
import subprocess
import time
from pathlib import Path

logger = logging.getLogger("catbot.netmap")

ROOT = Path(__file__).parent
# peeky_port sits beside catbot in Codestuff; override if it ever moves
NETMAP_HOME = Path(os.getenv("NETMAP_HOME", str(ROOT.parent / "peeky_port")))
NETMAP_JAVA = os.getenv("NETMAP_JAVA", "java")
NETMAP_MAIN = "com.github.copilot.netmap.cli.NetMapCli"
# a full sweep is ~30s; investigate probes services on top of that
NETMAP_TIMEOUT = int(os.getenv("NETMAP_TIMEOUT", "240"))
# how long a scan stays fresh enough to reuse for follow-up questions
NETMAP_CACHE_SEC = int(os.getenv("NETMAP_CACHE_SEC", "300"))

IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")

# the complete set of commands a model may ask for: command -> allowed flags
ALLOWED_COMMANDS = {
    "scan": {"--save"},
    "devices": {"--risky"},
    "risks": set(),
    "investigate": set(),
    "history": set(),
}

_cache: dict[str, tuple[float, dict]] = {}


def classpath() -> Path:
    return NETMAP_HOME / "target" / "classes"


def available() -> tuple[bool, str]:
    """Whether the bridge can run, and if not, a message Anna can act on."""
    if not NETMAP_HOME.exists():
        return False, (f"I can't find the Net Map project at {NETMAP_HOME}. "
                       "Set NETMAP_HOME in .env if it moved.")
    if not classpath().exists():
        return False, ("Net Map isn't built yet — run `./mvnw -DskipTests compile` "
                       f"in {NETMAP_HOME} and I'll be able to scan.")
    return True, ""


def parse_request(spec: str) -> tuple[list[str] | None, str]:
    """Turn a model-written request line into safe argv, or explain the refusal.

    Whitelist-only by design: this path is not behind the terminal permission
    gate, so it must be impossible to widen from the prompt side.
    """
    tokens = (spec or "").strip().split()
    if not tokens:
        return None, "empty network request"

    command = tokens[0].lower()
    if command not in ALLOWED_COMMANDS:
        return None, (f"'{command}' isn't a Net Map command. Valid ones: "
                      + ", ".join(sorted(ALLOWED_COMMANDS)))

    argv = [command]
    allowed_flags = ALLOWED_COMMANDS[command]
    positional = []
    for token in tokens[1:]:
        if token.startswith("--"):
            if token not in allowed_flags:
                return None, f"'{token}' isn't a valid option for {command}"
            argv.append(token)
        else:
            positional.append(token)

    if command == "investigate":
        if len(positional) != 1:
            return None, "investigate needs exactly one IP address"
        if not IPV4_RE.match(positional[0]):
            return None, f"'{positional[0]}' isn't a valid IPv4 address"
        if not all(0 <= int(part) <= 255 for part in positional[0].split(".")):
            return None, f"'{positional[0]}' isn't a valid IPv4 address"
        argv.append(positional[0])
    elif positional:
        return None, f"{command} doesn't take extra arguments"

    return argv, ""


def run(spec: str, use_cache: bool = True) -> dict:
    """Run one Net Map command. Always returns a dict; errors use an 'error' key.

    Blocking — callers on the async path should use asyncio.to_thread.
    """
    argv, refusal = parse_request(spec)
    if argv is None:
        return {"error": refusal}

    ok, why = available()
    if not ok:
        return {"error": why}

    # --save is a side effect, so it must never be served from cache
    key = " ".join(argv)
    cacheable = use_cache and "--save" not in argv
    if cacheable:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < NETMAP_CACHE_SEC:
            data = dict(hit[1])
            data["fromCache"] = True
            data["cacheAgeSeconds"] = round(time.time() - hit[0])
            return data

    command = [NETMAP_JAVA, "-cp", str(classpath()), NETMAP_MAIN] + argv
    logger.info(f"netmap: running {key}")
    try:
        proc = subprocess.run(command, capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              timeout=NETMAP_TIMEOUT)
    except FileNotFoundError:
        return {"error": "Java isn't on the PATH, so I can't run the network "
                         "scanner. Set NETMAP_JAVA in .env to the java.exe path."}
    except subprocess.TimeoutExpired:
        return {"error": f"the network scan took longer than {NETMAP_TIMEOUT}s "
                         "and I stopped it"}

    output = (proc.stdout or "").strip()
    if not output:
        detail = (proc.stderr or "").strip()[:400] or f"exit code {proc.returncode}"
        return {"error": f"the scanner returned nothing ({detail})"}

    try:
        # the CLI prints one JSON document, including for its own errors
        data = json.loads(output)
    except json.JSONDecodeError:
        return {"error": f"couldn't read the scanner's output: {output[:400]}"}

    if cacheable and "error" not in data:
        _cache[key] = (time.time(), data)
    return data


# ------------------------------------------------------------ model framing

# a scan can list dozens of devices; these caps keep one answer from eating the
# whole context window while still covering everything interesting
MAX_DEVICES = 40
MAX_SNAPSHOTS = 6
MAX_IDENTITIES = 15


def trim(data: dict) -> dict:
    """Shrink a result to something worth spending context tokens on."""
    data = dict(data)

    devices = data.get("devices")
    if isinstance(devices, list) and len(devices) > MAX_DEVICES:
        # risky devices sort first out of the scanner, so the head is the signal
        data["devices"] = devices[:MAX_DEVICES]
        data["devicesOmitted"] = len(devices) - MAX_DEVICES

    # history grows without bound; keep the most recent scans only
    for location in data.get("locations", []) or []:
        snapshots = location.get("snapshots", [])
        if len(snapshots) > MAX_SNAPSHOTS:
            location["snapshots"] = snapshots[-MAX_SNAPSHOTS:]
            location["snapshotsOmitted"] = len(snapshots) - MAX_SNAPSHOTS
        for snapshot in location.get("snapshots", []):
            for field in ("addedDevices", "removedDevices"):
                items = snapshot.get(field, [])
                if len(items) > MAX_IDENTITIES:
                    snapshot[field] = items[:MAX_IDENTITIES]
                    snapshot[field + "Omitted"] = len(items) - MAX_IDENTITIES

    # connection edges are the bulkiest part of a scan and rarely what Anna asks
    # about; keep the count and drop the list unless it's small
    connections = data.get("connections")
    if isinstance(connections, list) and len(connections) > 25:
        data["connectionCount"] = len(connections)
        data.pop("connections")
        data["connectionsOmitted"] = True

    return data


def as_context(spec: str, data: dict) -> str:
    """Format a result for a model to answer from."""
    if "error" in data:
        return f"NET MAP ERROR for '{spec}': {data['error']}"
    header = f"NET MAP RESULT for '{spec}'"
    if data.get("fromCache"):
        header += f" (cached scan from {data['cacheAgeSeconds']}s ago)"
    return f"{header}:\n{json.dumps(trim(data), separators=(',', ':'))}"
