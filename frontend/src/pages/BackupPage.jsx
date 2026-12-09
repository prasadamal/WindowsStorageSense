/**
 * Back up my important papers: one password-protected archive of chosen
 * Smart Collections, saved wherever you like (best: a USB drive or another drive).
 */

import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Archive, CheckCircle2, Eye, EyeOff, FolderOpen, ShieldCheck } from 'lucide-react';
import api from '../api';
import { formatBytes } from '../utils';
import { useToast } from '../components/Toast';
import { Skeleton } from '../components/Skeleton';
import { askForFolder } from '../viewers/shared';
import { sinceLabel } from '../home/homeUtils.mjs';

export default function BackupPage() {
  const navigate = useNavigate();
  const { toast } = useToast();
  const [info, setInfo] = useState(null);
  const [error, setError] = useState(null);
  const [chosen, setChosen] = useState(new Set());
  const [dest, setDest] = useState('');
  const [pw, setPw] = useState('');
  const [pw2, setPw2] = useState('');
  const [show, setShow] = useState(false);
  const [job, setJob] = useState(null);
  const [result, setResult] = useState(null);

  const load = async () => {
    try {
      const { data } = await api.get('/backup/papers');
      setInfo(data);
      setChosen(new Set(data.collections.filter((c) => c.default).map((c) => c.name)));
      if (data.removable[0] && !dest) setDest(data.removable[0].root);
    } catch (err) { setError(err); }
  };
  useEffect(() => { load(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!job || job.status !== 'running') return undefined;
    const t = setInterval(async () => {
      try {
        const { data } = await api.get('/backup/job/' + job.id);
        setJob(data);
        if (data.status === 'done') { toast.success('Backup saved'); setTimeout(load, 500); }
        if (data.status === 'error') toast.error(data.error || 'The backup failed');
      } catch { /* ignore */ }
    }, 600);
    return () => clearInterval(t);
  }, [job]); // eslint-disable-line react-hooks/exhaustive-deps

  const cols = info?.collections || [];
  const sel = cols.filter((c) => chosen.has(c.name));
  const total = sel.reduce((n, c) => n + c.bytes, 0);
  const count = sel.reduce((n, c) => n + c.count, 0);
  const problem = !sel.length ? 'Choose at least one collection.'
    : !dest ? 'Choose where to save it.'
    : pw.length < 8 ? 'The password needs at least 8 characters.'
    : pw !== pw2 ? 'The two passwords are different.' : null;

  const start = async () => {
    try {
      const { data } = await api.post('/backup/papers', { collections: [...chosen], dest_folder: dest, password: pw });
      setResult(data); setJob(data.job); setPw(''); setPw2('');
    } catch (err) { toast.error(err.message); }
  };

  if (error) return <div className="p-6"><div role="alert" className="rounded-lg border border-rose-800 p-3 text-sm text-rose-200">{error.message}</div></div>;
  if (!info) return <div className="space-y-3 p-6"><Skeleton className="h-10 w-72" /><Skeleton className="h-48 w-full rounded-2xl" /></div>;

  return (
    <div className="mx-auto max-w-3xl space-y-5 p-6">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold text-white"><Archive className="h-6 w-6 text-brand-400" /> Back up my important papers</h1>
        <p className="text-sm text-slate-400">One locked file with your tax papers, IDs, policies and more. Keep it on a USB drive or another drive, so a broken laptop doesn’t take them with it.</p>
        <p className="mt-1 text-xs text-slate-500">Last backup: {info.last?.at ? `${sinceLabel(new Date(info.last.at * 1000).toISOString())} · ${info.last.files} files · ${info.last.archive}` : 'never'}</p>
        {info.last?.same_drive && <p className="text-xs text-amber-300">Your last backup is on the same drive as the papers. If that drive fails, both are lost: use a USB or another drive.</p>}
      </div>

      {!info.indexed ? (
        <div className="card text-sm text-slate-300">
          The app needs to sort your files into collections first. Turn on <button type="button" className="text-brand-400 underline" onClick={() => navigate('/find')}>Find</button> and index your folders, then come back.
        </div>
      ) : (
        <>
          <section className="card">
            <h2 className="mb-2 text-sm font-semibold text-white">1. What to include</h2>
            <div className="grid gap-1 sm:grid-cols-2">
              {cols.map((c) => (
                <label key={c.name} className="flex items-center gap-2 py-1 text-sm text-slate-200">
                  <input type="checkbox" checked={chosen.has(c.name)} onChange={() => setChosen((s) => { const n = new Set(s); n.has(c.name) ? n.delete(c.name) : n.add(c.name); return n; })} />
                  <span className="flex-1">{c.name}</span><span className="text-xs text-slate-500">{c.count} · {formatBytes(c.bytes)}</span>
                </label>
              ))}
            </div>
            <p className="mt-2 text-xs text-slate-400">About {count} files, {formatBytes(total)} (a file in two collections is saved once).</p>
          </section>

          <section className="card">
            <h2 className="mb-2 text-sm font-semibold text-white">2. Where to save it</h2>
            {info.removable.length > 0 && (
              <div className="mb-2 flex flex-wrap gap-2">
                {info.removable.map((d) => (
                  <button key={d.root} type="button" onClick={() => setDest(d.root)}
                    className={`rounded-full border px-3 py-1 text-xs ${dest === d.root ? 'border-brand-500 text-white' : 'border-slate-700 text-slate-300'}`}>
                    USB: {d.label} ({formatBytes(d.free)} free)
                  </button>
                ))}
              </div>
            )}
            <div className="flex gap-2">
              <input className="input flex-1" value={dest} onChange={(e) => setDest(e.target.value)} placeholder="Folder, e.g. E:\Backups" aria-label="Save in folder" />
              <button type="button" className="btn-ghost flex items-center gap-1 border border-slate-700 px-3" disabled={!window.electron?.pickFolder}
                onClick={async () => { const f = await askForFolder(); if (f) setDest(f); }}><FolderOpen className="h-4 w-4" /> Choose</button>
            </div>
            <p className="mt-1 text-xs text-slate-500">It will be saved as “{info.archive_name}”. A cloud-synced folder (OneDrive, Google Drive) also works: only the locked file is uploaded.</p>
          </section>

          <section className="card">
            <h2 className="mb-2 text-sm font-semibold text-white">3. A password to lock it</h2>
            <div className="grid gap-2 sm:grid-cols-2">
              <label className="text-xs text-slate-400">Password
                <span className="mt-1 flex items-center gap-1">
                  <input className="input flex-1" type={show ? 'text' : 'password'} autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} />
                  <button type="button" aria-label={show ? 'Hide password' : 'Show password'} className="text-slate-400" onClick={() => setShow(!show)}>{show ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}</button>
                </span>
              </label>
              <label className="text-xs text-slate-400">Type it again
                <input className="input mt-1 w-full" type={show ? 'text' : 'password'} autoComplete="new-password" value={pw2} onChange={(e) => setPw2(e.target.value)} />
              </label>
            </div>
            <p className="mt-2 flex items-start gap-2 text-xs text-amber-200"><ShieldCheck className="mt-0.5 h-3.5 w-3.5 flex-shrink-0" />
              Write this password down somewhere safe. Without it nobody can open the backup, not even this app. It is never saved.</p>
          </section>

          {problem && <p className="text-xs text-slate-400">{problem}</p>}
          <button type="button" className="btn-primary flex items-center gap-2" disabled={!!problem || job?.status === 'running'} onClick={start}>
            <Archive className="h-4 w-4" /> {job?.status === 'running' ? `Saving… ${job.percent}%` : 'Make the backup'}
          </button>

          {job && (
            <section className="card">
              {job.status === 'running' && <div className="h-2 rounded bg-slate-800"><div className="h-2 rounded bg-brand-500 transition-all" style={{ width: job.percent + '%' }} /></div>}
              {job.status === 'done' && (
                <p className="flex items-start gap-2 text-sm text-emerald-200"><CheckCircle2 className="mt-0.5 h-4 w-4 flex-shrink-0" />
                  <span>Saved {result.files} files to <b>{job.result.archive}</b>. To open it later, use 7-Zip (or this app’s Open File) and your password.
                    {' '}<button type="button" className="text-brand-400 underline" onClick={() => window.electron?.showInFolder?.(job.result.archive)}>Show it</button></span></p>
              )}
              {job.status === 'error' && <p role="alert" className="text-sm text-rose-300">{job.error}</p>}
            </section>
          )}
        </>
      )}
    </div>
  );
}
