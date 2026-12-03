/*
 * Preload for the Catbot Studio window (web/studio.html).
 * Lets the Studio preview edits on the pet instantly, resize the pet window,
 * and size itself to its content so it never needs a scroll bar.
 */
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('catbotStudio', {
  preview: (changes) => ipcRenderer.send('studio-preview', changes),
  setScale: (pct) => ipcRenderer.send('pet-scale', pct),
  fit: (contentHeight) => ipcRenderer.send('studio-fit', contentHeight),
  close: () => ipcRenderer.send('studio-close'),
});
