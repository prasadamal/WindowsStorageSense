// Pure helpers for "Coming up" (tested with `node --test`).

export const BUCKETS = [
  { key: 'overdue', title: 'Overdue' },
  { key: 'today', title: 'Today' },
  { key: 'week', title: 'This week' },
  { key: 'month', title: 'This month' },
  { key: 'later', title: 'Later' },
];

export function dueLabel(days) {
  if (days === 0) return 'today';
  if (days === 1) return 'tomorrow';
  if (days === -1) return 'yesterday';
  if (days > 1) return 'in ' + days + ' days';
  return Math.abs(days) + ' days ago';
}

export function groupItems(items) {
  const groups = BUCKETS.map((b) => ({ ...b, items: [] }));
  for (const it of items || []) {
    const g = groups.find((x) => x.key === it.bucket);
    if (g) g.items.push(it);
  }
  return groups.filter((g) => g.items.length);
}

// A notification must never name a file: lock screens are not private.
export function notificationText(summary) {
  const n = summary?.needs_attention || 0;
  if (!n) return '';
  const bits = [];
  if (summary.overdue) bits.push(summary.overdue + ' overdue');
  if (summary.today) bits.push(summary.today + ' today');
  if (summary.week) bits.push(summary.week + ' this week');
  return (n === 1 ? '1 thing needs' : n + ' things need') + ' your attention (' + bits.join(', ') + '). Open the app to see what.';
}

export function shouldNotify({ summary, lastDay, today, enabled }) {
  return Boolean(enabled) && (summary?.needs_attention || 0) > 0 && lastDay !== today;
}

// Local calendar date as YYYY-MM-DD, `addDays` from `now`.
export function dateString(now, addDays = 0) {
  const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + addDays);
  const pad = (n) => String(n).padStart(2, '0');
  return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
}

export const PRESETS = [
  { key: 'tomorrow', label: 'Tomorrow', days: 1 },
  { key: 'week', label: 'In a week', days: 7 },
  { key: 'month', label: 'In a month', days: 30 },
  { key: 'quarter', label: 'In 3 months', days: 91 },
];

export function labelIcon(label) {
  if (/warranty/i.test(label)) return '🔧';
  if (/premium|policy/i.test(label)) return '🛡️';
  if (/payment|due|last date|deadline/i.test(label)) return '💳';
  if (/lease|agreement/i.test(label)) return '🏠';
  if (/reminder/i.test(label)) return '🔔';
  return '⏳';
}
