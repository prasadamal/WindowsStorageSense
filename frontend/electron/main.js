/**
 * Electron main process — Adukku (formerly WindowsStorageSense) v3
 *
 * Startup sequence:
 *   1. Show splash window immediately (zero perceived wait)
 *   2. Spawn the PyInstaller-compiled backend (or python in dev)
 *   3. Poll /health until the backend is ready (max ~30 s)
 *   4. Create the main BrowserWindow, show it, close splash
 *   5. Create system-tray icon
 *
 * This process draws the window frame and passes on every click, so it must
 * never wait: it does not look at the person's files itself (a drive that has
 * gone away would hold it for a minute) but asks the backend, with a time
 * limit. keeper.js restarts the backend when it crashes or hangs.
 */

const {
  app, BrowserWindow, Tray, Menu, shell, ipcMain,
  nativeImage, dialog, protocol, net, powerMonitor,
} = require('electron');
const path    = require('path');
const { pathToFileURL } = require('url');
const { spawn } = require('child_process');
const http    = require('http');
const fs      = require('fs');
const crypto  = require('crypto');
const { createKeeper } = require('./keeper');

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
// Chromium allows six connections per address. Six pictures or films that wait
// for a slow drive must not keep the rest of the window waiting too.
app.commandLine.appendSwitch('ignore-connections-limit', '127.0.0.1');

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

  backendExitInfo = null;
  try {
    const child = spawn(exe, args, {
      stdio: 'pipe',
      windowsHide: true,
      detached: false,
      env: { ...process.env, WSS_API_TOKEN: API_TOKEN },
    });

    pythonProcess = child;
    child.stdout.on('data', (d) => console.log('[backend]', d.toString().trim()));
    child.stderr.on('data', (d) => console.error('[backend]', d.toString().trim()));
    child.on('exit', (code, signal) => {
      console.log(`[backend] exited — code ${code}, signal ${signal}`);
      if (pythonProcess !== child) return;      // one we ended ourselves
      backendExitInfo = { code, signal };
      pythonProcess = null;
      keeper.ended();
    });
    child.on('error', (err) => {
      console.error('[backend] spawn error:', err);
      backendExitInfo = { code: err.message, signal: null };
      if (!mainWindow) dialog.showErrorBox('Backend error', `Failed to start backend:\n${err.message}`);
    });
  } catch (err) {
    console.error('Failed to spawn backend:', err);
    backendExitInfo = { code: err.message, signal: null };
  }
}

function stopPythonBackend() {
  if (pythonProcess) {
    try { pythonProcess.kill(); } catch {}
    pythonProcess = null;
  }
}

/** End the backend and wait (briefly) until it is gone, so its port is free. */
function endPythonBackend() {
  const child = pythonProcess;
  pythonProcess = null;
  if (!child || child.exitCode !== null) return Promise.resolve();
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, 5000);
    child.once('exit', () => { clearTimeout(timer); resolve(); });
    try { child.kill(); } catch { resolve(); }
  });
}

/** One request to the backend that always ends: the answer, or null. */
function askBackend(route, { body = null, limit = 2000 } = {}) {
  return new Promise((resolve) => {
    const data = body === null ? null : JSON.stringify(body);
    const headers = { [TOKEN_HEADER]: API_TOKEN };
    if (data !== null) { headers['Content-Type'] = 'application/json'; headers['Content-Length'] = Buffer.byteLength(data); }
    const req = http.request(API_URL + route, { method: data === null ? 'GET' : 'POST', headers, agent: false }, (res) => {
      let text = '';
      res.setEncoding('utf8');
      res.on('data', (chunk) => { text += chunk; });
      res.on('end', () => {
        clearTimeout(timer);
        try { resolve(res.statusCode === 200 ? JSON.parse(text) : null); } catch { resolve(null); }
      });
    });
    const timer = setTimeout(() => { req.destroy(); resolve(null); }, limit);
    req.on('error', () => { clearTimeout(timer); resolve(null); });
    req.end(data ?? undefined);
  });
}

const keeper = createKeeper({
  start: startPythonBackend,
  ready: () => waitForBackend(),
  ask: async (limit) => (await askBackend('/health', { limit }))?.authenticated === true,
  end: endPythonBackend,
  tell: (state) => {
    console.log('[keeper]', state.status, state.why || '');
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('backend-state', state);
  },
});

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
  keepWindowAlive(mainWindow);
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

/**
 * The page is a process of its own. If it crashes it is loaded again; if it
 * stops answering, the person is asked. The backend, and any copy or move it is
 * doing, is not affected by either.
 */
