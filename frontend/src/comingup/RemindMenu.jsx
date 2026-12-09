import React, { useEffect, useRef, useState } from 'react';
import { Bell } from 'lucide-react';
import api from '../api';
import { useToast } from '../components/Toast';
import { PRESETS, dateString } from './comingUpUtils.mjs';

/** A small bell button: "remind me about this file" tomorrow / in a week / ... / on a date. */
export default function RemindMenu({ path, name, className = '' }) {
  const { toast } = useToast();
  const [open, setOpen] = useState(false);
  const [custom, setCustom] = useState('');
  const box = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const close = (e) => { if (!box.current?.contains(e.target)) setOpen(false); };
    const esc = (e) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', esc);
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', esc); };
  }, [open]);

  const save = async (at) => {
    try {
      await api.post('/reminders', { path, at });
      toast.success('We’ll remind you on ' + at);
      setOpen(false);
    } catch (err) { toast.error(err.message); }
  };

  return (
    <span className={'relative inline-block ' + className} ref={box}>
      <button type="button" className="btn-ghost p-1.5" title="Remind me about this file" aria-haspopup="menu" aria-expanded={open}
        aria-label={'Remind me about ' + name} onClick={() => setOpen((o) => !o)}>
        <Bell className="h-4 w-4" />
      </button>
      {open && (
        <div role="menu" className="absolute right-0 z-20 mt-1 w-52 rounded-xl border border-slate-700 bg-slate-900 p-2 shadow-2xl">
          <p className="px-2 pb-1 text-[11px] text-slate-500">Remind me…</p>
          {PRESETS.map((p) => (
            <button key={p.key} type="button" role="menuitem" className="block w-full rounded px-2 py-1.5 text-left text-sm text-slate-200 hover:bg-slate-800"
              onClick={() => save(dateString(new Date(), p.days))}>{p.label}</button>
          ))}
          <div className="mt-1 flex items-center gap-1 border-t border-slate-700/60 pt-2">
            <input type="date" aria-label="Pick a date" className="min-w-0 flex-1 rounded bg-slate-800 px-1.5 py-1 text-xs text-slate-200"
              min={dateString(new Date(), 1)} value={custom} onChange={(e) => setCustom(e.target.value)} />
            <button type="button" className="btn-ghost border border-slate-700 px-2 py-1 text-xs" disabled={!custom} onClick={() => save(custom)}>Set</button>
          </div>
        </div>
      )}
    </span>
  );
}
