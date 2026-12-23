import React, { useEffect, useRef, useState } from 'react';
import { Pause, Play, X, RotateCcw, Cloud, Lock, ExternalLink } from 'lucide-react';
import api from '../api';
import { formatBytes } from '../utils';
import { transferTitle, percent, timeLeft, conflictQuestion } from './explorerUtils.mjs';
import { silentText } from '../work/workUtils.mjs';

// ---------------------------------------------------------------------------
// Copy / move progress (bottom of the file browser)
// ---------------------------------------------------------------------------
export function TransfersPanel({ onFinished, wake = 0 }) {
  const [jobs, setJobs] = useState([]);
  const [hidden, setHidden] = useState(new Set());
  const seen = useRef(new Map());
  const mountedAt = useRef(Date.now() / 1000 - 1);
  const pollNow = useRef(() => {});

  useEffect(() => {
    let stop = false;
    let timer;
    const poll = async () => {
      try {
        const res = await api.get('/explorer/transfers');
        if (stop) return;
        const list = res.data.jobs || [];
        setJobs(list);
        for (const j of list) {
          const before = seen.current.get(j.id);
          const ended = ['done', 'cancelled', 'failed'].includes(j.state);
          // Report each job once when it ends, including ones that finished
          // between two polls (small copies take milliseconds).
          if (ended && before !== j.state && (before || j.finished >= mountedAt.current)) onFinished?.(j);
          seen.current.set(j.id, j.state);
        }
        const active = list.some((j) => ['preparing', 'running', 'paused', 'cancelling'].includes(j.state));
        timer = setTimeout(poll, active ? 500 : 2000);
      } catch {
        timer = setTimeout(poll, 3000);
      }
    };
    pollNow.current = () => { clearTimeout(timer); poll(); };
    poll();
    return () => { stop = true; clearTimeout(timer); };
  }, [onFinished]);
  useEffect(() => { if (wake) pollNow.current(); }, [wake]);

  const visible = jobs.filter((j) => !hidden.has(j.id) && (!j.finished || Date.now() / 1000 - j.finished < 600));
  if (!visible.length) return null;
  const control = (id, action) => api.post(`/explorer/transfer/${id}/${action}`).catch(() => {});

  return (
    <div className="border-t border-slate-700/60 bg-slate-900/80 px-4 py-2 space-y-2 max-h-56 overflow-auto" aria-label="Copy and move progress">
      {visible.map((j) => {
        const active = ['preparing', 'running', 'paused', 'cancelling'].includes(j.state);
        return (
          <div key={j.id} className="text-xs text-slate-300">
            <div className="flex items-center gap-2">
              <span className="flex-1 truncate font-medium">{transferTitle(j)}</span>
              {active && (
                <>
                  <span className="text-slate-500">
                    {formatBytes(j.done_bytes)} of {formatBytes(j.total_bytes)}
                    {j.state === 'running' && j.bytes_per_second ? ` · ${formatBytes(j.bytes_per_second)}/s · ${timeLeft(j.seconds_left)}` : ''}
                  </span>
                  {j.state === 'cancelling' ? null : j.state === 'paused'
                    ? <button className="btn-ghost p-1" title="Resume" onClick={() => control(j.id, 'resume')}><Play className="w-3.5 h-3.5" /></button>
                    : <button className="btn-ghost p-1" title="Pause" onClick={() => control(j.id, 'pause')}><Pause className="w-3.5 h-3.5" /></button>}
                  <button className="btn-ghost p-1 text-red-400" title="Stop" disabled={j.state === 'cancelling'} onClick={() => control(j.id, 'cancel')}><X className="w-3.5 h-3.5" /></button>
                </>
              )}
              {!active && (
                <button className="btn-ghost p-1" title="Hide" onClick={() => setHidden(new Set([...hidden, j.id]))}><X className="w-3.5 h-3.5" /></button>
              )}
            </div>
            {active && (
              <div className="mt-1 h-1.5 rounded bg-slate-700 overflow-hidden" role="progressbar" aria-valuenow={percent(j)} aria-valuemin={0} aria-valuemax={100}>
                <div className={`h-full ${j.state === 'paused' ? 'bg-amber-500' : 'bg-brand-500'}`} style={{ width: percent(j) + '%' }} />
              </div>
            )}
            {active && j.state === 'cancelling' && <p className="mt-0.5 text-slate-400">Stopping. What was already copied or moved stays there.</p>}
            {active && j.silent_drives?.length > 0
              ? <p className="mt-0.5 text-amber-300">{silentText(j.silent_drives)}. It goes on when the drive is back, or press Stop.</p>
              : active && j.current && <p className="mt-0.5 truncate text-slate-500">{j.current}</p>}
            {j.state === 'failed' && j.errors.length > 0 && <p className="mt-0.5 text-amber-300">{j.errors[j.errors.length - 1]}</p>}
            {!active && j.state !== 'failed' && (j.error_count > 0 || j.skipped_count > 0 || j.replaced.length > 0) && (
              <details className="mt-1 text-slate-400">
                <summary className="cursor-pointer">
                  {[j.error_count && `${j.error_count} not done`, j.skipped_count && `${j.skipped_count} skipped`,
                    j.replaced.length && `${j.replaced.length} replaced (old ones are in the Recycle Bin)`].filter(Boolean).join(' · ')}
                </summary>
                <ul className="mt-1 space-y-0.5">
                  {[...j.errors, ...j.skipped].slice(0, 20).map((e, i) => <li key={i} className="truncate" title={e}>{e}</li>)}
                </ul>
              </details>
            )}
          </div>
        );
      })}
    </div>
  );
}

