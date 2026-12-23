/**
 * Home: where am I, what's in my way, and what can I find?
 *
 *  1. Find anything (searches names and what's inside files; see the Find page)
 *  2. Where the space is (one bar, plus drive free space)
 *  3. Make room: a ranked list of what could go, each with the rule in plain
 *     words. Every file is counted once. Nothing is removed from here.
 *  4. Sorted for you (Smart Collections) and recent files
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, FileSearch, HardDrive, RefreshCw, Search, ShieldCheck, Sparkles } from 'lucide-react';
import api from '../api';
import useStore from '../store';
import { formatBytes } from '../utils';
import { useToast } from '../components/Toast';
import { Skeleton } from '../components/Skeleton';
import { mediaUrl } from '../viewers/shared';
import { silentText } from '../work/workUtils.mjs';
import { ComingUpRow, useComingUp, useComingUpActions } from './ComingUpPage';
import { Bell } from 'lucide-react';
import { formatDate, formatSize } from '../find/findUtils.mjs';
import { greeting, protectedNote, reviewRoute, sinceLabel, spaceSegments } from '../home/homeUtils.mjs';

const SEGMENT_COLORS = ['#38bdf8', '#a78bfa', '#34d399', '#fbbf24', '#fb7185', '#2dd4bf', '#f97316', '#94a3b8'];

function SpaceBar({ library }) {
  const segs = spaceSegments(library);
  if (!segs.length) return null;
  return (
    <div>
      <div className="flex h-3 w-full overflow-hidden rounded-full bg-slate-800" role="img"
        aria-label={'Space by kind: ' + segs.map((s) => `${s.label} ${Math.round(s.share * 100)}%`).join(', ')}>
        {segs.map((s, i) => (
          <div key={s.key} style={{ width: s.share * 100 + '%', background: SEGMENT_COLORS[i % SEGMENT_COLORS.length] }} title={s.label} />
        ))}
      </div>
      <ul className="mt-3 grid gap-x-6 gap-y-1.5 sm:grid-cols-2">
        {segs.map((s, i) => (
          <li key={s.key} className="flex items-center gap-2 text-sm">
            <span className="h-2.5 w-2.5 flex-shrink-0 rounded-full" style={{ background: SEGMENT_COLORS[i % SEGMENT_COLORS.length] }} />
            <span className="flex-1 truncate text-slate-300">{s.label}</span>
            <span className="text-xs text-slate-500">{s.count.toLocaleString()} file{s.count === 1 ? '' : 's'}</span>
            <span className="w-16 text-right text-slate-200">{formatBytes(s.bytes)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Thumbs({ paths }) {
  const [urls, setUrls] = useState([]);
  useEffect(() => {
    let live = true;
    if (!paths?.length) return undefined;
    api.post('/view/sign', { paths }).then(({ data }) => {
      if (live) setUrls(paths.map((p) => mediaUrl('/view/thumb', data.signed[p], { w: 160 })));
    }).catch(() => {});
    return () => { live = false; };
  }, [paths]);
  if (!urls.length) return null;
  return (
    <div className="flex -space-x-3" aria-hidden="true">
      {urls.map((u, i) => (
        <img key={u} src={u} alt="" loading="lazy" className="h-12 w-12 rounded-lg border-2 border-slate-900 object-cover shadow"
          style={{ transform: `rotate(${(i - 1) * 4}deg)` }} onError={(e) => { e.currentTarget.style.display = 'none'; }} />
      ))}
    </div>
  );
}

function MakeRoom({ cleanup, onReview }) {
  const rules = cleanup?.rules || [];
  const max = Math.max(1, ...rules.map((r) => r.bytes));
  if (!rules.length) {
    return (
      <p className="text-sm text-slate-400">
        Nothing obvious to clear. Your PC looks tidy: no old installers, forgotten downloads, big old videos or duplicates were found.
      </p>
    );
  }
  return (
    <>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-sm text-slate-400">
          You could free up <span className="text-2xl font-bold text-white">{formatBytes(cleanup.total_bytes)}</span>
          <span className="ml-2 text-xs">across {cleanup.total_count.toLocaleString()} files, each counted once</span>
        </p>
      </div>
      <ul className="mt-3 divide-y divide-slate-700/40">
        {rules.map((r) => (
          <li key={r.id} className="flex items-center gap-3 py-3">
            <span className="text-xl" aria-hidden="true">{r.emoji}</span>
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium text-slate-100">{r.title}</p>
              <p className="text-xs text-slate-500">{r.rule}</p>
              <div className="mt-1.5 h-1 w-full rounded bg-slate-800"><div className="h-1 rounded bg-brand-500" style={{ width: Math.max(3, (r.bytes / max) * 100) + '%' }} /></div>
            </div>
            <div className="w-24 flex-shrink-0 text-right">
              <p className="text-sm font-semibold text-white">{formatBytes(r.bytes)}</p>
              <p className="text-[11px] text-slate-500">{r.count.toLocaleString()} file{r.count === 1 ? '' : 's'}</p>
            </div>
            <button type="button" className="btn-ghost flex items-center gap-1 border border-slate-700 px-3 py-1.5 text-xs" onClick={() => onReview(r)}>
              Review <ArrowRight className="h-3 w-3" />
            </button>
          </li>
        ))}
      </ul>
      {cleanup.protected_kept > 0 && (
        <p className="mt-2 flex items-start gap-2 text-xs text-slate-500">
          <ShieldCheck className="mt-0.5 h-3.5 w-3.5 flex-shrink-0 text-emerald-400" /> {protectedNote(cleanup.protected_kept)}
        </p>
      )}
      <p className="mt-1 text-[11px] text-slate-600">
        Windows doesn’t always record when you open a file, so we also look at when it last changed. You always review first; removed files go to the Recycle Bin.
      </p>
    </>
  );
}

export default function HomePage() {
  const navigate = useNavigate();
  const { toast } = useToast();
  const { startScan, pollScanStatus } = useStore();
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [scanning, setScanning] = useState(false);
  const [q, setQ] = useState('');
  const timer = useRef(null);

  const load = useCallback(async () => {
    try { setData((await api.get('/home')).data); setError(null); }
    catch (err) { setError(err); }
  }, []);
  useEffect(() => { load(); return () => clearInterval(timer.current); }, [load]);

  const scan = async () => {
    setScanning(true);
    try {
      const paths = (data?.drives || []).filter((d) => !d.not_answering).map((d) => d.path);
      const sid = await startScan(paths);
      timer.current = setInterval(async () => {
        const st = await pollScanStatus(sid);
        if (st && st.status !== 'running') {
          clearInterval(timer.current);
          setScanning(false);
          toast.success(st.status === 'complete' ? 'Scan finished' : 'Scan stopped');
          load();
        }
      }, 2000);
    } catch (err) { setScanning(false); toast.error(err.message); }
  };

  const search = (e) => {
    e.preventDefault();
    if (q.trim()) navigate('/find', { state: { q: q.trim() } });
  };
  const review = (r) => navigate(reviewRoute(r));
  const openRecent = (f) => navigate('/view', { state: { path: f.path } });

  const coming = useComingUp(90);
  const comingActions = useComingUpActions(coming.reload);
  const sys = (data?.drives || [])[0];
  const silent = (data?.drives || []).filter((d) => d.not_answering).map((d) => d.path.replace(/\\$/, ''));
  const search_ = data?.search;

  return (
    <div className="mx-auto max-w-5xl space-y-6 p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-white">{greeting(new Date().getHours())}</h1>
          <p className="text-sm text-slate-400">
            {data?.has_data
              ? `${data.total_files.toLocaleString()} files · ${formatBytes(data.total_bytes)} looked at · last scan ${sinceLabel(data.scanned_at)}`
              : 'Let’s take a look at your PC.'}
          </p>
        </div>
        <button type="button" className="btn-secondary flex items-center gap-2" onClick={scan} disabled={scanning || !data}>
          <RefreshCw className={`h-4 w-4 ${scanning ? 'animate-spin' : ''}`} /> {scanning ? 'Scanning…' : data?.has_data ? 'Scan again' : 'Scan my PC'}
        </button>
      </header>

      <form onSubmit={search} className="flex items-center gap-3 rounded-2xl border border-slate-700/60 bg-slate-800/60 px-4 py-3 focus-within:border-brand-600/60">
        <Search className="h-5 w-5 flex-shrink-0 text-slate-500" />
        <input value={q} onChange={(e) => setQ(e.target.value)} aria-label="Find anything"
          placeholder="Find anything: a file name, or what’s inside it (“rent agreement”, “PAN card”…)"
          className="flex-1 bg-transparent text-white placeholder-slate-500 outline-none" />
        <kbd className="hidden text-[10px] text-slate-500 sm:block">Ctrl+Shift+F</kbd>
      </form>

      {error && <div role="alert" className="rounded-lg border border-rose-800 p-3 text-sm text-rose-200">{error.message}</div>}
      {!data && !error && <div className="space-y-3"><Skeleton className="h-32 w-full rounded-2xl" /><Skeleton className="h-56 w-full rounded-2xl" /></div>}

      {silent.length > 0 && (
        <p role="status" className="rounded-lg border border-amber-700/50 bg-amber-900/20 p-3 text-sm text-amber-200">
          {silentText(silent)}. {silent.length === 1 ? 'It' : 'They'} may be asleep, unplugged or off the network. Nothing on {silent.length === 1 ? 'it' : 'them'} is shown or scanned until {silent.length === 1 ? 'it is' : 'they are'} back.
        </p>
      )}

      {data && !data.has_data && (
        <section className="card text-sm text-slate-300">
          <p className="font-medium text-white">No scan yet</p>
          <p className="mt-1 text-slate-400">A scan lists what’s on your drives (it reads file names and sizes, not their contents) so we can show where space went and what you could clear.</p>
        </section>
      )}

      {coming.data?.items?.length > 0 && (
        <section className="card">
          <div className="mb-1 flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white"><Bell className="h-4 w-4 text-brand-400" /> Coming up
              {coming.data.summary.needs_attention > 0 && <span className="rounded-full bg-rose-600/30 px-2 py-0.5 text-[11px] text-rose-200">{coming.data.summary.needs_attention} need attention</span>}
            </h2>
            <button type="button" className="text-xs text-brand-400 hover:underline" onClick={() => navigate('/coming-up')}>See all {coming.data.items.length}</button>
          </div>
          <ul className="-mx-3 divide-y divide-slate-700/40">
            {coming.data.items.slice(0, 4).map((i) => <ComingUpRow key={i.id} item={i} onDone={comingActions.done} onOpen={comingActions.open} />)}
          </ul>
        </section>
      )}

      {data?.has_data && (
        <>
          <section className="card">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-sm font-semibold text-white">Where your space is</h2>
              <Thumbs paths={data.thumbs} />
            </div>
            <SpaceBar library={data.library} />
            {sys && (
              <p className="mt-4 flex items-center gap-2 border-t border-slate-700/40 pt-3 text-xs text-slate-400">
                <HardDrive className="h-3.5 w-3.5" /> {sys.label || sys.path}: <b className="text-slate-200">{formatBytes(sys.free_bytes)}</b> free of {formatBytes(sys.total_bytes)}
              </p>
            )}
          </section>

          <section className="card">
            <h2 className="mb-2 text-sm font-semibold text-white">Make room</h2>
            <MakeRoom cleanup={data.cleanup} onReview={review} />
          </section>
        </>
      )}

      {data && (
        <section className="card">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white"><Sparkles className="h-4 w-4 text-violet-300" /> Sorted for you</h2>
            <span className="flex gap-3">
              {search_?.collections?.length > 0 && <button type="button" className="text-xs text-brand-400 hover:underline" onClick={() => navigate('/backup')}>Back them up</button>}
              <button type="button" className="text-xs text-brand-400 hover:underline" onClick={() => navigate('/find')}>Open Find</button>
            </span>
          </div>
          {search_?.collections?.length ? (
            <div className="flex flex-wrap gap-2">
              {search_.collections.map((c) => (
                <button key={c.name} type="button" onClick={() => navigate('/find', { state: { collection: c.name } })}
                  className="rounded-full border border-slate-700 px-3 py-1 text-xs text-slate-300 hover:border-brand-600/60 hover:text-white">
                  {c.name} <span className="text-slate-500">{c.count}</span>
                </button>
              ))}
            </div>
          ) : (
            <p className="flex items-start gap-2 text-sm text-slate-400">
              <FileSearch className="mt-0.5 h-4 w-4 flex-shrink-0" />
              <span>Turn on <button type="button" className="text-brand-400 underline" onClick={() => navigate('/find')}>Find</button> to search inside your files and have bills, tax papers, IDs and tickets sorted for you, without moving anything.</span>
            </p>
          )}
        </section>
      )}

      {data?.recents?.length > 0 && (
        <section className="card">
          <h2 className="mb-2 text-sm font-semibold text-white">Recently changed</h2>
          <ul className="divide-y divide-slate-700/40">
            {data.recents.map((f) => (
              <li key={f.path} className="flex items-center gap-3 py-2 text-sm">
                <button type="button" className="min-w-0 flex-1 truncate text-left text-slate-200 hover:underline" title={f.path} onClick={() => openRecent(f)}>{f.name}</button>
                <span className="text-xs text-slate-500">{formatDate(new Date(String(f.last_modified)).toISOString())} · {formatSize(f.size_bytes)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
