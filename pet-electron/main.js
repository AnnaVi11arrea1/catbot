/*
 * Catbot 3D desktop pet — transparent Electron shell.
 *
 * Loads web/catbot3d.html (served by the catbot server's HTTP twin) in a
 * frameless, fully transparent, always-on-top window, so the Cyber-Feline
 * Unit floats directly on the desktop — no panel, no background.
 *
 *   Drag the cat     move him around (handled in preload via IPC)
 *   Click            pet him
 *   Double-click     lightsaber
 *   Status pill      open the Catbot chat
 *   Tray icon        chat / show-hide / quit
 *
 * The voice engine lives in Python (catbot_ears.py) — this window just
 * renders him and polls the server for state, same as the browser version.
 */
const { app, BrowserWindow, Tray, Menu, ipcMain, shell } = require('electron');
const path = require('path');
const fs = require('fs');
const { execFileSync, spawn } = require('child_process');

// Open links in Google Chrome, not the Windows default browser. CATBOT_CHROME
// overrides the path; if Chrome isn't installed, fall back to the default.
function chromePath() {
  const rel = path.join('Google', 'Chrome', 'Application', 'chrome.exe');
  const candidates = [process.env.CATBOT_CHROME]
    .concat(['PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA']
      .map((v) => process.env[v] && path.join(process.env[v], rel)));
  return candidates.find((p) => p && fs.existsSync(p));
}
// Same profile pick as open_chrome.py: the signed-in profile, so the link lands
// as a tab in your existing window. CATBOT_CHROME_PROFILE overrides.
function chromeProfile() {
  if (process.env.CATBOT_CHROME_PROFILE) return process.env.CATBOT_CHROME_PROFILE;
  try {
    const state = JSON.parse(fs.readFileSync(path.join(process.env.LOCALAPPDATA,
      'Google', 'Chrome', 'User Data', 'Local State'), 'utf8'));
    const prof = state.profile || {};
    const cache = prof.info_cache || {};
    const signedIn = Object.keys(cache).filter((d) => cache[d].user_name);
    return (prof.last_active_profiles || []).find((d) => signedIn.includes(d))
      || signedIn[0] || prof.last_used;
  } catch (e) { return undefined; }
}
function openInChrome(url) {
  const exe = chromePath();
  if (!exe) return shell.openExternal(url);
  const profile = chromeProfile();
  const args = profile ? [`--profile-directory=${profile}`, url] : [url];
  spawn(exe, args, { detached: true, stdio: 'ignore' }).unref();
}

const STOP_SCRIPT = path.join(__dirname, '..', 'stop_catbot.ps1');

const PORT = process.env.CATBOT_PORT || '8800';
const HTTP_PORT = process.env.CATBOT_HTTP_PORT || String(Number(PORT) + 1);
const CHAT_URL = `https://localhost:${PORT}`;
const PET_URL = `http://127.0.0.1:${HTTP_PORT}/catbot3d.html?pet=1&clear=1`;
const TERM_URL = `http://127.0.0.1:${HTTP_PORT}/terminal`;
// no server? load from disk — cat renders with default colors, no state
const LOCAL_PAGE = path.join(__dirname, '..', 'web', 'catbot3d.html');
const ICON = path.join(__dirname, '..', 'catbot_tray.png');
const W = 380, H = 440;

let win = null;
let studioWin = null;  // 🎨 Studio, its own window beside the pet
let petScale = 100;    // % of W×H — the Studio's Size slider (persisted as look.pet_scale)
let shownScale = 100;  // the size actually on screen — eases toward petScale
const petSize = () => ({ width: Math.round(W * shownScale / 100),
                         height: Math.round(H * shownScale / 100) });
let tray = null;
let termWin = null;    // Catbot's own dedicated terminal window

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) app.quit();

async function serverUp() {
  try {
    const res = await fetch(`http://127.0.0.1:${HTTP_PORT}/api/look`,
                            { signal: AbortSignal.timeout(1500) });
    return res.ok;
  } catch { return false; }
}

