/**
 * Electron main process — Adukku (formerly WindowsStorageSense) v3
 *
 * Startup sequence:
 *   1. Show splash window immediately (zero perceived wait)
 *   2. Spawn the PyInstaller-compiled backend (or python in dev)
 *   3. Poll /health until the backend is ready (max ~30 s)
 *   4. Create the main BrowserWindow, show it, close splash
 *   5. Create system-tray icon
 */

const {
  app, BrowserWindow, Tray, Menu, shell, ipcMain,
  nativeImage, dialog, protocol, net,
} = require('electron');
const path    = require('path');
const { pathToFileURL } = require('url');
const { spawn } = require('child_process');
const http    = require('http');
const fs      = require('fs');
const crypto  = require('crypto');

const isDev     = process.env.NODE_ENV === 'development';

// The app was renamed to Adukku. Keep the old data folder (onboarding, reading
// positions, recent files) so the rename does not reset anyone's setup.
app.setPath('userData', path.join(app.getPath('appData'), 'WindowsStorageSense'));
app.setName('Adukku');
const UI_URL    = 'app://viewer/index.html';
const UI_ROOT   = path.join(__dirname, '..', 'dist');

protocol.registerSchemesAsPrivileged([{
  scheme: 'app', privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true, codeCache: true },
}]);
const API_PORT  = 8765;
const API_URL   = `http://127.0.0.1:${API_PORT}`;

let mainWindow   = null;
let splashWindow = null;
let tray         = null;
let pythonProcess = null;
let backendExitInfo = null;
let pendingViewer = null;
let viewerReady = false;

// Random secret for this launch. The backend rejects any request that does
// not carry it, so web pages and other local programs cannot drive the API.
const API_TOKEN = crypto.randomBytes(32).toString('base64url');
const TOKEN_HEADER = 'X-WSS-Token';

// ---------------------------------------------------------------------------
// Resolve paths that differ between dev and packaged exe
// ---------------------------------------------------------------------------

/**
 * In production the electron-builder `extraResources` rule copies the
 * PyInstaller one-directory bundle  (backend/dist/main/)  into the app's
 * resources folder.  The resulting layout on-disk is:
 *
 *   resources/
 *     backend/          ← `from: ../backend/dist/main`  `to: backend`
 *       main.exe        ← PyInstaller entry-point
 *       *.dll / *.pyd   ← bundled C extensions
 *       …
 */
function resolvePythonExe() {
  if (isDev) {
    return process.platform === 'win32' ? 'python' : 'python3';
  }
  return path.join(process.resourcesPath, 'backend', 'main.exe');
}

function resolvePythonArgs() {
  if (isDev) {
    const script = path.join(__dirname, '..', '..', 'backend', 'main.py');
    return [script, '--host', '127.0.0.1', '--port', String(API_PORT)];
  }
  return ['--host', '127.0.0.1', '--port', String(API_PORT)];
}

// ---------------------------------------------------------------------------
// Splash window
// ---------------------------------------------------------------------------

