import test from 'node:test';
import assert from 'node:assert/strict';
import {
  sortEntries, nextSort, clickSelect, arrowSelect, historyPush, historyGo, newTab, tabTitle,
  parentOf, driveOf, dropMode, canDrop, transferTitle, percent, timeLeft, conflictQuestion,
  wantsThumbnail, RECYCLE_BIN,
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
