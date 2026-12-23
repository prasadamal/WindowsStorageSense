import test from 'node:test';
import assert from 'node:assert/strict';
import {
  sortEntries, nextSort, clickSelect, arrowSelect, historyPush, historyGo, newTab, tabTitle,
  parentOf, driveOf, dropMode, canDrop, transferTitle, percent, timeLeft, conflictQuestion, pathCrumbs,
  wantsThumbnail, RECYCLE_BIN, selectedInOrder, visibleLines, linePieces, scrollForLine,
} from './explorerUtils.mjs';

const f = (name, extra = {}) => ({ name, path: 'C:\\d\\' + name, is_dir: false, size_bytes: 0, ...extra });

test('folders first, natural name order, size and date sorting', () => {
  const list = [f('file 10'), f('file 2'), f('B', { is_dir: true }), f('a', { is_dir: true })];
  assert.deepEqual(sortEntries(list).map((e) => e.name), ['a', 'B', 'file 2', 'file 10']);
  const sized = [f('x', { size_bytes: 5 }), f('y', { size_bytes: 50 }), f('z', { size_bytes: 1 })];
  assert.deepEqual(sortEntries(sized, 'size', 'desc').map((e) => e.name), ['y', 'x', 'z']);
  assert.deepEqual(nextSort({ key: 'name', dir: 'asc' }, 'name'), { key: 'name', dir: 'desc' });
  assert.deepEqual(nextSort({ key: 'name', dir: 'asc' }, 'modified'), { key: 'modified', dir: 'desc' });
});

test('click, ctrl-click and shift-click selection', () => {
  const paths = ['a', 'b', 'c', 'd', 'e'];
  let s = clickSelect(paths, new Set(), null, 'b');
  assert.deepEqual([...s.selected], ['b']);
  s = clickSelect(paths, s.selected, s.anchor, 'd', { shift: true });
  assert.deepEqual([...s.selected], ['b', 'c', 'd']);
  s = clickSelect(paths, s.selected, s.anchor, 'a', { ctrl: true });
  assert.deepEqual([...s.selected].sort(), ['a', 'b', 'c', 'd']);
  s = clickSelect(paths, s.selected, s.anchor, 'a', { ctrl: true });
  assert.ok(!s.selected.has('a'));
  const arrow = arrowSelect(paths, new Set(['b']), 'b', 'b', 1, true);
  assert.deepEqual([...arrow.selected], ['b', 'c']);
  assert.equal(arrowSelect(paths, new Set(), null, null, 1, false).focus, 'a');
});

test('back and forward history', () => {
  let t = newTab('C:\\', 1);
  t = historyPush(t, 'C:\\Users');
  t = historyPush(t, 'C:\\Users\\a');
  t = historyGo(t, -2);
  assert.equal(t.path, 'C:\\');
  t = historyGo(t, 1);
  assert.equal(t.path, 'C:\\Users');
  t = historyPush(t, 'D:\\');
  assert.deepEqual(t.history, ['C:\\', 'C:\\Users', 'D:\\']);
  assert.equal(historyGo(t, 1), t);
});

test('the address bar of a folder that has not answered', () => {
  assert.deepEqual(pathCrumbs('Z:\\a\\b').map((c) => c.path), ['Z:\\', 'Z:\\a', 'Z:\\a\\b']);
  assert.deepEqual(pathCrumbs('Z:\\').map((c) => c.name), ['Z:\\']);
  assert.deepEqual(pathCrumbs('\\\\nas\\films\\old').map((c) => c.path), ['\\\\nas\\films\\', '\\\\nas\\films\\old']);
  assert.deepEqual(pathCrumbs('recycle'), []);
});

test('titles and parents', () => {
  assert.equal(tabTitle('C:\\Users\\amal\\Documents'), 'Documents');
  assert.equal(tabTitle('C:\\'), 'C:');
  assert.equal(tabTitle(RECYCLE_BIN), 'Recycle Bin');
  assert.equal(parentOf('C:\\Users\\amal'), 'C:\\Users');
  assert.equal(parentOf('C:\\Users'), 'C:\\');
  assert.equal(parentOf('C:\\'), null);
  assert.equal(parentOf('/home/a'), '/home');
});

test('drag rules follow File Explorer', () => {
  assert.equal(driveOf('c:\\x'), 'C:');
  assert.equal(driveOf('\\\\nas\\share\\x'), '\\\\nas\\share');
  assert.equal(dropMode(['C:\\a.txt'], 'C:\\Docs'), 'move');
  assert.equal(dropMode(['C:\\a.txt'], 'E:\\Docs'), 'copy');
  assert.equal(dropMode(['C:\\a.txt'], 'C:\\Docs', { ctrl: true }), 'copy');
  assert.equal(dropMode(['C:\\a.txt'], 'E:\\Docs', { shift: true }), 'move');
  assert.equal(canDrop(['C:\\Docs\\a.txt'], 'C:\\Docs'), false);
  assert.equal(canDrop(['C:\\Docs'], 'C:\\Docs\\Sub'), false);
  assert.equal(canDrop(['C:\\Docs\\a.txt'], 'C:\\Other'), true);
  assert.equal(canDrop(['C:\\a.txt'], 'C:\\'), false);
  assert.equal(canDrop(['C:\\a.txt'], RECYCLE_BIN), false);
});

