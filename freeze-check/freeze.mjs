// Drives the installed Adukku through things that can make it hang.
// node freeze.mjs <old|new> <Adukku.exe> <net|proc|disk|busy>
import { spawn, execFileSync, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { connect, sleep } from './cdp.mjs';

const [version, exe, group] = process.argv.slice(2);
const FLAG = process.env.FLAG, SHARE = process.env.SHARE, here = import.meta.dirname, root = path.dirname(exe);
const API = 'http://127.0.0.1:8765';
const say = (what, data) => console.log('RESULT ' + JSON.stringify({ version, what, ...data }));
const note = (...a) => console.log(new Date().toISOString().slice(11, 19), ...a);
const within = (promise, ms, otherwise = null) => Promise.race([promise, sleep(ms).then(() => otherwise)]);
const py = (code, ...args) => spawnSync('python', ['-c', code, ...args], { encoding: 'utf8' }).stdout.trim();
const ps = (...args) => spawnSync('pwsh', ['-NoProfile', '-File', path.join(here, 'win.ps1'), ...args], { encoding: 'utf8' }).stdout.trim();
const freeze = (on) => (on ? fs.writeFileSync(FLAG, '') : fs.rmSync(FLAG, { force: true }));
const backendPid = () => py("import psutil,sys\nr=sys.argv[1].lower()\nprint(' '.join(str(p.pid) for p in psutil.process_iter(['name','exe']) if p.info['name']=='main.exe' and (p.info['exe'] or '').lower().startswith(r)))", root);

let app, p, token;
async function start(folder = 'C:\\files\\small') {
  fs.rmSync(path.join(process.env.APPDATA, 'WindowsStorageSense'), { recursive: true, force: true });
  const data = fs.mkdtempSync(path.join(process.env.RUNNER_TEMP, 'data-'));
  app = spawn(exe, ['--remote-debugging-port=9333'], { env: { ...process.env, APP_DATA_DIR: data }, stdio: 'ignore' });
  p = await connect('app://viewer'); await sleep(1500);
  await p.run((q) => { localStorage.setItem('onboarding_complete', 'true');
    localStorage.setItem('adukku.files.tabs', JSON.stringify([{ id: 't', path: q }])); localStorage.setItem('adukku.files.active', '"t"'); }, folder);
  await p.send('Page.reload'); await sleep(2500);
  await p.run(() => { location.hash = '#/explorer'; }); await sleep(800);
  await helpers();
  token = await p.run(() => window.electron.getApiToken());
  if ((await shows(folder, 30000)) === null) throw new Error('first folder never showed: ' + (await p.run(() => location.href + ' ' + document.body.innerText.slice(0, 150))));
}
async function helpers() {
  await p.run(() => {
    window.go = async (to) => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'l', ctrlKey: true, bubbles: true }));
      let box; for (let i = 0; i < 40 && !box; i++) { await new Promise((r) => setTimeout(r, 25)); box = document.querySelector('[aria-label="Folder path"]'); }
      if (!box) return false;
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(box, to);
      box.dispatchEvent(new Event('input', { bubbles: true })); await new Promise((r) => setTimeout(r, 30));
      box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); return true;
    };
    window.showing = (f) => { const r = document.querySelector('[data-path]')?.dataset.path || ''; return r.slice(0, r.lastIndexOf('\\')) === f; };
  });
}
async function shows(folder, cap) {   // ms until a row of that folder is on the screen, null when it never came
  const t = Date.now();
  while (Date.now() - t < cap) { if (await within(p.run((f) => window.showing(f), folder).catch(() => false), 2000, false)) return Date.now() - t; await sleep(40); }
  return null;
}
const text = async () => ((await within(p.run(() => [...document.querySelectorAll('[role=status],[role=alert]')].map((e) => e.innerText.replace(/\s+/g, ' ').trim()).filter(Boolean)), 3000)) || []);
async function shot(name) {
  const r = await within(p.send('Page.captureScreenshot', { format: 'jpeg', quality: 45 }), 5000);
  if (r?.result?.data) console.log(`PIC ${version}-${name} ${r.result.data}`);
}
async function ask(route, { body, cap = 60000, work = false } = {}) {
  const t = Date.now();
  try {
    const r = await fetch(API + route, { method: body ? 'POST' : 'GET', signal: AbortSignal.timeout(cap),
      headers: { 'X-WSS-Token': token, 'Content-Type': 'application/json', ...(work ? { 'X-Adukku-Work': '1' } : {}) }, body: body && JSON.stringify(body) });
    let data = await r.json().catch(() => null);
    return { ms: Date.now() - t, status: r.status, data };
  } catch (e) { return { ms: Date.now() - t, status: 0, data: String(e.name) }; }
}
const list = (f, o) => ask('/explorer/list?path=' + encodeURIComponent(f), o);
function sample(fn, every = 250) {   // longest time one answer took while this runs
  let worst = 0, on = true, since = 0, all = [];
  const loop = (async () => { while (on) { since = Date.now(); await fn(); const d = Date.now() - since; all.push(d); worst = Math.max(worst, d); since = 0; await sleep(every); } })();
  return { stop: () => { on = false; if (since) worst = Math.max(worst, Date.now() - since); all.sort((a, b) => a - b); return { worstMs: worst, medianMs: all[all.length >> 1] ?? null, answers: all.length }; }, loop };
}
async function stop() {
  freeze(false);
  try { p?.close(); } catch { /* gone */ }
  if (app) spawnSync('taskkill', ['/PID', String(app.pid), '/T', '/F']);
  for (const id of backendPid().split(' ').filter(Boolean)) spawnSync('taskkill', ['/PID', id, '/F']);
  app = null; await sleep(2500);
}
async function shareBack() { for (let i = 0; i < 40; i++) { if (py("import os;print(len(os.listdir('Z:\\\\')))").match(/^\d/)) return true; await sleep(1500); } return false; }
async function step(name, fn, folder) {
  note('---', name);
  try { await start(folder); await fn(); } catch (e) { say(name, { problem: String(e).slice(0, 300) }); try { await shot('problem-' + name.replace(/\W+/g, '-')); } catch { /* */ } }
  await stop();
}
const HOME = 'C:\\files\\small';

