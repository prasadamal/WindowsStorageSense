/**
 * Coming up: what is about to run out or fall due.
 *
 * Two sources: dates the app found inside your documents ("valid till",
 * "renewal due"...) and reminders you set yourself. Only the date and a short
 * label are kept from documents, never the text around it.
 */

import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Bell, Check, FolderOpen, ExternalLink } from 'lucide-react';
import api from '../api';
import { useToast } from '../components/Toast';
import { Skeleton } from '../components/Skeleton';
import { dueLabel, groupItems, labelIcon } from '../comingup/comingUpUtils.mjs';
import { KEY_ENABLED, noticesEnabled } from '../comingup/useComingUpNotice';
import { opensInViewer } from '../find/findUtils.mjs';

const dateText = (ts) => new Date(ts * 1000).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });

export function ComingUpRow({ item, onDone, onOpen }) {
  const done = item.source === 'reminder' ? 'Done' : 'I’ve dealt with this';
  return (
    <li className="flex items-center gap-3 px-3 py-2.5">
      <span className="text-xl" aria-hidden="true">{labelIcon(item.label)}</span>
      <div className="min-w-0 flex-1">
        <button type="button" className="block max-w-full truncate text-left text-sm font-medium text-slate-100 hover:underline" title={item.path} onClick={() => onOpen(item)}>{item.title}</button>
        <p className={'text-xs ' + (item.bucket === 'overdue' ? 'text-rose-300' : 'text-slate-400')}>
          {item.label} · {dateText(item.ts)} · {dueLabel(item.days)}
          {item.note ? ' · ' + item.note : ''}
        </p>
        {item.collections?.length > 0 && <p className="mt-0.5 text-[10px] text-slate-500">{item.collections.join(' · ')}</p>}
      </div>
      <button type="button" className="btn-ghost flex items-center gap-1 border border-slate-700 px-2 py-1 text-xs" onClick={() => onDone(item)}>
        <Check className="h-3 w-3" /> {done}
      </button>
      <button type="button" aria-label={'Show ' + item.title + ' in folder'} className="text-slate-500 hover:text-white" onClick={() => window.electron?.showInFolder?.(item.path)}>
        <FolderOpen className="h-4 w-4" />
      </button>
    </li>
  );
}

export function useComingUp(days = 90) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const load = useCallback(async () => {
    try { setData((await api.get('/coming-up', { params: { days } })).data); setError(null); }
    catch (err) { setError(err); }
  }, [days]);
  useEffect(() => { load(); }, [load]);
  return { data, error, reload: load };
}

export function useComingUpActions(reload) {
  const navigate = useNavigate();
  const { toast } = useToast();
  const done = async (item) => {
    try {
      if (item.source === 'reminder') await api.post('/reminders/' + item.id.replace('rem:', '') + '/done');
      else await api.post('/coming-up/dismiss', { path: item.path, ts: item.ts, label: item.label });
      reload();
    } catch (err) { toast.error(err.message); }
  };
  const open = (item) => {
    const ext = '.' + item.path.split('.').pop().toLowerCase();
    if (opensInViewer(ext)) navigate('/view', { state: { path: item.path } });
    else window.electron?.openFile?.(item.path);
  };
  return { done, open };
}

export default function ComingUpPage() {
  const [days, setDays] = useState(90);
  const { data, error, reload } = useComingUp(days);
  const { done, open } = useComingUpActions(reload);
  const [notify, setNotify] = useState(noticesEnabled());
  const groups = groupItems(data?.items);

  const toggle = (on) => {
    setNotify(on);
    try { localStorage.setItem(KEY_ENABLED, on ? 'on' : 'off'); } catch { /* ignore */ }
  };

  return (
    <div className="mx-auto max-w-3xl p-6">
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-bold text-white"><Bell className="h-5 w-5 text-brand-400" /> Coming up</h1>
          <p className="text-sm text-slate-400">Passports, policies, warranties and bills that are about to run out, plus your own reminders.</p>
        </div>
        <label className="flex items-center gap-2 text-xs text-slate-300">
          Show the next
          <select className="rounded bg-slate-800 px-1.5 py-1" value={days} onChange={(e) => setDays(Number(e.target.value))}>
            <option value={30}>30 days</option><option value={90}>3 months</option><option value={180}>6 months</option><option value={365}>a year</option>
          </select>
        </label>
      </div>
      {error && <div role="alert" className="rounded-lg border border-rose-800 p-3 text-sm text-rose-200">{error.message}</div>}
      {!data && !error && <div className="space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-14 w-full rounded-lg" />)}</div>}
      {data && !groups.length && (
        <div className="card text-sm text-slate-300">
          <p className="font-medium text-white">Nothing coming up</p>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-slate-400">
            <li>The app looks for dates written in your documents, such as “valid till 31/03/2027” or “renewal due”. Turn on <b>Find</b> and index your folders so it can.</li>
            <li>Or press the 🔔 on any search result to set your own reminder.</li>
          </ul>
        </div>
      )}
      {groups.map((g) => (
        <section key={g.key} className="mb-5">
          <h2 className={'mb-1.5 text-xs font-semibold uppercase tracking-widest ' + (g.key === 'overdue' ? 'text-rose-300' : 'text-slate-500')}>{g.title} · {g.items.length}</h2>
          <ul className="divide-y divide-slate-700/40 rounded-xl border border-slate-700/40">
            {g.items.map((i) => <ComingUpRow key={i.id} item={i} onDone={done} onOpen={open} />)}
          </ul>
        </section>
      ))}
      <label className="mt-6 flex items-start gap-2 text-xs text-slate-300">
        <input type="checkbox" className="mt-0.5" checked={notify} onChange={(e) => toggle(e.target.checked)} />
        <span>Tell me once a day when something needs attention
          <span className="block text-[11px] text-slate-500">The Windows notification never names a file, only how many things need you. The app checks while it runs, also from the tray.</span>
        </span>
      </label>
    </div>
  );
}
