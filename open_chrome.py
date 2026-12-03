"""Open URLs in Google Chrome, whatever the Windows default browser is.

webbrowser.open() hands the URL to the system default (often Edge), so every
place Catbot opens a page goes through open_url() instead. Set CATBOT_CHROME
to a chrome.exe path if Chrome lives somewhere unusual. If Chrome can't be
found at all we fall back to the default browser rather than failing.
"""
import os
import shutil
import subprocess
import json
import webbrowser
from pathlib import Path


def chrome_path():
    override = os.environ.get("CATBOT_CHROME")
    if override and Path(override).is_file():
        return override
    rel = Path("Google") / "Chrome" / "Application" / "chrome.exe"
    for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if base and (Path(base) / rel).is_file():
            return str(Path(base) / rel)
    for name in ("chrome", "google-chrome", "google-chrome-stable", "chromium"):
        found = shutil.which(name)
        if found:
            return found
    return None


def chrome_profile():
    """Pick the profile directory you're signed into, so links open as a tab in
    that profile's existing window instead of a separate window for another one.
    CATBOT_CHROME_PROFILE (e.g. "Profile 1") overrides."""
    override = os.environ.get("CATBOT_CHROME_PROFILE")
    if override:
        return override
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    try:
        state = json.loads((Path(local) / "Google" / "Chrome" / "User Data" /
                            "Local State").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    prof = state.get("profile", {})
    cache = prof.get("info_cache", {})
    signed_in = [d for d, info in cache.items() if info.get("user_name")]
    # most recently active signed-in profile, then any signed-in, then last used
    for d in prof.get("last_active_profiles", []):
        if d in signed_in:
            return d
    if signed_in:
        return signed_in[0]
    return prof.get("last_used")


def open_url(url: str) -> None:
    exe = chrome_path()
    if exe:
        args = [exe]
        profile = chrome_profile()
        if profile:
            args.append(f"--profile-directory={profile}")
        flags = 0
        if os.name == "nt":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(args + [url], creationflags=flags, close_fds=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        webbrowser.open(url)
