/**
 * Electron preload script — v3.0
 *
 * Exposes a typed API bridge to the renderer via contextBridge.
 * Nothing from Node/Electron leaks into the renderer directly.
 */

const { contextBridge, ipcRenderer, webUtils } = require('electron');

contextBridge.exposeInMainWorld('electron', {
  pickFile: () => ipcRenderer.invoke('viewer-pick-file'),
  pickFolder: () => ipcRenderer.invoke('viewer-pick-folder'),
  pickArchiveDestination: (format) => ipcRenderer.invoke('viewer-save-archive', format),
  filePathForDrop: (file) => webUtils.getPathForFile(file),
  takePendingViewer: () => ipcRenderer.invoke('viewer-pending'),
  onOpenViewer: (callback) => {
    const listener = (_, path) => callback(path);
    ipcRenderer.on('viewer-open', listener);
    return () => ipcRenderer.removeListener('viewer-open', listener);
  },
  takePendingFolder: () => ipcRenderer.invoke('folder-pending'),
  onOpenFolder: (callback) => {
    const listener = (_, folder) => callback(folder);
    ipcRenderer.on('folder-open', listener);
    return () => ipcRenderer.removeListener('folder-open', listener);
  },
  /** Start a real Windows file drag for these paths */
  startDrag: (paths) => ipcRenderer.send('start-drag', paths),
  /** Win+E opens Adukku (optional) */
  getWinE: () => ipcRenderer.invoke('win-e-get'),
  setWinE: (enabled) => ipcRenderer.invoke('win-e-set', Boolean(enabled)),
  /** Automatic updates */
  updates: {
    get: () => ipcRenderer.invoke('update-get'),
    check: () => ipcRenderer.invoke('update-check'),
    install: () => ipcRenderer.invoke('update-install'),
    setAuto: (auto) => ipcRenderer.invoke('update-set-auto', Boolean(auto)),
    onState: (callback) => {
      const listener = (_, st) => callback(st);
      ipcRenderer.on('update-state', listener);
      return () => ipcRenderer.removeListener('update-state', listener);
    },
  },
  /** The background process: is it there, and start it again */
  backend: {
    get: () => ipcRenderer.invoke('backend-get'),
    restart: () => ipcRenderer.invoke('backend-restart'),
    onState: (callback) => {
      const listener = (_, st) => callback(st);
      ipcRenderer.on('backend-state', listener);
      return () => ipcRenderer.removeListener('backend-state', listener);
    },
  },
  /** Base URL of the local FastAPI backend */
  getApiUrl: ()           => ipcRenderer.invoke('api-url'),

  /** Per-launch secret the backend requires on every request */
  getApiToken: ()         => ipcRenderer.invoke('api-token'),

  /** Open a file path with the OS default application */
  openFile: (filePath)    => ipcRenderer.invoke('open-file', filePath),

  /** Reveal a file in Windows Explorer */
  showInFolder: (filePath) => ipcRenderer.invoke('show-item', filePath),

  /** Open a URL in the system browser */
  openExternal: (url)     => ipcRenderer.invoke('open-external', url),

  /** Download the HTML storage report and open it in the browser */
  openReport: ()          => ipcRenderer.invoke('open-report'),

  /** Application version string from package.json */
  getVersion: ()          => ipcRenderer.invoke('app-version'),

  /** Current OS platform */
  platform: process.platform,
});
