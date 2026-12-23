/**
 * Files: Adukku's file browser.
 *
 * Tabs with back/forward history, sortable details view and a picture grid,
 * click / Ctrl / Shift selection and arrow keys, drag and drop (inside the app
 * and to and from File Explorer), a copy/move queue with progress and a
 * choice when names clash, Undo (Ctrl+Z), the Recycle Bin, Properties, the
 * shared Windows clipboard and "More Windows options" from the shell.
 */
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  FolderOpen, File, ChevronRight, ArrowLeft, ArrowRight, ArrowUp, Search, Plus, Trash2, Copy,
  Scissors, Clipboard, RefreshCw, Edit2, ExternalLink, Grid, List, X, Music, Film, Image, FileText,
  Archive, Code, Cpu, Cloud, CloudOff, Undo2, Info, HardDrive, Star, Eye, EyeOff, Recycle, MoreHorizontal,
  FileSearch, Link2,
} from 'lucide-react';
import api from '../api';
import { formatBytes, formatRelativeDate } from '../utils';
import { mediaUrl } from '../viewers/shared';
import { silentText } from '../work/workUtils.mjs';
import {
  RECYCLE_BIN, sortEntries, nextSort, clickSelect, arrowSelect, historyPush, historyGo, newTab, tabTitle,
  parentOf, dropMode, canDrop, wantsThumbnail, selectedInOrder, pathCrumbs,
} from '../files/explorerUtils.mjs';
import EntryList from '../files/EntryList';
import { TransfersPanel, ConflictDialog, PropertiesPanel, RecycleBinView } from '../files/panels';

const ICON_MAP = {
  folder:   <FolderOpen className="w-4 h-4 text-yellow-400" />,
  image:    <Image      className="w-4 h-4 text-pink-400" />,
  video:    <Film       className="w-4 h-4 text-purple-400" />,
  audio:    <Music      className="w-4 h-4 text-green-400" />,
  document: <FileText   className="w-4 h-4 text-blue-400" />,
  archive:  <Archive    className="w-4 h-4 text-orange-400" />,
  code:     <Code       className="w-4 h-4 text-cyan-400" />,
  exe:      <Cpu        className="w-4 h-4 text-red-400" />,
  file:     <File       className="w-4 h-4 text-slate-400" />,
};
const entryIcon = (entry) => ICON_MAP[entry.icon] ?? ICON_MAP.file;
const DRAG_TYPE = 'application/x-adukku-paths';
const isWindows = () => window.electron?.platform === 'win32';

const store = {
  get(key, fallback) { try { const v = localStorage.getItem(key); return v ? JSON.parse(v) : fallback; } catch { return fallback; } },
  set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private mode */ } },
};

function CloudBadge({ cloud }) {
  if (!cloud) return null;
  return cloud === 'online'
    ? <span title="Online only (OneDrive). Opening it downloads it."><Cloud className="w-3.5 h-3.5 text-sky-400 flex-shrink-0" /></span>
    : <span title="Always kept on this PC"><CloudOff className="w-3.5 h-3.5 text-emerald-400 flex-shrink-0" /></span>;
}

// ---------------------------------------------------------------------------
// Context menu
// ---------------------------------------------------------------------------
function ContextMenu({ x, y, onClose, items }) {
  const ref = useRef(null);
  const [pos, setPos] = useState({ top: y, left: x });
  useEffect(() => {
    const handler = (e) => { if (ref.current && !ref.current.contains(e.target)) onClose(); };
    const esc = (e) => { if (e.key === 'Escape') onClose(); };
    document.addEventListener('mousedown', handler);
    document.addEventListener('keydown', esc);
    return () => { document.removeEventListener('mousedown', handler); document.removeEventListener('keydown', esc); };
  }, [onClose]);
  useEffect(() => {
    const r = ref.current?.getBoundingClientRect();
    if (!r) return;
    setPos({ top: Math.max(4, Math.min(y, window.innerHeight - r.height - 4)), left: Math.max(4, Math.min(x, window.innerWidth - r.width - 4)) });
  }, [x, y, items]);
  return (
    <div ref={ref} role="menu" className="fixed z-50 bg-slate-800 border border-slate-600 rounded-lg shadow-xl py-1 min-w-[200px] max-h-[80vh] overflow-auto" style={pos}>
      {items.map((item, i) => (item === '---' ? <div key={i} className="my-1 border-t border-slate-700" /> : (
        <button key={i} role="menuitem" disabled={item.disabled}
          onClick={() => { const keep = item.action(); if (keep !== 'keep') onClose(); }}
          className="w-full flex items-center gap-2 px-3 py-1.5 text-sm text-slate-200 hover:bg-slate-700 text-left disabled:opacity-40">
          <span className="w-4 h-4 flex-shrink-0">{item.icon}</span>
          <span className="flex-1">{item.label}</span>
          {item.hint && <span className="text-xs text-slate-500">{item.hint}</span>}
        </button>
      )))}
    </div>
  );
}

