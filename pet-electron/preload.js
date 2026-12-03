/*
 * Preload for the Catbot 3D pet window.
 *
 * Exposes a tiny API to the page and implements window dragging: pointer
 * drags move the whole window (like the classic pet), while short clicks
 * still reach the page so petting / lightsaber keep working. The page's
 * own click handler ignores anything that moved > 8px, so drag and pet
 * don't fight.
 */
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('catbotPet', {
  openChat: () => ipcRenderer.send('open-chat'),
  openStudio: () => ipcRenderer.send('open-studio'),
});

window.addEventListener('DOMContentLoaded', () => {
  let dragging = false;
  let lastX = 0, lastY = 0;

  window.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    // UI elements (the 🎨 Studio panel, buttons, the status pill) must keep
    // their own pointer interactions — dragging a slider used to drag the
    // whole window along with it
    if (e.target.closest?.('#studio, button, input, select, a, #status')) return;
    // Shift+drag turns him around (handled by the page), so don't move the window
    if (e.shiftKey) return;
    dragging = true;
    lastX = e.screenX; lastY = e.screenY;
  }, true);

  window.addEventListener('pointermove', (e) => {
    if (!dragging) return;
    const dx = e.screenX - lastX, dy = e.screenY - lastY;
    if (dx || dy) {
      ipcRenderer.send('pet-drag', dx, dy);
      lastX = e.screenX; lastY = e.screenY;
    }
  }, true);

  const stop = () => { dragging = false; };
  window.addEventListener('pointerup', stop, true);
  window.addEventListener('pointercancel', stop, true);
  window.addEventListener('blur', stop);
});
