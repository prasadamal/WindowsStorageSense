/**
 * Find by what's inside: search files by their contents and meaning.
 *
 * Everything runs on this PC: the backend reads the chosen folders, keeps a
 * private index next to the app's data and answers searches from it.
 * Keyboard: type, ↑/↓ to pick a result, Enter to open it, Esc to clear.
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  Archive, Copy, ExternalLink, File, FileSearch, FileSpreadsheet, FileText, Film, FolderOpen,
  FolderPlus, Image, Mail, Music, Pause, Play, Presentation, RefreshCw, ScanText, Search,
  ShieldCheck, Sparkles, Square, Trash2, X,
} from 'lucide-react';
import api from '../api';
import { useToast } from '../components/Toast';
import { Skeleton } from '../components/Skeleton';
import RemindMenu from '../comingup/RemindMenu';
import {
  EXAMPLES, formatDate, formatSize, moveCursor, opensInViewer, phaseLabel, progressPercent, shortFolder,
} from '../find/findUtils.mjs';

const KIND_ICONS = {
  pdf: FileText, image: Image, word: FileText, spreadsheet: FileSpreadsheet, presentation: Presentation,
  video: Film, audio: Music, email: Mail, archive: Archive, text: FileText,
};

function Snippet({ parts }) {
  if (!parts?.length) return null;
  return (
    <p className="mt-1 text-sm text-slate-400 leading-relaxed line-clamp-2">
      {parts.map((p, i) => (p.hit
        ? <mark key={i} className="bg-brand-600/30 text-brand-100 rounded px-0.5">{p.text}</mark>
        : <span key={i}>{p.text}</span>))}
    </p>
  );
}

function ResultRow({ r, active, onOpen, onReveal, onCopy, onHover }) {
  const Icon = KIND_ICONS[r.kind] || File;
  const ref = useRef(null);
  useEffect(() => { if (active) ref.current?.scrollIntoView({ block: 'nearest' }); }, [active]);
  return (
    <li ref={ref} role="option" aria-selected={active} onMouseEnter={onHover}
      className={`group rounded-xl border px-4 py-3 transition-colors ${active
        ? 'border-brand-600/50 bg-brand-600/10' : 'border-slate-700/40 bg-slate-800/40 hover:bg-slate-800/70'}`}>
      <div className="flex items-start gap-3">
        <Icon className="w-5 h-5 mt-0.5 flex-shrink-0 text-slate-400" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={onOpen} className="truncate text-left font-medium text-slate-100 hover:underline" title={r.path}>
              {r.name}
            </button>
            {r.page && <span className="text-xs text-slate-400">{r.ext === '.pdf' ? 'page' : 'slide'} {r.page}</span>}
            {r.label && !r.page && <span className="text-xs text-slate-400">{r.label}</span>}
            {r.matched_by.includes('meaning') && (
              <span className="inline-flex items-center gap-1 rounded-full bg-violet-600/20 px-2 py-0.5 text-[11px] text-violet-200"
                title="Found because the text is about the same thing, even if the words differ">
                <Sparkles className="w-3 h-3" /> matched by meaning
              </span>
            )}
          </div>
          <p className="mt-0.5 truncate text-xs text-slate-500" title={r.folder}>
            {shortFolder(r.folder)} · {formatDate(r.modified)} · {formatSize(r.size)}
          </p>
          <Snippet parts={r.snippet} />
          <p className="mt-1 text-[11px] text-slate-500">{r.why}</p>
          {r.collections?.length > 0 && (
            <p className="mt-1 flex flex-wrap gap-1">
              {r.collections.map((c) => <span key={c} className="rounded bg-slate-700/60 px-1.5 py-0.5 text-[10px] text-slate-300">{c}</span>)}
              {r.sensitive?.length > 0 && <span className="rounded bg-amber-900/40 px-1.5 py-0.5 text-[10px] text-amber-200">contains sensitive numbers</span>}
            </p>
          )}
        </div>
        <div className={`flex flex-shrink-0 gap-1 ${active ? 'opacity-100' : 'opacity-0 group-hover:opacity-100'}`}>
          <button type="button" className="btn-ghost p-1.5" title={opensInViewer(r.ext) ? 'Open in viewer (Enter)' : 'Open (Enter)'} onClick={onOpen}>
            <ExternalLink className="w-4 h-4" />
          </button>
          <button type="button" className="btn-ghost p-1.5" title="Show in its folder" onClick={onReveal}>
            <FolderOpen className="w-4 h-4" />
          </button>
          <button type="button" className="btn-ghost p-1.5" title="Copy path" onClick={onCopy}>
            <Copy className="w-4 h-4" />
          </button>
          <RemindMenu path={r.path} name={r.name} />
        </div>
      </div>
    </li>
  );
}

function IndexPanel({ status, settings, onRefresh }) {
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);
  const run = async (fn, okMessage) => {
    setBusy(true);
    try {
      await fn();
      if (okMessage) toast.success(okMessage);
    } catch (err) {
      toast.error(err.message);
    } finally {
      setBusy(false);
      onRefresh();
    }
  };
  const addFolder = async () => {
    const folder = await window.electron?.pickFolder?.();
    if (!folder) return;
    run(async () => {
      const { data } = await api.post('/search/folders', { add: [folder] });
      if (data.refused?.length) throw new Error(`Can't index ${data.refused[0].path}: ${data.refused[0].reason}`);
    }, 'Folder added. Start indexing to include it.');
  };
  const removeFolder = (folder) => run(() => api.post('/search/folders', { remove: [folder] }));
  const setOcr = (on) => run(() => api.post('/search/settings', { ocr_enabled: on }),
    on ? 'Photo and scan reading is on. It applies from the next indexing run.' : null);
  const wipe = () => {
    if (!window.confirm('Delete the search index? Your files are not touched. You can index again any time.')) return;
    run(() => api.delete('/search/index'), 'Search index deleted');
  };
  const running = status?.running;
  const stats = status?.stats || {};
  const pct = progressPercent(status);
  return (
    <aside className="card space-y-4">
      <div>
        <h2 className="text-sm font-semibold text-white">What gets searched</h2>
        <ul className="mt-2 space-y-1">
          {(settings?.folders || []).map((f) => (
            <li key={f} className="flex items-center gap-2 text-xs text-slate-300">
              <FolderOpen className="w-3.5 h-3.5 flex-shrink-0 text-slate-500" />
              <span className="flex-1 truncate" title={f}>{shortFolder(f, 38)}</span>
              <button type="button" aria-label={'Stop searching ' + f} className="text-slate-500 hover:text-rose-300" onClick={() => removeFolder(f)} disabled={busy || running}>
                <X className="w-3.5 h-3.5" />
              </button>
            </li>
          ))}
          {!settings?.folders?.length && <li className="text-xs text-slate-500">No folders yet.</li>}
        </ul>
        <button type="button" className="btn-ghost mt-2 flex items-center gap-1.5 px-2 py-1 text-xs" onClick={addFolder}
          disabled={busy || running || !window.electron?.pickFolder}>
          <FolderPlus className="w-3.5 h-3.5" /> Add folder
        </button>
        <p className="mt-2 text-[11px] leading-snug text-slate-500">
          System folders, app data, hidden folders and secret files (passwords, keys, .env) are always skipped.
        </p>
      </div>

      <div>
        <div className="flex items-center justify-between text-xs">
          <span className="text-slate-300">{phaseLabel(status)}</span>
          {running && <span className="text-slate-500">{status.done} / {status.total}</span>}
        </div>
        {(running || status?.state === 'paused') && (
          <div className="mt-1.5 h-1.5 rounded bg-slate-700">
            <div className="h-1.5 rounded bg-brand-500 transition-all" style={{ width: pct + '%' }} />
          </div>
        )}
        {status?.current && <p className="mt-1 truncate text-[11px] text-slate-500" title={status.current}>{status.current}</p>}
        <p className="mt-1 text-[11px] text-slate-500">
          {stats.files || 0} files · {stats.files_with_text || 0} with text · index {formatSize(stats.index_bytes)}
          {status?.finished_at && !running ? ' · last run ' + formatDate(new Date(status.finished_at * 1000).toISOString()) : ''}
        </p>
        <div className="mt-2 flex flex-wrap gap-1.5">
          {!running && (
            <button type="button" className="btn-primary flex items-center gap-1.5 px-3 py-1.5 text-xs" disabled={busy || !settings?.folders?.length}
              onClick={() => run(() => api.post('/search/index/start'))}>
              <RefreshCw className="w-3.5 h-3.5" /> {stats.files ? 'Update index' : 'Start indexing'}
            </button>
          )}
          {running && status.state !== 'paused' && (
            <button type="button" className="btn-ghost flex items-center gap-1.5 border border-slate-700 px-2 py-1 text-xs" onClick={() => run(() => api.post('/search/index/pause'))}>
              <Pause className="w-3.5 h-3.5" /> Pause
            </button>
          )}
          {running && status.state === 'paused' && (
            <button type="button" className="btn-ghost flex items-center gap-1.5 border border-slate-700 px-2 py-1 text-xs" onClick={() => run(() => api.post('/search/index/resume'))}>
              <Play className="w-3.5 h-3.5" /> Resume
            </button>
          )}
          {running && (
            <button type="button" className="btn-ghost flex items-center gap-1.5 border border-slate-700 px-2 py-1 text-xs" onClick={() => run(() => api.post('/search/index/cancel'))}>
              <Square className="w-3.5 h-3.5" /> Stop
            </button>
          )}
        </div>
      </div>

      <div className="space-y-2 border-t border-slate-700/40 pt-3">
        <label className="flex items-start gap-2 text-xs text-slate-300">
          <input type="checkbox" className="mt-0.5" checked={!!settings?.ocr_enabled} onChange={(e) => setOcr(e.target.checked)} disabled={busy} />
          <span>
            <span className="flex items-center gap-1"><ScanText className="w-3.5 h-3.5" /> Read text in photos and scans</span>
            <span className="block text-[11px] text-slate-500">
              {status?.ocr?.available ? 'Uses Windows’ own text recognition. Slower.' : (status?.ocr?.reason || 'Checking…')}
            </span>
          </span>
        </label>
        <p className="flex items-start gap-2 text-[11px] text-slate-500">
          <Sparkles className="w-3.5 h-3.5 flex-shrink-0" />
          {status?.meaning?.available ? 'Meaning search is on (works for English, Hindi, Malayalam and more).'
            : (status?.meaning?.reason || 'Checking meaning search…')}
        </p>
        <p className="flex items-start gap-2 text-[11px] text-slate-500">
          <ShieldCheck className="w-3.5 h-3.5 flex-shrink-0" />
          The index stays on this PC and never leaves it. Your files are only read, never changed.
        </p>
        <button type="button" className="btn-ghost flex items-center gap-1.5 px-2 py-1 text-xs text-rose-300" onClick={wipe} disabled={busy}>
          <Trash2 className="w-3.5 h-3.5" /> Delete index
        </button>
      </div>
    </aside>
  );
}

export default function FindPage() {
  const navigate = useNavigate();
  const { state: arrived } = useLocation();
  const { toast } = useToast();
  const [query, setQuery] = useState(arrived?.q || '');
  const [ignore, setIgnore] = useState([]);
  const [response, setResponse] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [cursor, setCursor] = useState(-1);
  const [status, setStatus] = useState(null);
  const [settings, setSettings] = useState(null);
  const [collection, setCollection] = useState(arrived?.collection || null);
  const [collections, setCollections] = useState(null);
  const inputRef = useRef(null);
  const seq = useRef(0);

  const refresh = useCallback(async () => {
    try {
      const [st, se, co] = await Promise.all([api.get('/search/index/status'), api.get('/search/settings'),
        api.get('/search/collections')]);
      setStatus(st.data);
      setSettings(se.data);
      setCollections(co.data);
    } catch (err) {
      setError(err);
    }
  }, []);

  useEffect(() => { refresh(); inputRef.current?.focus(); }, [refresh]);
  useEffect(() => {
    const t = setInterval(refresh, status?.running ? 1000 : 10000);
    return () => clearInterval(t);
  }, [refresh, status?.running]);

  const search = useCallback(async (text, ignored, coll) => {
    const run = ++seq.current;
    if (!text.trim() && !coll) { setResponse(null); setLoading(false); return; }
    setLoading(true);
    setError(null);
    try {
      const { data } = await api.post('/search/query', { query: text, ignore: ignored, collection: coll || null });
      if (run === seq.current) { setResponse(data); setCursor(data.results.length ? 0 : -1); }
    } catch (err) {
      if (run === seq.current) setError(err);
    } finally {
      if (run === seq.current) setLoading(false);
    }
  }, []);

  // Search as you type (short pause first).
  useEffect(() => {
    const t = setTimeout(() => search(query, ignore, collection), 300);
    return () => clearTimeout(t);
  }, [query, ignore, collection, search]);

  const results = response?.results || [];

  const open = (r) => {
    if (opensInViewer(r.ext)) navigate('/view', { state: { path: r.path, page: r.page || undefined } });
    else window.electron?.openFile?.(r.path).then((msg) => { if (msg) toast.error(msg); });
  };
  // Opens the folder in Adukku's own file browser with the file selected.
  const reveal = (r) => navigate('/explorer', { state: { path: r.folder, select: r.path, newTab: true } });
  const copy = async (r) => {
    try { await navigator.clipboard.writeText(r.path); toast.success('Path copied'); }
    catch { toast.error('Could not copy the path'); }
  };

  const onKeyDown = (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); setCursor((c) => moveCursor(c, 1, results.length)); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setCursor((c) => moveCursor(c, -1, results.length)); }
    else if (e.key === 'Enter') {
      e.preventDefault();
      if (results[cursor]) open(results[cursor]); else search(query, ignore, collection);
    } else if (e.key === 'Escape') { setQuery(''); setIgnore([]); setCollection(null); }
  };

  const typed = (text) => { setQuery(text); setIgnore([]); };
  const chips = response?.query?.chips || [];
  const neverIndexed = status && !status.running && !(status.stats?.files);

  return (
    <div className="mx-auto max-w-6xl p-6">
      <div className="mb-5">
        <h1 className="flex items-center gap-2 text-xl font-bold text-white"><FileSearch className="w-5 h-5 text-brand-400" /> Find</h1>
        <p className="text-sm text-slate-400">Search your files by what’s inside them. Private: everything stays on this PC.</p>
      </div>
      <div className="grid gap-5 lg:grid-cols-[1fr_280px]">
        <section className="min-w-0">
          <div className="flex items-center gap-3 rounded-xl border border-slate-700/60 bg-slate-800/60 px-4 py-3 focus-within:border-brand-600/60">
            <Search className="w-5 h-5 flex-shrink-0 text-slate-500" />
            <input ref={inputRef} value={query} onChange={(e) => typed(e.target.value)} onKeyDown={onKeyDown}
              aria-label="Search inside your files" role="combobox" aria-expanded={results.length > 0}
              placeholder="Describe the file: “rent agreement my landlord sent last year”"
              className="flex-1 bg-transparent text-white placeholder-slate-500 outline-none" />
            {query && <button type="button" aria-label="Clear search" onClick={() => typed('')} className="text-slate-500 hover:text-white"><X className="w-4 h-4" /></button>}
            <kbd className="hidden text-[10px] text-slate-500 sm:block">Ctrl+Shift+F</kbd>
          </div>

          {(chips.length > 0 || collection) && (
            <div className="mt-3 flex flex-wrap items-center gap-2" aria-label="Understood filters">
              <span className="text-xs text-slate-500">Filters:</span>
              {collection && (
                <span className="inline-flex items-center gap-1 rounded-full border border-brand-600/50 bg-brand-600/15 px-2.5 py-0.5 text-xs text-brand-100">
                  Collection: {collection}
                  <button type="button" aria-label={'Remove collection ' + collection} className="text-brand-300 hover:text-white"
                    onClick={() => setCollection(null)}><X className="w-3 h-3" /></button>
                </span>
              )}
              {chips.map((c) => (
                <span key={c.key} className="inline-flex items-center gap-1 rounded-full border border-slate-600 bg-slate-800 px-2.5 py-0.5 text-xs text-slate-200">
                  {c.label}
                  <button type="button" aria-label={'Remove filter ' + c.label} className="text-slate-400 hover:text-white"
                    onClick={() => setIgnore((list) => [...list, c.key])}><X className="w-3 h-3" /></button>
                </span>
              ))}
            </div>
          )}

          <div className="mt-4">
            {error && <div role="alert" className="rounded-lg border border-rose-800 p-3 text-sm text-rose-200">{error.message}</div>}

            {!query && !collection && !error && !neverIndexed && collections?.indexed_files > 0 && (
              <div className="mb-5">
                <p className="mb-2 text-xs text-slate-500">Sorted for you (files stay where they are):</p>
                <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
                  {collections.collections.filter((c) => c.count > 0).map((c) => (
                    <button key={c.name} type="button" onClick={() => setCollection(c.name)} title={c.description}
                      className="flex items-center gap-3 rounded-xl border border-slate-700/50 bg-slate-800/40 px-3 py-2.5 text-left hover:border-brand-600/50 hover:bg-slate-800/80">
                      <span className="text-xl" aria-hidden="true">{c.emoji}</span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium text-slate-100">{c.name}</span>
                        <span className="block text-[11px] text-slate-500">{c.count} file{c.count === 1 ? '' : 's'}</span>
                      </span>
                    </button>
                  ))}
                </div>
                {collections.sensitive.length > 0 && (
                  <p className="mt-3 flex items-start gap-2 rounded-lg border border-amber-700/40 bg-amber-900/10 p-2.5 text-xs text-amber-200">
                    <ShieldCheck className="mt-0.5 w-3.5 h-3.5 flex-shrink-0" />
                    <span>
                      Some files contain sensitive numbers ({collections.sensitive.map((x) => `${x.count} with ${x.label}s`).join(', ')}).
                      Keep them somewhere private, and avoid sharing them by accident. (Only the kind of number is noted, never the number.)
                    </span>
                  </p>
                )}
              </div>
            )}

            {!query && !collection && !error && (
              neverIndexed ? (
                <div className="card text-sm text-slate-300">
                  <p className="font-medium text-white">Get started</p>
                  <p className="mt-1 text-slate-400">
                    Check the folders on the right, then choose <b>Start indexing</b>. The app reads your documents once
                    (it can take a while; it runs quietly in the background) and keeps a private index on this PC.
                  </p>
                </div>
              ) : (
                <div>
                  <p className="mb-2 text-xs text-slate-500">Try:</p>
                  <div className="flex flex-wrap gap-2">
                    {EXAMPLES.map((ex) => (
                      <button key={ex} type="button" onClick={() => typed(ex)}
                        className="rounded-full border border-slate-700 px-3 py-1 text-xs text-slate-300 hover:border-brand-600/60 hover:text-white">{ex}</button>
                    ))}
                  </div>
                </div>
              )
            )}

            {(query || collection) && loading && !response && (
              <div className="space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-20 w-full rounded-xl" />)}</div>
            )}

            {(query || collection) && response && !results.length && !loading && (
              <div className="card text-sm text-slate-400">
                <p className="text-slate-200">Nothing found{query ? <> for “{query}”</> : <> in {collection}</>}.</p>
                <ul className="mt-2 list-disc space-y-0.5 pl-5 text-xs">
                  {chips.length > 0 && (response.without_filters
                    ? <li className="text-slate-200">{response.without_filters} file{response.without_filters === 1 ? '' : 's'} match without the filters.{' '}
                      <button type="button" className="text-brand-400 underline" onClick={() => setIgnore(chips.map((c) => c.key))}>Remove filters</button></li>
                    : <li>Remove a filter chip above.</li>)}
                  <li>Try other words, or describe what the file is about.</li>
                  {!response.indexed_files && <li>The index is empty: start indexing first.</li>}
                  {status?.running && <li>Indexing is still running; more files will appear.</li>}
                  {response.meaning_note && <li>{response.meaning_note}</li>}
                </ul>
              </div>
            )}

            {results.length > 0 && (
              <>
                <p className="mb-2 text-xs text-slate-500">
                  {results.length} result{results.length === 1 ? '' : 's'} · {response.took_ms} ms
                  {loading && ' · updating…'}
                  {response.meaning_note && ' · ' + response.meaning_note}
                </p>
                <ul role="listbox" aria-label="Search results" className="space-y-2">
                  {results.map((r, i) => (
                    <ResultRow key={r.path} r={r} active={i === cursor} onHover={() => setCursor(i)}
                      onOpen={() => open(r)} onReveal={() => reveal(r)} onCopy={() => copy(r)} />
                  ))}
                </ul>
                <p className="mt-3 text-[11px] text-slate-500">↑ ↓ to choose · Enter to open · Esc to clear</p>
              </>
            )}
          </div>
        </section>
        <IndexPanel status={status} settings={settings} onRefresh={refresh} />
      </div>
    </div>
  );
}
