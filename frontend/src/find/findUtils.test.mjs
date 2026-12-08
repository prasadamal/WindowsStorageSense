import test from 'node:test';
import assert from 'node:assert/strict';
import { formatDate, formatSize, moveCursor, opensInViewer, phaseLabel, progressPercent, shortFolder } from './findUtils.mjs';

test('formatSize', () => {
  assert.equal(formatSize(0), '0 B');
  assert.equal(formatSize(1536), '1.5 KB');
  assert.equal(formatSize(25 * 1024 * 1024), '25 MB');
});

test('formatDate is relative for recent days', () => {
  const now = new Date(2026, 11, 8, 15);
  assert.equal(formatDate('2026-12-08T09:00:00', now), 'Today');
  assert.equal(formatDate('2026-12-07T23:00:00', now), 'Yesterday');
  assert.equal(formatDate('2026-12-04T10:00:00', now), '4 days ago');
  assert.equal(formatDate('2026-03-02T10:00:00', now), '2 Mar');
  assert.equal(formatDate('2024-03-02T10:00:00', now), '2 Mar 2024');
  assert.equal(formatDate('nonsense', now), '');
});

test('moveCursor clamps and wraps in from nothing', () => {
  assert.equal(moveCursor(-1, 1, 5), 0);
  assert.equal(moveCursor(-1, -1, 5), 4);
  assert.equal(moveCursor(4, 1, 5), 4);
  assert.equal(moveCursor(0, -1, 5), 0);
  assert.equal(moveCursor(2, 1, 0), -1);
});

test('which files open in the built-in viewer', () => {
  assert.ok(opensInViewer('.PDF'));
  assert.ok(opensInViewer('.heic'));
  assert.ok(!opensInViewer('.docx'));
  assert.ok(!opensInViewer(undefined));
});

test('progress and phase labels', () => {
  assert.equal(progressPercent({ done: 5, total: 20 }), 25);
  assert.equal(progressPercent({ state: 'done', total: 0 }), 100);
  assert.equal(phaseLabel({ running: true, phase: 'reading' }), 'Reading files');
  assert.equal(phaseLabel({ state: 'paused', paused_reason: 'battery saver is on' }), 'Paused: battery saver is on');
  assert.equal(phaseLabel({ running: false, finished_at: 1 }), 'Up to date');
});

test('shortFolder keeps the drive and the last folders', () => {
  const p = 'C:\\Users\\amal\\OneDrive\\Documents\\Very Long Folder Name\\Another One\\Tax';
  const s = shortFolder(p, 40);
  assert.ok(s.startsWith('C:\\…\\') && s.endsWith('\\Tax') && s.length <= 44);
  assert.equal(shortFolder('D:\\x'), 'D:\\x');
});
