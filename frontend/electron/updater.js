/**
 * Automatic updates from the project's GitHub Releases (electron-updater).
 *
 * - On by default; can be turned off in Settings.
 * - Checks at most once a day (and when asked), downloads in the background,
 *   then asks: "Restart now" or install the next time Adukku quits.
 * - The check is the only connection Adukku makes by itself. It sends nothing
 *   about your files: it downloads a small "latest.yml" from GitHub and, when
 *   there is a newer version, the installer (checked against its SHA-512).
 * - Off in development, in the portable build and in the Microsoft Store
 *   version (the Store updates it).
 */
const { app, ipcMain } = require('electron');
const path = require('path');
const fs = require('fs');

const DAY = 24 * 60 * 60 * 1000;
let updater = null;
let windowRef = () => null;
let isTrusted = () => false;
const state = { status: 'idle', version: null, percent: 0, error: null, checkedAt: null };

const settingsFile = () => path.join(app.getPath('userData'), 'updates.json');
function readSettings() {
  try { return { auto: true, lastCheck: 0, ...JSON.parse(fs.readFileSync(settingsFile(), 'utf8')) }; } catch { return { auto: true, lastCheck: 0 }; }
}
function writeSettings(patch) {
  const next = { ...readSettings(), ...patch };
  try { fs.writeFileSync(settingsFile(), JSON.stringify(next)); } catch { /* read-only profile */ }
  return next;
}

function unavailableReason() {
  if (!app.isPackaged) return 'Updates work in the installed app.';
  if (process.platform !== 'win32') return 'Updates are for the Windows app.';
  if (process.windowsStore) return 'The Microsoft Store keeps this version up to date.';
  if (process.env.PORTABLE_EXECUTABLE_DIR) return 'The portable version does not update itself.';
  return null;
}

function publish() {
  const win = windowRef();
  if (win && !win.isDestroyed()) win.webContents.send('update-state', snapshot());
}

function snapshot() {
  const s = readSettings();
  return { ...state, auto: s.auto, current: app.getVersion(), unavailable: unavailableReason() };
}

function set(patch) {
  Object.assign(state, patch);
  publish();
}

function load() {
  if (updater || unavailableReason()) return updater;
  ({ autoUpdater: updater } = require('electron-updater'));
  updater.autoDownload = true;
  updater.autoInstallOnAppQuit = true;
  updater.allowPrerelease = false;
  updater.on('checking-for-update', () => set({ status: 'checking', error: null }));
  updater.on('update-available', (info) => set({ status: 'downloading', version: info.version, percent: 0 }));
  updater.on('update-not-available', () => set({ status: 'none', checkedAt: Date.now() }));
  updater.on('download-progress', (p) => set({ status: 'downloading', percent: Math.round(p.percent || 0) }));
  updater.on('update-downloaded', (info) => set({ status: 'ready', version: info.version, percent: 100 }));
  updater.on('error', (err) => set({ status: 'error', error: friendly(err) }));
  return updater;
}

function friendly(err) {
  const msg = String(err?.message || err || '');
  if (/ENOTFOUND|ETIMEDOUT|ECONNRESET|net::|getaddrinfo/i.test(msg)) return 'No internet connection. Adukku will try again later.';
  if (/404|latest\.yml/i.test(msg)) return 'No published version was found yet.';
  return 'Could not check for updates right now.';
}

async function check() {
  const u = load();
  if (!u) return snapshot();
  writeSettings({ lastCheck: Date.now() });
  try {
    await u.checkForUpdates();
  } catch (err) {
    set({ status: 'error', error: friendly(err) });
  }
  return snapshot();
}

function setup({ getWindow, trusted, mayQuit = async () => true }) {
  windowRef = getWindow;
  isTrusted = trusted;

  ipcMain.handle('update-get', (e) => (isTrusted(e) ? snapshot() : null));
  ipcMain.handle('update-check', (e) => (isTrusted(e) ? check() : null));
  ipcMain.handle('update-install', async (e) => {
    if (!isTrusted(e) || state.status !== 'ready' || !updater) return false;
    if (!(await mayQuit())) return false;       // a copy or move is still going
    setImmediate(() => updater.quitAndInstall(false, true));
    return true;
  });
  ipcMain.handle('update-set-auto', (e, auto) => {
    if (!isTrusted(e)) return null;
    writeSettings({ auto: Boolean(auto) });
    publish();
    return snapshot();
  });

  // Daily check while the app runs (it usually lives in the tray).
  const tick = () => {
    const s = readSettings();
    if (s.auto && !unavailableReason() && Date.now() - (s.lastCheck || 0) > DAY && state.status !== 'downloading' && state.status !== 'ready') check();
  };
  setTimeout(tick, 60 * 1000);
  setInterval(tick, 60 * 60 * 1000).unref?.();
}

module.exports = { setup };
