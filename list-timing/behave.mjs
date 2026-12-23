// Uses Adukku's Files page like a person would, in a real browser, and checks
// what is on screen.   node behave.mjs <root> <out folder> <new|old>
import fs from 'node:fs';
import { connect, sleep } from './cdp.mjs';
const [root, out, which] = process.argv.slice(2);
const N = 100005, big = `${root}/big`;
const p = await connect('localhost:3000');
await p.send('Runtime.enable'); await p.send('Page.enable');
let bad = 0;
const check = (name, ok, more = '') => { if (!ok) bad++; console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${more !== '' ? `  [${more}]` : ''}`); };

await p.send('Page.addScriptToEvaluateOnNewDocument', { source: `
  window.electron = { getApiToken: async () => 'timing', platform: 'linux', startDrag: (l) => { window.dragged = l; } };
  localStorage.setItem('onboarding_complete', 'true');
  if (!localStorage.getItem('adukku.files.tabs')) { localStorage.setItem('adukku.files.tabs', '[{"id":"t","path":${JSON.stringify(root)}}]'); localStorage.setItem('adukku.files.active', '"t"'); }
  window.T = {
    rows: () => [...document.querySelectorAll('[data-path]')],
    box: () => { let e = document.querySelector('[data-path]'); while (e && !/auto|scroll/.test(getComputedStyle(e).overflowY)) e = e.parentElement; return e; },
    frame: () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))),
    name: (r) => r.dataset.path.split('/').pop(),
    seen: () => { const b = T.box().getBoundingClientRect(), h = document.querySelector('thead')?.getBoundingClientRect().height || 0;
      return T.rows().filter((r) => { const q = r.getBoundingClientRect(); return q.top >= b.top + h - 1 && q.bottom <= b.bottom + 1; }); },
    // Is every part of the visible area covered by rows (except padding at the very ends)?
    covered: () => { const e = T.box(), b = e.getBoundingClientRect(); const q = T.rows().map((r) => r.getBoundingClientRect());
      const top = Math.min(...q.map((r) => r.top)), bottom = Math.max(...q.map((r) => r.bottom));
      return (top <= b.top + 45 - 0 || e.scrollTop < 1) && (bottom >= b.bottom - 14 || e.scrollTop + e.clientHeight >= e.scrollHeight - 2); },
    status: () => [...document.querySelectorAll('span')].map((s) => s.textContent).filter((t) => /item|selected/.test(t) && t.length < 60).join(' | '),
    at: (n) => { const r = T.rows().find((x) => T.name(x) === n)?.getBoundingClientRect(); return r && [r.left + 60, r.top + r.height / 2]; },
  };` });
await p.send('Page.navigate', { url: 'http://localhost:3000/index.html?check=1#/explorer' });
await p.until(() => window.T && T.rows().length > 3);
const clickOn = async (name, mod = 0) => { const at = await p.run((n) => T.at(n), name); if (!at) throw new Error(`not on the page: ${name}`); await p.click(at[0], at[1], mod); await p.run(() => T.frame()); };
const shot = async (name) => { const r = await p.send('Page.captureScreenshot', { format: 'png' }); fs.writeFileSync(`${out}/${which}-${name}.png`, Buffer.from(r.result.data, 'base64')); };
const button = (title) => p.run((t) => { const b = [...document.querySelectorAll('button')].find((x) => (x.title || x.getAttribute('aria-label') || '').startsWith(t)); b.click(); return T.frame(); }, title);
const openFrom = async (name) => {
  await p.key('l', 2); await p.until(() => document.activeElement.getAttribute('aria-label') === 'Folder path');
  await p.run(() => document.activeElement.select()); await p.send('Input.insertText', { text: `${root}/${name}` }); await p.key('Enter'); await p.until((n) => T.rows().some((r) => r.dataset.path.includes(`/${n}/`)), name); await sleep(150); };
const up = async (n) => { await p.key('Backspace'); await p.until((m) => T.rows().some((r) => T.name(r) === m), n); await sleep(150); };

// -- the look, for comparing with the old version pixel by pixel
await openFrom('small'); await p.click(5, 700); await shot('small-details');
await button('Picture view'); await sleep(900); await shot('small-pictures'); await button('Details view');
await up('small');
await openFrom('big'); await shot('big-details');
if (which === 'old') { await button('Picture view'); await sleep(1500); await shot('big-pictures'); console.log('pictures taken'); process.exit(0); }

// -- details view
let s = await p.run(() => ({ rows: T.rows().length, count: document.querySelector('table').getAttribute('aria-rowcount'), status: T.status(), first: T.name(T.rows()[0]) }));
check('100,005 items open with few rows on the page', s.rows < 100 && s.count === String(100006) && /100,005 items/.test(s.status) && s.first === 'Folder 1', JSON.stringify(s));
s = await p.run(async () => { const b = T.box(); b.scrollTop = b.scrollHeight; await T.frame(); const r = T.rows(); return { last: T.name(r[r.length - 1]), gap: b.getBoundingClientRect().bottom - r[r.length - 1].getBoundingClientRect().bottom, idx: r[r.length - 1].getAttribute('aria-rowindex') }; });
check('one jump reaches the last file', s.last.startsWith('File 99999') && s.gap > 0 && s.gap < 12 && s.idx === '100006', JSON.stringify(s));
s = await p.run(async () => { const b = T.box(); let miss = 0, wrong = 0; for (let i = 0; i < 60; i++) { b.scrollTop = Math.abs(Math.sin(i * 7.3)) * b.scrollHeight; await new Promise((r) => requestAnimationFrame(() => { const c = new MessageChannel(); c.port1.onmessage = r; c.port2.postMessage(0); })); if (!T.covered()) miss++; const r = T.rows(); for (let k = 1; k < r.length; k++) if (+r[k].getAttribute('aria-rowindex') !== +r[k - 1].getAttribute('aria-rowindex') + 1) wrong++; } return { miss, wrong }; });
check('60 random jumps: rows there in the same frame, in order', !s.miss && !s.wrong, JSON.stringify(s));

await p.run(async () => { T.box().scrollTop = 0; await T.frame(); });
await clickOn('File 3 report.docx'); await p.key('End'); await sleep(900);
s = await p.run(() => { const r = T.rows(); return T.name(r[r.length - 1]); });
check('End key after a click goes to the bottom', s.startsWith('File 99999'), s);
await p.key('Home'); await sleep(900);
check('Home key goes back to the top', (await p.run(() => T.box().scrollTop)) < 2);

await clickOn('File 0 report.jpg');
await p.run(async () => { T.box().scrollTop = 28 * 50000; await T.frame(); });
const mid = await p.run(() => { const v = T.seen(); return { n: T.name(v[5]), i: +v[5].getAttribute('aria-rowindex') }; });
await clickOn(mid.n, 8);
s = await p.run(() => T.status());
check('Shift+click selects 49,000+ rows, most never drawn', s.includes(`${mid.i - 7 + 1} selected`), `${s} / row ${mid.i}`);
await clickOn(mid.n); check('a plain click selects one', (await p.run(() => T.status())).includes('1 selected'));
let t = Date.now(); await p.key('a', 2); await p.run(() => T.frame());
check('Ctrl+A selects all', (await p.run(() => T.status())).includes('100005 selected'), `${Date.now() - t} ms`);
const before = await p.run(() => T.box().scrollTop);
t = Date.now(); await p.key('F5'); await sleep(100); await p.until(() => !document.querySelector('.animate-spin')); await p.run(() => T.frame());
s = await p.run(() => ({ st: T.status(), top: T.box().scrollTop }));
check('refresh keeps the selection and the place', s.st.includes('100005 selected') && Math.abs(s.top - before) < 1, `${Date.now() - t} ms, ${before} -> ${s.top}`);

await p.run(async () => { T.box().scrollTop = 0; await T.frame(); }); await clickOn('File 10 report.png');
for (let i = 0; i < 45; i++) await p.key('ArrowDown');
s = await p.run(async () => { await T.frame(); return T.seen().filter((r) => r.className.includes('text-white')).map(T.name); });
check('45 x arrow down: the selected row is on screen', s.length === 1 && s[0].startsWith('File 55 '), s.join());
await p.run(async () => { T.box().scrollTop = 28 * 70000; await T.frame(); }); await p.key('ArrowUp');
s = await p.run(async () => { await T.frame(); return T.seen().filter((r) => r.className.includes('text-white')).map(T.name); });
check('arrow up after scrolling far away comes back to it, clear of the titles', s.length === 1 && s[0].startsWith('File 54 '), s.join());
await p.key('ArrowDown', 8); await p.key('ArrowDown', 8);
check('Shift+arrow extends', (await p.run(async () => { await T.frame(); return T.status(); })).includes('3 selected'));

for (const [label, test] of [['Size', (a) => a.every((v, i) => !i || a[i - 1].size >= v.size)], ['Name', (a) => a.every((v, i) => !i || v.n > a[i - 1].n)], ['Name', (a) => a.every((v, i) => !i || v.n < a[i - 1].n)]]) {
  t = Date.now();
  await p.run(async (l) => { [...document.querySelectorAll('th')].find((x) => x.textContent.startsWith(l)).click(); await T.frame(); T.box().scrollTop = T.box().scrollHeight / 2; await T.frame(); }, label);
  const a = await p.run(() => T.rows().map((r) => ({ n: +(T.name(r).match(/\d+/) || [0])[0], size: parseFloat(r.cells[3].textContent) * (/KB/.test(r.cells[3].textContent) ? 1024 : 1) })));
  check(`sort by ${label}: the middle of the list is in order`, test(a), `${Date.now() - t} ms`);
}
await p.run(async () => { [...document.querySelectorAll('th')].find((x) => x.textContent.startsWith('Name')).click(); await T.frame(); });

await p.run(async () => { T.box().scrollTop = 28 * 30000; await T.frame(); });
const target = await p.run(() => T.name(T.seen()[8])); await clickOn(target); await p.key('F2');
await p.until(() => document.activeElement.getAttribute('aria-label') === 'New name');
await p.send('Input.insertText', { text: 'Renamed by test' });
s = await p.run(async () => { const at = T.box().scrollTop; T.box().scrollTop = 0; await T.frame(); const far = document.activeElement.value; T.box().scrollTop = T.box().scrollHeight; await T.frame(); const far2 = document.activeElement.value; T.box().scrollTop = at; await T.frame(); return [far, far2, document.activeElement.value]; });
check('a half-typed new name survives scrolling away and back', s.every((v) => v?.startsWith('Renamed by test')), s.join(' / '));
await p.key('Enter');
await p.until(() => T.seen().some((r) => T.name(r).startsWith('Renamed by test')));
check('after the rename the file is shown at its new place, selected', (await p.run(() => T.seen().filter((r) => r.className.includes('text-white')).map(T.name))).join().startsWith('Renamed by test'));
await button('Undo'); await sleep(200); await p.until(() => !document.querySelector('.animate-spin'));

await p.run(async () => { T.box().scrollTop = 28 * 30000; await T.frame(); }); await button('New folder');
await p.until(() => document.activeElement.getAttribute('aria-label') === 'New name');
check('a new folder opens for naming, on screen', await p.run(() => T.seen().some((r) => r.contains(document.activeElement))));
await p.key('Escape'); await sleep(200); await button('Undo'); await sleep(200); await p.until(() => !document.querySelector('.animate-spin'));
check('undo takes it away again', /100,005 items/.test(await p.run(() => T.status())));

await p.run(async () => { T.box().scrollTop = 28 * 60000; await T.frame(); document.querySelector('[aria-label^="Search names"]').focus(); });
await p.send('Input.insertText', { text: '777' }); await p.key('Enter');
await p.until(() => /found/.test(T.status()));
s = await p.run(async () => { await T.frame(); const b = T.box(); const top = b.scrollTop; const h = T.rows()[0].getBoundingClientRect().height; b.scrollTop = b.scrollHeight; await T.frame(); const r = T.rows(); return { st: T.status(), top, h, rows: r.length, covered: T.covered(), last: r[r.length - 1].getAttribute('aria-rowindex') }; });
check('search results: start at the top, taller rows, end reachable', s.top === 0 && s.h > 30 && s.covered && s.last === String(parseInt(s.st.replace(/,/g, ''), 10) + 1), JSON.stringify(s));
await button('Clear search'); await sleep(200);
check('clearing the search brings the folder back', /100,005 items/.test(await p.run(() => T.status())));
await p.run(() => document.activeElement.blur());

await p.run(() => T.rows()[7].dispatchEvent(new DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: new DataTransfer() })));
check('dragging a row hands Windows the right file', (await p.run(() => window.dragged)).length === 1);

// -- picture view
await button('Picture view'); await sleep(300);
s = await p.run(async () => { const b = T.box(); b.scrollTop = b.scrollHeight; await T.frame(); const r = T.rows(); return { tiles: r.length, last: T.name(r[r.length - 1]), covered: T.covered(), gap: b.getBoundingClientRect().bottom - r[r.length - 1].getBoundingClientRect().bottom, cut: r.some((x) => x.scrollHeight > x.clientHeight + 1) }; });
check('pictures: few tiles, last one reachable, nothing cut off', s.tiles < 400 && s.last.startsWith('File 99999') && s.covered && s.gap > 0 && s.gap < 20 && !s.cut, JSON.stringify(s));
s = await p.run(async () => { const b = T.box(); let miss = 0; for (let i = 0; i < 40; i++) { b.scrollTop = Math.abs(Math.sin(i * 3.1)) * b.scrollHeight; await T.frame(); if (!T.covered()) miss++; } const c = getComputedStyle(T.rows()[0].parentElement).gridTemplateColumns.split(' ').length; const r = T.rows().map((x) => +T.name(x).match(/\d+/)[0]); return { miss, c, order: r.every((v, i) => !i || v > r[i - 1]) }; });
check('pictures: 40 random jumps covered and in order', !s.miss && s.order, JSON.stringify(s));
await p.run(async () => { T.box().scrollTop = 0; await T.frame(); });
await p.until(() => T.seen().some((r) => r.querySelector('img')?.naturalWidth > 0)); check('pictures: previews appear', true);
await shot('big-pictures');
await p.run(async () => { T.box().scrollTop = 175 * 3000; await T.frame(); });
s = await p.run(async () => { const keep = T.seen()[14], n = T.name(keep); T.box().scrollTop += 700; await T.frame(); T.box().scrollTop += 700; await T.frame(); return T.rows().find((r) => T.name(r) === n) === keep; });
check('pictures: a tile is kept, not rebuilt, while scrolling past it', s);
const tile = await p.run(() => T.name(T.seen()[8])); await clickOn(tile); await p.key('F2');
await p.until(() => document.activeElement.getAttribute('aria-label') === 'New name'); await p.send('Input.insertText', { text: 'Half typed' });
s = await p.run(async () => { const at = T.box().scrollTop, v = []; for (const y of [0, T.box().scrollHeight, at]) { T.box().scrollTop = y; await T.frame(); v.push(document.activeElement.value, T.covered()); } return v; });
check('pictures: a half-typed name survives scrolling away and back', s.every((v) => v === true || v?.startsWith('Half typed')), s.join(' / '));
await p.key('Escape'); await p.run(async () => { T.box().scrollTop = 0; await T.frame(); });
await clickOn('File 7 report.pdf'); for (let i = 0; i < 40; i++) await p.key('ArrowDown');
s = await p.run(async () => { await T.frame(); return T.seen().filter((r) => r.className.includes('ring-1')).map(T.name); });
check('pictures: 40 x arrow keeps the selected tile on screen', s.length === 1 && s[0].startsWith('File 47 '), s.join());
await p.send('Emulation.setDeviceMetricsOverride', { width: 1024, height: 700, deviceScaleFactor: 1.25, mobile: false }); await sleep(300);
s = await p.run(async () => { const b = T.box(); b.scrollTop = b.scrollHeight; await T.frame(); return { c: T.covered(), last: T.name(T.rows().at(-1)) }; });
check('pictures: still right after the window shrinks at 125% scale', s.c && s.last.startsWith('File 99999'), JSON.stringify(s));
await button('Details view'); s = await p.run(async () => { const b = T.box(); b.scrollTop = b.scrollHeight; await T.frame(); return { c: T.covered(), last: T.name(T.rows().at(-1)) }; });
check('details: right at 125% scale too', s.c && s.last.startsWith('File 99999'), JSON.stringify(s));
await p.send('Emulation.clearDeviceMetricsOverride'); await sleep(200);

// -- moving around
for (const view of ['Details view', 'Picture view']) {
  await button(view); await p.run(async () => { T.box().scrollTop = T.box().scrollHeight * 0.7; await T.frame(); });
  await up('big');
  s = await p.run(async () => { await T.frame(); return { sel: T.seen().filter((r) => /text-white|ring-1/.test(r.className)).map(T.name).join(), n: T.rows().length }; });
  check(`${view}: going up shows the folder you came from, among 1,000`, s.sel === 'big', JSON.stringify(s));
  await clickOn('big'); await p.key('Enter'); await p.until(() => T.rows().some((r) => r.dataset.path.includes('/big/')));
  s = await p.run(async () => { await T.frame(); return { top: T.box().scrollTop, first: T.name(T.rows()[0]) }; });
  check(`${view}: a folder opens at its top`, s.top === 0 && s.first === 'Folder 1', JSON.stringify(s));
}
await button('Details view'); await p.run(async () => { T.box().scrollTop = T.box().scrollHeight; await T.frame(); });
await p.key('l', 2); await p.until(() => document.activeElement.getAttribute('aria-label') === 'Folder path');
await p.run(() => document.activeElement.select()); await p.send('Input.insertText', { text: `${root}/small` }); await p.key('Enter');
await p.until(() => T.rows().some((r) => r.dataset.path.includes('/small/'))); await p.run(() => T.frame());
s = await p.run(() => ({ top: T.box().scrollTop, first: T.name(T.rows()[0]), c: T.covered() }));
check('from the bottom of a huge folder to a small one: starts at the top', s.top === 0 && s.c, JSON.stringify(s));
check('no errors in the page', !p.logs.length, p.logs.join('\n').slice(0, 900));
console.log(bad ? `${bad} FAILED` : 'ALL OK'); process.exit(bad ? 1 : 0);