test('transfer wording', () => {
  const job = { mode: 'copy', count: 3, destination: 'E:\\Photos', state: 'running', total_bytes: 200, done_bytes: 50 };
  assert.equal(transferTitle(job), 'Copying 3 items to Photos');
  assert.equal(transferTitle({ ...job, state: 'done', mode: 'move', count: 1 }), 'Moved 1 item to Photos');
  assert.equal(percent(job), 25);
  assert.equal(timeLeft(30), '30 s left');
  assert.equal(timeLeft(5400), '1 h 30 min left');
  assert.equal(conflictQuestion([{ name: 'a.pdf' }]), '“a.pdf” is already in this folder.');
  assert.match(conflictQuestion([{}, {}]), /^2 items/);
});

test('no thumbnails for online-only cloud files', () => {
  assert.equal(wantsThumbnail(f('a.jpg', { icon: 'image' })), true);
  assert.equal(wantsThumbnail(f('a.jpg', { icon: 'image', cloud: 'online' })), false);
  assert.equal(wantsThumbnail(f('a.pdf', { icon: 'document' })), false);
});

test('modified dates sort by time, with the name as tie-breaker', () => {
  const list = [
    f('file 10', { modified: '2026-01-02T10:00:00' }), f('new', { modified: '2026-12-01T00:00:00.5' }),
    f('file 2', { modified: '2026-01-02T10:00:00' }), f('unknown', { modified: '' }),
  ];
  assert.deepEqual(sortEntries(list, 'modified').map((e) => e.name), ['unknown', 'file 2', 'file 10', 'new']);
  assert.equal(sortEntries(list, 'modified', 'desc')[0].name, 'new');
});

test('the selection comes out in list order, without items that are gone', () => {
  assert.deepEqual(selectedInOrder(['a', 'b', 'c'], new Set(['c', 'x', 'a'])), ['a', 'c']);
  assert.deepEqual(selectedInOrder(['a', 'b'], new Set(['b'])), ['b']);
  assert.deepEqual(selectedInOrder(['a', 'b'], new Set(['x'])), []);
  assert.deepEqual(selectedInOrder(['a'], new Set()), []);
});

test('only the lines near the screen are drawn, anywhere in a huge folder', () => {
  const at = (offset, count = 100000) => visibleLines({ offset, viewport: 560, size: 28, count });
  assert.deepEqual(at(-36), { start: 0, end: 40 });
  for (const offset of [0, 13, 28 * 777, 28 * 50000 + 5, 28 * 100000 - 560]) {
    const { start, end } = at(offset);
    assert.ok(start <= Math.floor(offset / 28) && end >= Math.min(100000, Math.ceil((offset + 560) / 28)), `covers ${offset}`);
    assert.ok(end - start <= 72, 'and draws little else');
  }
  assert.equal(at(28 * 100000 - 560).end, 100000);
  assert.deepEqual(at(0, 3), { start: 0, end: 3 });
  assert.deepEqual(at(1e6, 3), { start: 3, end: 3 }); // scrolled past the end of a short list
});

test('drawn lines and gaps always add up to the whole list', () => {
  const total = (pieces) => pieces.reduce((n, p) => n + (typeof p === 'object' ? p.gap : 1), 0);
  const drawn = (pieces) => pieces.filter((p) => typeof p === 'number');
  for (const pinned of [-1, 0, 7, 55, 999]) {
    const pieces = linePieces({ start: 48, end: 64, count: 1000, pinned });
    assert.equal(total(pieces), 1000);
    if (pinned >= 0) assert.ok(drawn(pieces).includes(pinned), 'the line being renamed stays');
    assert.deepEqual(drawn(pieces), [...drawn(pieces)].sort((a, b) => a - b));
  }
  // A short folder opened from far down a long one still shows its items.
  assert.deepEqual(linePieces({ start: 90000, end: 90048, count: 3 }), [0, 1, 2]);
  assert.deepEqual(linePieces({ start: 0, end: 48, count: 0 }), []);
});

test('scrolling to an item', () => {
  const box = { viewport: 500, size: 28, lead: 36, cover: 28 };
  assert.equal(scrollForLine({ ...box, line: 3, scrollTop: 0 }), 0); // already in view
  assert.equal(scrollForLine({ ...box, line: 1000, scrollTop: 0 }), 36 + 1001 * 28 - 500); // just in at the bottom
  assert.equal(scrollForLine({ ...box, line: 10, scrollTop: 5000 }), 36 + 280 - 28); // clear of the column titles
  assert.equal(scrollForLine({ ...box, line: 0, scrollTop: 40, block: 'center' }), 0);
  const middle = scrollForLine({ ...box, line: 1000, scrollTop: 0, block: 'center' });
  assert.equal(36 + 28000 - middle, 28 + (500 - 28 - 28) / 2);
});