if (group === 'net') {
  for (let i = 1; i <= 60; i++) { fs.mkdirSync(`${SHARE}\\d${i}`, { recursive: true }); fs.writeFileSync(`${SHARE}\\d${i}\\inside.txt`, 'x'); }
  fs.writeFileSync(`${SHARE}\\video\\clip.mp4`, Buffer.alloc(3e6));
  await step('8 clicks on a drive that went dead, then a folder on C', async () => {
    say('the network drive shows its folder while it works', { ms: (await p.run((f) => window.go(f), 'Z:\\d50'), await shows('Z:\\d50', 20000)) });
    await p.run((f) => window.go(f), HOME); await shows(HOME, 10000);
    note('psutil', py("import psutil;print([x[:3] for x in psutil.disk_partitions(all=False)], [x[:3] for x in psutil.disk_partitions(all=True)])"));
    freeze(true); await sleep(300);
    const health = sample(() => ask('/health', { cap: 120000 }));
    for (let i = 1; i <= 8; i++) { await p.run((f) => window.go(f), `Z:\\d${i}`); await sleep(400); }
    await sleep(3500);
    const said = await text(); await shot('dead-drive');
    await p.run((f) => window.go(f), 'C:\\files\\other');
    const ms = await shows('C:\\files\\other', 100000);
    say('8 clicks on a dead network drive, then a folder on C', { folderOnCShownMs: ms ?? 'not within 100 s', health: health.stop(), windowSaid: said });
    await p.run(() => { location.hash = '#/home'; }); await sleep(6000); say('Home with a dead drive', { windowSaid: (await text()).slice(0, 4) }); await shot('dead-drive-home');
    freeze(false); await p.run(() => { location.hash = '#/explorer'; }); await sleep(1500); await helpers();
    const t = Date.now(); let back = null;
    while (Date.now() - t < 60000 && back === null) { await p.run((f) => window.go(f), 'Z:\\d9'); back = (await shows('Z:\\d9', 6000)) === null ? null : Date.now() - t; if (back === null) { await p.run((f) => window.go(f), HOME); await sleep(500); } }
    say('the dead drive came back', { shownAgainMs: back ?? 'not within 60 s' });
  });
  await shareBack();
  await step('45 requests on a dead drive', async () => {
    await list('Z:\\d50'); freeze(true); await sleep(300);
    const many = Array.from({ length: 45 }, (_, i) => list(`Z:\\d${i + 1}`, { cap: 100000, work: true }));
    await sleep(3000);
    const [h, c] = await Promise.all([ask('/health', { cap: 90000 }), list(HOME, { cap: 90000 })]);
    say('45 requests waiting for a dead drive', { healthMs: h.status ? h.ms : 'no answer in 90 s', folderOnCMs: c.status ? c.ms : 'no answer in 90 s' });
    freeze(false); await within(Promise.all(many), 20000);
  });
  await shareBack();
  await step('open with', async () => {
    freeze(true); await sleep(300);
    const ipc = sample(() => within(p.run(() => window.electron.getVersion()), 130000), 100);
    spawn(exe, ['Z:\\video\\clip.mp4'], { stdio: 'ignore' }); await sleep(3000);
    const hung = ps('hung', String(app.pid));
    const t = Date.now(); let free = null;
    while (Date.now() - t < 75000 && free === null) { free = await within(p.run(() => window.electron.getVersion()).then(() => Date.now() - t), 75000); }
    await sleep(3000);
    say('a file on a dead drive is opened from Explorer', { windowFrameWaitedMs: ipc.stop().worstMs, windowsSaysNotResponding: hung, windowSaid: await text() }); await shot('open-with');
  });
  await shareBack();
  await step('film from a dead drive', async () => {
    const r = await ask('/view/info?p=' + encodeURIComponent('Z:\\video\\clip.mp4')); note('info', r.status, JSON.stringify(r.data).slice(0, 300));
    const signed = r.data?.signed;
    if (!signed) { say('film', { problem: 'no signed address: ' + JSON.stringify(r.data).slice(0, 200) }); return; }
    freeze(true); await sleep(300);
    const films = Array.from({ length: 3 }, () => fetch(`${API}/view/stream?${signed}&mode=remux&start=0`, { headers: { Range: 'bytes=0-' }, signal: AbortSignal.timeout(90000) }).catch(() => null));
    await sleep(1000);
    const h = await ask('/health', { cap: 90000 });
    say('a film on a drive that went dead', { healthMs: h.status ? h.ms : 'no answer in 90 s' });
    freeze(false); await within(Promise.all(films), 5000);
  });
}

