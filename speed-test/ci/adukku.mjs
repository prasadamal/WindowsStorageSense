// Drives the installed Adukku through its own page. Nothing in Adukku is changed.
//   node adukku.mjs parent <parent> <folder>   go to the parent, with the folder selected
//   node adukku.mjs open   <parent> <folder>   press Enter on it and time it in the page
//   node adukku.mjs scroll <parent> <folder>   the same steady scroll the native app does
const [cmd, parent, folder] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function target() {
  for (let i = 0; i < 120; i++) {
    try {
      const t = (await (await fetch('http://127.0.0.1:9333/json')).json()).find((p) => p.type === 'page' && p.url.startsWith('app://viewer'));
      if (t) return t;
    } catch { /* not up yet */ }
    await sleep(1000);
  }
  throw new Error('Adukku window not found');
}
const ws = new WebSocket((await target()).webSocketDebuggerUrl);
await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = no; });
let id = 0; const waiting = new Map();
ws.onmessage = (m) => { const d = JSON.parse(m.data); waiting.get(d.id)?.(d); waiting.delete(d.id); };
const send = (method, params = {}) => new Promise((ok) => { waiting.set(++id, ok); ws.send(JSON.stringify({ id, method, params })); });
const run = async (fn, ...args) => {
  const r = await send('Runtime.evaluate', { expression: `(${fn})(...${JSON.stringify(args)})`, awaitPromise: true, returnByValue: true });
  if (r.error || r.result.exceptionDetails) throw new Error(JSON.stringify(r.error || r.result.exceptionDetails));
  return r.result.result.value;
};
const until = async (fn, ...args) => { for (let i = 0; i < 300; i++) { if (await run(fn, ...args)) return; await sleep(100); } throw new Error(`timed out waiting for ${fn}`); };

async function goParent() {
  if (!(await run(() => localStorage.getItem('onboarding_complete') === 'true'))) {
    await run((p) => {
      localStorage.setItem('onboarding_complete', 'true');
      localStorage.setItem('adukku.files.tabs', JSON.stringify([{ id: 'speed', path: p }]));
      localStorage.setItem('adukku.files.active', JSON.stringify('speed'));
    }, parent);
    await send('Page.reload'); await sleep(4000);
  }
  if (!(await run(() => location.hash.startsWith('#/explorer')))) { await run(() => { location.hash = '#/explorer'; }); await sleep(1500); }
  await run((f) => {
    const first = document.querySelector('tr[data-path]')?.dataset.path || '';
    if (first.startsWith(f + '\\')) window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Backspace' }));
    else window.dispatchEvent(new KeyboardEvent('keydown', { key: 'F5' }));
  }, folder);
  await until((f) => [...document.querySelectorAll('tr[data-path]')].some((r) => r.dataset.path === f), folder);
  await sleep(500);
  await run((f) => { [...document.querySelectorAll('tr[data-path]')].find((r) => r.dataset.path === f).click(); }, folder);
  await sleep(500);
}

let out = {};
if (cmd === 'parent') await goParent();
if (cmd === 'open') {
  await goParent();
  out = await run((f) => new Promise((done) => {
    performance.clearResourceTimings();
    let busy = 0, beat = performance.now(), live = true;
    const ch = new MessageChannel();
    ch.port1.onmessage = () => { const n = performance.now(); busy = Math.max(busy, n - beat); beat = n; if (live) ch.port2.postMessage(0); };
    ch.port2.postMessage(0);
    const t0 = performance.now();
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    const look = () => {
      const r = document.querySelector('tr[data-path]');
      if (!r || !r.dataset.path.startsWith(f + '\\')) { requestAnimationFrame(look); return; }
      requestAnimationFrame(() => { const c = new MessageChannel(); c.port1.onmessage = () => {
        const shown = performance.now() - t0; live = false;
        const list = performance.getEntriesByType('resource').filter((e) => e.name.includes('/explorer/list')).pop();
        done({ rowsMs: shown, listRequestMs: list ? list.duration : null, busyMs: busy, rowsDrawn: document.querySelectorAll('tr[data-path]').length, hidden: document.hidden });
      }; c.port2.postMessage(0); });
    };
    requestAnimationFrame(look);
  }), folder);
}
if (cmd === 'scroll') {
  out = await run(() => new Promise((done) => {
    let el = document.querySelector('tr[data-path]'); while (el && !/auto|scroll/.test(getComputedStyle(el).overflowY)) el = el.parentElement;
    el.scrollTop = 0;
    const gaps = []; let start = 0, last = 0, behind = 0;
    const step = (t) => {
      if (!start) start = t; else gaps.push(t - last);
      last = t;
      if (t - start >= 6000) {
        const v = [...gaps].sort((a, b) => a - b), refresh = v[Math.floor(v.length / 4)];
        done({ frames: gaps.length, medianMs: v[Math.floor(v.length / 2)], quarterMs: refresh, p99Ms: v[Math.floor((v.length - 1) * 0.99)], worstMs: v[v.length - 1], slowGaps: gaps.filter((g) => g > v[Math.floor(v.length / 2)] * 1.5).map((g) => +g.toFixed(1)), reachedPx: el.scrollTop, wantedPx: 60000, framesShortOfRows: behind, rowsDrawn: document.querySelectorAll('tr[data-path]').length, hidden: document.hidden });
        return;
      }
      const want = (t - start) / 1000 * 10000; el.scrollTop = want;
      if (el.scrollTop < want - 50) behind++;
      requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }));
}
if (cmd === 'end') {   // keep asking for the bottom of the list for 20 seconds
  out = await run(() => new Promise((done) => {
    let el = document.querySelector('tr[data-path]'); while (el && !/auto|scroll/.test(getComputedStyle(el).overflowY)) el = el.parentElement;
    const t0 = performance.now(); let worst = 0, last = t0;
    const step = () => {
      const t = performance.now(); worst = Math.max(worst, t - last); last = t;
      const rows = document.querySelectorAll('tr[data-path]').length;
      if (t - t0 > 20000 || rows >= 100000) { done({ seconds: (t - t0) / 1000, rowsReached: rows, worstFrameMs: worst }); return; }
      el.scrollTop = el.scrollHeight; requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }));
}
console.log(JSON.stringify(out));
ws.close();