// ---------------------------------------------------------------------------
// "Already in this folder": Replace / Skip / Keep both
// ---------------------------------------------------------------------------
export function ConflictDialog({ conflicts, onChoose, onCancel }) {
  const first = useRef(null);
  useEffect(() => { first.current?.focus(); }, []);
  const folders = conflicts.some((c) => c.src_is_dir && c.target_is_dir);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50" role="dialog" aria-modal="true" aria-labelledby="conflict-title"
      onKeyDown={(e) => e.key === 'Escape' && onCancel()}>
      <div className="w-[440px] rounded-xl border border-slate-700 bg-slate-900 p-5 shadow-2xl">
        <h2 id="conflict-title" className="text-base font-semibold text-white">{conflictQuestion(conflicts)}</h2>
        {conflicts.length > 1 && (
          <ul className="mt-2 max-h-32 overflow-auto text-xs text-slate-400">
            {conflicts.slice(0, 50).map((c) => <li key={c.src} className="truncate">{c.name}</li>)}
          </ul>
        )}
        <div className="mt-4 grid gap-2">
          <button ref={first} className="btn-primary justify-start" onClick={() => onChoose('keep_both')}>
            Keep both <span className="ml-auto text-xs opacity-75">adds “(1)” to the new name</span>
          </button>
          <button className="btn-ghost justify-start border border-slate-700" onClick={() => onChoose('replace')}>
            Replace <span className="ml-auto text-xs text-slate-500">{folders ? 'folders are merged; ' : ''}old files go to the Recycle Bin</span>
          </button>
          <button className="btn-ghost justify-start border border-slate-700" onClick={() => onChoose('skip')}>
            Skip these <span className="ml-auto text-xs text-slate-500">only the others are done</span>
          </button>
          <button className="btn-ghost text-slate-400" onClick={onCancel}>Cancel</button>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Properties (right side)
// ---------------------------------------------------------------------------
const when = (t) => (t ? new Date(t * 1000).toLocaleString() : '—');

export function PropertiesPanel({ path, onClose }) {
  const [info, setInfo] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    setInfo(null); setError('');
    if (!path) return;
    api.get('/explorer/properties', { params: { path } })
      .then((r) => setInfo(r.data))
      .catch((e) => setError(e.response?.data?.detail || 'Could not read this item'));
  }, [path]);
  const row = (label, value) => (
    <div className="grid grid-cols-[90px_1fr] gap-2 py-1 border-b border-slate-800">
      <dt className="text-slate-500">{label}</dt><dd className="text-slate-200 break-all">{value}</dd>
    </div>
  );
  return (
    <aside className="w-72 flex-shrink-0 border-l border-slate-700/50 p-4 overflow-auto text-xs" aria-label="Properties">
      <div className="flex items-center justify-between mb-3">
        <h2 className="text-sm font-semibold text-white">Properties</h2>
        <button className="btn-ghost p-1" onClick={onClose} title="Close"><X className="w-4 h-4" /></button>
      </div>
      {error && <p className="text-red-300">{error}</p>}
      {!info && !error && <p className="text-slate-500">Reading…</p>}
      {info && (
        <>
          <p className="text-sm text-white break-all mb-2">{info.name}</p>
          <dl>
            {row('Type', info.type)}
            {row('Where', info.location)}
            {row('Size', info.is_dir
              ? `${formatBytes(info.size_bytes)}${info.size_complete ? '' : '+ (still counting stopped)'}`
              : formatBytes(info.size_bytes))}
            {info.is_dir && row('Contains', `${info.files.toLocaleString()} files, ${info.folders.toLocaleString()} folders`)}
            {row('Created', when(info.created))}
            {row('Modified', when(info.modified))}
            {row('Opened', when(info.accessed))}
            {row('Flags', [info.readonly && 'Read-only', info.hidden && 'Hidden', info.system && 'System',
              info.compressed && 'Compressed', info.encrypted && 'Encrypted'].filter(Boolean).join(', ') || 'None')}
          </dl>
          {info.cloud && (
            <p className="mt-3 flex items-center gap-1 text-sky-300"><Cloud className="w-3.5 h-3.5" />
              {info.cloud === 'online' ? 'Online only: opening it downloads it from OneDrive' : 'Always kept on this PC'}</p>
          )}
          {info.protected && (
            <p className="mt-2 flex items-center gap-1 text-amber-300"><Lock className="w-3.5 h-3.5" />
              Protected: Adukku will not move, rename or delete this</p>
          )}
          {window.electron?.platform === 'win32' && (
            <button className="btn-ghost mt-4 w-full border border-slate-700 text-xs"
              onClick={() => api.post('/explorer/windows-properties', { path })}>
              <ExternalLink className="w-3.5 h-3.5" /> Windows Properties (security, versions)…
            </button>
          )}
        </>
      )}
    </aside>
  );
}