if (group === 'proc') {
  await step('background part killed', async () => {
    const old = backendPid(); spawnSync('taskkill', ['/PID', old, '/F']);
    const t = Date.now(); await sleep(700); const said = await text(); await shot('killed');
    let ms = null;
    while (Date.now() - t < 60000 && ms === null) { await p.run((f) => window.go(f), 'C:\\files\\other'); if ((await shows('C:\\files\\other', 5000)) !== null) ms = Date.now() - t; else { await p.run((f) => window.go(f), HOME); await sleep(300); } }
    say('the background part crashed', { worksAgainMs: ms ?? 'not within 60 s', windowSaid: said, after: await text(), newProcess: backendPid() !== old && Boolean(backendPid()) });
  });
  await step('background part hangs', async () => {
    const old = backendPid(); py('import psutil,sys\npsutil.Process(int(sys.argv[1])).suspend()', old);
    const t = Date.now(); await p.run((f) => window.go(f), 'C:\\files\\other');
    await sleep(18000); const said = await text(); await shot('hangs');
    const ms = await shows('C:\\files\\other', 110000);
    say('the background part hangs', { worksAgainMs: ms === null ? 'not within 128 s' : Date.now() - t, windowSaid: said, newProcess: backendPid() !== old });
  });
  await step('page hangs', async () => {
    // Chromium never calls a page hung while a debugger is attached, so let go of it first.
    await p.run(() => { setTimeout(() => { const t = Date.now(); while (Date.now() - t < 600000); }, 1500); }); p.close(); await sleep(2500);
    const t = Date.now(); let dialog = '';
    for (let i = 0; i < 12 && !dialog; i++) { ps('click', String(app.pid)); await sleep(3000); dialog = ps('dialog', String(app.pid)); }
    const seen = Date.now() - t; let back = null;
    if (dialog) { console.log(`PIC ${version}-page-hangs ${ps('shot')}`); ps('reload', String(app.pid)); const u = Date.now();
      while (back === null && Date.now() - u < 40000) {
        await sleep(700); const q = await within(connect('app://viewer'), 4000); if (!q) continue;
        p = q; if ((await within(p.run(() => document.readyState), 1500)) !== 'complete') { p.close(); continue; }
        await helpers(); if ((await shows(HOME, 3000)) !== null) back = Date.now() - u;
      }
      console.log(`PIC ${version}-page-reloaded ${ps('shot')}`); }
    say('the window page hangs', { askedAfterMs: dialog ? seen : 'never', dialog, backAfterReloadMs: back });
  });
  await step('page crashes', async () => {
    p.send('Page.crash'); await sleep(2500);
    const t = Date.now(); let back = null;
    try { p = await within(connect('app://viewer'), 10000); const url = p && (await within(p.run(() => location.href), 5000)); if (url) { await helpers(); if ((await shows(HOME, 20000)) !== null) back = Date.now() - t + 2500; } } catch (e) { note(e); }
    say('the window page crashes', { backMs: back ?? 'stays empty' });
  });
}