function RenameInput({ value, onConfirm, onCancel }) {
  const [name, setName] = useState(value);
  const inputRef = useRef(null);
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    const dot = value.lastIndexOf('.');
    el.focus();
    el.setSelectionRange(0, dot > 0 ? dot : value.length); // like Explorer: name without extension
  }, [value]);
  return (
    <input ref={inputRef} aria-label="New name"
      className="bg-slate-700 text-white text-sm rounded px-1 py-0.5 outline-none ring-1 ring-brand-500 w-full"
      value={name} onChange={(e) => setName(e.target.value)}
      onClick={(e) => e.stopPropagation()} onDoubleClick={(e) => e.stopPropagation()}
      onKeyDown={(e) => { e.stopPropagation(); if (e.key === 'Enter') onConfirm(name); if (e.key === 'Escape') onCancel(); }}
      onBlur={() => onConfirm(name)} />
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------
export default function FileExplorerPage() {
  const location = useLocation();
  const navigateRoute = useNavigate();

  const [tabs, setTabs] = useState(() => store.get('adukku.files.tabs', []).filter((t) => t && t.path).map((t) => newTab(t.path, t.id)));
  const [activeId, setActiveId] = useState(() => store.get('adukku.files.active', null));
  const active = tabs.find((t) => t.id === activeId) || tabs[0];
  const path = active?.path || '';

  const [listing, setListing] = useState({ path: '', entries: [], breadcrumbs: [], hidden_count: 0 });
  const [loading, setLoading] = useState(false);
  const [slow, setSlow] = useState(null); // how the folder is getting on, when it takes more than a second
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [reload, setReload] = useState(0);

  const [sort, setSort] = useState(() => store.get('adukku.files.sort', { key: 'name', dir: 'asc' }));
  const [viewMode, setViewMode] = useState(() => store.get('adukku.files.view', 'list'));
  const [showHidden, setShowHidden] = useState(() => store.get('adukku.files.hidden', false));
  const [drawn, setDrawn] = useState({ from: 0, to: 0 }); // picture view: the tiles on the page

  const [sel, setSel] = useState({ selected: new Set(), anchor: null, focus: null });
  const [clipboard, setClipboard] = useState({ paths: [], mode: null });
  const [renaming, setRenaming] = useState(null);
  const [ctxMenu, setCtxMenu] = useState(null);
  const [conflict, setConflict] = useState(null);
  const [propsPath, setPropsPath] = useState(null);
  const [undoLabel, setUndoLabel] = useState(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState(null);
  const [address, setAddress] = useState(null); // string while editing
  const [quickAccess, setQuickAccess] = useState([]);
  const [drives, setDrives] = useState([]);
  const [dropTarget, setDropTarget] = useState(null);
  const [thumbs, setThumbs] = useState({});
  const [wake, setWake] = useState(0);
  const pendingSelect = useRef(null);
  const scroller = useRef(null);
  const listRef = useRef(null);
  const reveal = useRef(null); // { path, block }: scroll to this item once it is in the list

  // ---- tabs ---------------------------------------------------------------
  const updateActive = useCallback((fn) => {
    setTabs((list) => list.map((t) => (t.id === (active?.id) ? fn(t) : t)));
  }, [active?.id]);

  const go = useCallback((target, { select = null } = {}) => {
    if (!target) return;
    pendingSelect.current = select;
    if (!active) {
      const t = newTab(target);
      setTabs([t]); setActiveId(t.id);
      return;
    }
    updateActive((t) => historyPush(t, target));
  }, [active, updateActive]);

  const openTab = useCallback((target) => {
    const t = newTab(target);
    setTabs((list) => [...list, t]);
    setActiveId(t.id);
  }, []);

  const closeTab = useCallback((id) => {
    setTabs((list) => {
      const i = list.findIndex((t) => t.id === id);
      const next = list.filter((t) => t.id !== id);
      if (id === active?.id && next.length) setActiveId(next[Math.max(0, i - 1)].id);
      return next.length ? next : list; // keep at least one tab
    });
  }, [active?.id]);

  useEffect(() => { store.set('adukku.files.tabs', tabs.map((t) => ({ id: t.id, path: t.path }))); }, [tabs]);
  useEffect(() => { if (active) store.set('adukku.files.active', active.id); }, [active]);
  useEffect(() => { store.set('adukku.files.sort', sort); }, [sort]);
  useEffect(() => { store.set('adukku.files.view', viewMode); }, [viewMode]);
  useEffect(() => { store.set('adukku.files.hidden', showHidden); }, [showHidden]);

  // ---- first load and "open this folder" requests ----------------------------
  useEffect(() => {
    api.get('/explorer/quick-access').then((res) => {
      const locs = res.data.locations || [];
      setQuickAccess(locs);
      setTabs((list) => {
        if (list.length || location.state?.path) return list;
        const t = newTab(locs[0]?.path || 'C:\\');
        setActiveId(t.id);
        return [t];
      });
    }).catch(() => {});
    api.get('/drives').then((res) => setDrives(res.data.drives || [])).catch(() => {});
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const st = location.state;
    if (!st?.path) return;
    if (st.newTab || !active) openTab(st.path); else go(st.path);
    pendingSelect.current = st.select || null;
    navigateRoute(location.pathname, { replace: true, state: null });
  }, [location.key]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---- listing ----------------------------------------------------------------
  const refreshUndo = useCallback(() => {
    api.get('/explorer/undo').then((r) => setUndoLabel(r.data.label)).catch(() => {});
  }, []);

  useEffect(() => {
    setSearchResults(null); setSearchQuery(''); setAddress(null);
    if (!path || path === RECYCLE_BIN) { setListing({ path, entries: [], breadcrumbs: [], hidden_count: 0 }); return; }
    let cancelled = false;
    const leave = new AbortController(); // going somewhere else stops waiting for this folder
    setLoading(true); setError(''); setSlow(null);
    api.get('/explorer/list', { params: { path, show_hidden: showHidden }, signal: leave.signal, onSlow: (info) => { if (!cancelled) setSlow(info); } })
      .then((res) => {
        if (cancelled) return;
        setListing(res.data);
        const want = pendingSelect.current;
        pendingSelect.current = null;
        setSel(want ? { selected: new Set([want]), anchor: want, focus: want } : (s) => {
          if (!s.selected.size) return s;
          const here = new Set(res.data.entries.map((e) => e.path));
          return { ...s, selected: new Set([...s.selected].filter((p) => here.has(p))) };
        });
        if (want) reveal.current = { path: want, block: 'center' };
      })
      .catch((err) => { if (!cancelled) { setError(err.stopped ? 'Stopped. Press F5 to try this folder again.' : err.response?.data?.detail || err.message || 'Cannot open this location.'); setListing({ path, entries: [], breadcrumbs: [], hidden_count: 0 }); } })
      .finally(() => { if (!cancelled) { setLoading(false); setSlow(null); } });
    refreshUndo();
    return () => { cancelled = true; leave.abort(); };
  }, [path, showHidden, reload, refreshUndo]);

  const refresh = useCallback(() => setReload((n) => n + 1), []);

  const displayEntries = useMemo(
    () => sortEntries(searchResults ?? listing.entries, sort.key, sort.dir),
    [searchResults, listing.entries, sort],
  );
  const paths = useMemo(() => displayEntries.map((e) => e.path), [displayEntries]);
  const selected = sel.selected;
  const selectedList = () => selectedInOrder(paths, selected);
  const cutPaths = useMemo(() => new Set(clipboard.mode === 'cut' ? clipboard.paths : []), [clipboard]);

  useLayoutEffect(() => {
    if (!reveal.current) return;
    const { path: target, block } = reveal.current;
    reveal.current = null;
    listRef.current?.scrollToIndex(paths.indexOf(target), block);
  }, [paths, sel]);

  // ---- thumbnails (grid view) ---------------------------------------------------
  // Asked for once the scrolling pauses, so flying past thousands of pictures
  // does not make a preview of each one.
  const drawnTimer = useRef(0);
  const onRange = useCallback((from, to) => {
    clearTimeout(drawnTimer.current);
    drawnTimer.current = setTimeout(() => setDrawn({ from, to }), 100);
  }, []);
  useEffect(() => () => clearTimeout(drawnTimer.current), []);
  useEffect(() => {
    if (viewMode !== 'grid') return;
    const want = displayEntries.slice(drawn.from, drawn.to)
      .filter((e) => wantsThumbnail(e) && !(e.path in thumbs)).map((e) => e.path).slice(0, 300);
    if (!want.length) return;
    api.post('/view/sign', { paths: want }).then((r) => {
      setThumbs((t) => ({ ...t, ...Object.fromEntries(want.map((p) => [p, r.data.signed?.[p] || null])) }));
    }).catch(() => {});
  }, [viewMode, displayEntries, drawn, thumbs]);

  // ---- transfers --------------------------------------------------------------------
  const startTransfer = useCallback(async (srcs, dest, mode, policy) => {
    try {
      await api.post('/explorer/transfer', { paths: srcs, destination: dest, mode, conflict: policy });
      setWake((n) => n + 1);
    } catch (err) {
      setError(err.response?.data?.detail || 'Could not start.');
    }
  }, []);

  const transfer = useCallback(async (srcs, dest, mode) => {
    if (!srcs.length || !dest || dest === RECYCLE_BIN) return;
    try {
      const plan = (await api.post('/explorer/transfer/plan', { paths: srcs, destination: dest, mode })).data;
      if (plan.problems.length) setError(`${plan.problems.length} item${plan.problems.length === 1 ? '' : 's'} can't be ${mode === 'move' ? 'moved' : 'copied'}: ${plan.problems[0]}`);
      if (!plan.items.length) return;
      if (plan.conflicts.length) { setConflict({ srcs, dest, mode, conflicts: plan.conflicts }); return; }
      await startTransfer(srcs, dest, mode, 'keep_both');
    } catch (err) {
      setError(err.response?.data?.detail || 'Could not start.');
    }
  }, [startTransfer]);

  const onTransferFinished = useCallback(() => { refresh(); refreshUndo(); }, [refresh, refreshUndo]);

  // ---- clipboard ----------------------------------------------------------------------
  const putOnClipboard = (list, mode) => {
    if (!list.length) return;
    setClipboard({ paths: list, mode });
    setNotice(`${list.length} item${list.length === 1 ? '' : 's'} ${mode === 'cut' ? 'cut' : 'copied'}. Paste here or in File Explorer.`);
    if (isWindows()) api.post('/explorer/clipboard', { paths: list, mode }).catch(() => {});
  };

  const paste = async (dest = path) => {
    let clip = clipboard;
    if (isWindows()) {
      try {
        const r = await api.get('/explorer/clipboard');
        if (r.data.paths?.length) clip = { paths: r.data.paths, mode: r.data.mode };
      } catch { /* use our own */ }
    }
    if (!clip.paths?.length) { setNotice('Nothing to paste. Copy or cut something first.'); return; }
    await transfer(clip.paths, dest, clip.mode === 'cut' ? 'move' : 'copy');
    if (clip.mode === 'cut') {
      setClipboard({ paths: [], mode: null });
      if (isWindows()) api.post('/explorer/clipboard', { paths: [], mode: 'copy' }).catch(() => {});
    }
  };

  // ---- other actions --------------------------------------------------------------------
  const open = (entry) => {
    if (entry.is_dir) go(entry.path);
    else navigateRoute('/view', { state: { path: entry.path } });
  };

  const remove = async (list) => {
    if (!list.length || path === RECYCLE_BIN) return;
    const label = list.length === 1 ? `“${list[0].split(/[\\/]/).pop()}”` : `${list.length} items`;
    if (!window.confirm(`Move ${label} to the Recycle Bin? You can undo with Ctrl+Z.`)) return;
    let res;
    try {
      res = await api.post('/explorer/delete', { paths: list });
    } catch (err) { setError(err.message); refresh(); return; }
    if (res.data.errors?.length) setError(`${res.data.errors.length} not removed: ${res.data.errors[0]}`);
    else setNotice(`${res.data.deleted.length} moved to the Recycle Bin · Ctrl+Z to undo`);
    refresh();
  };

  const newFolder = async () => {
    if (!path || path === RECYCLE_BIN) return;
    const names = new Set(listing.entries.map((e) => e.name.toLowerCase()));
    let name = 'New folder', n = 2;
    while (names.has(name.toLowerCase())) name = `New folder (${n++})`;
    try {
      const r = await api.post('/explorer/folder', { parent_path: path, name });
      pendingSelect.current = r.data.path;
      setRenaming(r.data.path);
      refresh();
    } catch (err) {
      setError(err.response?.data?.detail || 'Could not create the folder.');
    }
  };

  const confirmRename = async (newName) => {
    const target = renaming;
    setRenaming(null);
    if (!target || !newName || newName === target.split(/[\\/]/).pop()) return;
    try {
      const r = await api.post('/explorer/rename', { path: target, new_name: newName });
      pendingSelect.current = r.data.path;
      refresh();
    } catch (err) {
      setError(err.response?.data?.detail || 'Rename failed.');
    }
  };

  const undo = async () => {
    const r = await api.post('/explorer/undo');
    if (r.data.undone) setNotice(`Undone: ${r.data.undone}${r.data.errors.length ? ` (${r.data.errors[0]})` : ''}`);
    else setNotice('Nothing to undo');
    refresh();
  };

  const searching = useRef(null);
  useEffect(() => () => searching.current?.abort(), [path]);
  const runSearch = async () => {
    if (!searchQuery.trim() || !path || path === RECYCLE_BIN) return;
    searching.current?.abort();
    const mine = searching.current = new AbortController();
    setLoading(true);
    try {
      const res = await api.get('/explorer/search', { params: { root_path: path, query: searchQuery, limit: 500 }, signal: mine.signal });
      setSearchResults(res.data.results || []);
    } catch (err) {
      if (mine.signal.aborted) return;
      if (err.stopped) setNotice('Search stopped'); else { setSearchResults([]); setError(err.message); }
    } finally {
      if (searching.current === mine) setLoading(false);
    }
  };

  const copyPaths = (list) => navigator.clipboard?.writeText(list.join('\r\n')).then(() => setNotice('Path copied'));

  const showWindowsOptions = async (entryPath, x, y) => {
    try {
      const r = await api.get('/explorer/shell-verbs', { params: { path: entryPath } });
      const verbs = r.data.verbs || [];
      setCtxMenu({
        x, y,
        items: verbs.length ? verbs.map((v) => ({
          label: v.label, icon: <MoreHorizontal className="w-3.5 h-3.5" />,
          action: () => { api.post('/explorer/shell-verb', { path: entryPath, verb: v.verb }).catch((e) => setError(e.response?.data?.detail || 'Windows could not do that')); },
        })) : [{ label: 'Windows offered nothing more for this item', disabled: true, action: () => {} }],
      });
    } catch {
      setError('Could not ask Windows for more options');
    }
  };

  // ---- selection ----------------------------------------------------------------------------
  const onItemClick = (entry, e) => {
    e.stopPropagation();
    setSel((s) => ({ ...clickSelect(paths, s.selected, s.anchor, entry.path, { ctrl: e.ctrlKey || e.metaKey, shift: e.shiftKey }), focus: entry.path }));
  };

  // ---- context menus ------------------------------------------------------------------------
  const itemMenu = (e, entry) => {
    e.preventDefault();
    e.stopPropagation();
    let targets = [entry.path];
    if (selected.has(entry.path)) targets = selectedList();
    else setSel({ selected: new Set([entry.path]), anchor: entry.path, focus: entry.path });
    const one = targets.length === 1;
    setCtxMenu({
      x: e.clientX, y: e.clientY,
      items: [
        { label: 'Open', icon: <ExternalLink className="w-3.5 h-3.5" />, hint: 'Enter', action: () => open(entry) },
        entry.is_dir && { label: 'Open in new tab', icon: <Plus className="w-3.5 h-3.5" />, action: () => openTab(entry.path) },
        !entry.is_dir && { label: 'Open with the usual app', icon: <ExternalLink className="w-3.5 h-3.5" />, action: () => api.post('/explorer/open', { path: entry.path }) },
        { label: 'Show in File Explorer', icon: <FolderOpen className="w-3.5 h-3.5" />, action: () => api.post('/explorer/open-in-explorer', { path: entry.path }) },
        '---',
        { label: 'Cut', icon: <Scissors className="w-3.5 h-3.5" />, hint: 'Ctrl+X', action: () => putOnClipboard(targets, 'cut') },
        { label: 'Copy', icon: <Copy className="w-3.5 h-3.5" />, hint: 'Ctrl+C', action: () => putOnClipboard(targets, 'copy') },
        entry.is_dir && one && { label: 'Paste into this folder', icon: <Clipboard className="w-3.5 h-3.5" />, action: () => paste(entry.path) },
        { label: one ? 'Copy path' : 'Copy paths', icon: <Link2 className="w-3.5 h-3.5" />, action: () => copyPaths(targets) },
        '---',
        one && { label: 'Rename', icon: <Edit2 className="w-3.5 h-3.5" />, hint: 'F2', action: () => setRenaming(entry.path) },
        { label: 'Delete', icon: <Trash2 className="w-3.5 h-3.5 text-red-400" />, hint: 'Del', action: () => remove(targets) },
        '---',
        one && { label: 'Properties', icon: <Info className="w-3.5 h-3.5" />, hint: 'Alt+Enter', action: () => setPropsPath(entry.path) },
        isWindows() && one && { label: 'More Windows options…', icon: <MoreHorizontal className="w-3.5 h-3.5" />,
          action: () => { showWindowsOptions(entry.path, e.clientX, e.clientY); return 'keep'; } },
      ].filter(Boolean).filter((item, i, all) => !(item === '---' && (i === 0 || all[i - 1] === '---' || i === all.length - 1))),
    });
  };

  const backgroundMenu = (e) => {
    e.preventDefault();
    if (!path || path === RECYCLE_BIN) return;
    setCtxMenu({
      x: e.clientX, y: e.clientY,
      items: [
        { label: 'New folder', icon: <Plus className="w-3.5 h-3.5" />, hint: 'Ctrl+Shift+N', action: newFolder },
        { label: 'Paste', icon: <Clipboard className="w-3.5 h-3.5" />, hint: 'Ctrl+V', action: () => paste() },
        '---',
        { label: 'Refresh', icon: <RefreshCw className="w-3.5 h-3.5" />, hint: 'F5', action: refresh },
        { label: showHidden ? 'Hide hidden items' : 'Show hidden items', icon: showHidden ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />, action: () => setShowHidden(!showHidden) },
        { label: 'Copy folder path', icon: <Link2 className="w-3.5 h-3.5" />, action: () => copyPaths([path]) },
        { label: 'Properties of this folder', icon: <Info className="w-3.5 h-3.5" />, action: () => setPropsPath(path) },
      ],
    });
  };

  // ---- drag and drop ----------------------------------------------------------------------
  const dragStart = (e, entry) => {
    const list = selected.has(entry.path) ? selectedList() : [entry.path];
    if (!selected.has(entry.path)) setSel({ selected: new Set([entry.path]), anchor: entry.path, focus: entry.path });
    e.dataTransfer.setData(DRAG_TYPE, JSON.stringify(list));
    e.dataTransfer.effectAllowed = 'copyMove';
    if (window.electron?.startDrag) {
      // A real Windows file drag: works inside Adukku and into File Explorer,
      // e-mail, WhatsApp Desktop and other apps.
      e.preventDefault();
      window.electron.startDrag(list);
    }
  };

  const droppedPaths = (e) => {
    const own = e.dataTransfer.getData(DRAG_TYPE);
    if (own) { try { return JSON.parse(own); } catch { return []; } }
    return [...(e.dataTransfer.files || [])].map((f) => window.electron?.filePathForDrop?.(f)).filter(Boolean);
  };

  const dropHandlers = (dest) => ({
    onDragOver: (e) => {
      if (!dest || dest === RECYCLE_BIN) return;
      e.preventDefault();
      e.stopPropagation();
      e.dataTransfer.dropEffect = e.ctrlKey ? 'copy' : e.shiftKey ? 'move' : 'copy';
      setDropTarget(dest);
    },
    onDragLeave: () => setDropTarget((t) => (t === dest ? null : t)),
    onDrop: (e) => {
      e.preventDefault();
      e.stopPropagation();
      setDropTarget(null);
      const srcs = droppedPaths(e);
      if (!canDrop(srcs, dest)) return;
      transfer(srcs, dest, dropMode(srcs, dest, { ctrl: e.ctrlKey, shift: e.shiftKey }));
    },
  });

  // ---- keyboard ---------------------------------------------------------------------------------
  const keyState = useRef({});
  keyState.current = { selected, paths, sel, path, renaming, conflict, ctxMenu, active, tabs, displayEntries };
  useEffect(() => {
    const handler = (e) => {
      const k = keyState.current;
      const tag = e.target?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || k.renaming || k.conflict || k.ctxMenu) return;
      const ctrl = e.ctrlKey || e.metaKey;
      const list = selectedInOrder(k.paths, k.selected);
      const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
      const stop = () => { e.preventDefault(); e.stopPropagation(); };
      if (ctrl && e.shiftKey && key === 'n') { stop(); newFolder(); return; }
      if (ctrl && key === 'c') { stop(); putOnClipboard(list, 'copy'); return; }
      if (ctrl && key === 'x') { stop(); putOnClipboard(list, 'cut'); return; }
      if (ctrl && key === 'v') { stop(); paste(); return; }
      if (ctrl && key === 'a') { stop(); setSel({ selected: new Set(k.paths), anchor: k.paths[0], focus: k.paths[0] }); return; }
      if (ctrl && key === 'z') { stop(); undo(); return; }
      if (ctrl && key === 't') { stop(); openTab(k.path); return; }
      if (ctrl && key === 'w') { stop(); if (k.tabs.length > 1) closeTab(k.active.id); return; }
      if (ctrl && key === 'l') { stop(); setAddress(k.path === RECYCLE_BIN ? '' : k.path); return; }
      if (e.altKey && key === 'Enter') { stop(); if (list.length === 1) setPropsPath(list[0]); return; }
      if (e.altKey && key === 'ArrowLeft') { stop(); updateActive((t) => historyGo(t, -1)); return; }
      if (e.altKey && key === 'ArrowRight') { stop(); updateActive((t) => historyGo(t, 1)); return; }
      if ((e.altKey && key === 'ArrowUp') || key === 'Backspace') { stop(); const p = parentOf(k.path); if (p) go(p, { select: k.path }); return; }
      if (key === 'F5') { stop(); refresh(); return; }
      if (key === 'F2' && list.length === 1) { stop(); setRenaming(list[0]); return; }
      if (key === 'Delete' && list.length) { stop(); remove(list); return; }
      if (key === 'Enter' && list.length === 1) { stop(); const en = k.displayEntries.find((x) => x.path === list[0]); if (en) open(en); return; }
      if (key === 'ArrowDown' || key === 'ArrowUp') {
        stop();
        const step = key === 'ArrowDown' ? 1 : -1;
        setSel((s) => {
          const next = arrowSelect(k.paths, s.selected, s.anchor, s.focus, step, e.shiftKey);
          reveal.current = { path: next.focus, block: 'nearest' };
          return next;
        });
        return;
      }
      if (key === 'Escape') { setSel({ selected: new Set(), anchor: null, focus: null }); setSearchResults(null); setSearchQuery(''); }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }); // re-bound each render so handlers see current state

  // ---- render helpers ------------------------------------------------------------------------
  const waiting = Boolean(slow) && listing.path !== path; // the rows on hand are still those of the folder before
  const crumbs = waiting ? pathCrumbs(path) : listing.breadcrumbs || [];
  const selBytes = useMemo(
    () => (selected.size ? displayEntries.reduce((a, e) => (selected.has(e.path) ? a + (e.size_bytes || 0) : a), 0) : 0),
    [displayEntries, selected],
  );
  const sortHeader = (key, label, cls = '') => (
    <th className={`py-1.5 px-2 font-medium select-none cursor-pointer hover:text-slate-300 ${cls}`}
      onClick={() => setSort(nextSort(sort, key))} aria-sort={sort.key === key ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none'}>
      {label}{sort.key === key ? (sort.dir === 'asc' ? ' ▲' : ' ▼') : ''}
    </th>
  );
  const listHeader = (
    <thead className="sticky top-0 bg-surface-950 z-10">
      <tr className="text-slate-500 text-xs border-b border-slate-700/50">
        {sortHeader('name', 'Name', 'text-left')}
        {sortHeader('modified', 'Modified', 'text-right w-32')}
        {sortHeader('type', 'Type', 'text-left w-20')}
        {sortHeader('size', 'Size', 'text-right w-24')}
      </tr>
    </thead>
  );
  const renderRow = (entry, index) => (
    <tr key={entry.path} data-path={entry.path} data-renaming={renaming === entry.path || undefined}
      aria-rowindex={index + 2} draggable={renaming !== entry.path}
      onDragStart={(e) => dragStart(e, entry)}
      {...(entry.is_dir ? dropHandlers(entry.path) : {})}
      className={`cursor-default select-none ${dropTarget === entry.path ? 'bg-brand-600/30' : selected.has(entry.path) ? 'bg-brand-600/20 text-white' : 'hover:bg-slate-700/30 text-slate-300'} ${entry.hidden ? 'opacity-60' : ''} ${cutPaths.has(entry.path) ? 'opacity-50' : ''}`}
      onClick={(e) => onItemClick(entry, e)} onDoubleClick={() => open(entry)} onContextMenu={(e) => itemMenu(e, entry)}>
      <td className="py-1 px-2">
        <div className="flex items-center gap-2 min-w-0">
          {entryIcon(entry)}
          {renaming === entry.path
            ? <RenameInput value={entry.name} onConfirm={confirmRename} onCancel={() => setRenaming(null)} />
            : <span className="truncate" title={searchResults ? entry.path : entry.name}>{entry.name}</span>}
          <CloudBadge cloud={entry.cloud} />
        </div>
        {searchResults && <div className="pl-6 text-[11px] text-slate-500 truncate">{parentOf(entry.path)}</div>}
      </td>
      <td className="py-1 px-2 text-right text-slate-500 text-xs" title={entry.modified}>{formatRelativeDate(entry.modified)}</td>
      <td className="py-1 px-2 text-slate-500 text-xs truncate">{entry.is_dir ? 'Folder' : (entry.extension || '').replace('.', '').toUpperCase() || 'File'}</td>
      <td className="py-1 px-2 text-right text-slate-500 text-xs">{entry.is_dir ? '' : formatBytes(entry.size_bytes)}</td>
    </tr>
  );
  const renderTile = (entry, style) => (
    <div key={entry.path} data-path={entry.path} style={style} draggable={renaming !== entry.path}
      onDragStart={(e) => dragStart(e, entry)} {...(entry.is_dir ? dropHandlers(entry.path) : {})}
      className={`flex flex-col items-center gap-1 p-2 rounded-lg select-none text-center transition-colors ${
        dropTarget === entry.path ? 'bg-brand-600/30' : selected.has(entry.path) ? 'bg-brand-600/25 ring-1 ring-brand-500' : 'hover:bg-slate-700/40'} ${entry.hidden ? 'opacity-60' : ''}`}
      onClick={(e) => onItemClick(entry, e)} onDoubleClick={() => open(entry)} onContextMenu={(e) => itemMenu(e, entry)}>
      <div className="h-24 w-full flex items-center justify-center overflow-hidden rounded bg-slate-800/40">
        {thumbs[entry.path]
          ? <img loading="lazy" alt="" className="max-h-24 max-w-full object-contain" src={mediaUrl('/view/thumb', thumbs[entry.path], { w: 192 })}
              onError={() => setThumbs((t) => ({ ...t, [entry.path]: null }))} />
          : <span className="scale-[2.5]">{entryIcon(entry)}</span>}
      </div>
      {renaming === entry.path
        ? <RenameInput value={entry.name} onConfirm={confirmRename} onCancel={() => setRenaming(null)} />
        : <span className="text-xs text-slate-300 line-clamp-2 leading-tight w-full break-all" title={entry.name}>{entry.name}</span>}
      <span className="flex items-center gap-1 text-[11px] text-slate-600"><CloudBadge cloud={entry.cloud} />{!entry.is_dir && formatBytes(entry.size_bytes)}</span>
    </div>
  );
  const sideItem = (key, icon, label, target, extra = null) => (
    <button key={key} onClick={() => go(target)} title={target === RECYCLE_BIN ? 'Recycle Bin' : target}
      {...dropHandlers(target)}
      className={`w-full flex items-center gap-2 px-2 py-1.5 rounded text-sm text-left transition-colors ${
        dropTarget === target ? 'ring-1 ring-brand-500 bg-brand-600/20' : ''} ${
        path === target ? 'bg-brand-600/20 text-brand-400' : 'text-slate-400 hover:text-slate-200 hover:bg-slate-700/40'}`}>
      {icon}<span className="truncate flex-1">{label}</span>{extra}
    </button>
  );

  return (
    <div className="flex h-full flex-col">
      {/* Tabs */}
      <div className="flex items-end gap-1 px-2 pt-2 border-b border-slate-700/50 bg-surface-950 overflow-x-auto flex-shrink-0" role="tablist">
        {tabs.map((t) => (
          <div key={t.id} role="tab" aria-selected={t.id === active?.id}
            onClick={() => setActiveId(t.id)} onAuxClick={(e) => e.button === 1 && tabs.length > 1 && closeTab(t.id)}
            className={`group flex items-center gap-2 max-w-[200px] px-3 py-1.5 rounded-t-lg text-xs cursor-pointer ${
              t.id === active?.id ? 'bg-slate-800 text-white' : 'text-slate-400 hover:bg-slate-800/50'}`}>
            {t.path === RECYCLE_BIN ? <Recycle className="w-3.5 h-3.5" /> : <FolderOpen className="w-3.5 h-3.5 text-yellow-400" />}
            <span className="truncate">{tabTitle(t.path)}</span>
            {tabs.length > 1 && (
              <button aria-label="Close tab" className="opacity-50 hover:opacity-100" onClick={(e) => { e.stopPropagation(); closeTab(t.id); }}><X className="w-3 h-3" /></button>
            )}
          </div>
        ))}
        <button className="px-2 py-1.5 text-slate-400 hover:text-white" title="New tab (Ctrl+T)" onClick={() => openTab(path || quickAccess[0]?.path)}><Plus className="w-3.5 h-3.5" /></button>
      </div>

      <div className="flex flex-1 min-h-0">
        {/* Sidebar */}
        <aside className="w-52 flex-shrink-0 border-r border-slate-700/50 p-3 space-y-1 overflow-auto">
          <p className="text-xs font-semibold uppercase tracking-wider text-slate-500 px-2 mb-1">Quick access</p>
          {quickAccess.map((loc) => sideItem(loc.path, <Star className="w-4 h-4 flex-shrink-0" />, loc.name, loc.path))}
          <p className="text-xs font-semibold uppercase tracking-wider text-slate-500 px-2 pt-3 mb-1">This PC</p>
          {drives.map((d) => sideItem(d.path, <HardDrive className="w-4 h-4 flex-shrink-0" />,
            `${d.label || 'Drive'} (${d.path.replace(/\\$/, '')})`, d.path,
            d.not_answering ? <span className="text-[10px] text-amber-400">not answering</span>
              : <span className="text-[10px] text-slate-500">{formatBytes(d.free_bytes, 0)} free</span>))}
          <div className="pt-3">{sideItem('bin', <Recycle className="w-4 h-4 flex-shrink-0" />, 'Recycle Bin', RECYCLE_BIN)}</div>
        </aside>

        <div className="flex-1 flex flex-col min-w-0">
          {/* Toolbar */}
          <div className="flex items-center gap-1 px-3 py-2 border-b border-slate-700/50 bg-surface-950 flex-shrink-0">
            <button onClick={() => updateActive((t) => historyGo(t, -1))} disabled={!active || active.index <= 0}
              className="p-1.5 rounded hover:bg-slate-700/50 disabled:opacity-30 text-slate-400" title="Back (Alt+Left)"><ArrowLeft className="w-4 h-4" /></button>
            <button onClick={() => updateActive((t) => historyGo(t, 1))} disabled={!active || active.index >= active.history.length - 1}
              className="p-1.5 rounded hover:bg-slate-700/50 disabled:opacity-30 text-slate-400" title="Forward (Alt+Right)"><ArrowRight className="w-4 h-4" /></button>
            <button onClick={() => { const p = parentOf(path); if (p) go(p, { select: path }); }} disabled={!parentOf(path)}
              className="p-1.5 rounded hover:bg-slate-700/50 disabled:opacity-30 text-slate-400" title="Up (Alt+Up)"><ArrowUp className="w-4 h-4" /></button>
            <button onClick={refresh} className="p-1.5 rounded hover:bg-slate-700/50 text-slate-400" title="Refresh (F5)"><RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} /></button>

            {/* Address bar: breadcrumbs, click the empty part (or Ctrl+L) to type a path */}
            {address !== null ? (
              <input autoFocus aria-label="Folder path" value={address}
                className="flex-1 min-w-0 bg-slate-800 rounded-lg px-2 py-1 text-sm text-slate-200 outline-none ring-1 ring-brand-500"
                onChange={(e) => setAddress(e.target.value)} onBlur={() => setAddress(null)}
                onKeyDown={(e) => { if (e.key === 'Enter') { go(address.trim().replace(/^"|"$/g, '')); setAddress(null); } if (e.key === 'Escape') setAddress(null); }} />
            ) : (
              <div className="flex items-center gap-1 flex-1 min-w-0 overflow-hidden bg-slate-800/60 rounded-lg px-2 py-1 cursor-text"
                onClick={(e) => { if (e.target === e.currentTarget) setAddress(path === RECYCLE_BIN ? '' : path); }}>
                {path === RECYCLE_BIN ? <span className="text-sm text-slate-300">Recycle Bin</span> : crumbs.map((crumb, i) => (
                  <React.Fragment key={crumb.path}>
                    {i > 0 && <ChevronRight className="w-3 h-3 text-slate-600 flex-shrink-0" />}
                    <button onClick={() => go(crumb.path)} {...dropHandlers(crumb.path)}
                      className={`text-sm truncate flex-shrink-0 max-w-[160px] rounded px-1 ${dropTarget === crumb.path ? 'bg-brand-600/30' : ''} ${i === crumbs.length - 1 ? 'text-white' : 'text-slate-400 hover:text-white'}`}
                      title={crumb.path}>{crumb.name}</button>
                  </React.Fragment>
                ))}
              </div>
            )}

            <div className="flex items-center gap-1 bg-slate-800 rounded-lg px-2 py-1 ml-1">
              <Search className="w-3.5 h-3.5 text-slate-500" />
              <input aria-label="Search names in this folder" className="bg-transparent text-sm text-slate-200 outline-none w-36 placeholder-slate-600"
                placeholder={`Search ${tabTitle(path)}`} value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && runSearch()} />
              {searchQuery && <button aria-label="Clear search" onClick={() => { setSearchQuery(''); setSearchResults(null); }} className="text-slate-500 hover:text-slate-300"><X className="w-3 h-3" /></button>}
            </div>
            <button className="btn-ghost p-1.5" title="Search inside files (words, photos of documents)"
              onClick={() => navigateRoute('/find', { state: { q: searchQuery } })}><FileSearch className="w-4 h-4" /></button>
          </div>

          {/* Command bar */}
          <div className="flex items-center gap-1 px-3 py-1 border-b border-slate-700/50 text-xs flex-shrink-0">
            <button onClick={newFolder} disabled={path === RECYCLE_BIN} className="btn-ghost px-2 py-1 text-xs" title="New folder (Ctrl+Shift+N)"><Plus className="w-3.5 h-3.5" /> New folder</button>
            <button onClick={() => putOnClipboard(selectedList(), 'cut')} disabled={!selected.size} className="btn-ghost p-1.5" title="Cut (Ctrl+X)"><Scissors className="w-3.5 h-3.5" /></button>
            <button onClick={() => putOnClipboard(selectedList(), 'copy')} disabled={!selected.size} className="btn-ghost p-1.5" title="Copy (Ctrl+C)"><Copy className="w-3.5 h-3.5" /></button>
            <button onClick={() => paste()} disabled={path === RECYCLE_BIN} className="btn-ghost p-1.5" title="Paste (Ctrl+V)"><Clipboard className="w-3.5 h-3.5" /></button>
            <button onClick={() => { const l = selectedList(); if (l.length === 1) setRenaming(l[0]); }} disabled={selected.size !== 1} className="btn-ghost p-1.5" title="Rename (F2)"><Edit2 className="w-3.5 h-3.5" /></button>
            <button onClick={() => remove(selectedList())} disabled={!selected.size} className="btn-ghost p-1.5 text-red-400" title="Delete (Del)"><Trash2 className="w-3.5 h-3.5" /></button>
            <button onClick={undo} disabled={!undoLabel} className="btn-ghost px-2 py-1 text-xs" title={undoLabel ? `Undo ${undoLabel} (Ctrl+Z)` : 'Nothing to undo'}><Undo2 className="w-3.5 h-3.5" /> Undo</button>
            <button onClick={() => setPropsPath(selected.size === 1 ? selectedList()[0] : path)} disabled={path === RECYCLE_BIN} className="btn-ghost p-1.5" title="Properties (Alt+Enter)"><Info className="w-3.5 h-3.5" /></button>
            <div className="flex-1" />
            <button onClick={() => setShowHidden(!showHidden)} className="btn-ghost p-1.5" title={showHidden ? 'Hide hidden items' : 'Show hidden items'}>{showHidden ? <Eye className="w-3.5 h-3.5" /> : <EyeOff className="w-3.5 h-3.5" />}</button>
            <div className="flex rounded-lg overflow-hidden border border-slate-700">
              <button onClick={() => setViewMode('list')} className={`p-1.5 ${viewMode === 'list' ? 'bg-slate-700 text-white' : 'text-slate-500 hover:text-white'}`} title="Details view"><List className="w-3.5 h-3.5" /></button>
              <button onClick={() => setViewMode('grid')} className={`p-1.5 ${viewMode === 'grid' ? 'bg-slate-700 text-white' : 'text-slate-500 hover:text-white'}`} title="Picture view"><Grid className="w-3.5 h-3.5" /></button>
            </div>
          </div>

          {error && (
            <div role="alert" className="px-4 py-2 bg-red-900/30 border-b border-red-700/50 text-red-300 text-sm flex items-center justify-between flex-shrink-0">
              <span className="truncate">{error}</span><button aria-label="Dismiss" onClick={() => setError('')}><X className="w-4 h-4" /></button>
            </div>
          )}

          <div className="flex flex-1 min-h-0">
            {/* Content */}
            <div ref={scroller} className={`flex-1 overflow-auto p-2 [overflow-anchor:none] ${dropTarget === path ? 'ring-2 ring-inset ring-brand-500/60' : ''}`}
              onClick={() => setSel({ selected: new Set(), anchor: null, focus: null })}
              onContextMenu={backgroundMenu}
              {...(path !== RECYCLE_BIN ? dropHandlers(path) : {})}>
              {path === RECYCLE_BIN ? <RecycleBinView onRestored={refreshUndo} /> : loading && (!listing.entries.length || waiting) ? (
                <div className="flex flex-col items-center justify-center gap-3 h-40 text-sm text-slate-400" role="status">
                  <RefreshCw className="w-5 h-5 animate-spin text-slate-500" />
                  {slow && <p>{slow.silent_drives?.length ? `${silentText(slow.silent_drives)}. You can go to another folder, or press Stop below.` : 'Still opening this folder…'}</p>}
                </div>
              ) : displayEntries.length === 0 ? (
                <div className="flex flex-col items-center justify-center h-40 text-slate-600">
                  <FolderOpen className="w-10 h-10 mb-2" />
                  <p>{searchResults ? `Nothing named like “${searchQuery}” here` : 'This folder is empty'}</p>
                  {searchResults && <button className="mt-2 text-xs text-brand-400 hover:underline" onClick={() => navigateRoute('/find', { state: { q: searchQuery } })}>Search inside files instead</button>}
                </div>
              ) : (
                <EntryList ref={listRef} scroller={scroller} items={displayEntries} view={viewMode} header={listHeader}
                  renderRow={renderRow} renderTile={renderTile} resetKey={searchResults ?? listing.path} onRange={onRange}
                  pinned={renaming ? paths.indexOf(renaming) : -1} />
              )}
            </div>
            {propsPath && <PropertiesPanel path={propsPath} onClose={() => setPropsPath(null)} />}
          </div>

          <TransfersPanel onFinished={onTransferFinished} wake={wake} />

          {/* Status bar */}
          <div className="flex items-center gap-3 px-4 py-1 border-t border-slate-700/50 text-xs text-slate-500 flex-shrink-0">
            {path !== RECYCLE_BIN && !waiting && <span>{displayEntries.length.toLocaleString()} item{displayEntries.length === 1 ? '' : 's'}{searchResults ? ` found` : ''}</span>}
            {!showHidden && listing.hidden_count > 0 && path !== RECYCLE_BIN && <button className="hover:text-slate-300" onClick={() => setShowHidden(true)}>+{listing.hidden_count} hidden</button>}
            {selected.size > 0 && <span>{selected.size} selected{selBytes ? ` · ${formatBytes(selBytes)}` : ''}</span>}
            {notice && <span className="ml-auto text-slate-400 truncate" role="status">{notice}</span>}
          </div>
        </div>
      </div>

      {ctxMenu && <ContextMenu x={ctxMenu.x} y={ctxMenu.y} items={ctxMenu.items} onClose={() => setCtxMenu(null)} />}
      {conflict && (
        <ConflictDialog conflicts={conflict.conflicts} onCancel={() => setConflict(null)}
          onChoose={(policy) => { const c = conflict; setConflict(null); startTransfer(c.srcs, c.dest, c.mode, policy); }} />
      )}
    </div>
  );
}
