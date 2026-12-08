import test from 'node:test';
import assert from 'node:assert/strict';
import { dateString, dueLabel, groupItems, labelIcon, notificationText, PRESETS, shouldNotify } from './comingUpUtils.mjs';

test('dueLabel', () => {
  assert.equal(dueLabel(0), 'today');
  assert.equal(dueLabel(1), 'tomorrow');
  assert.equal(dueLabel(12), 'in 12 days');
  assert.equal(dueLabel(-1), 'yesterday');
  assert.equal(dueLabel(-9), '9 days ago');
});

test('groupItems keeps order and drops empty groups', () => {
  const g = groupItems([{ bucket: 'month', id: 1 }, { bucket: 'overdue', id: 2 }, { bucket: 'month', id: 3 }]);
  assert.deepEqual(g.map((x) => x.key), ['overdue', 'month']);
  assert.deepEqual(g[1].items.map((i) => i.id), [1, 3]);
  assert.deepEqual(groupItems(null), []);
});

test('notification text never contains a file name and says what is needed', () => {
  assert.equal(notificationText({ needs_attention: 0 }), '');
  assert.match(notificationText({ needs_attention: 1, today: 1 }), /^1 thing needs your attention \(1 today\)/);
  const t = notificationText({ needs_attention: 5, overdue: 1, today: 1, week: 3 });
  assert.match(t, /^5 things need your attention \(1 overdue, 1 today, 3 this week\)/);
});

test('shouldNotify once a day, only when enabled and something needs attention', () => {
  const s = { needs_attention: 2 };
  assert.ok(shouldNotify({ summary: s, lastDay: '2026-12-09', today: '2026-12-10', enabled: true }));
  assert.ok(!shouldNotify({ summary: s, lastDay: '2026-12-10', today: '2026-12-10', enabled: true }));
  assert.ok(!shouldNotify({ summary: s, lastDay: null, today: '2026-12-10', enabled: false }));
  assert.ok(!shouldNotify({ summary: { needs_attention: 0 }, lastDay: null, today: 'x', enabled: true }));
});

test('dateString and presets cross month and year ends', () => {
  const now = new Date(2026, 11, 28, 15);
  assert.equal(dateString(now, 0), '2026-12-28');
  assert.equal(dateString(now, 7), '2027-01-04');
  assert.deepEqual(PRESETS.map((p) => dateString(now, p.days)), ['2026-12-29', '2027-01-04', '2027-01-27', '2027-03-29']);
});

test('labelIcon', () => {
  assert.equal(labelIcon('Warranty ends'), '🔧');
  assert.equal(labelIcon('Premium due'), '🛡️');
  assert.equal(labelIcon('Expires'), '⏳');
  assert.equal(labelIcon('Reminder'), '🔔');
});
