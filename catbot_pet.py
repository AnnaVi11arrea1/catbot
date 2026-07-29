"""
Catbot Desktop Pet — a chunky galactic robot cat that floats on your desktop.

Frameless, transparent, always-on-top. Windows-friendly.

    Drag         move him around
    Double-click open the Catbot chat in your browser
    Right-click  menu (open chat / hide / quit)
    System tray  Catbot face icon — open chat, show/hide pet, quit

Run without a console window:  pythonw catbot_pet.py
"""
import json
import logging
import math
import random
import threading
import webbrowser
import tkinter as tk
from tkinter import colorchooser
from pathlib import Path

# pythonw has no console — log to a file so voice problems are diagnosable
logging.basicConfig(
    filename=str(Path(__file__).parent / "pet.log"), level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s")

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

CHAT_URL = "https://localhost:8800"
ICON_PNG = Path(__file__).parent / "catbot_tray.png"
LOOK_FILE = Path(__file__).parent / "catbot_look.json"
TRANS = "#0f0e17"          # transparency key color (won't appear in the art)
# canvas is larger than the base art so the cat can be scaled up to 1.4x
W, H = 350, 340

DEFAULT_LOOK = {
    "fur": "#b8bfd8",      # body color
    "eye": "#3fdc84",      # iris color
    "width": 1.0,          # 0.6 – 1.4
    "height": 1.0,         # 0.6 – 1.4
    "ear": 1.0,            # 0.5 – 1.8
    "ear_width": 1.0,      # 0.6 – 1.6
    "pupil": 1.0,          # 0.4 – 1.8
    "hat": "none",         # none / party / wizard / crown / top hat / beanie / bow
}

HATS = ["none", "party", "wizard", "crown", "top hat", "beanie", "bow"]


def load_look() -> dict:
    try:
        saved = json.loads(LOOK_FILE.read_text(encoding="utf-8"))
        return {**DEFAULT_LOOK, **saved}
    except Exception:
        return dict(DEFAULT_LOOK)


def darken(hex_color: str, factor: float = 0.62) -> str:
    """Outline shade derived from any fill color."""
    try:
        h = hex_color.lstrip("#")
        r, g, b = (int(h[i:i+2], 16) for i in (0, 2, 4))
        return f"#{int(r*factor):02x}{int(g*factor):02x}{int(b*factor):02x}"
    except Exception:
        return "#7d84a6"

KOKORO_VOICES = ["af_heart", "af_bella", "af_nicole", "af_sky", "af_sarah",
                 "bf_emma", "bf_isabella", "am_michael"]

STATE_TEXT = {
    "off":      "⏸ paused — click me to resume",
    "loading":  "🎙 waking up my ears…",
    "asleep":   "😴 say “Catbot Engage” · click = pause",
    "engaged":  "👂 listening — just talk!",
    "thinking": "💭 thinking…",
    "speaking": "🗣 speaking… (click = hush)",
    "error":    "⚠ voice hiccup (right-click)",
}
STATE_GLOW = {"loading": "#8890b5", "asleep": "#3a5f6f", "engaged": "#8be9fd", "thinking": "#ff79c6",
              "speaking": "#7bffb2", "error": "#ff5555", "off": "#555b77"}

BODY = "#b8bfd8"
LINE = "#7d84a6"
PINK = "#ffb3d9"
CYAN = "#8be9fd"
MAGENTA = "#ff79c6"
EYE = "#2b2f45"


class CatbotPet:
    def __init__(self):
        self.root = tk.Tk()
        self.root.overrideredirect(True)          # no title bar
        self.root.attributes("-topmost", True)    # float above windows
        self.root.attributes("-transparentcolor", TRANS)
        sw = self.root.winfo_screenwidth()
        self.root.geometry(f"{W}x{H}+{sw - W - 60}+80")

        self.cv = tk.Canvas(self.root, width=W, height=H, bg=TRANS,
                            highlightthickness=0)
        self.cv.pack()

        self.t = 0.0
        self.blink_until = 0
        self.next_blink = 120
        self.drag_off = None
        self.look = load_look()
        self.editor = None

        self.cv.bind("<Button-1>", self._press)
        self.cv.bind("<B1-Motion>", self._drag)
        self.cv.bind("<ButtonRelease-1>", self._release)
        self.cv.bind("<Double-Button-1>", lambda e: webbrowser.open(CHAT_URL))

        # voice engine — the pet's own ears and Kokoro voice.
        # The big ear model takes ~20s to load, so boot it in the background
        # and let the cat appear immediately.
        self.vstate, self.vdetail = "loading", ""
        self.voice_on = tk.BooleanVar(value=True)
        self.engine = None
        if HAS_VOICE:
            def boot_engine():
                try:
                    engine = VoiceEngine(on_state=self._on_voice_state)
                    engine.start()
                    self.engine = engine
                except Exception:
                    self._on_voice_state("error", "voice engine failed to start")
            import threading
            threading.Thread(target=boot_engine, daemon=True).start()
        else:
            self.vstate = "off"

        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="💬 Open Catbot chat",
                         command=lambda: webbrowser.open(CHAT_URL))
        if HAS_VOICE:
            menu.add_checkbutton(label="🎙 Voice (ears + speech)",
                                 variable=self.voice_on,
                                 command=lambda: self.engine and self.engine.set_enabled(self.voice_on.get()))
            vm = tk.Menu(menu, tearoff=0)
            for v in KOKORO_VOICES:
                vm.add_command(label=v, command=lambda v=v: self.engine and self.engine.set_voice(v))
            vm.add_separator()
            vm.add_command(
                label="Custom ElevenLabs voice",
                command=lambda: self.engine and self.engine.set_voice("elevenlabs"))
            menu.add_cascade(label="🗣 Voice", menu=vm)
        menu.add_command(label="🎨 Customize Catbot", command=self._open_editor)
        menu.add_command(label="🫥 Hide pet (stays in tray)", command=self._hide)
        menu.add_separator()
        menu.add_command(label="✖ Quit Catbot", command=self.quit)
        self.cv.bind("<Button-3>", lambda e: menu.tk_popup(e.x_root, e.y_root))

        self.visible = True
        self.tray = None
        if HAS_TRAY and ICON_PNG.exists():
            self._start_tray()

        self._tick()
        self.root.mainloop()

    # ---------------- system tray ----------------
    def _start_tray(self):
        image = Image.open(ICON_PNG)
        tray_menu = pystray.Menu(
            pystray.MenuItem("💬 Open Catbot chat",
                             lambda: webbrowser.open(CHAT_URL), default=True),
            pystray.MenuItem("🐱 Show / hide pet",
                             lambda: self.root.after(0, self._toggle)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("✖ Quit Catbot",
                             lambda: self.root.after(0, self.quit)),
        )
        self.tray = pystray.Icon("catbot", image, "Catbot — click to chat", tray_menu)
        threading.Thread(target=self.tray.run, daemon=True).start()

    def _hide(self):
        self.visible = False
        self.root.withdraw()

    def _toggle(self):
        self.visible = not self.visible
        (self.root.deiconify if self.visible else self.root.withdraw)()

    def quit(self):
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    # ---------------- the pop-out look editor ----------------
    def _save_look(self):
        try:
            LOOK_FILE.write_text(json.dumps(self.look, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _open_editor(self):
        if self.editor and self.editor.winfo_exists():
            self.editor.lift()
            return
        BG, FG, ACC = "#161b30", "#e8eaf6", "#8be9fd"
        ed = self.editor = tk.Toplevel(self.root)
        ed.title("🎨 Customize Catbot")
        ed.configure(bg=BG)
        ed.attributes("-topmost", True)
        ed.resizable(False, False)
        # pop out right next to the cat
        ed.geometry(f"+{max(0, self.root.winfo_x() - 300)}+{self.root.winfo_y()}")

        tk.Label(ed, text="✨ Catbot Studio ✨", bg=BG, fg=ACC,
                 font=("Segoe UI", 12, "bold")).pack(pady=(10, 4))

        # ---- color pickers ----
        def color_row(label, key):
            row = tk.Frame(ed, bg=BG)
            row.pack(fill="x", padx=16, pady=4)
            tk.Label(row, text=label, bg=BG, fg=FG, width=9,
                     anchor="w", font=("Segoe UI", 10)).pack(side="left")
            swatch = tk.Label(row, text="        ", bg=self.look[key],
                              relief="solid", bd=1)
            swatch.pack(side="left", padx=6)

            def pick():
                rgb, hexval = colorchooser.askcolor(
                    color=self.look[key], parent=ed,
                    title=f"Pick {label.lower()}")
                if hexval:
                    self.look[key] = hexval
                    swatch.configure(bg=hexval)
                    self._save_look()
            tk.Button(row, text="pick…", command=pick, bg="#2a3152", fg=FG,
                      activebackground=ACC, relief="flat",
                      padx=10).pack(side="left")

        color_row("Fur color", "fur")
        color_row("Eye color", "eye")

        # ---- sliders ----
        def slider_row(label, key, lo, hi):
            tk.Label(ed, text=label, bg=BG, fg=FG, anchor="w",
                     font=("Segoe UI", 10)).pack(fill="x", padx=16, pady=(8, 0))
            var = tk.DoubleVar(value=self.look[key])

            def changed(_v):
                self.look[key] = round(var.get(), 2)
                self._save_look()
            s = tk.Scale(ed, from_=lo, to=hi, resolution=0.05,
                         orient="horizontal", variable=var, command=changed,
                         bg=BG, fg=FG, troughcolor="#2a3152",
                         highlightthickness=0, activebackground=ACC,
                         length=240)
            s.pack(padx=16)
            return var

        vars_ = {
            "width": slider_row("↔ Chunky-ness (width)", "width", 0.6, 1.4),
            "height": slider_row("↕ Tall-ness (height)", "height", 0.6, 1.4),
            "ear": slider_row("🐰 Ear height", "ear", 0.5, 1.8),
            "ear_width": slider_row("🦊 Ear width", "ear_width", 0.6, 1.6),
            "pupil": slider_row("👁 Pupil size", "pupil", 0.4, 1.8),
        }

        # ---- hat wardrobe ----
        hat_row = tk.Frame(ed, bg=BG)
        hat_row.pack(fill="x", padx=16, pady=(10, 0))
        tk.Label(hat_row, text="🎩 Hat", bg=BG, fg=FG, width=9,
                 anchor="w", font=("Segoe UI", 10)).pack(side="left")
        hat_var = tk.StringVar(value=self.look.get("hat", "none"))

        def hat_changed(choice):
            self.look["hat"] = choice
            self._save_look()
        om = tk.OptionMenu(hat_row, hat_var, *HATS, command=hat_changed)
        om.configure(bg="#2a3152", fg=FG, activebackground=ACC,
                     relief="flat", highlightthickness=0, width=10)
        om["menu"].configure(bg="#2a3152", fg=FG)
        om.pack(side="left", padx=6)

        # ---- footer buttons ----
        foot = tk.Frame(ed, bg=BG)
        foot.pack(pady=12)

        def reset():
            self.look.update(DEFAULT_LOOK)
            self._save_look()
            for key, var in vars_.items():
                var.set(DEFAULT_LOOK[key])
            ed.destroy()
            self._open_editor()      # rebuild so swatches refresh too

        tk.Button(foot, text="↺ Reset", command=reset, bg="#2a3152", fg=FG,
                  relief="flat", padx=14).pack(side="left", padx=6)
        tk.Button(foot, text="Done ✔", command=ed.destroy, bg=ACC,
                  fg="#10131f", relief="flat", padx=14,
                  font=("Segoe UI", 10, "bold")).pack(side="left", padx=6)

    # ---------------- the hat wardrobe ----------------
    @staticmethod
    def _draw_hat(cv, y, hat, line, cx=150):  # default: right of the antenna
        if hat == "party":
            cv.create_polygon(cx - 14, y - 2, cx + 2, y - 38, cx + 16, y - 6,
                              fill="#ff79c6", outline="#c1408f", width=2)
            cv.create_line(cx - 9, y - 12, cx + 12, y - 15, fill="#8be9fd", width=3)
            cv.create_line(cx - 4, y - 24, cx + 9, y - 26, fill="#8be9fd", width=3)
            cv.create_oval(cx - 3, y - 44, cx + 7, y - 34, fill="#f1fa8c", outline="")
        elif hat == "wizard":
            cv.create_oval(cx - 24, y - 10, cx + 24, y + 2, fill="#6249c9",
                           outline="#42309e", width=2)
            cv.create_polygon(cx - 16, y - 4, cx + 4, y - 46, cx + 16, y - 4,
                              fill="#6249c9", outline="#42309e", width=2)
            cv.create_text(cx + 2, y - 20, text="★", fill="#f1fa8c",
                           font=("Segoe UI", 10))
        elif hat == "crown":
            cv.create_polygon(cx - 16, y - 2, cx - 16, y - 22, cx - 8, y - 12,
                              cx, y - 26, cx + 8, y - 12, cx + 16, y - 22,
                              cx + 16, y - 2,
                              fill="#f5c542", outline="#b8860b", width=2)
            for dx in (-10, 0, 10):
                cv.create_oval(cx + dx - 2, y - 8, cx + dx + 2, y - 4,
                               fill="#ff5555", outline="")
        elif hat == "top hat":
            cv.create_oval(cx - 22, y - 8, cx + 22, y + 2, fill="#23233a",
                           outline="#0d0d18", width=2)
            cv.create_rectangle(cx - 13, y - 34, cx + 13, y - 4,
                                fill="#23233a", outline="#0d0d18", width=2)
            cv.create_rectangle(cx - 13, y - 12, cx + 13, y - 5,
                                fill="#ff79c6", outline="")
        elif hat == "beanie":
            cv.create_arc(cx - 18, y - 26, cx + 18, y + 10, start=0, extent=180,
                          style="chord", fill="#8be9fd", outline="#4a9db3", width=2)
            cv.create_rectangle(cx - 18, y - 6, cx + 18, y + 1,
                                fill="#4a9db3", outline="")
            cv.create_oval(cx - 5, y - 32, cx + 5, y - 22, fill="#ff79c6", outline="")
        elif hat == "bow":
            cv.create_polygon(cx - 20, y - 20, cx - 2, y - 10, cx - 20, y - 0,
                              fill="#ff79c6", outline="#c1408f", width=2)
            cv.create_polygon(cx + 16, y - 20, cx - 2, y - 10, cx + 16, y - 0,
                              fill="#ff79c6", outline="#c1408f", width=2)
            cv.create_oval(cx - 7, y - 15, cx + 3, y - 5, fill="#ffb3d9",
                           outline="#c1408f", width=2)

    # ---------------- voice state (called from worker threads) ----------------
    def _on_voice_state(self, state, detail=""):
        def apply():
            self.vstate, self.vdetail = state, detail
        try:
            self.root.after(0, apply)
        except RuntimeError:
            pass  # window is closing

    # ---------------- window dragging & the pause button ----------------
    def _press(self, e):
        self.drag_off = (e.x, e.y)
        self._moved = False

    def _drag(self, e):
        if abs(e.x - self.drag_off[0]) + abs(e.y - self.drag_off[1]) > 5:
            self._moved = True
        x = self.root.winfo_x() + e.x - self.drag_off[0]
        y = self.root.winfo_y() + e.y - self.drag_off[1]
        self.root.geometry(f"+{x}+{y}")

    def _release(self, e):
        # a click (no drag) = the pause button: instantly hush + pause,
        # or resume listening if already paused
        if self._moved or not self.engine:
            return
        self.voice_on.set(not self.voice_on.get())
        if self.voice_on.get():
            self.engine.set_enabled(True)
        else:
            self.engine.set_enabled(False)   # includes hush(): stops speech NOW

    # ---------------- animation loop ----------------
    def _tick(self):
        self.t += 1
        if self.t >= self.next_blink:
            self.blink_until = self.t + 6
            self.next_blink = self.t + random.randint(90, 200)
        self._draw()
        self.root.after(50, self._tick)   # ~20 fps

    def _draw(self):
        cv = self.cv
        cv.delete("all")
        look = self.look
        fur = look["fur"]
        line = darken(fur)
        eye_c = look["eye"]
        eye_line = darken(eye_c, 0.5)
        ear = look["ear"]
        ew = look.get("ear_width", 1.0)

        bob = math.sin(self.t / 14) * 7           # floaty bob
        sleeping = self.vstate in ("asleep", "off", "loading")

        # sparkles
        for (sx_, sy_, col, phase) in [(24, 30, CYAN, 0), (210, 22, MAGENTA, 2),
                                       (206, 150, "#bd93f9", 4), (16, 130, CYAN, 1)]:
            tw = (math.sin(self.t / 8 + phase) + 1) / 2
            if tw > 0.25:
                sz = 2 + tw * 2.5
                syy = sy_ + bob * 0.4
                cv.create_line(sx_ - sz, syy, sx_ + sz, syy, fill=col, width=2)
                cv.create_line(sx_, syy - sz, sx_, syy + sz, fill=col, width=2)

        if sleeping:
            art_bottom = self._draw_sleeping(cv, look, fur, line)
        else:
            art_bottom = self._draw_awake(cv, look, fur, line, eye_c, eye_line,
                                          ear, ew, bob)

        # editor scaling for the whole cat, then center in the canvas
        sx, sy = look["width"], look["height"]
        cv.scale("all", 120, 130, sx, sy)
        cv.move("all", 55, 42)

        # voice status pill just under the art
        if HAS_VOICE or self.vstate == "error":
            base = 130 + (art_bottom - 130) * sy + 42 + 10
            label = STATE_TEXT.get(self.vstate, "")
            cv.create_rectangle(85, base, 265, base + 22, fill="#161b30",
                                outline=STATE_GLOW.get(self.vstate, line), width=1)
            cv.create_text(175, base + 11, text=label, fill="#c9cff0",
                           font=("Segoe UI", 8))

    # ---------------- awake pose ----------------
    def _draw_awake(self, cv, look, fur, line, eye_c, eye_line, ear, ew, bob):
        tail_a = math.sin(self.t / 12) * 0.5
        y = 66 + bob

        # tail — attached low on the haunch, away from the whiskers
        tx, ty = 52, y + 78
        ex = tx - 30 * math.cos(0.9 + tail_a)
        ey = ty + 18 * math.sin(0.8 + tail_a) - 4
        cv.create_line(tx, ty, ex, ey, fill=fur, width=13, capstyle="round")
        cv.create_line(tx, ty, ex, ey, fill=line, width=2)

        # body (chunky!)
        cv.create_oval(36, y, 208, y + 96, fill=fur, outline=line, width=3)

        # ears — height AND width adjustable
        apex = y + 6 - 32 * ear
        spread = 8 * (ear - 1) + 10 * (ew - 1)
        wide = 20 * (ew - 1)
        cv.create_polygon(70 - wide, y + 6, 76 - spread, apex, 100, y - 4,
                          fill=fur, outline=line, width=3)
        cv.create_polygon(174 + wide, y + 6, 168 + spread, apex, 144, y - 4,
                          fill=fur, outline=line, width=3)
        in_apex = y + 1 - 16 * ear
        in_spread = 5 * (ear - 1) + 7 * (ew - 1)
        in_wide = 14 * (ew - 1)
        cv.create_polygon(77 - in_wide, y + 1, 80 - in_spread, in_apex, 94, y - 3,
                          fill=PINK, outline="")
        cv.create_polygon(167 + in_wide, y + 1, 164 + in_spread, in_apex, 150, y - 3,
                          fill=PINK, outline="")

        # antenna — color shows the voice state
        rate = 4 if self.vstate in ("thinking", "speaking") else 9
        glow = 4 + (math.sin(self.t / rate) + 1) * 1.6
        cv.create_line(122, y - 8, 122, y + 4, fill=line, width=3)
        cv.create_oval(122 - glow, y - 14 - glow, 122 + glow, y - 14 + glow,
                       fill=STATE_GLOW.get(self.vstate, CYAN), outline="")

        # head/back stripes
        for dx in (-14, 0, 14):
            cv.create_arc(104 + dx, y + 2, 140 + dx, y + 26, start=40, extent=100,
                          style="arc", outline=line, width=3)
        cv.create_arc(178, y + 28, 216, y + 56, start=140, extent=90,
                      style="arc", outline=line, width=3)
        cv.create_arc(174, y + 50, 212, y + 78, start=140, extent=90,
                      style="arc", outline=line, width=3)

        # big cat eyes (blink)
        if self.t < self.blink_until:
            cv.create_line(84, y + 39, 106, y + 39, fill=EYE, width=4, capstyle="round")
            cv.create_line(138, y + 39, 160, y + 39, fill=EYE, width=4, capstyle="round")
        else:
            pw = min(9.5, 4 * look["pupil"])
            ph = min(11.5, 8.5 * look["pupil"])
            for ex_ in (95, 149):
                cv.create_oval(ex_ - 11, y + 27, ex_ + 11, y + 51,
                               fill=eye_c, outline=eye_line, width=2)
                cv.create_oval(ex_ - pw, y + 39 - ph, ex_ + pw, y + 39 + ph,
                               fill=EYE, outline="")
                cv.create_oval(ex_ - 6, y + 30, ex_ + 0, y + 37, fill="white", outline="")
                cv.create_oval(ex_ + 3, y + 42, ex_ + 7, y + 46, fill="#d8ffe9", outline="")

        # blush
        cv.create_oval(66, y + 46, 84, y + 56, fill=PINK, outline="")
        cv.create_oval(160, y + 46, 178, y + 56, fill=PINK, outline="")

        # mouth
        if self.vstate == "speaking":
            mo = 3 + (math.sin(self.t / 2.2) + 1) * 2.5
            cv.create_oval(122 - 5, y + 48 - mo / 2, 122 + 5, y + 48 + mo / 2 + 3,
                           fill="#5a4a5f", outline=EYE, width=2)
        else:
            cv.create_arc(110, y + 44, 122, y + 56, start=180, extent=180,
                          style="arc", outline=EYE, width=2)
            cv.create_arc(122, y + 44, 134, y + 56, start=180, extent=180,
                          style="arc", outline=EYE, width=2)

        # whiskers — anchored at the silhouette, sweeping outward
        cv.create_line(38, y + 38, 10, y + 32, fill=line, width=2, capstyle="round")
        cv.create_line(37, y + 47, 8, y + 47, fill=line, width=2, capstyle="round")
        cv.create_line(39, y + 56, 12, y + 62, fill=line, width=2, capstyle="round")
        cv.create_line(206, y + 38, 234, y + 32, fill=line, width=2, capstyle="round")
        cv.create_line(207, y + 47, 236, y + 47, fill=line, width=2, capstyle="round")
        cv.create_line(205, y + 56, 232, y + 62, fill=line, width=2, capstyle="round")

        # chest light
        pulse = (math.sin(self.t / 9 + 1) + 1) / 2
        cv.create_oval(114, y + 66, 130, y + 82, fill="#0b0e1a", outline=line, width=2)
        r = 3 + pulse * 2.5
        cv.create_oval(122 - r, y + 74 - r, 122 + r, y + 74 + r, fill=MAGENTA, outline="")

        # little front paws
        cv.create_oval(84, y + 88, 116, y + 104, fill=fur, outline=line, width=2)
        cv.create_oval(128, y + 88, 160, y + 104, fill=fur, outline=line, width=2)

        # hat, perched by the antenna
        self._draw_hat(cv, y, look.get("hat", "none"), line)
        return 181

    # ---------------- sleeping pose: curled in his catbot bed ----------------
    def _draw_sleeping(self, cv, look, fur, line):
        breathe = math.sin(self.t / 22) * 2        # slow, gentle
        y = 128 + breathe * 0.4

        # bed: back rim
        cv.create_oval(34, y - 4, 216, y + 78, fill="#232a4d", outline="#151a33", width=3)

        # loaf body, lying down
        cv.create_oval(52, y - 6 - breathe, 198, y + 54, fill=fur, outline=line, width=3)

        # sleepy ears (small, on the left of the head)
        eyy = y - 4 - breathe
        cv.create_polygon(70, eyy, 76, eyy - 18, 96, eyy - 2,
                          fill=fur, outline=line, width=3)
        cv.create_polygon(120, eyy - 2, 116, eyy - 19, 100, eyy - 3,
                          fill=fur, outline=line, width=3)

        # antenna drooping sideways, dim glow
        cv.create_line(96, eyy - 12, 106, eyy - 22, fill=line, width=3)
        g = 3.5 + (math.sin(self.t / 16) + 1)
        cv.create_oval(108 - g, eyy - 26 - g, 108 + g, eyy - 26 + g,
                       fill=STATE_GLOW.get(self.vstate, "#3a5f6f"), outline="")

        # closed eyes — content little arcs
        cv.create_arc(74, y + 8, 94, y + 22, start=200, extent=140,
                      style="arc", outline=EYE, width=3)
        cv.create_arc(108, y + 8, 128, y + 22, start=200, extent=140,
                      style="arc", outline=EYE, width=3)
        # blush + tiny sleeping mouth
        cv.create_oval(70, y + 26, 86, y + 35, fill=PINK, outline="")
        cv.create_oval(116, y + 26, 132, y + 35, fill=PINK, outline="")
        cv.create_arc(96, y + 24, 108, y + 34, start=180, extent=180,
                      style="arc", outline=EYE, width=2)

        # tail curled around the front
        cv.create_arc(120, y + 18, 210, y + 66, start=250, extent=120,
                      style="arc", outline=fur, width=12)
        cv.create_oval(196, y + 22, 210, y + 36, fill=fur, outline=line, width=2)

        # bed: front rim (he's IN it) with a little moon emblem
        cv.create_arc(34, y + 18, 216, y + 96, start=180, extent=180,
                      style="chord", fill="#2a3152", outline="#151a33", width=3)
        cv.create_text(125, y + 62, text="☾", fill="#8be9fd", font=("Segoe UI", 13))

        # drifting Zzz
        for i, (size, col) in enumerate([(9, "#4a7a8a"), (12, "#6fa9bd"), (15, "#8be9fd")]):
            phase = (self.t / 6 + i * 9) % 28
            zx = 150 + i * 14 + phase * 0.5
            zy = y - 20 - phase - i * 6
            if zy > 8:
                cv.create_text(zx, zy, text="z", fill=col,
                               font=("Segoe UI", size, "bold"))

        # hat stays on even in bed (fashion never sleeps)
        self._draw_hat(cv, int(eyy) - 2, look.get("hat", "none"), line, cx=93)
        return y + 96


if __name__ == "__main__":
    CatbotPet()