async function createWindow() {
  const { screen } = require('electron');
  const area = screen.getPrimaryDisplay().workArea;

  try {
    const r = await fetch(`http://127.0.0.1:${HTTP_PORT}/api/look`,
                          { signal: AbortSignal.timeout(1500) });
    petScale = shownScale = clampScale((await r.json()).pet_scale);
  } catch { /* server still booting — start at 100% */ }
  const { width: PW, height: PH } = petSize();
  win = new BrowserWindow({
    width: PW, height: PH,
    x: area.x + area.width - PW - 40, y: area.y + 40,
    // NOTE: resizable:false at construction breaks sizing of transparent
    // windows on Windows (window blows up to screen size) — lock it after.
    transparent: true, frame: false,
    alwaysOnTop: true, hasShadow: false, skipTaskbar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      backgroundThrottling: false,
    },
  });
  win.setAlwaysOnTop(true, 'screen-saver');   // float above most windows
  win.setBounds({ x: area.x + area.width - PW - 40, y: area.y + 40,
                  width: PW, height: PH });
  win.setResizable(false);

  /* start_catbot boots the server alongside the pet. Give it up to 20 s
     before falling back to the disk copy, so startup shows ONE Catbot instead
     of the disk copy first and then the real one. The window is transparent,
     so nothing is visible while we wait. */
  let up = await serverUp();
  for (let i = 0; !up && i < 40; i++) {
    await new Promise(r => setTimeout(r, 500));
    up = await serverUp();
  }
  if (up) {
    win.loadURL(PET_URL);
  } else {
    win.loadFile(LOCAL_PAGE, { query: { pet: '1', clear: '1' } });
    /* start_catbot launches the pet and the server together, so the server is
       often still booting at this point. The disk copy can't reach /api/* or
       fetch /skins/*.glb (no look sync, no voice state, skin picker does
       nothing), so keep checking and hop onto the server once it answers. */
    const retry = setInterval(async () => {
      if (!win || win.isDestroyed()) return clearInterval(retry);
      if (await serverUp()) { clearInterval(retry); win.loadURL(PET_URL); }
    }, 2000);
  }

  /* right-click menu — the classic pet had one, so this one does too.
     Pet/saber/smash call into the page via window.catbotActions
     (defined at the bottom of web/catbot3d.html). */
  const act = (name) =>
    win.webContents.executeJavaScript(`window.catbotActions?.${name}?.()`)
       .catch(() => {});
  win.webContents.on('context-menu', async () => {
    // Brain switch: radio items mirroring GET /api/brain (picks which model
    // answers spoken questions; the server applies it on the next question)
    let brainItems = [{ label: '(server offline)', enabled: false }];
    try {
      const r = await fetch(`http://127.0.0.1:${HTTP_PORT}/api/brain`,
                            { signal: AbortSignal.timeout(1500) });
      const { brain, choices } = await r.json();
      brainItems = Object.entries(choices).map(([key, label]) => ({
        label, type: 'radio', checked: key === brain,
        click: () => fetch(`http://127.0.0.1:${HTTP_PORT}/api/brain`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ brain: key }),
        }).catch(() => {}),
      }));
    } catch {}
    Menu.buildFromTemplate([
      { label: '💬 Open Catbot chat', click: () => openInChrome(CHAT_URL) },
      { type: 'separator' },
      { label: '🐾 Pet him', click: () => act('pet') },
      { label: '⚔️ Lightsaber', click: () => act('saber') },
      { label: '💥 Smash a rock', click: () => act('smash') },
      { type: 'separator' },
      { label: '🎨 Customize Catbot (look, size, voice)', click: openStudio },
      { label: '🧠 Brain (voice model)', submenu: brainItems },
      { label: '🖥 Catbot terminal (say "open a catbot terminal")',
        click: () => openInChrome(CHAT_URL + '/#terminal') },
      { type: 'separator' },
      { label: '🫥 Hide pet (tray icon brings him back)', click: () => win.hide() },
      { label: '↻ Reload the cat', click: () => win.reload() },
      { type: 'separator' },
      { label: '✖ Quit Catbot (stops everything)', click: quitEverything },
    ]).popup({ window: win });
  });
}

/* ---- IPC from the preload: drag + open chat ---- */
ipcMain.on('pet-drag', (_e, dx, dy) => {
  if (!win) return;
  // always re-assert the fixed size: on scaled displays, bare setPosition
  // round-trips the size through DIP conversion and the window slowly
  // inflates with every move event
  const b = win.getBounds();
  if (sizeAnchor) { sizeAnchor.cx += dx; sizeAnchor.bottom += dy; }  // dragged mid-resize
  win.setBounds({ x: Math.round(b.x + dx), y: Math.round(b.y + dy), ...petSize() });
});
ipcMain.on('open-studio', () => openStudio());

