# Legacy desktop pets (archived 2026-12-03)

Retired in favour of the Electron pet (`pet-electron/`), which `start_catbot.bat`
launches. They're kept here, not deleted, in case they're wanted again.

| File | What it was |
|---|---|
| `catbot_pet.py` | The original 2D pet (tkinter), with its own colour picker and built-in voice. |
| `catbot_pet3d.py` | A 3D pet that showed `web/catbot3d.html` in an opaque rounded "porthole" window (pywebview / WebView2), with built-in voice. |
| `.pet3d_profile/` | `catbot_pet3d.py`'s WebView2 browser profile (cookies and storage). It's gitignored, so it isn't committed. |

## Using one again

They load files that sit next to them (`open_chrome.py`, `web/`, `catbot_tray.png`,
`catbot_look.json`, `pet.log`), so they only run from the repo root:

```
move archive\legacy-pets\catbot_pet3d.py .
move archive\legacy-pets\.pet3d_profile .
venv\Scripts\pythonw.exe catbot_pet3d.py
```

Run only one pet at a time. They have their own voice built in, so don't also run
`catbot_ears.py`, or two copies will fight over the microphone.

`stop_catbot.ps1` still knows both script names, so it stops them either way.

The page still has small hooks for the porthole pet (`window.pywebview` in
`web/catbot3d.html`, plus the opaque backdrop when `?clear` isn't set). They do
nothing under Electron.