function createSplash() {
  splashWindow = new BrowserWindow({
    width:  380,
    height: 320,
    frame:      false,
    transparent: false,
    resizable:  false,
    alwaysOnTop: true,
    center:     true,
    backgroundColor: '#080f1e',
    skipTaskbar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  splashWindow.loadFile(path.join(__dirname, 'splash.html'));
}

function setSplashProgress(pct, msg) {
  if (!splashWindow || splashWindow.isDestroyed()) return;
  splashWindow.webContents.executeJavaScript(
    `window.postMessage(${JSON.stringify({ pct, msg })}, '*')`,
  ).catch(() => {});
}

function closeSplash() {
  if (splashWindow && !splashWindow.isDestroyed()) {
    splashWindow.close();
    splashWindow = null;
  }
}

// ---------------------------------------------------------------------------
// Python backend
// ---------------------------------------------------------------------------

function startPythonBackend() {
  const exe  = resolvePythonExe();
  const args = resolvePythonArgs();

  if (!isDev && !fs.existsSync(exe)) {
    dialog.showErrorBox(
      'Backend not found',
      `The compiled backend executable was not found.\n\nExpected:\n${exe}\n\n` +
      'Please reinstall the application.',
    );
    app.exit(1);
    return;
  }

  try {
    pythonProcess = spawn(exe, args, {
      stdio: 'pipe',
      windowsHide: true,
      detached: false,
      env: { ...process.env, WSS_API_TOKEN: API_TOKEN },
    });

    pythonProcess.stdout.on('data', (d) => console.log('[backend]', d.toString().trim()));
    pythonProcess.stderr.on('data', (d) => console.error('[backend]', d.toString().trim()));
    pythonProcess.on('exit', (code, signal) => {
      console.log(`[backend] exited — code ${code}, signal ${signal}`);
      backendExitInfo = { code, signal };
      pythonProcess = null;
    });
    pythonProcess.on('error', (err) => {
      console.error('[backend] spawn error:', err);
      dialog.showErrorBox('Backend error', `Failed to start backend:\n${err.message}`);
    });
  } catch (err) {
    console.error('Failed to spawn backend:', err);
  }
}

function stopPythonBackend() {
  if (pythonProcess) {
    try { pythonProcess.kill(); } catch {}
    pythonProcess = null;
  }
}

// ---------------------------------------------------------------------------
// Wait for backend to respond on /health
// ---------------------------------------------------------------------------

function waitForBackend(retries = 40, interval = 750) {
  return new Promise((resolve, reject) => {
    let attempt = 0;
    const retryOrFail = (message) => {
      if (backendExitInfo) {
        reject(new Error(
          `The backend exited during startup (code ${backendExitInfo.code}). ` +
          `See %LOCALAPPDATA%\\WindowsStorageSense\\backend.log for details.`,
        ));
      } else if (attempt < retries) {
        setTimeout(try_, interval);
      } else {
        reject(new Error(message));
      }
    };
    const try_ = () => {
      attempt++;
      const pct = Math.min(85, 10 + attempt * 2);
      setSplashProgress(pct, `Starting backend… (${attempt})`);

      const req = http.get(
        `${API_URL}/health`,
        { headers: { [TOKEN_HEADER]: API_TOKEN } },
        (res) => {
          let body = '';
          res.setEncoding('utf8');
          res.on('data', (chunk) => { body += chunk; });
          res.on('end', () => {
            if (res.statusCode !== 200) {
              retryOrFail(`Backend returned ${res.statusCode}`);
              return;
            }
            let info = {};
            try { info = JSON.parse(body); } catch {}
            if (info.authenticated === true) {
              resolve();
            } else if (attempt >= 4) {
              // Something answers on our port but it is not the backend we
              // started (e.g. a copy left running by a crashed session).
              reject(new Error(
                `Port ${API_PORT} is in use by another program. ` +
                'Close other copies of Adukku (check Task Manager for main.exe) and try again.',
              ));
            } else {
              retryOrFail('Backend did not authenticate');
            }
          });
        },
      );
      req.on('error', () => retryOrFail('Backend did not start in time'));
      req.setTimeout(3000, () => req.destroy());
    };
    try_();
  });
}

// ---------------------------------------------------------------------------
// Main window
// ---------------------------------------------------------------------------

function createMainWindow() {
  mainWindow = new BrowserWindow({
    // Default window dimensions: 1366×820 matches common laptop screens (1366×768+).
    // minWidth/minHeight: smallest usable size where all sidebar items remain visible.
    width:     1366,
    height:    820,
    minWidth:  1024,
    minHeight: 680,
    title: 'Adukku',
    backgroundColor: '#0f172a',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      // Allow local file: loads and the local API
      webSecurity: true,
    },
    show: false,
    titleBarStyle: 'hidden',
    titleBarOverlay: {
      color:       '#080f1e',
      symbolColor: '#94a3b8',
      height:      32,
    },
    icon: resolveIcon(),
  });

  if (isDev) {
    mainWindow.loadURL('http://localhost:3000');
    mainWindow.webContents.openDevTools({ mode: 'detach' });
  } else {
    mainWindow.loadURL(UI_URL);
  }

  mainWindow.once('ready-to-show', () => {
    setSplashProgress(100, 'Ready!');
    setTimeout(() => {
      closeSplash();
      mainWindow.show();
      mainWindow.focus();
    }, 300);
  });

  mainWindow.on('close', (e) => {
    // Minimize to tray instead of quitting
    if (!app.isQuiting) {
      e.preventDefault();
      mainWindow.hide();
    }
  });

  mainWindow.webContents.on('did-start-loading', () => { viewerReady = false; });
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    // Open web links in the system browser; nothing else.
    if (isWebUrl(url)) shell.openExternal(url);
    return { action: 'deny' };
  });

  // The UI is a single page: never navigate the app window anywhere else.
  mainWindow.webContents.on('will-navigate', (e, url) => {
    if (!isAppUrl(url)) e.preventDefault();
  });
}

