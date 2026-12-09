// Pure helpers for "Organise my PC" (tested with `node --test`).

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const KIND_WORDS = {
  photos: 'photos', screenshots: 'screenshots', videos: 'videos', music: 'music', documents: 'documents',
  archives: 'zip/rar files', installers: 'installers', ebooks: 'e-books', other: 'other files',
  movies: 'movies', tv: 'TV episodes', game_installers: 'game installers',
};

// What a whole folder was recognised as (shown as a badge in the preview).
export const FOLDER_BADGES = {
  game_installer: '🎮 Game installer', tv: '📺 TV show', movie: '🎬 Movie', album: '🖼️ Photo album',
  music: '🎵 Music album', course: '🎓 Course', documents: '📄 Documents', mixed: '📁 Folder', private: '🔒 Private',
};

export function folderBadge(op) {
  if (!op?.unit) return null;
  return FOLDER_BADGES[op.folder_type] || FOLDER_BADGES.mixed;
}

export const SCAN_MODES = [
  { id: 'libraries', title: 'My folders', text: 'Documents, Downloads, Pictures, Videos and Music (as ticked below).' },
  { id: 'deep', title: 'Deep check: every drive', text: 'Also every folder on each drive that has a job, except Windows, programs, installed games and tools.' },
  { id: 'custom', title: 'Custom', text: 'My folders, plus folders you pick.' },
];

// Windows' own folders that can move to the files drive, in plain words.
export function windowsFoldersText(folders, chosen) {
  const go = folders.filter((f) => f.can_move && chosen.includes(f.name));
  if (!go.length) return '';
  const target = go[0].target.replace(/\\[^\\]+$/, '');
  return `${list(go.map((f) => f.name))} will live in ${target}. They keep their names everywhere in Windows, so new files go there instead of C.`;
}

// "Photos/{year}/{month} {month_name}" -> "Photos\2026\03 March" (an example for the UI)
export function exampleLayoutPath(template, now = new Date(), type = 'PDFs', collection = 'Tax') {
  const y = String(now.getFullYear());
  const m = String(now.getMonth() + 1).padStart(2, '0');
  return template.replaceAll('{year}', y).replaceAll('{month}', m).replaceAll('{month_name}', MONTHS[now.getMonth()])
    .replaceAll('{type}', type).replaceAll('{collection}', collection).replaceAll('{source}', 'Downloads')
    .replaceAll('{show}', 'Breaking Bad').replaceAll('{title}', 'Inception')
    .split('/').join('\\');
}

function list(words) {
  if (words.length <= 1) return words.join('');
  return words.slice(0, -1).join(', ') + ' and ' + words[words.length - 1];
}

// A rule in plain words: "Photos and screenshots from Downloads, older than 30 days → Recycle Bin"
export function ruleSummary(rule) {
  const w = rule?.when || {};
  const t = rule?.then || {};
  const bits = [];
  bits.push(w.kinds?.length ? list(w.kinds.map((k) => KIND_WORDS[k] || k)) : 'Files');
  if (w.extensions?.length) bits.push('ending ' + list(w.extensions));
  if (w.name_contains) bits.push(`named like “${w.name_contains}”`);
  if (w.sources?.length) bits.push('from ' + list(w.sources));
  if (w.collections?.length) bits.push('in ' + list(w.collections));
  if (w.older_than_days != null) bits.push(`older than ${w.older_than_days} days`);
  if (w.newer_than_days != null) bits.push(`from the last ${w.newer_than_days} days`);
  if (w.larger_than_mb != null) bits.push(`over ${w.larger_than_mb} MB`);
  if (w.smaller_than_mb != null) bits.push(`under ${w.smaller_than_mb} MB`);
  let then = 'leave where they are';
  if (t.action === 'recycle') then = 'send to the Recycle Bin';
  if (t.action === 'move') {
    then = t.folder ? `put in ${t.folder.split('/').join('\\')}` : t.to_role === 'media' ? 'put on the media drive'
      : t.to_role === 'system' ? 'keep on this drive, tidied' : t.to_role === 'files' ? 'put on the files drive'
        : t.to_role === 'games' ? 'put on the games drive' : 'organise';
  }
  const first = bits[0].charAt(0).toUpperCase() + bits[0].slice(1);
  return [first, ...bits.slice(1)].join(', ') + ' → ' + then;
}

export function isDangerous(rule) {
  return rule?.then?.action === 'recycle' && !(rule.when?.older_than_days > 0) &&
    !(rule.when?.name_contains) && !(rule.when?.extensions?.length) && !(rule.when?.sources?.length);
}

export function validateRule(rule) {
  const w = rule?.when || {};
  const t = rule?.then || {};
  const hasCondition = (w.kinds?.length || w.extensions?.length || w.name_contains || w.sources?.length ||
    w.collections?.length || w.older_than_days != null || w.newer_than_days != null ||
    w.larger_than_mb != null || w.smaller_than_mb != null);
  if (!hasCondition) return 'Choose at least one “when”, so the rule doesn’t apply to every file.';
  if (!['keep', 'move', 'recycle'].includes(t.action)) return 'Choose what should happen.';
  if (t.folder && /(^|\/)\.\.(\/|$)|^[a-z]:|^[\\/]/i.test(t.folder)) return 'The folder must be a simple name like Tax/{year}.';
  for (const n of ['older_than_days', 'newer_than_days', 'larger_than_mb', 'smaller_than_mb']) {
    if (w[n] != null && !(Number(w[n]) >= 0)) return 'Numbers must be zero or more.';
  }
  return null;
}

export function confirmText(summary, excluded = 0, formatBytes = (b) => b + ' B') {
  const m = summary?.by_action?.move || { count: 0, bytes: 0 };
  const r = summary?.by_action?.recycle || { count: 0, bytes: 0 };
  const parts = [];
  if (m.count) parts.push(`move ${m.count} item${m.count === 1 ? '' : 's'} (${formatBytes(m.bytes)})`);
  if (r.count) parts.push(`send ${r.count} item${r.count === 1 ? '' : 's'} (${formatBytes(r.bytes)}) to the Recycle Bin`);
  if (!parts.length) return '';
  let text = 'This will ' + parts.join(' and ') + '.';
  if (excluded) text += ` ${excluded} item${excluded === 1 ? '' : 's'} you unticked will stay.`;
  return text + ' You can undo the moves afterwards.';
}

export function progressPercent(st) {
  if (!st?.bytes_total) return st?.state === 'done' ? 100 : 0;
  return Math.min(100, Math.round((st.bytes_done / st.bytes_total) * 100));
}

export const STEPS = ['Drives', 'What', 'How', 'Preview', 'Done'];
