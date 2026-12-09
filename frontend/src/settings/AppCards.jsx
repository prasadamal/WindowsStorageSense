import React, { useEffect, useState } from 'react';
import { Download, RefreshCw, Keyboard } from 'lucide-react';

function Toggle({ on, onChange, label, disabled }) {
  return (
    <button role="switch" aria-checked={on} aria-label={label} disabled={disabled} onClick={() => onChange(!on)}
      className={`w-12 h-6 rounded-full transition-colors flex-shrink-0 disabled:opacity-40 ${on ? 'bg-brand-600' : 'bg-slate-700'}`}>
      <div className={`w-4 h-4 bg-white rounded-full mx-1 transition-transform ${on ? 'translate-x-6' : 'translate-x-0'}`} />
    </button>
  );
}

export function useUpdateState() {
  const [st, setSt] = useState(null);
  useEffect(() => {
    const u = window.electron?.updates;
    if (!u) return undefined;
    u.get().then(setSt).catch(() => {});
    return u.onState(setSt);
  }, []);
  return st;
}

export function updateMessage(st) {
  if (!st) return '';
  if (st.unavailable) return st.unavailable;
  switch (st.status) {
    case 'checking': return 'Checking…';
    case 'downloading': return `Downloading version ${st.version} (${st.percent}%)…`;
    case 'ready': return `Version ${st.version} is ready. Restart Adukku to finish, or it installs when you quit.`;
    case 'none': return 'You have the latest version.';
    case 'error': return st.error;
    default: return st.auto ? 'Adukku checks once a day.' : 'Automatic checks are off.';
  }
}

export function UpdatesCard() {
  const st = useUpdateState();
  if (!window.electron?.updates) return null;
  const busy = st?.status === 'checking' || st?.status === 'downloading';
  return (
    <div className="card space-y-3">
      <div className="flex items-start gap-4">
        <div className="flex-1">
          <h2 className="font-semibold text-white">Updates</h2>
          <p className="text-xs text-slate-400 mt-1">
            Version {st?.current || '…'}. New versions download in the background from the project&apos;s GitHub releases.
            Nothing about your files is sent; this is the only connection Adukku makes by itself.
          </p>
        </div>
        <Toggle label="Update automatically" on={Boolean(st?.auto)} disabled={!st || Boolean(st.unavailable)}
          onChange={(v) => window.electron.updates.setAuto(v)} />
      </div>
      <p className="text-sm text-slate-300" role="status">{updateMessage(st)}</p>
      <div className="flex gap-2">
        <button className="btn-secondary text-sm flex items-center gap-2" disabled={!st || st.unavailable || busy}
          onClick={() => window.electron.updates.check()}>
          <RefreshCw className={`w-4 h-4 ${busy ? 'animate-spin' : ''}`} /> Check now
        </button>
        {st?.status === 'ready' && (
          <button className="btn-primary text-sm flex items-center gap-2" onClick={() => window.electron.updates.install()}>
            <Download className="w-4 h-4" /> Restart and update
          </button>
        )}
      </div>
    </div>
  );
}

export function WinECard() {
  const [st, setSt] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { window.electron?.getWinE?.().then(setSt).catch(() => {}); }, []);
  if (!window.electron?.getWinE) return null;
  const change = async (v) => {
    setBusy(true);
    const ok = await window.electron.setWinE(v);
    setSt(await window.electron.getWinE());
    setBusy(false);
    if (!ok) window.alert('Windows did not accept the change.');
  };
  return (
    <div className="card flex items-start gap-4">
      <Keyboard className="w-5 h-5 text-slate-400 mt-0.5" />
      <div className="flex-1">
        <h2 className="font-semibold text-white">Open Adukku with Win+E</h2>
        <p className="text-xs text-slate-400 mt-1">
          Pressing Win+E opens Adukku&apos;s Files instead of File Explorer. Only for your Windows account; turn it off
          to get File Explorer back. Folders opened from other apps still open in File Explorer.
        </p>
        {st && !st.available && <p className="text-xs text-amber-300 mt-1">{st.reason}</p>}
      </div>
      <Toggle label="Open Adukku with Win+E" on={Boolean(st?.enabled)} disabled={!st?.available || busy} onChange={change} />
    </div>
  );
}

export function UpdateBanner() {
  const st = useUpdateState();
  const [hidden, setHidden] = useState(false);
  if (!st || st.status !== 'ready' || hidden) return null;
  return (
    <div role="status" className="flex items-center gap-3 px-4 py-1.5 bg-brand-600/20 border-b border-brand-700/40 text-xs text-slate-200">
      <Download className="w-3.5 h-3.5" />
      <span className="flex-1">Adukku {st.version} is ready.</span>
      <button className="btn-primary text-xs py-0.5" onClick={() => window.electron.updates.install()}>Restart now</button>
      <button className="text-slate-400 hover:text-white" onClick={() => setHidden(true)}>Later</button>
    </div>
  );
}
