import test from 'node:test';
import assert from 'node:assert/strict';
import { ageLabel, greeting, protectedNote, reviewRoute, selectionTotals, sinceLabel, spaceSegments } from './homeUtils.mjs';

test('greeting by hour', () => {
  assert.equal(greeting(3), 'Still up?');
  assert.equal(greeting(9), 'Good morning');
  assert.equal(greeting(14), 'Good afternoon');
  assert.equal(greeting(20), 'Good evening');
});

test('spaceSegments merges small slices and sorts', () => {
  const lib = [
    { key: 'a', label: 'A', count: 1, bytes: 10, share: 0.1 },
    { key: 'b', label: 'B', count: 2, bytes: 80, share: 0.8 },
    { key: 'c', label: 'C', count: 3, bytes: 5, share: 0.05 },
    { key: 'd', label: 'D', count: 4, bytes: 1, share: 0.01 },
    { key: 'e', label: 'E', count: 5, bytes: 1, share: 0.005 },
  ];
  const seg = spaceSegments(lib);
  assert.deepEqual(seg.map((s) => s.key), ['b', 'a', 'c', 'merged']);
  assert.equal(seg[3].count, 9);
  assert.ok(Math.abs(seg.reduce((n, s) => n + s.share, 0) - 0.965) < 1e-9);
  assert.deepEqual(spaceSegments(null), []);
});

test('sinceLabel', () => {
  const now = new Date('2026-12-09T12:00:00Z');
  assert.equal(sinceLabel('2026-12-09T11:59:00Z', now), 'just now');
  assert.equal(sinceLabel('2026-12-09 09:00:00', now), '3 hours ago');
  assert.equal(sinceLabel('2026-12-08T10:00:00Z', now), 'yesterday');
  assert.equal(sinceLabel('2026-11-29T10:00:00Z', now), '10 days ago');
  assert.equal(sinceLabel(null, now), 'never');
  assert.equal(sinceLabel('garbage', now), 'never');
});

test('ageLabel', () => {
  assert.equal(ageLabel(1), '1 day');
  assert.equal(ageLabel(45), '2 months');
  assert.equal(ageLabel(400), '1 year 1 mo');
  assert.equal(ageLabel(null), '');
});

test('reviewRoute and protectedNote', () => {
  assert.equal(reviewRoute({ id: 'old_installers', action: 'paths' }), '/make-room/old_installers');
  assert.equal(reviewRoute({ id: 'junk', action: '/junk' }), '/junk');
  assert.equal(protectedNote(0), '');
  assert.match(protectedNote(1), /^1 file in your .* is never suggested\.$/);
  assert.match(protectedNote(4), /^4 files in your .* are never suggested\.$/);
});

test('selectionTotals', () => {
  const items = [{ path: 'a', size: 5 }, { path: 'b', size: 7 }, { path: 'c', size: 11 }];
  assert.deepEqual(selectionTotals(items, new Set(['a', 'c'])), { count: 2, bytes: 16 });
  assert.deepEqual(selectionTotals(items, new Set()), { count: 0, bytes: 0 });
});
