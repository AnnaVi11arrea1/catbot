"""
youtube_watch.py — no-API-key "is this channel live right now?" check.

Fetches a channel's /live page and looks for live-stream markers in the HTML
(hlsManifestUrl / "isLive":true) plus the canonical watch video id. No API key,
no quota — just a polite periodic GET. Brittle if YouTube reshapes its HTML,
which is the accepted tradeoff for keyless operation. Swap check_live() for a
YouTube Data API call later if you want rock-solid detection.

Channel specs accepted (comma-separated in CATBOT_YT_CHANNELS):
    @veritasium            handle
    UCxxxxxxxxxxxxxxxxxx   channel id
    https://youtube.com/@x full url
"""
import re
import json
import html as _htmlmod

import httpx

_CANONICAL = re.compile(
    r'<link rel="canonical" href="https://www\.youtube\.com/watch\?v=([\w-]{11})"')
_VIDEOID = re.compile(r'"videoId":"([\w-]{11})"')
_TITLE_META = re.compile(r'<meta name="title" content="([^"]+)"')
_TITLE_TAG = re.compile(r'<title>([^<]+)</title>')
_AUTHOR = re.compile(r'"author":"([^"]+)"')
_OWNER = re.compile(r'"ownerChannelName":"([^"]+)"')

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Catbot-LiveWatch",
    "Accept-Language": "en-US,en;q=0.9",
    "Cookie": "CONSENT=YES+1",  # skip the EU consent interstitial
}


def parse_channels(raw: str) -> list[str]:
    """Split the CATBOT_YT_CHANNELS env value into a clean list."""
    return [c.strip() for c in (raw or "").split(",") if c.strip()]


def _json_unescape(s: str) -> str:
    try:
        return json.loads(f'"{s}"')
    except Exception:
        return s


def _live_url(spec: str) -> str:
    spec = spec.strip()
    if spec.startswith("http"):
        base = spec.rstrip("/")
        return base if base.endswith("/live") else base + "/live"
    if spec.startswith("@"):
        return f"https://www.youtube.com/{spec}/live"
    if re.fullmatch(r"UC[\w-]{20,}", spec):
        return f"https://www.youtube.com/channel/{spec}/live"
    return f"https://www.youtube.com/@{spec}/live"


def _display_name(spec: str, html: str) -> str:
    m = _AUTHOR.search(html) or _OWNER.search(html)
    if m:
        return _json_unescape(m.group(1))
    return spec.lstrip("@")


async def check_live(client: httpx.AsyncClient, spec: str) -> dict | None:
    """Return {video_id, url, title, channel} if the channel is streaming
    RIGHT NOW, else None. Upcoming/scheduled streams are treated as not-live."""
    url = _live_url(spec)
    r = await client.get(url, headers=HEADERS)
    if r.status_code != 200:
        return None
    page = r.text

    is_upcoming = '"isUpcoming":true' in page
    is_live = ("hlsManifestUrl" in page) or ('"isLive":true' in page)
    if not is_live or is_upcoming:
        return None

    vm = _CANONICAL.search(page) or _VIDEOID.search(page)
    if not vm:
        return None
    video_id = vm.group(1)

    tm = _TITLE_META.search(page) or _TITLE_TAG.search(page)
    title = _htmlmod.unescape(tm.group(1).strip()) if tm else "a live stream"
    title = re.sub(r"\s*-\s*YouTube$", "", title)

    return {
        "video_id": video_id,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "title": title,
        "channel": _display_name(spec, page),
    }