/* ---- 🎨 Studio window ----
   The Studio used to render inside the pet's own 380×440 window, where it got
   squished and scrolled. Now it's a separate always-on-top window placed next
   to the cat on whichever side has room (left first, then right, then below/
   above), clamped to the screen, and sized to its content. */
const STUDIO_W = 270;
function clampScale(v) { v = Number(v); return Number.isFinite(v) ? Math.min(200, Math.max(50, v)) : 100; }
function placeStudio(h) {
  if (!studioWin || studioWin.isDestroyed() || !win) return;
  const { screen } = require('electron');
  const p = win.getBounds();
  const area = screen.getDisplayMatching(p).workArea;
  const gap = 8;
  h = Math.min(h, area.height);
  let x, y = p.y + Math.round((p.height - h) / 2);
  if (p.x - gap - STUDIO_W >= area.x) x = p.x - gap - STUDIO_W;                       // left
  else if (p.x + p.width + gap + STUDIO_W <= area.x + area.width) x = p.x + p.width + gap; // right
  else {                                                                              // below / above
    x = p.x + Math.round((p.width - STUDIO_W) / 2);
    y = (p.y + p.height + gap + h <= area.y + area.height) ? p.y + p.height + gap : p.y - gap - h;
  }
  x = Math.min(Math.max(x, area.x), area.x + area.width - STUDIO_W);
  y = Math.min(Math.max(y, area.y), area.y + area.height - h);
  studioWin.setBounds({ x, y, width: STUDIO_W, height: h });
}
function openStudio() {
  if (studioWin && !studioWin.isDestroyed()) { studioWin.show(); studioWin.focus(); return; }
  studioWin = new BrowserWindow({
    width: STUDIO_W, height: 640, show: false, frame: false, resizable: false,
    alwaysOnTop: true, skipTaskbar: true, backgroundColor: '#10142a',
    title: 'Catbot Studio',
    webPreferences: { preload: path.join(__dirname, 'studio-preload.js'),
                      contextIsolation: true },
  });
  studioWin.setAlwaysOnTop(true, 'screen-saver');
  placeStudio(640);
  studioWin.loadURL(`http://127.0.0.1:${HTTP_PORT}/studio.html`);
  studioWin.on('closed', () => { studioWin = null; });
}
ipcMain.on('studio-fit', (_e, contentH) => {     // page measured itself → no scroll bar
  placeStudio(Math.ceil(contentH) + 2);
  if (studioWin && !studioWin.isDestroyed()) studioWin.show();
});
ipcMain.on('studio-close', () => { if (studioWin && !studioWin.isDestroyed()) studioWin.close(); });
ipcMain.on('studio-preview', (_e, changes) => {
  if (!win) return;
  win.webContents.executeJavaScript(
    `window.catbotApplyLook && window.catbotApplyLook(${JSON.stringify(changes)})`).catch(() => {});
});
/* Size slider: the pet window GLIDES to the new size (eased, ~60 fps) instead
   of snapping on every slider tick — snapping made him jump around. His feet
   stay pinned to one anchor (bottom-centre, captured when the resize starts,
   so rounding can't make him creep), and the Studio only moves at the end,
   and only if he grew into it. */
let sizeAnchor = null, sizeTimer = null;
function overlaps(a, b) {
  return a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;
}
function sizeStep() {
  if (!win || win.isDestroyed()) return;
  const diff = petScale - shownScale;
  shownScale = Math.abs(diff) < .4 ? petScale : shownScale + diff * .22;
  const { screen } = require('electron');
  const { width, height } = petSize();
  const area = screen.getDisplayMatching(win.getBounds()).workArea;
  let x = Math.round(sizeAnchor.cx - width / 2), y = Math.round(sizeAnchor.bottom - height);
  x = Math.min(Math.max(x, area.x), area.x + area.width - width);
  y = Math.min(Math.max(y, area.y), area.y + area.height - height);
  win.setBounds({ x, y, width, height });
  if (shownScale === petScale) {                       // arrived
    clearInterval(sizeTimer); sizeTimer = null; sizeAnchor = null;
    win.setResizable(false);
    if (studioWin && !studioWin.isDestroyed() && overlaps(win.getBounds(), studioWin.getBounds()))
      placeStudio(studioWin.getBounds().height);
  }
}
ipcMain.on('pet-scale', (_e, pct) => {
  if (!win) return;
  petScale = clampScale(pct);
  if (sizeTimer) return;                               // already gliding — new target picked up
  const b = win.getBounds();
  sizeAnchor = { cx: b.x + b.width / 2, bottom: b.y + b.height };
  win.setResizable(true);                              // Windows ignores setBounds sizes otherwise
  sizeTimer = setInterval(sizeStep, 16);
});
ipcMain.on('open-chat', () => openInChrome(CHAT_URL));