const disk = (...lines) => { const f = path.join(process.env.RUNNER_TEMP, 'dp.txt'); fs.writeFileSync(f, lines.join('\r\n')); const r = spawnSync('diskpart', ['/s', f], { encoding: 'utf8' }); note('diskpart', r.status, r.stdout.trim().split('\n').pop()); return r.status; };
const diskLater = (...lines) => new Promise((ok) => { const f = path.join(process.env.RUNNER_TEMP, 'dp.txt'); fs.writeFileSync(f, lines.join('\r\n')); spawn('diskpart', ['/s', f], { stdio: 'ignore' }).on('exit', ok); });
if (group === 'disk') {
  const vhd = path.join(process.env.RUNNER_TEMP, 'usb.vhd'); const sel = `select vdisk file="${vhd}"`;
  disk(`create vdisk file="${vhd}" maximum=9000 type=expandable`, 'attach vdisk', 'create partition primary', 'format fs=ntfs quick label=USB', 'assign letter=V'); await sleep(2000);
  fs.mkdirSync('C:\\big', { recursive: true }); const chunk = Buffer.alloc(64 << 20, 7); const make = (f, n) => { const h = fs.openSync(f, 'w'); for (let i = 0; i < n; i++) fs.writeSync(h, chunk); fs.closeSync(h); };
  make('C:\\big\\film.mkv', 48); fs.mkdirSync('V:\\in'); fs.writeFileSync('V:\\in\\a.txt', 'a'); fs.mkdirSync('V:\\to');
  const size = 48 * (64 << 20);
  const tree = (d) => { try { return fs.readdirSync(d).map((n) => `${n} ${Math.round(fs.statSync(path.join(d, n)).size / 1048576)} MB`); } catch (e) { return String(e.code); } };
  const half = async (d) => { for (let i = 0; i < 3000; i++) { try { for (const n of fs.readdirSync(d)) { const s = fs.statSync(path.join(d, n)).size; if (s > 0) { await sleep(300); return `${n}`; } } } catch { /* */ } await sleep(5); } return null; };
  for (const [name, route, body] of [['Move to…', '/explorer/move', { paths: ['C:\\big\\film.mkv'], destination: 'V:\\to' }], ['drag and paste', '/explorer/transfer', { paths: ['C:\\big\\film.mkv'], destination: 'V:\\to', mode: 'move' }]]) {
    await step('killed in the middle of a move: ' + name, async () => {
      ask(route, { body, cap: 60000, work: true }); const seen = await half('V:\\to');
      spawnSync('taskkill', ['/PID', backendPid(), '/F']); await sleep(400);
      const after = tree('V:\\to'), source = fs.existsSync('C:\\big\\film.mkv') && fs.statSync('C:\\big\\film.mkv').size === size;
      await sleep(12000);
      say(`the background part crashed in the middle of a 3 GB move (${name})`, { inTheMiddleOf: seen, leftRightAfter: after, leftLater: tree('V:\\to'), originalWhole: source, windowSaid: await text() }); await shot('cut-off-' + route.split('/').pop());
      for (const n of fs.readdirSync('V:\\to')) fs.rmSync('V:\\to\\' + n, { force: true });
      if (!fs.existsSync('C:\\big\\film.mkv')) make('C:\\big\\film.mkv', 48);
    });
  }
  if (version === 'new') await step('stop a move', async () => {
    ask('/explorer/move', { body: { paths: ['C:\\big\\film.mkv'], destination: 'V:\\to' }, work: true }); await half('V:\\to');
    let w = null; for (let i = 0; i < 40 && !w; i++) { w = (await ask('/work')).data.changing?.[0]; await sleep(50); }
    note('work', JSON.stringify(w)); const t = Date.now(); if (w) await ask(`/work/${w.id}/stop`, { body: {} });
    let busy = true; while (busy && Date.now() - t < 30000) { await sleep(100); busy = (await ask('/work')).data.changing?.length > 0; }
    say('Stop in the middle of a 3 GB move', { stoppedAfterMs: busy ? 'not within 30 s' : Date.now() - t, left: tree('V:\\to'), originalWhole: fs.existsSync('C:\\big\\film.mkv') && fs.statSync('C:\\big\\film.mkv').size === size });
  });
  py("import os\nd='C:\\\\pics'\nos.makedirs(d,exist_ok=True)\nfor i in range(20000):\n  with open(f'{d}\\\\{i}.bin','wb') as f: f.write(b'x'*20000)");
  await step('usb pulled', async () => {
    const job = await ask('/explorer/transfer', { body: { paths: ['C:\\pics'], destination: 'V:\\to', mode: 'copy' }, work: true });
    for (let i = 0; i < 400; i++) { try { if (fs.readdirSync('V:\\to\\pics').length > 200) break; } catch { /* */ } await sleep(20); }
    const health = sample(() => ask('/health', { cap: 60000 })); const here_ = sample(() => list(HOME, { cap: 60000 }));
    await diskLater(sel, 'detach vdisk'); note('gone', await within(new Promise((ok) => fs.access('V:\\', (e) => ok(Boolean(e)))), 3000, 'no answer'));
    await p.run((f) => window.go(f), 'V:\\in'); await sleep(4000); const said = await text(); await shot('usb');
    await p.run((f) => window.go(f), 'C:\\files\\other'); const ms = await shows('C:\\files\\other', 60000);
    const all = await ask('/explorer/transfers');
    say('a disk is pulled in the middle of a copy', { folderOnCShownMs: ms, health: health.stop(), folderOnC: here_.stop(), windowSaid: said, job: JSON.stringify(all.data).slice(0, 500), started: job.status });
    disk(sel, 'attach vdisk'); await sleep(2000); say('the pulled disk is back', { copied: (() => { const n = fs.readdirSync('V:\\to\\pics'); return { files: n.length, unfinished: n.filter((x) => x.endsWith('part')).length }; })() });
  });
  disk(sel, 'detach vdisk');
}

