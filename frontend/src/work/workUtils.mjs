// Pure helpers for slow work (unit-tested in workUtils.test.mjs).

// "Still working" answers carry this (see backend/work.py).
export const stillWorking = (response) => (response?.status === 202 && response.data?.adukku_work) || null;

export const SHOW_AFTER = 2; // seconds: quicker things are not worth a line

const list = (names) => (names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`);
const driveName = (d) => (d.startsWith('\\\\') ? d : `Drive ${d}`);

export function silentText(drives) {
  if (!drives?.length) return '';
  return drives.length === 1 ? `${driveName(drives[0])} is not answering` : `${list(drives.map(driveName))} are not answering`;
}

export function elapsed(seconds) {
  const s = Math.max(0, Math.round(seconds || 0));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${s % 60} s`;
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}

// The two halves of a line in the bar: what is going on, and the detail.
export function workLine(w) {
  const label = w.label && w.label !== 'Working' ? w.label : 'Working on it';
  if (w.state === 'stopping') return { text: w.changes ? `${label}: stopping after the current file` : `${label}: stopping`, detail: '' };
  const silent = silentText(w.silent_drives);
  if (silent) return { text: `${label}: ${silent.toLowerCase().startsWith('drive') ? silent[0].toLowerCase() + silent.slice(1) : silent}`, detail: 'It may be asleep, unplugged or off the network. The rest of Adukku keeps working.' };
  if (w.found) return { text: `${label}: ${w.found.toLocaleString()} files found`, detail: '' };
  if (w.total > 1) return { text: `${label}: ${w.done || 0} of ${w.total}`, detail: '' };
  return { text: label, detail: '' };
}

// Longest-running first; quick things never flash up.
export function visibleWork(works) {
  return works.filter((w) => w.seconds >= SHOW_AFTER || w.state === 'stopping').sort((a, b) => b.seconds - a.seconds);
}

// How long to wait before asking again: soon at first, then twice a second.
export const pollDelay = (n) => Math.min(500, 120 + n * 60);

export function backendMessage(state, now = 0) {
  switch (state?.status) {
    case 'silent': return { tone: 'warn', text: 'Adukku’s background part is not answering. It is restarted by itself if it stays silent.', action: 'Restart it now' };
    case 'restarting': return { tone: 'warn', text: state.why === 'crashed' ? 'Adukku’s background part stopped. Starting it again…' : 'Restarting Adukku’s background part…' };
    case 'failed': return { tone: 'bad', text: 'Adukku’s background part keeps stopping, so your files can’t be shown right now. Nothing on your PC was changed by this.', action: 'Try again' };
    default: return null;
  }
}
