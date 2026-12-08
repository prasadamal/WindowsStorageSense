import React, { useState } from 'react';
import { Globe2, FolderOpen, ChevronDown, ChevronRight } from 'lucide-react';
import api from '../api';
import { formatSize, formatDate } from './findUtils.mjs';

/**
 * "Where did this come from?": your files grouped by the site or app they were
 * downloaded from (Windows records this when a browser or chat app saves a file).
 * Read-only: nothing is changed or moved.
 */
export default function SourcesPanel() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [open, setOpen] = useState(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try { setData((await api.get('/search/sources')).data); }
    catch (err) { setError(err); }
    setLoading(false);
  };

  return (
    <section className="card mt-6">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 text-sm font-semibold text-white"><Globe2 className="w-4 h-4 text-brand-400" /> Where did my files come from?</h2>
          <p className="text-xs text-slate-500">Group files by the site or app they were downloaded from (WhatsApp, Gmail, your bank, installers…).</p>
        </div>
        <button type="button" className="btn-ghost border border-slate-700 px-3 py-1.5 text-xs" onClick={load} disabled={loading}>
          {loading ? 'Looking…' : data ? 'Refresh' : 'Show'}
        </button>
      </div>
      {error && <p role="alert" className="mt-3 text-xs text-rose-300">{error.message}</p>}
      {data && !data.supported && <p className="mt-3 text-xs text-slate-400">This works on Windows only.</p>}
      {data?.supported && data.scanned === 0 && (
        <p className="mt-3 text-xs text-slate-400">No files to check yet. Start indexing on the Find page first (it lists your files).</p>
      )}
      {data?.supported && data.scanned > 0 && (
        <div className="mt-3 space-y-1.5">
          {data.groups.map((g) => (
            <div key={g.source} className="rounded-lg border border-slate-700/40">
              <button type="button" className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm" onClick={() => setOpen(open === g.source ? null : g.source)}>
                {open === g.source ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
                <span className="flex-1 font-medium text-slate-100">{g.source}</span>
                <span className="text-xs text-slate-400">{g.count} file{g.count === 1 ? '' : 's'} · {formatSize(g.bytes)}</span>
              </button>
              {open === g.source && (
                <ul className="border-t border-slate-700/40 px-3 py-1">
                  {g.files.map((f) => (
                    <li key={f.path} className="flex items-center gap-2 py-1 text-xs text-slate-300">
                      <span className="flex-1 truncate" title={f.path}>{f.name}</span>
                      <span className="text-slate-500">{formatDate(new Date(f.mtime * 1000).toISOString())} · {formatSize(f.size)}</span>
                      <button type="button" aria-label={'Show ' + f.name + ' in folder'} className="text-slate-400 hover:text-white"
                        onClick={() => window.electron?.showInFolder?.(f.path)}><FolderOpen className="w-3.5 h-3.5" /></button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ))}
          <p className="pt-1 text-[11px] text-slate-500">{data.unknown} of {data.scanned} files have no recorded source (made on this PC, or copied from a USB drive).</p>
        </div>
      )}
    </section>
  );
}
