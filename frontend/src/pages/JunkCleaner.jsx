import React, { useEffect, useState } from 'react';
import { Trash2, RefreshCw, AlertTriangle } from 'lucide-react';
import api from '../api';
import { formatBytes } from '../utils';

export default function JunkCleaner() {
  const [categories, setCategories] = useState([]);
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState(new Set());
  const [cleaning, setCleaning] = useState(false);
  const [result, setResult] = useState(null);

  const loadJunk = async () => {
    setLoading(true);
    try {
      const res = await api.get('/junk/scan');
      const cats = (res.data.categories || []).filter((c) => c.exists && c.size_bytes > 0);
      setCategories(cats);
      setSelected((prev) => new Set([...prev].filter((id) => cats.some((c) => c.id === id && c.can_clean))));
    } catch {}
    setLoading(false);
  };

  useEffect(() => {
    loadJunk();
  }, []);

  const cleanable = categories.filter((c) => c.can_clean);

  const toggleAll = () => {
    if (selected.size === cleanable.length) setSelected(new Set());
    else setSelected(new Set(cleanable.map((c) => c.id)));
  };

  const toggle = (id) => {
    if (!cleanable.some((c) => c.id === id)) return;
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const totalSelected = categories
    .filter((c) => selected.has(c.id))
    .reduce((acc, c) => acc + c.size_bytes, 0);

  const handleClean = async () => {
    if (selected.size === 0) return;
    const emptiesBin = selected.has('recycle_bin');
    const confirmed = window.confirm(
      `This will clean ${formatBytes(totalSelected)} of junk.\n\n` +
      'Junk files are moved to the Recycle Bin.' +
      (emptiesBin ? '\nThe Recycle Bin will be emptied: its current contents are deleted permanently.' : '') +
      '\n\nContinue?'
    );
    if (!confirmed) return;
    setCleaning(true);
    try {
      const res = await api.post('/junk/delete', {
        category_ids: Array.from(selected),
      });
      setResult(res.data);
      setSelected(new Set());
      loadJunk();
    } catch (err) { setResult({ failed: err.message }); }
    setCleaning(false);
  };

  const totalJunk = categories.reduce((acc, c) => acc + c.size_bytes, 0);

  return (
    <div className="p-6 space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">Junk Cleaner</h1>
          <p className="text-slate-400 text-sm">Select categories to clean. Nothing is removed without your confirmation, and files go to the Recycle Bin.</p>
        </div>
        <button onClick={loadJunk} className="btn-secondary flex items-center gap-2 text-sm">
          <RefreshCw className="w-4 h-4" /> Rescan
        </button>
      </div>

      {totalJunk > 0 && (
        <div className="card bg-yellow-500/10 border-yellow-500/30">
          <div className="flex items-center gap-3">
            <AlertTriangle className="w-5 h-5 text-yellow-400" />
            <div>
              <p className="font-semibold text-white">{formatBytes(totalJunk)} of junk detected</p>
              <p className="text-sm text-slate-400">Across {categories.length} categories</p>
            </div>
          </div>
        </div>
      )}

      {result && (
        <div className="card bg-green-500/10 border-green-500/30">
          <p className="text-green-300 font-medium">
            {result.moved_to_recycle_bin_bytes > 0 && `Moved ${formatBytes(result.moved_to_recycle_bin_bytes)} to the Recycle Bin. `}
            {result.permanently_freed_bytes > 0 && `Emptied the Recycle Bin (${formatBytes(result.permanently_freed_bytes)} freed). `}
            {result.failed || (!result.moved_to_recycle_bin_bytes && !result.permanently_freed_bytes && 'Nothing was removed. ')}
            {result.error_count > 0 && `${result.error_count} file(s) were in use or locked and were skipped.`}
          </p>
          {result.moved_to_recycle_bin_bytes > 0 && (
            <p className="text-xs text-slate-400 mt-1">
              The space is freed once the Recycle Bin is emptied.
            </p>
          )}
          {result.skipped?.length > 0 && (
            <p className="text-xs text-yellow-300/80 mt-1">{result.skipped.join(' · ')}</p>
          )}
        </div>
      )}

      {loading ? (
        <div className="flex items-center justify-center py-12">
          <RefreshCw className="w-5 h-5 animate-spin text-slate-400" />
        </div>
      ) : (
        <div className="card">
          <div className="flex items-center justify-between mb-4">
            <button onClick={toggleAll} className="text-sm text-brand-400 hover:text-brand-300">
              {selected.size === cleanable.length && cleanable.length > 0 ? 'Deselect All' : 'Select All'}
            </button>
            {selected.size > 0 && (
              <span className="text-sm text-slate-400">
                {formatBytes(totalSelected)} selected
              </span>
            )}
          </div>

          <div className="space-y-3">
            {categories.map((c) => (
              <div
                key={c.id}
                className={`flex items-center gap-3 p-3 rounded-lg border transition-colors
                  ${!c.can_clean ? 'opacity-60 cursor-not-allowed border-slate-700/50 bg-slate-800/20'
                    : selected.has(c.id) ? 'cursor-pointer border-brand-500 bg-brand-600/10'
                    : 'cursor-pointer border-slate-700/50 bg-slate-800/30 hover:border-slate-600'}`}
                onClick={() => toggle(c.id)}
              >
                <input
                  type="checkbox"
                  className="w-4 h-4 accent-brand-600"
                  checked={selected.has(c.id)}
                  disabled={!c.can_clean}
                  onChange={() => toggle(c.id)}
                  onClick={(e) => e.stopPropagation()}
                />
                <div className="flex-1 min-w-0">
                  <p className="text-sm font-medium text-white flex items-center gap-2">
                    {c.label}
                    {c.requires_admin && <span className="badge badge-yellow">Admin</span>}
                    {c.permanent && <span className="badge badge-red">Permanent</span>}
                  </p>
                  <p className="text-xs text-slate-400 mt-0.5 truncate">{c.paths?.join(', ')}</p>
                  {(c.note || (c.requires_admin && !c.can_clean)) && (
                    <p className="text-xs text-slate-500 mt-0.5">
                      {c.requires_admin && !c.can_clean && c.deletable ? 'Run Adukku as administrator to clean this. ' : ''}
                      {c.note}
                    </p>
                  )}
                </div>
                <span className="text-sm font-semibold text-slate-300 flex-shrink-0">
                  {formatBytes(c.size_bytes)}
                </span>
              </div>
            ))}

            {categories.length === 0 && (
              <p className="text-slate-500 text-center py-6">No junk found — your system is clean! 🎉</p>
            )}
          </div>

          {selected.size > 0 && (
            <div className="mt-4 pt-4 border-t border-slate-700/50 flex items-center justify-between">
              <span className="text-sm text-slate-400">
                {selected.size} categor{selected.size > 1 ? 'ies' : 'y'} · {formatBytes(totalSelected)}
              </span>
              <button
                onClick={handleClean}
                disabled={cleaning}
                className="btn-danger flex items-center gap-2 text-sm"
              >
                {cleaning ? <RefreshCw className="w-4 h-4 animate-spin" /> : <Trash2 className="w-4 h-4" />}
                Clean Selected
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