if (group === 'busy') {
  await step('big jobs at once', async () => {
    const health = sample(() => ask('/health', { cap: 60000 }), 200); const folder = sample(() => list(HOME, { cap: 60000 }), 200);
    const jobs = [ask('/scan/start', { body: { drive_paths: ['C:\\'] } }), ...['largest-files', 'extension-stats', 'age-distribution', 'orphaned-files'].map((r) => ask('/analyzer/' + r, { body: { root_paths: ['C:\\'] }, cap: 45000, work: true })),
      ask('/optimizer/empty-folders/scan', { body: { root_paths: ['C:\\'] }, cap: 45000, work: true }), ask('/duplicates/scan', { body: {} }), ask('/explorer/search?root_path=C%3A%5C&query=zzzz&limit=500', { cap: 45000, work: true })];
    await sleep(2500); const clicks = [];
    for (let i = 0; i < 10; i++) { const f = i % 2 ? HOME : 'C:\\files\\other'; await p.run((q) => window.go(q), f); clicks.push(await shows(f, 60000)); await sleep(1500); }
    await shot('busy');
    say('8 big jobs at once', { clickToFolderMs: clicks, health: health.stop(), folder: folder.stop() }); await within(Promise.all(jobs), 1000);
  });
  py("import os\nd='C:\\\\many'\nos.makedirs(d,exist_ok=True)\nfor i in range(100000): open(f'{d}\\\\File {i} report.txt','w').close()");
  await step('100,000 files', async () => {
    await p.run(() => { let last = performance.now(); window.worst = 0; const c = new MessageChannel(); c.port1.onmessage = () => { const n = performance.now(); window.worst = Math.max(window.worst, n - last); last = n; c.port2.postMessage(0); }; c.port2.postMessage(0); });
    const health = sample(() => ask('/health', { cap: 60000 }), 100); await p.run(() => { window.worst = 0; });
    await p.run((f) => window.go(f), 'C:\\many'); const ms = await shows('C:\\many', 90000);
    say('a folder of 100,000 files', { shownMs: ms, longestWindowBlockMs: Math.round(await p.run(() => window.worst)), health: health.stop() });
  });
}
process.exit(0);
