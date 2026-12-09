/**
 * Review one "Make room" rule: see exactly which files, untick any you want to
 * keep, then move the rest to the Recycle Bin (after a dry run and a confirm).
 */

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, FolderOpen, Trash2 } from 'lucide-react';
import api from '../api';
import { formatBytes, reportDeleteResult } from '../utils';
import { useToast } from '../components/Toast';
import { Skeleton } from '../components/Skeleton';
import { ageLabel, selectionTotals } from '../home/homeUtils.mjs';

export default function CleanupReviewPage() {
  const { ruleId } = useParams();
  const navigate = useNavigate();
  const { toast } = useToast();
  const [rule, setRule] = useState(null);
  const [error, setError] = useState(null);
  const [selected, setSelected] = useState(new Set());
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setRule(null);
    try {
      const { data } = await api.get('/cleanup/rule/' + encodeURIComponent(ruleId), { params: { limit: 1000 } });
      setRule(data);
      setSelected(new Set(data.items.map((i) => i.path)));
      setError(null);
    } catch (err) { setError(err); }
  }, [ruleId]);
  useEffect(() => { load(); }, [load]);

  const items = rule?.items || [];
  const totals = useMemo(() => selectionTotals(items, selected), [items, selected]);
  const toggle = (path) => setSelected((s) => { const n = new Set(s); n.has(path) ? n.delete(path) : n.add(path); return n; });

  const apply = async () => {
    const paths = items.filter((i) => selected.has(i.path)).map((i) => i.path);
    if (!paths.length) return;
    setBusy(true);
    try {
      const preview = await api.post('/files/delete', { paths, dry_run: true });
      const n = preview.data.deleted;
      const skipped = preview.data.skipped?.length || 0;
      if (!n) { toast.info('Nothing can be removed from this selection' + (skipped ? ` (${skipped} protected)` : '')); return; }
      if (!window.confirm(`Move ${n} file${n === 1 ? '' : 's'} (${formatBytes(preview.data.bytes)}) to the Recycle Bin? You can restore them from there.`)) return;
      const res = await api.post('/files/delete', { paths });
      reportDeleteResult(toast, res.data, { noun: 'file' });
      load();
    } catch (err) { toast.error(err.message); }
    finally { setBusy(false); }
  };

  return (
    <div className="mx-auto max-w-4xl p-6">
      <button type="button" className="mb-3 flex items-center gap-1 text-xs text-slate-400 hover:text-white" onClick={() => navigate('/home')}>
        <ArrowLeft className="h-3.5 w-3.5" /> Back to Home
      </button>
      {error && <div role="alert" className="rounded-lg border border-rose-800 p-3 text-sm text-rose-200">{error.message}</div>}
      {!rule && !error && <div className="space-y-2">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-12 w-full rounded-lg" />)}</div>}
      {rule && (
        <>
          <h1 className="flex items-center gap-2 text-xl font-bold text-white"><span aria-hidden="true">{rule.emoji}</span> {rule.title}</h1>
          <p className="text-sm text-slate-400">{rule.rule}</p>
          {!items.length ? (
            <div className="card mt-4 text-sm text-slate-400">Nothing left here. 🎉</div>
          ) : (
            <>
              <div className="sticky top-0 z-10 mt-4 flex flex-wrap items-center gap-3 rounded-xl border border-slate-700/50 bg-slate-900/95 p-3 backdrop-blur">
                <label className="flex items-center gap-2 text-xs text-slate-300">
                  <input type="checkbox" checked={selected.size === items.length} onChange={(e) => setSelected(e.target.checked ? new Set(items.map((i) => i.path)) : new Set())} />
                  Select all
                </label>
                <span className="flex-1 text-sm text-slate-300">{totals.count} selected · <b className="text-white">{formatBytes(totals.bytes)}</b></span>
                <button type="button" className="btn-danger flex items-center gap-2 px-3 py-1.5 text-sm" onClick={apply} disabled={busy || !totals.count}>
                  <Trash2 className="h-4 w-4" /> Move to Recycle Bin
                </button>
              </div>
              <ul className="mt-3 divide-y divide-slate-700/40 rounded-xl border border-slate-700/40">
                {items.map((i) => (
                  <li key={i.path} className="flex items-center gap-3 px-3 py-2.5">
                    <input type="checkbox" aria-label={'Select ' + i.name} checked={selected.has(i.path)} onChange={() => toggle(i.path)} />
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm text-slate-100" title={i.path}>{i.name}</p>
                      <p className="truncate text-xs text-slate-500" title={i.folder}>{i.folder} · untouched for {ageLabel(i.age_days)}</p>
                    </div>
                    <span className="w-20 flex-shrink-0 text-right text-sm text-slate-300">{formatBytes(i.size)}</span>
                    <button type="button" aria-label={'Show ' + i.name + ' in folder'} className="text-slate-500 hover:text-white" onClick={() => window.electron?.showInFolder?.(i.path)}>
                      <FolderOpen className="h-4 w-4" />
                    </button>
                  </li>
                ))}
              </ul>
              {rule.count > items.length && <p className="mt-2 text-xs text-slate-500">Showing the biggest {items.length} of {rule.count}. Review again after this to see the rest.</p>}
            </>
          )}
        </>
      )}
    </div>
  );
}