// ---------------------------------------------------------------------------
// Tray icon
// ---------------------------------------------------------------------------

function resolveIcon() {
  const candidates = [
    path.join(__dirname, '..', 'public', 'icon.ico'),
    path.join(__dirname, '..', 'public', 'icon.png'),
    path.join(process.resourcesPath || '', 'icon.ico'),
  ];
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }
  return undefined;
}

function createTray() {
  const trayIconPath = (() => {
    const candidates = [
      path.join(__dirname, '..', 'public', 'tray-icon.png'),
      path.join(process.resourcesPath || '', 'tray-icon.png'),
    ];
    for (const p of candidates) if (fs.existsSync(p)) return p;
    return null;
  })();

  const icon = trayIconPath
    ? nativeImage.createFromPath(trayIconPath).resize({ width: 16, height: 16 })
    : nativeImage.createEmpty();

  tray = new Tray(icon);
  tray.setToolTip('Adukku — your PC, neatly arranged');

  const menu = Menu.buildFromTemplate([
    {
      label: 'Open Adukku',
      click: () => { mainWindow.show(); mainWindow.focus(); },
    },
    { type: 'separator' },
    {
      label: 'Quit',
      click: () => {
        app.isQuiting = true;
        app.quit();
      },
    },
  ]);

  tray.setContextMenu(menu);
  tray.on('double-click', () => { mainWindow.show(); mainWindow.focus(); });
}

// ---------------------------------------------------------------------------
// IPC handlers
// ---------------------------------------------------------------------------

function isWebUrl(url) {
  try {
    const { protocol } = new URL(url);
    return protocol === 'https:' || protocol === 'http:';
  } catch {
    return false;
  }
}

function isAppUrl(url) {
  try {
    const target = new URL(url);
    if (isDev) return target.origin === 'http://localhost:3000';
    target.hash = '';
    return target.href === UI_URL;
  } catch {
    return false;
  }
}

function fromAppWindow(event) {
  return Boolean(mainWindow) && event.sender === mainWindow.webContents
    && isAppUrl(event.senderFrame?.url || '');
}

// Folders (and "--files", used by the optional Win+E setting) open in the
// Files page; files open in the viewer.
let pendingFolder = null;
const sendFolder = (folder) => {
  if (viewerReady && mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('folder-open', folder);
  } else {
    pendingFolder = folder;
  }
};