/* ---- Catbot's dedicated terminal window ----
   Its own frameless, always-on-top, resizable window (NOT the pet, NOT one of
   Anna's shells) that shows terminal.html. Opened/closed automatically in step
   with the server's terminal gate — a poll watches /api/terminal and mirrors
   its open/closed state here, so "catbot open terminal" (by voice or chat)
   makes this window appear, and closing the gate hides it. */
function openTerminalWindow() {
  if (termWin && !termWin.isDestroyed()) { termWin.show(); termWin.focus(); return; }
  const { screen } = require('electron');
  const area = screen.getPrimaryDisplay().workArea;
  termWin = new BrowserWindow({
    width: 620, height: 460,
    x: area.x + 60, y: area.y + area.height - 500,
    frame: false, resizable: true, alwaysOnTop: true, skipTaskbar: false,
    backgroundColor: '#0a0512', title: 'Catbot Terminal',
    webPreferences: { contextIsolation: true },
  });
  termWin.setAlwaysOnTop(true, 'floating');
  termWin.loadURL(TERM_URL);
  termWin.on('closed', () => { termWin = null; });
}
function closeTerminalWindow() {
  if (termWin && !termWin.isDestroyed()) termWin.close();
  termWin = null;
}
let lastTermOpen = false;
async function watchTerminalGate() {
  try {
    const r = await fetch(`http://127.0.0.1:${HTTP_PORT}/api/terminal`,
                          { signal: AbortSignal.timeout(2000) });
    const d = await r.json();
    if (d.open && !lastTermOpen) openTerminalWindow();
    else if (!d.open && lastTermOpen) closeTerminalWindow();
    lastTermOpen = d.open;
  } catch (e) { /* server down — leave the window as-is */ }
}
ipcMain.on('open-terminal', openTerminalWindow);

/* Quitting Catbot must take the whole stack down with it — the server and
   the voice ears run as separate processes, so just closing this window
   would leave them orphaned (a headless mic still listening). We kill them
   SYNCHRONOUSLY here, while this process is still alive, then exit ourselves.
   (A detached child spawned at quit time gets killed with our job object
   before it can finish — so we can't rely on one.) The teardown runs with
   -SkipElectron so it doesn't try to kill us mid-call; app.exit() closes us. */
let tearingDown = false;
function quitEverything() {
  if (tearingDown) return;
  tearingDown = true;
  if (win) { try { win.hide(); } catch (e) {} }   // vanish immediately
  try {
    execFileSync('powershell.exe',
      ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', STOP_SCRIPT,
       '-SkipElectron'],
      { timeout: 15000, stdio: 'ignore', windowsHide: true });
  } catch (e) { /* server/ears may already be gone — quit regardless */ }
  app.exit(0);
}

function createTray() {
  try {
    tray = new Tray(ICON);
    tray.setToolTip('Catbot 3D — click to chat');
    const menu = Menu.buildFromTemplate([
      { label: '💬 Open Catbot chat', click: () => openInChrome(CHAT_URL) },
      { label: '🐱 Show / hide pet',
        click: () => win && (win.isVisible() ? win.hide() : win.show()) },
      { label: '🖥 Catbot terminal', click: openTerminalWindow },
      { type: 'separator' },
      { label: '✖ Quit Catbot (stops everything)', click: quitEverything },
    ]);
    tray.setContextMenu(menu);
    tray.on('click', () => openInChrome(CHAT_URL));
  } catch (e) { /* tray icon missing — pet still works */ }
}

app.whenReady().then(async () => {
  await createWindow();
  createTray();
  watchTerminalGate();
  setInterval(watchTerminalGate, 2500);   // mirror the server's terminal gate
});
// closing the pet window also tears down the whole stack (no headless orphan)
app.on('window-all-closed', quitEverything);
