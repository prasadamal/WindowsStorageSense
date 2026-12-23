// Drives the installed Adukku. node window.mjs <ready|open|scroll|last> <parent> <folder name>
import { connect, sleep } from './cdp.mjs';
const [cmd, parent, name] = process.argv.slice(2);
const folder = parent + name;
const p = await connect('app://viewer');
async function ready() {
  if (!(await p.run(() => localStorage.getItem('onboarding_complete') === 'true' && localStorage.getItem('speed') === '1'))) {
    await p.run((q) => { localStorage.setItem('onboarding_complete', 'true'); localStorage.setItem('speed', '1');
      localStorage.setItem('adukku.files.tabs', JSON.stringify([{ id: 'speed', path: q }])); localStorage.setItem('adukku.files.active', '"speed"'); }, parent);
    await p.send('Page.reload'); await sleep(4000);
  }
  if (!(await p.run(() => location.hash.startsWith('#/explorer')))) { await p.run(() => { location.hash = '#/explorer'; }); await sleep(1500); }
  await p.run((q) => { const first = document.querySelector('[data-path]')?.dataset.path || '';
    if (first && first.slice(0, first.lastIndexOf('\\') + 1) !== q) window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Backspace' })); else window.dispatchEvent(new KeyboardEvent('keydown', { key: 'F5' })); }, parent);
  await p.until((f) => [...document.querySelectorAll('[data-path]')].some((r) => r.dataset.path === f), folder);
  await sleep(400);
  await p.run((f) => { [...document.querySelectorAll('[data-path]')].find((r) => r.dataset.path === f).click(); }, folder);
  await sleep(400);
}
const box = `(() => { let e = document.querySelector('[data-path]'); while (e && !/auto|scroll/.test(getComputedStyle(e).overflowY)) e = e.parentElement; return e; })()`;
await p.run(`() => { window.speedBox = () => ${box}; }`);
let out = {};
if (cmd === 'ready') await ready();
if (cmd === 'open') {
  await ready();
  out = await p.run((f) => new Promise((done) => {
    performance.clearResourceTimings();
    let busy = 0, beat = performance.now(), live = true;
    const ch = new MessageChannel();
    ch.port1.onmessage = () => { const n = performance.now(); busy = Math.max(busy, n - beat); beat = n; if (live) ch.port2.postMessage(0); };
    ch.port2.postMessage(0);
    const t0 = performance.now();
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    const look = () => {
      const r = document.querySelector('[data-path]');
      if (!r || !r.dataset.path.startsWith(f + '\\')) { requestAnimationFrame(look); return; }
      requestAnimationFrame(() => { const c = new MessageChannel(); c.port1.onmessage = () => {
        live = false; const list = performance.getEntriesByType('resource').filter((e) => e.name.includes('/explorer/list')).pop();
        done({ rowsMs: performance.now() - t0, requestMs: list?.duration ?? null, busyMs: busy, rowsDrawn: document.querySelectorAll('[data-path]').length });
      }; c.port2.postMessage(0); });
    };
    requestAnimationFrame(look);
  }), folder);
}
if (cmd === 'scroll') out = await p.run(() => new Promise((done) => {
  const el = window.speedBox(); el.scrollTop = 0;
  const gaps = []; let start = 0, last = 0, short = 0, blank = 0;
  const step = (t) => {
    if (!start) start = t; else gaps.push(t - last);
    last = t;
    if (gaps.length) { const b = el.getBoundingClientRect(), q = [...document.querySelectorAll('[data-path]')]; if (q[q.length - 1].getBoundingClientRect().bottom < b.bottom - 14 && el.scrollTop + el.clientHeight < el.scrollHeight - 60) blank++; }
    if (t - start >= 6000) { const v = [...gaps].sort((a, b) => a - b), m = v[v.length >> 1];
      done({ frames: gaps.length, medianMs: m, p99Ms: v[Math.floor((v.length - 1) * 0.99)], worstMs: v[v.length - 1], missedPct: 100 * gaps.reduce((n, g) => n + Math.max(0, Math.round(g / m) - 1), 0) / gaps.length, framesNotThereYet: short, framesPartlyEmpty: blank }); return; }
    const want = (t - start) / 1000 * 10000; el.scrollTop = want; if (el.scrollTop < want - 50) short++;
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}));
if (cmd === 'last') out = await p.run(() => new Promise((done) => {   // ask for the bottom until the last file shows, 20 s at most
  const el = window.speedBox(); el.scrollTop = 0; const t0 = performance.now();
  const step = () => {
    const q = document.querySelectorAll('[data-path]'), end = q[q.length - 1], at = end.dataset.path, t = performance.now() - t0;
    if (q.length >= 100000 || end.getAttribute('aria-rowindex') === '100001' || t > 20000) { done({ ms: t, row: end.hasAttribute('aria-rowindex') ? +end.getAttribute('aria-rowindex') - 1 : q.length, name: at.split('\\').pop() }); return; }
    el.scrollTop = el.scrollHeight; requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}));
console.log(JSON.stringify(out)); p.close();