const adjustViewerQueue = (args, cwd) => {
  const candidates = args.slice(isDev || !app.isPackaged ? 2 : 1);
  if (candidates.includes('--files')) sendFolder('');
  for (const arg of candidates) {
    if (arg.startsWith('-')) continue;
    const filename = path.resolve(cwd, arg);
    try {
      if (fs.statSync(filename).isDirectory()) { sendFolder(filename); break; }
      if (!fs.statSync(filename).isFile()) continue;
    } catch { continue; }
    pendingViewer = filename;
    if (viewerReady && mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('viewer-open', filename);
      pendingViewer = null;
    }
    break;
  }
};
ipcMain.handle('folder-pending', (event) => {
  if (!fromAppWindow(event)) return null;
  viewerReady = true;
  const folder = pendingFolder;
  pendingFolder = null;
  return folder;
});

// Real Windows file drag (into File Explorer, mail, chat apps, or back into Adukku).
const DRAG_FALLBACK_ICON = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAYAAAAf8/9hAAAAHElEQVQ4T2NkYGD4z0AEYBzVMKoBQ0MDAwMDAwAAiAABNGs6zQAAAABJRU5ErkJggg==';
let dragIcon = null;
ipcMain.on('start-drag', (event, files) => {
  if (!fromAppWindow(event) || !Array.isArray(files)) return;
  const list = files.filter((f) => typeof f === 'string' && path.isAbsolute(f) && fs.existsSync(f)).slice(0, 1000);
  if (!list.length) return;
  if (!dragIcon) {
    const png = [path.join(__dirname, '..', 'public', 'tray-icon.png'), path.join(process.resourcesPath || '', 'tray-icon.png')]
      .find((p) => fs.existsSync(p));
    dragIcon = png ? nativeImage.createFromPath(png).resize({ width: 32, height: 32 }) : nativeImage.createEmpty();
    if (dragIcon.isEmpty()) dragIcon = nativeImage.createFromDataURL(DRAG_FALLBACK_ICON);
  }
  event.sender.startDrag({ file: list[0], files: list, icon: dragIcon });
});

// Optional: open Adukku's Files page when Win+E is pressed. This is the
// per-user override File Explorer itself reads; turning it off removes it.
const WIN_E_CLSID = 'HKCU\\Software\\Classes\\CLSID\\{52205fd8-5dfb-447d-801a-d0b52f2e83e1}';
const WIN_E_KEY = WIN_E_CLSID + '\\shell\\opennewwindow\\command';
const reg = (args) => new Promise((resolve) => {
  const child = spawn('reg.exe', args, { windowsHide: true });
  let out = '';
  child.stdout.on('data', (d) => { out += d; });
  child.on('close', (code) => resolve({ code, out }));
  child.on('error', () => resolve({ code: -1, out: '' }));
});
const winEUnavailable = () => {
  if (process.platform !== 'win32') return 'Only on Windows';
  if (!app.isPackaged) return 'Only in the installed app';
  if (process.windowsStore) return 'Not available in the Microsoft Store version';
  return null;
};
ipcMain.handle('win-e-get', async (event) => {
  if (!fromAppWindow(event)) return null;
  const unavailable = winEUnavailable();
  if (unavailable) return { enabled: false, available: false, reason: unavailable };
  const { code, out } = await reg(['query', WIN_E_KEY, '/ve']);
  return { enabled: code === 0 && out.toLowerCase().includes(process.execPath.toLowerCase()), available: true };
});
ipcMain.handle('win-e-set', async (event, enabled) => {
  if (!fromAppWindow(event) || winEUnavailable()) return false;
  if (enabled) {
    const a = await reg(['add', WIN_E_KEY, '/ve', '/d', `"${process.execPath}" --files`, '/f']);
    const b = await reg(['add', WIN_E_KEY, '/v', 'DelegateExecute', '/d', '', '/f']);
    return a.code === 0 && b.code === 0;
  }
  const { out } = await reg(['query', WIN_E_CLSID, '/s']);
  const keys = out.split(/\r?\n/).filter((l) => l.startsWith('HKEY_')).map((l) => l.trim().toLowerCase());
  const ours = keys.every((k) => /\{52205fd8-5dfb-447d-801a-d0b52f2e83e1\}(\\shell(\\opennewwindow(\\command)?)?)?$/.test(k));
  const target = ours ? WIN_E_CLSID : WIN_E_CLSID + '\\shell\\opennewwindow';
  const { code } = await reg(['delete', target, '/f']);
  return code === 0;
});

