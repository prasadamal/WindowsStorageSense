// Pure helpers for the Home and Make-room screens (tested with `node --test`).

export function greeting(hour) {
  if (hour < 5) return 'Still up?';
  if (hour < 12) return 'Good morning';
  if (hour < 17) return 'Good afternoon';
  return 'Good evening';
}

// Small slices are merged so the bar stays readable; order is biggest first.
export function spaceSegments(library, minShare = 0.02) {
  const sorted = [...(library || [])].sort((a, b) => b.bytes - a.bytes);
  const big = sorted.filter((t) => t.share >= minShare);
  const small = sorted.filter((t) => t.share < minShare);
  if (small.length) {
    big.push({
      key: 'merged', label: 'Smaller things', emoji: '•',
      count: small.reduce((n, t) => n + t.count, 0),
      bytes: small.reduce((n, t) => n + t.bytes, 0),
      share: small.reduce((n, t) => n + t.share, 0),
    });
  }
  return big;
}

// "just now", "3 hours ago", "yesterday", "12 days ago", or a date.
export function sinceLabel(iso, now = new Date()) {
  if (!iso) return 'never';
  const d = new Date(String(iso).includes('T') || String(iso).endsWith('Z') ? iso : String(iso).replace(' ', 'T') + 'Z');
  if (Number.isNaN(d.getTime())) return 'never';
  const mins = Math.floor((now - d) / 60000);
  if (mins < 2) return 'just now';
  if (mins < 60) return mins + ' minutes ago';
  const hours = Math.floor(mins / 60);
  if (hours < 24) return hours + (hours === 1 ? ' hour ago' : ' hours ago');
  const days = Math.floor(hours / 24);
  if (days === 1) return 'yesterday';
  if (days < 30) return days + ' days ago';
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
}

export function ageLabel(days) {
  if (days == null) return '';
  if (days < 30) return days + (days === 1 ? ' day' : ' days');
  if (days < 365) { const m = Math.round(days / 30); return m + (m === 1 ? ' month' : ' months'); }
  const y = Math.floor(days / 365); const m = Math.round((days % 365) / 30);
  return y + (y === 1 ? ' year' : ' years') + (m ? ' ' + m + ' mo' : '');
}

// Where "Review" goes: the rules we can review here open the review screen, the rest have their own page.
export function reviewRoute(rule) {
  return rule.action === 'paths' ? '/make-room/' + rule.id : rule.action;
}

export function protectedNote(count) {
  if (!count) return '';
  return count + (count === 1 ? ' file in your' : ' files in your') +
    ' Tax, IDs, Insurance and other important collections ' + (count === 1 ? 'is' : 'are') + ' never suggested.';
}

export function selectionTotals(items, selected) {
  let count = 0; let bytes = 0;
  for (const it of items) if (selected.has(it.path)) { count++; bytes += it.size; }
  return { count, bytes };
}
