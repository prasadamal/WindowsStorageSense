// Pure helpers for the file browser (unit-tested in explorerUtils.test.mjs).

export const RECYCLE_BIN = '::recycle-bin';

// ---------------------------------------------------------------------------
// Sorting: folders first, then by the chosen column; names compare like
// File Explorer ("file 2" before "file 10").
// ---------------------------------------------------------------------------
const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });

export function sortEntries(entries, key = 'name', dir = 'asc') {
  const sign = dir === 'desc' ? -1 : 1;
  const value = (e) => {
    if (key === 'size') return e.is_dir ? -1 : e.size_bytes || 0;
    if (key === 'modified') return e.modified || '';
    if (key === 'type') return e.is_dir ? '' : (e.extension || '');
    return e.name;
  };
  return [...entries].sort((a, b) => {
    if (a.is_dir !== b.is_dir) return a.is_dir ? -1 : 1;
    const va = value(a), vb = value(b);
    let c = typeof va === 'number' ? va - vb : collator.compare(String(va), String(vb));
    if (c === 0 && key !== 'name') c = collator.compare(a.name, b.name);
    return c * sign;
  });
}

export function nextSort(current, key) {
  if (current.key === key) return { key, dir: current.dir === 'asc' ? 'desc' : 'asc' };
  return { key, dir: key === 'modified' || key === 'size' ? 'desc' : 'asc' };
}

// ---------------------------------------------------------------------------
// Selection: click, Ctrl+click, Shift+click (range from the anchor)
// ---------------------------------------------------------------------------
export function clickSelect(paths, selected, anchor, path, { ctrl = false, shift = false } = {}) {
  if (shift && anchor && paths.includes(anchor)) {
    const a = paths.indexOf(anchor), b = paths.indexOf(path);
    const range = paths.slice(Math.min(a, b), Math.max(a, b) + 1);
    const next = ctrl ? new Set([...selected, ...range]) : new Set(range);
    return { selected: next, anchor };
  }
  if (ctrl) {
    const next = new Set(selected);
    if (next.has(path)) next.delete(path); else next.add(path);
    return { selected: next, anchor: path };
  }
  return { selected: new Set([path]), anchor: path };
}

export function arrowSelect(paths, selected, anchor, focus, step, shift) {
  if (!paths.length) return { selected, anchor, focus };
  const at = paths.indexOf(focus);
  const nextIndex = at < 0 ? (step > 0 ? 0 : paths.length - 1) : Math.min(paths.length - 1, Math.max(0, at + step));
  const target = paths[nextIndex];
  if (shift) {
    const r = clickSelect(paths, selected, anchor || focus || target, target, { shift: true });
    return { ...r, focus: target };
  }
  return { selected: new Set([target]), anchor: target, focus: target };
}

// ---------------------------------------------------------------------------
// History per tab: back / forward like a browser
// ---------------------------------------------------------------------------
export function historyPush(tab, path) {
  if (tab.history[tab.index] === path) return tab;
  const history = [...tab.history.slice(0, tab.index + 1), path].slice(-100);
  return { ...tab, path, history, index: history.length - 1 };
}

export function historyGo(tab, step) {
  const index = tab.index + step;
  if (index < 0 || index >= tab.history.length) return tab;
  return { ...tab, index, path: tab.history[index] };
}

export function newTab(path, id = Date.now() + Math.random()) {
  return { id, path, history: path ? [path] : [], index: path ? 0 : -1 };
}

export function tabTitle(path) {
  if (!path) return 'New tab';
  if (path === RECYCLE_BIN) return 'Recycle Bin';
  const trimmed = path.replace(/[\\/]+$/, '');
  const name = trimmed.split(/[\\/]/).pop();
  return name || path;
}

export function parentOf(path) {
  if (!path || path === RECYCLE_BIN) return null;
  const trimmed = path.replace(/[\\/]+$/, '');
  if (/^[A-Za-z]:$/.test(trimmed) || trimmed === '') return null;
  const i = Math.max(trimmed.lastIndexOf('\\'), trimmed.lastIndexOf('/'));
  if (i < 0) return null;
  const parent = trimmed.slice(0, i);
  if (/^[A-Za-z]:$/.test(parent)) return parent + '\\';
  return parent || '/';
}

// ---------------------------------------------------------------------------
// Drag and drop: File Explorer's rule. Same drive = move, other drive = copy;
// Ctrl forces copy, Shift forces move.
// ---------------------------------------------------------------------------
export function driveOf(path) {
  if (!path) return '';
  const unc = path.match(/^\\\\[^\\]+\\[^\\]+/);
  if (unc) return unc[0].toLowerCase();
  const m = path.match(/^([A-Za-z]):/);
  return m ? m[1].toUpperCase() + ':' : '/';
}

export function dropMode(sources, destination, { ctrl = false, shift = false } = {}) {
  if (ctrl) return 'copy';
  if (shift) return 'move';
  return sources.every((s) => driveOf(s) === driveOf(destination)) ? 'move' : 'copy';
}

const norm = (p) => (p || '').replace(/\//g, '\\').replace(/\\+$/, '').toLowerCase();

export function isInsideOrSame(child, parent) {
  const c = norm(child), p = norm(parent);
  return c === p || c.startsWith(p + '\\');
}

// A drop is refused when the folder is one of the items (or inside one), and
// pointless when every item is already in that folder.
export function canDrop(sources, destination) {
  if (!sources.length || !destination || destination === RECYCLE_BIN) return false;
  if (sources.some((s) => isInsideOrSame(destination, s))) return false;
  return sources.some((s) => norm(parentOf(s)) !== norm(destination));
}

// ---------------------------------------------------------------------------
// Transfers
// ---------------------------------------------------------------------------
export function transferTitle(job) {
  const verb = job.mode === 'move' ? 'Moving' : 'Copying';
  const done = job.mode === 'move' ? 'Moved' : 'Copied';
  const items = `${job.count} item${job.count === 1 ? '' : 's'}`;
  const to = tabTitle(job.destination);
  if (job.state === 'done') return `${done} ${items} to ${to}`;
  if (job.state === 'cancelled') return `Stopped ${verb.toLowerCase()} ${items}`;
  if (job.state === 'failed') return `Could not finish ${verb.toLowerCase()} ${items}`;
  if (job.state === 'paused') return `Paused: ${verb.toLowerCase()} ${items} to ${to}`;
  return `${verb} ${items} to ${to}`;
}

export function percent(job) {
  if (!job.total_bytes) return job.state === 'done' ? 100 : 0;
  return Math.min(100, Math.round((job.done_bytes / job.total_bytes) * 100));
}

export function timeLeft(seconds) {
  if (seconds == null) return '';
  if (seconds < 60) return `${Math.max(1, seconds)} s left`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min left`;
  const h = Math.floor(seconds / 3600), m = Math.round((seconds % 3600) / 60);
  return `${h} h ${m} min left`;
}

export function conflictQuestion(conflicts) {
  if (conflicts.length === 1) {
    const c = conflicts[0];
    return `“${c.name}” is already in this folder.`;
  }
  return `${conflicts.length} items with the same names are already in this folder.`;
}

// Thumbnails only for files that are really on this PC (asking for an
// online-only OneDrive file would download it).
export function wantsThumbnail(entry) {
  return !entry.is_dir && (entry.icon === 'image' || entry.icon === 'video') && entry.cloud !== 'online';
}