function keepWindowAlive(win) {
  let asking = null;
  let reloading = false;
  let crashes = [];
  const reload = () => {
    reloading = true;           // loaded again once the hung page is really gone, below:
    win.webContents.forcefullyCrashRenderer(); // a reload asked for before that is lost
  };
  win.on('unresponsive', async () => {
    if (asking || app.isQuiting) return;
    asking = new AbortController();
    try {
      const { response } = await dialog.showMessageBox(win, {
        type: 'warning',
        title: 'Adukku',
        message: "Adukku's window stopped answering.",
        detail: 'Reloading it takes a few seconds. Copying and moving files goes on in the background and is not affected.',
        buttons: ['Reload the window', 'Wait'],
        defaultId: 0,
        cancelId: 1,
        noLink: true,
        signal: asking.signal,
      });
      if (response === 0 && !asking.signal.aborted && !win.isDestroyed()) reload();
    } finally { asking = null; }
  });
  win.on('responsive', () => asking?.abort());
  win.webContents.on('render-process-gone', (_event, details) => {
    console.error('[window] page process gone:', details.reason);
    if (app.isQuiting || win.isDestroyed()) return;
    if (reloading) { reloading = false; win.webContents.reload(); return; }
    if (details.reason === 'clean-exit') return;
    crashes = [...crashes.filter((t) => Date.now() - t < 60_000), Date.now()];
    if (crashes.length <= 3) { win.webContents.reload(); return; }
    dialog.showMessageBox(win, {
      type: 'error', title: 'Adukku', message: "Adukku's window keeps closing.",
      detail: 'Your files are not affected. Try again, or restart the PC if it goes on.', buttons: ['Try again', 'Quit'], noLink: true,
    }).then(({ response }) => {
      crashes = [];
      if (response === 0) win.webContents.reload(); else quit();
    });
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
      click: () => quit(),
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

const openPaths = async (names) => {
  if (!names.length) return;
  // The backend looks, not this process. When it cannot tell in time (a drive
  // that is not answering), guess from the name: the page then shows the wait.
  const what = (await askBackend('/explorer/what', { body: { paths: names }, limit: 3000 }))?.what
    || names.map((n) => (path.extname(n) ? 'file' : 'folder'));
  const i = what.findIndex(Boolean);
  if (i < 0) return;
  if (what[i] === 'folder') { sendFolder(names[i]); return; }
  pendingViewer = names[i];
  if (viewerReady && mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('viewer-open', pendingViewer);
    pendingViewer = null;
  }
};

let startPaths = [];     // from the command line, looked at once the backend is up
const adjustViewerQueue = (args, cwd) => {
  const candidates = args.slice(isDev || !app.isPackaged ? 2 : 1);
  if (candidates.includes('--files')) sendFolder('');
  const names = candidates.filter((a) => !a.startsWith('-')).map((a) => path.resolve(cwd, a));
  if (mainWindow) openPaths(names); else startPaths = names;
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
ipcMain.on('start-drag', async (event, files) => {
  if (!fromAppWindow(event) || !Array.isArray(files)) return;
  const names = files.filter((f) => typeof f === 'string' && path.isAbsolute(f)).slice(0, 1000);
  // Windows looks at the files when a drag starts, in this process. So ask first
  // whether they are there, and start no drag from a drive that is not answering.
  const what = (await askBackend('/explorer/what', { body: { paths: names }, limit: 1500 }))?.what;
  const list = what ? names.filter((_, i) => what[i]) : [];
  if (!list.length || event.sender.isDestroyed()) return;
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
ipcMain.handle('backend-get',     (event)   => (fromAppWindow(event) ? keeper.state : null));
ipcMain.handle('backend-restart', (event)   => { if (fromAppWindow(event)) keeper.restartNow(); });

// ── Download report HTML to a temp file and open in browser ────────────────
ipcMain.handle('open-report', async () => {
  const os   = require('os');
  const http_ = require('http');
  const dest  = path.join(os.tmpdir(), 'storage-sense-report.html');

  return new Promise((resolve, reject) => {
    const file = fs.createWriteStream(dest);
    file.on('error', reject);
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
  require('./updater').setup({ getWindow: () => mainWindow, trusted: fromAppWindow, mayQuit });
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
  openPaths(startPaths);
  keeper.watch();
  powerMonitor.on('resume', () => keeper.woke());
});

/**
 * Quitting ends the backend, and with it a copy or move that is still going.
 * Ask first when there is one, then let it stop after the file it is at.
 * Never waits long: not for the backend, and not for a drive that is stuck.
 */
let quitAgreed = false;
let quitAsking = false;
async function busyWork() {
  const now = pythonProcess ? await askBackend('/work', { limit: 1500 }) : null;
  return [...(now?.changing || []).map((w) => w.label), ...(now?.jobs || [])];
}
async function stopWork(seconds = 30) {
  await askBackend('/work/stop-all', { body: {}, limit: 3000 });
  for (let i = 0; i < seconds * 2 && (await busyWork()).length; i += 1) await new Promise((r) => setTimeout(r, 500));
}
async function mayQuit() {
  if (quitAgreed) return true;
  if (quitAsking) return false;
  quitAsking = true;
  try {
    const going = await busyWork();
    if (going.length) {
      const { response } = await dialog.showMessageBox({
        type: 'question',
        title: 'Adukku',
        message: 'Adukku is still busy with your files.',
        detail: `${[...new Set(going)].slice(0, 5).join('\n')}\n\nIf you quit, Adukku first stops after the file it is at. What is finished stays and the rest is not done.`,
        buttons: ['Keep going', 'Stop and quit'],
        defaultId: 0,
        cancelId: 0,
        noLink: true,
      });
      if (response === 0) return false;
      await stopWork();
    }
    quitAgreed = true;
    return true;
  } finally { quitAsking = false; }
}
async function quit() {
  if (!(await mayQuit())) return;
  app.isQuiting = true;
  app.quit();
}

app.on('before-quit', (event) => {
  if (!quitAgreed && mainWindow) {
    event.preventDefault();
    quit();
    return;
  }
  app.isQuiting = true;
  keeper.stop();
  stopPythonBackend();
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