ipcMain.handle('viewer-pending', (event) => {
  if (!fromAppWindow(event)) return null;
  viewerReady = true;
  const filename = pendingViewer;
  pendingViewer = null;
  return filename;
});
async function chooseViewerPath(event, properties) {
  if (!fromAppWindow(event)) return null;
  const result = await dialog.showOpenDialog(mainWindow, { properties });
  return result.canceled ? null : result.filePaths[0];
}
ipcMain.handle('viewer-pick-file', (event) => chooseViewerPath(event, ['openFile']));
ipcMain.handle('viewer-pick-folder', (event) => chooseViewerPath(event, ['openDirectory', 'createDirectory']));
ipcMain.handle('viewer-save-archive', async (event, format) => {
  if (!fromAppWindow(event) || !['zip', '7z', 'tar'].includes(format)) return null;
  const result = await dialog.showSaveDialog(mainWindow, {
    defaultPath: 'Archive.' + format,
    filters: [{ name: format.toUpperCase(), extensions: [format] }],
  });
  return result.canceled ? null : result.filePath;
});

ipcMain.handle('api-url',        ()         => API_URL);
ipcMain.handle('api-token',      (event)    => (fromAppWindow(event) ? API_TOKEN : null));
// Opening a file with its usual app. Only Adukku's own window may ask, and
// never for programs or scripts (those would run, not open).
const RUNNABLE = /\.(exe|com|bat|cmd|msi|msp|ps1|psm1|vbs|vbe|js|jse|wsf|wsh|scr|pif|cpl|hta|reg|lnk|url|jar|appref-ms|msc|scf|inf|application|gadget)$/i;
ipcMain.handle('open-file', (event, p) => {
  if (!fromAppWindow(event)) return 'Not allowed';
  const target = String(p || '');
  if (!path.isAbsolute(target) || RUNNABLE.test(target)) return 'Adukku does not start programs or scripts';
  return shell.openPath(target);
});
ipcMain.handle('show-item', (event, p) => (fromAppWindow(event) ? shell.showItemInFolder(String(p)) : null));
ipcMain.handle('open-external',  (_, url)   => {
  if (!isWebUrl(url)) throw new Error('Only http(s) links can be opened');
  return shell.openExternal(url);
});
ipcMain.handle('app-version',    ()         => app.getVersion());

// ── Download report HTML to a temp file and open in browser ────────────────
ipcMain.handle('open-report', async () => {
  const os   = require('os');
  const http_ = require('http');
  const dest  = path.join(os.tmpdir(), 'storage-sense-report.html');

  return new Promise((resolve, reject) => {
    const file = fs.createWriteStream(dest);
    http_.get(`${API_URL}/report/export`, { headers: { [TOKEN_HEADER]: API_TOKEN } }, (res) => {
      if (res.statusCode !== 200) {
        res.resume();
        file.close();
        reject(new Error(`Report export failed (${res.statusCode})`));
        return;
      }
      res.pipe(file);
      file.on('finish', () => {
        file.close();
        shell.openPath(dest);
        resolve(dest);
      });
    }).on('error', reject);
  });
});

// ---------------------------------------------------------------------------
// App lifecycle
// ---------------------------------------------------------------------------

