// Pure helpers for the Find page (unit-tested with `node --test`).

export const EXAMPLES = [
  'rent agreement my landlord sent last year',
  'the PDF with my PAN number',
  'photo of the Wi-Fi password sticker',
  'salary slip March 2024',
  'big videos in Downloads',
  'വാടക കരാർ',
];

// File types the built-in viewer can show; others open in their usual app.
const VIEWER_EXTS = new Set(('pdf jpg jpeg jfif png gif webp avif bmp heic heif tif tiff psd dng cr2 nef arw svg ' +
  'mp4 mkv avi mov webm wmv m4v mpg mpeg ts mp3 m4a aac flac wav ogg opus wma ' +
  'txt md markdown csv tsv json log xml yaml yml ini html htm js py rtf ' +
  'zip 7z rar tar gz tgz xz bz2 iso').split(' ').map((e) => '.' + e));

export function opensInViewer(ext) {
  return VIEWER_EXTS.has(String(ext || '').toLowerCase());
}

export function formatSize(bytes) {
  const n = Number(bytes) || 0;
  if (n < 1024) return n + ' B';
  const units = ['KB', 'MB', 'GB', 'TB'];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return (v >= 10 ? Math.round(v) : Math.round(v * 10) / 10) + ' ' + units[i];
}

export function formatDate(iso, now = new Date()) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const days = Math.floor((startOfDay(now) - startOfDay(d)) / 86400000);
  if (days === 0) return 'Today';
  if (days === 1) return 'Yesterday';
  if (days > 1 && days < 7) return days + ' days ago';
  const opts = { day: 'numeric', month: 'short' };
  if (d.getFullYear() !== now.getFullYear()) opts.year = 'numeric';
  return d.toLocaleDateString('en-GB', opts);
}

function startOfDay(d) {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

export function moveCursor(cursor, delta, count) {
  if (!count) return -1;
  if (cursor < 0) return delta > 0 ? 0 : count - 1;
  return Math.min(count - 1, Math.max(0, cursor + delta));
}

export function progressPercent(status) {
  if (!status || !status.total) return status?.state === 'done' ? 100 : 0;
  return Math.min(100, Math.round((status.done / status.total) * 100));
}

export function phaseLabel(status) {
  if (!status) return '';
  if (status.state === 'paused') return 'Paused' + (status.paused_reason ? ': ' + status.paused_reason : '');
  if (status.state === 'error') return 'Stopped by an error';
  if (status.state === 'cancelled') return 'Stopped';
  if (!status.running) return status.finished_at ? 'Up to date' : 'Not started';
  return {
    scanning: 'Looking through your folders',
    reading: 'Reading files',
    meaning: 'Learning what files are about',
    sorting: 'Sorting into collections',
    cleanup: 'Tidying up',
  }[status.phase] || 'Working';
}

export function shortFolder(folder, max = 60) {
  if (!folder || folder.length <= max) return folder || '';
  const sep = folder.includes('\\') ? '\\' : '/';
  const parts = folder.split(sep);
  let out = parts[parts.length - 1];
  for (let i = parts.length - 2; i > 0; i--) {
    if ((parts[i] + sep + out).length + 4 > max) break;
    out = parts[i] + sep + out;
  }
  return parts[0] + sep + '…' + sep + out;
}
