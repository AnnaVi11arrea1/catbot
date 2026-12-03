"""
Catbot Desktop Pet 3D — the Cyber-Feline Unit (Prototype-V6) floating on your
desktop as a real-time 3D render.

A frameless, always-on-top, rounded "porthole to space" showing
web/catbot3d.html in pet mode. Same brains as the classic pet:

    Drag           move him around
    Click the cat  pet him (purr + hearts)
    Double-click   toggle the lightsaber
    Status pill    click to open the Catbot chat
    System tray    open chat / show-hide / voice on-off / quit

The voice engine (ears + Kokoro voice) boots in the background exactly like
the classic pet; it reports its state to the server, and the 3D cat polls
/api/monitor so his power core + face reflect asleep/listening/thinking/
speaking. Customizations from the classic pet's 🎨 editor (catbot_look.json)
restyle the 3D cat live via /api/look.

Note: the pet talks to the server's plain-HTTP twin (127.0.0.1:8801) because
the embedded WebView2 refuses the self-signed HTTPS cert. WebView2 also
cannot render into color-keyed layered windows, so the pet is a rounded
space-panel rather than an irregular transparent silhouette.

Run without a console window:  pythonw catbot_pet3d.py
(The classic 2D pet is still available:  pythonw catbot_pet.py)
"""
import logging
import os
import socket
import threading
from open_chrome import open_url
from pathlib import Path

import webview

logging.basicConfig(
    filename=str(Path(__file__).parent / "pet.log"), level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("pet3d")

try:                                  # tray is optional — pet works without it
    import pystray
    from PIL import Image
    HAS_TRAY = True
except ImportError:
    HAS_TRAY = False

try:                                  # voice is optional — needs models/ dir
    from catbot_voice import VoiceEngine
    HAS_VOICE = True
except Exception:
    HAS_VOICE = False

PORT = int(os.getenv("CATBOT_PORT", "8800"))
HTTP_PORT = int(os.getenv("CATBOT_HTTP_PORT", str(PORT + 1)))
CHAT_URL = f"https://localhost:{PORT}"
PET_URL = f"http://127.0.0.1:{HTTP_PORT}/catbot3d.html?pet=1"
LOCAL_PAGE = Path(__file__).parent / "web" / "catbot3d.html"
ICON_PNG = Path(__file__).parent / "catbot_tray.png"
STORAGE_DIR = Path(__file__).parent / ".pet3d_profile"
SINGLETON_PORT = 8807       # bound for the pet's lifetime — enforces one pet
WIN_W, WIN_H = 360, 400
CORNER_RADIUS = 26


def claim_singleton() -> socket.socket | None:
    """Two pets sharing one WebView2 profile deadlock on its lock file and
    neither window ever appears — so only one pet may run at a time."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", SINGLETON_PORT))
        s.listen(1)
        return s
    except OSError:
        return None


def http_twin_running() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", HTTP_PORT), timeout=1.5):
            return True
    except OSError:
        return False


class Api:
    """Called from JS inside the page (pywebview.api.*)."""

    def open_chat(self):
        open_url(CHAT_URL)


class Pet3D:
    def __init__(self):
        self.visible = True
        self.voice_on = True
        self.engine = None
        self.tray = None

        if http_twin_running():
            url = PET_URL
        else:
            # no server: load the page from disk — the cat still renders,
            # he just uses default colors and shows no voice state
            url = str(LOCAL_PAGE)
            log.info("catbot server not running — loading 3D pet from disk")

        screen = webview.screens[0]
        self.window = webview.create_window(
            "Catbot", url,
            width=WIN_W, height=WIN_H,
            x=screen.width - WIN_W - 60, y=60,
            frameless=True, easy_drag=True, on_top=True,
            background_color="#0b0e17",
            js_api=Api())
        self.window.events.shown += self._round_corners

        if HAS_VOICE:
            threading.Thread(target=self._boot_voice, daemon=True).start()
        if HAS_TRAY and ICON_PNG.exists():
            self._start_tray()

        # blocks until the window closes (quit from tray destroys it)
        webview.start(private_mode=False, storage_path=str(STORAGE_DIR))
        if self.tray:
            self.tray.stop()

    def _round_corners(self):
        """Shape the frameless window into a rounded space-porthole."""
        try:
            import System.Drawing as SD
            form = self.window.native
            r = CORNER_RADIUS * 2
            path = SD.Drawing2D.GraphicsPath()
            w, h = form.Width, form.Height
            path.AddArc(0, 0, r, r, 180, 90)
            path.AddArc(w - r, 0, r, r, 270, 90)
            path.AddArc(w - r, h - r, r, r, 0, 90)
            path.AddArc(0, h - r, r, r, 90, 90)
            path.CloseFigure()
            form.Region = SD.Region(path)
            log.info("pet window corners rounded")
        except Exception:
            log.exception("could not round pet window corners")

    # ---------------- voice engine (same as the classic pet) ----------------
    def _boot_voice(self):
        try:
            engine = VoiceEngine(on_state=lambda *a, **k: None)
            engine.start()
            self.engine = engine
            log.info("voice engine started")
        except Exception:
            log.exception("voice engine failed to start")

    def _toggle_voice(self):
        self.voice_on = not self.voice_on
        if self.engine:
            self.engine.set_enabled(self.voice_on)

    # ---------------- system tray ----------------
    def _start_tray(self):
        image = Image.open(ICON_PNG)
        tray_menu = pystray.Menu(
            pystray.MenuItem("💬 Open Catbot chat",
                             lambda: open_url(CHAT_URL), default=True),
            pystray.MenuItem("🐱 Show / hide pet", self._toggle_window),
            pystray.MenuItem("🎙 Voice (ears + speech)", self._toggle_voice,
                             checked=lambda item: self.voice_on),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("✖ Quit Catbot", self._quit),
        )
        self.tray = pystray.Icon("catbot", image,
                                 "Catbot 3D — click to chat", tray_menu)
        threading.Thread(target=self.tray.run, daemon=True).start()

    def _toggle_window(self):
        self.visible = not self.visible
        (self.window.show if self.visible else self.window.hide)()

    def _quit(self):
        try:
            self.window.destroy()
        except Exception:
            pass


if __name__ == "__main__":
    _lock = claim_singleton()
    if _lock is None:
        log.info("another Catbot 3D pet is already running — exiting")
    else:
        Pet3D()