app.whenReady().then(async () => {
  if (!gotLock) return;
  require('./updater').setup({ getWindow: () => mainWindow, trusted: fromAppWindow });
  protocol.handle('app', (request) => {
    try {
      const url = new URL(request.url);
      if (url.hostname !== 'viewer' || !['GET', 'HEAD'].includes(request.method)) return new Response(null, { status: 404 });
      const filename = path.resolve(UI_ROOT, '.' + decodeURIComponent(url.pathname));
      const relative = path.relative(UI_ROOT, filename);
      if (!relative || relative.startsWith('..') || path.isAbsolute(relative) || !fs.statSync(filename).isFile()) {
        return new Response(null, { status: 404 });
      }
      return net.fetch(pathToFileURL(filename).href, { method: request.method });
    } catch {
      return new Response(null, { status: 404 });
    }
  });
  // Show splash immediately so users see feedback right away
  createSplash();
  setSplashProgress(5, 'Initialising…');

  // Start backend
  setSplashProgress(10, 'Starting backend…');
  startPythonBackend();

  // Wait until healthy
  try {
    await waitForBackend();
  } catch (err) {
    closeSplash();
    const choice = dialog.showMessageBoxSync({
      type:    'error',
      title:   'Adukku — Startup Error',
      message: 'The backend failed to start.',
      detail:  `${err.message}\n\nPlease restart the application. If the problem persists, reinstall Adukku.`,
      buttons: ['Restart', 'Quit'],
    });
    if (choice === 0) {
      app.relaunch();
    }
    app.exit(1);
    return;
  }

  setSplashProgress(90, 'Loading interface…');
  createMainWindow();
  createTray();
});

// Asking the local backend something (with this launch's token), quickly.
function apiCall(method, route) {
  return new Promise((resolve) => {
    const req = http.request(`${API_URL}${route}`, { method, timeout: 2000, headers: { [TOKEN_HEADER]: API_TOKEN } }, (res) => {
      let body = '';
      res.on('data', (c) => { body += c; });
      res.on('end', () => { try { resolve(JSON.parse(body)); } catch { resolve(null); } });
    });
    req.on('error', () => resolve(null));
    req.on('timeout', () => { req.destroy(); resolve(null); });
    req.end();
  });
}

async function busyWork() {
  const [org, tr] = await Promise.all([apiCall('GET', '/organiser/status'), apiCall('GET', '/explorer/transfers')]);
  const transfers = (tr?.jobs || []).filter((j) => ['preparing', 'running', 'paused'].includes(j.state));
  return { organising: Boolean(org?.running), transfers };
}

// Quitting while files are being moved: ask, then stop safely (after the
// current file) instead of killing the backend in the middle of a move.
let quitReady = false;
app.on('before-quit', (event) => {
  app.isQuiting = true;
  if (quitReady || !pythonProcess) { stopPythonBackend(); return; }
  event.preventDefault();
  (async () => {
    const busy = await busyWork();
    if (busy.organising || busy.transfers.length) {
      const n = busy.transfers.length;
      const what = busy.organising ? 'Organise my PC is still moving files'
        : `${n} copy or move${n === 1 ? ' is' : 'es are'} still running`;
      const { response } = await dialog.showMessageBox({
        type: 'warning', buttons: ['Keep Adukku open', 'Stop safely and quit'], defaultId: 0, cancelId: 0,
        title: 'Adukku', message: what + '.',
        detail: 'If you quit, Adukku first stops after the current file, so nothing is left half-moved. '
          + 'What was already done can be undone later.',
      });
      if (response === 0) { app.isQuiting = false; return; }
      await apiCall('POST', '/organiser/cancel');
      for (const j of busy.transfers) await apiCall('POST', `/explorer/transfer/${j.id}/cancel`);
      for (let i = 0; i < 60; i += 1) {
        const b = await busyWork();
        if (!b.organising && !b.transfers.length) break;
        await new Promise((r) => setTimeout(r, 500));
      }
    }
    quitReady = true;
    stopPythonBackend();
    app.quit();
  })();
});

app.on('window-all-closed', () => {
  // On Windows/Linux keep running in tray; on macOS, quit
  if (process.platform === 'darwin') app.quit();
});

// Prevent multiple instances
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  adjustViewerQueue(process.argv, process.cwd());
  app.on('second-instance', (_event, argv, cwd) => {
    adjustViewerQueue(argv, cwd);
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();
    }
  });
}