// ---------------------------------------------------------------------------
// Recycle Bin
// ---------------------------------------------------------------------------
export function RecycleBinView({ onRestored }) {
  const [data, setData] = useState(null);
  const [selected, setSelected] = useState(new Set());
  const [message, setMessage] = useState('');
  const load = () => api.get('/explorer/recycle-bin').then((r) => setData(r.data)).catch(() => setData({ items: [], error: true }));
  useEffect(() => { load(); }, []);

  const restore = async (ids) => {
    const r = await api.post('/explorer/recycle-bin/restore', { ids });
    const n = r.data.restored.length;
    setMessage(`${n} item${n === 1 ? '' : 's'} put back${r.data.errors.length ? ` · ${r.data.errors.length} not: ${r.data.errors[0]}` : ''}`);
    setSelected(new Set());
    load();
    onRestored?.();
  };

  if (!data) return <p className="p-6 text-sm text-slate-500">Reading the Recycle Bin…</p>;
  if (data.supported === false) return <p className="p-6 text-sm text-slate-500">The Recycle Bin view works on Windows.</p>;
  return (
    <div className="p-3">
      <div className="flex items-center gap-3 mb-2 text-xs text-slate-400">
        <span>{data.count.toLocaleString()} items · {formatBytes(data.bytes)}</span>
        <button className="btn-primary text-xs py-1" disabled={!selected.size} onClick={() => restore([...selected])}>
          <RotateCcw className="w-3.5 h-3.5" /> Put back {selected.size || ''}
        </button>
        <span className="ml-auto">Emptying the bin is left to Windows, so nothing is deleted for good by mistake.</span>
      </div>
      {message && <p className="mb-2 text-xs text-emerald-300" role="status">{message}</p>}
      {data.items.length === 0 ? <p className="p-6 text-center text-slate-500">The Recycle Bin is empty</p> : (
        <table className="w-full text-sm">
          <thead><tr className="text-xs text-slate-500 border-b border-slate-700/50">
            <th className="text-left px-2 py-1 font-medium">Name</th>
            <th className="text-left px-2 py-1 font-medium">Was in</th>
            <th className="text-right px-2 py-1 font-medium w-28">Deleted</th>
            <th className="text-right px-2 py-1 font-medium w-20">Size</th>
            <th className="w-24" />
          </tr></thead>
          <tbody>
            {data.items.map((it) => (
              <tr key={it.id} className={`cursor-pointer ${selected.has(it.id) ? 'bg-brand-600/20' : 'hover:bg-slate-700/30'}`}
                onClick={(e) => {
                  const next = new Set(e.ctrlKey || e.metaKey ? selected : []);
                  if (next.has(it.id)) next.delete(it.id); else next.add(it.id);
                  setSelected(next);
                }}>
                <td className="px-2 py-1 truncate max-w-[240px]">{it.name}</td>
                <td className="px-2 py-1 truncate max-w-[300px] text-xs text-slate-500" title={it.folder}>{it.folder}</td>
                <td className="px-2 py-1 text-right text-xs text-slate-500">{new Date(it.deleted_at * 1000).toLocaleDateString()}</td>
                <td className="px-2 py-1 text-right text-xs text-slate-500">{formatBytes(it.size_bytes)}</td>
                <td className="px-2 py-1 text-right">
                  <button className="text-xs text-brand-400 hover:underline" onClick={(e) => { e.stopPropagation(); restore([it.id]); }}>Put back</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
