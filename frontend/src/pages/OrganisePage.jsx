/**
 * Organise my PC: give each drive a job, choose what to organise and how,
 * preview every change, then apply (with progress) and undo if you like.
 */

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  AlertTriangle, ArrowLeft, ArrowRight, Check, FolderPlus, FolderTree, Gamepad2, HardDrive, Lock, Plus, RotateCcw, Sparkles, Trash2, Wand2, X,
} from 'lucide-react';
import api from '../api';
import { formatBytes } from '../utils';
import { useToast } from '../components/Toast';
import { Skeleton } from '../components/Skeleton';
import {
  SCAN_MODES, STEPS, confirmText, exampleLayoutPath, folderBadge, isDangerous, progressPercent, ruleSummary, validateRule,
  windowsFoldersText,
} from '../organise/organiseUtils.mjs';

const ROLE_ICON = { system: '🪟', files: '🗂️', media: '🎞️', games: '🎮', untouched: '🚫' };
const KIND_ORDER = ['photos', 'screenshots', 'videos', 'movies', 'tv', 'music', 'documents', 'archives', 'installers', 'game_installers', 'ebooks', 'other'];
const LAYOUT_NAMES = { year_month: 'By year and month', year: 'By year', flat: 'All together', collection: 'By what they are (Tax, Bills…)', type: 'By type (PDFs, Word…)', show: 'A folder per show', title: 'A folder per film' };

// ---------------------------------------------------------------------------
// "What is filling C" and "Keep new files off C"
// ---------------------------------------------------------------------------
function SystemDriveCard() {
  const navigate = useNavigate();
  const [rep, setRep] = useState(null);
  useEffect(() => { api.get('/organiser/system-drive').then((r) => setRep(r.data)).catch(() => {}); }, []);
  if (!rep) return null;
  const used = rep.total ? Math.round((1 - rep.free / rep.total) * 100) : null;
  const biggest = Math.max(1, ...rep.folders.map((f) => f.bytes));
  return (
    <div className="card mb-4">
      <h2 className="text-sm font-semibold text-white">What’s filling your Windows drive</h2>
      {used != null && <p className="mt-1 text-xs text-slate-400">{formatBytes(rep.free)} free of {formatBytes(rep.total)} ({used}% used).
        {used >= 85 ? ' Windows slows down when its drive is this full.' : ''}</p>}
      <ul className="mt-2 space-y-1">
        {rep.folders.map((f) => (
          <li key={f.path} className="flex items-center gap-2 text-xs text-slate-300">
            <span className="w-24 flex-shrink-0">{f.name}</span>
            <span className="h-1.5 flex-1 rounded bg-slate-800"><span className="block h-1.5 rounded bg-brand-500" style={{ width: (f.bytes / biggest) * 100 + '%' }} /></span>
            <span className="w-20 flex-shrink-0 text-right text-slate-400">{f.complete ? '' : 'over '}{formatBytes(f.bytes)}</span>
          </li>
        ))}
      </ul>
      <p className="mt-3 text-xs text-slate-400">Also slows a PC down: apps that start with Windows, and junk files.</p>
      <div className="mt-2 flex flex-wrap gap-2">
        <button type="button" className="btn-ghost border border-slate-700 px-2 py-1 text-xs" onClick={() => navigate('/startup')}>Startup apps</button>
        <button type="button" className="btn-ghost border border-slate-700 px-2 py-1 text-xs" onClick={() => navigate('/junk')}>Junk</button>
        <button type="button" className="btn-ghost border border-slate-700 px-2 py-1 text-xs" onClick={() => navigate('/files')}>Big and old files</button>
      </div>
    </div>
  );
}

function WindowsFoldersCard({ onStarted }) {
  const { toast } = useToast();
  const [data, setData] = useState(null);
  const [chosen, setChosen] = useState([]);
  const [preview, setPreview] = useState(null);
  useEffect(() => {
    api.get('/organiser/windows-folders').then((r) => {
      setData(r.data);
      setChosen(r.data.folders.filter((f) => f.can_move && ['Documents', 'Downloads'].includes(f.name)).map((f) => f.name));
    }).catch(() => {});
  }, []);
  if (!data?.supported || !data.folders.length) return null;
  const toggle = (name) => { setPreview(null); setChosen((c) => (c.includes(name) ? c.filter((x) => x !== name) : [...c, name])); };
  const look = async () => {
    try { setPreview((await api.post('/organiser/windows-folders/plan', { names: chosen })).data); } catch (err) { toast.error(err.message); }
  };
  const go = async () => {
    if (!window.confirm(`Move ${preview.items} items (${formatBytes(preview.bytes)}) and tell Windows the new places?\n\n`
      + 'Close Word, Outlook and other apps first. If anything is in use, the location stays the same and you can try again. You can undo.')) return;
    try {
      await api.post('/organiser/windows-folders/move', { names: chosen, confirm: true });
      onStarted();
    } catch (err) { toast.error(err.message); }
  };
  return (
    <div className="card mt-4">
      <h2 className="text-sm font-semibold text-white">Keep new files off C too</h2>
      <p className="mt-1 text-xs text-slate-400">Move Windows’ own folders to your files drive, like File Explorer’s “Location → Move”. They keep their names and stay one click away; every app saves there from then on.</p>
      <div className="mt-2 grid gap-1 sm:grid-cols-2">
        {data.folders.map((f) => (
          <label key={f.name} className={`flex items-start gap-2 rounded-lg px-2 py-1.5 text-sm ${f.can_move ? 'text-slate-200' : 'text-slate-500'}`}>
            <input type="checkbox" className="mt-1" disabled={!f.can_move} checked={chosen.includes(f.name)} onChange={() => toggle(f.name)} />
            <span className="min-w-0"><span className="block">{f.name}</span>
              <span className="block truncate text-[11px] text-slate-500" title={f.path || ''}>{f.can_move ? `${f.path} → ${f.target}` : f.reason}</span></span>
          </label>
        ))}
      </div>
      {chosen.length > 0 && <p className="mt-2 text-xs text-slate-400">{windowsFoldersText(data.folders, chosen)}</p>}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button type="button" className="btn-secondary text-xs" disabled={!chosen.length} onClick={look}>See what moves</button>
        {preview && <>
          <span className="text-xs text-slate-300">{preview.items} items · {formatBytes(preview.bytes)}</span>
          <button type="button" className="btn-primary text-xs" onClick={go} disabled={!preview.folders.length}>Move them now</button>
        </>}
      </div>
    </div>
  );
}

// A list of folders with Add (folder picker or typed path) and Remove.
function FolderList({ folders, onChange, empty, addLabel }) {
  const [typed, setTyped] = useState('');
  const add = (f) => { const v = (f || '').trim().replace(/^"|"$/g, ''); if (v && !folders.includes(v)) onChange([...folders, v]); };
  return (
    <div>
      {!folders.length && <p className="text-xs text-slate-500">{empty}</p>}
      <ul className="space-y-1">
        {folders.map((f) => (
          <li key={f} className="flex items-center gap-2 rounded bg-slate-800/60 px-2 py-1 text-xs text-slate-200">
            <span className="min-w-0 flex-1 truncate" title={f}>{f}</span>
            <button type="button" aria-label={'Remove ' + f} className="text-slate-400 hover:text-rose-300" onClick={() => onChange(folders.filter((x) => x !== f))}><X className="h-3.5 w-3.5" /></button>
          </li>
        ))}
      </ul>
      <div className="mt-2 flex gap-2">
        {window.electron?.pickFolder && (
          <button type="button" className="btn-ghost flex items-center gap-1 border border-slate-700 px-2 py-1 text-xs"
            onClick={async () => add(await window.electron.pickFolder())}><FolderPlus className="h-3.5 w-3.5" /> {addLabel}</button>
        )}
        <input aria-label="Folder path" className="min-w-0 flex-1 rounded bg-slate-800 p-1 text-xs text-slate-100" placeholder="or paste a folder path"
          value={typed} onChange={(e) => setTyped(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') { add(typed); setTyped(''); } }} />
        <button type="button" className="btn-ghost px-2 py-1 text-xs" disabled={!typed.trim()} onClick={() => { add(typed); setTyped(''); }}>Add</button>
      </div>
    </div>
  );
}

function Stepper({ step, setStep, canGo }) {
  return (
    <ol className="mb-5 flex flex-wrap gap-2" aria-label="Steps">
      {STEPS.map((s, i) => (
        <li key={s}>
          <button type="button" disabled={!canGo(i)} onClick={() => setStep(i)}
            className={`rounded-full px-3 py-1 text-xs ${i === step ? 'bg-brand-600 text-white' : i < step ? 'bg-slate-700 text-slate-200' : 'bg-slate-800 text-slate-500'} disabled:opacity-50`}>
            {i + 1}. {s}
          </button>
        </li>
      ))}
    </ol>
  );
}

function Switch({ label, hint, checked, onChange }) {
  return (
    <label className="flex items-start gap-3 py-2">
      <input type="checkbox" className="mt-1" checked={!!checked} onChange={(e) => onChange(e.target.checked)} />
      <span><span className="text-sm text-slate-200">{label}</span>{hint && <span className="block text-xs text-slate-500">{hint}</span>}</span>
    </label>
  );
}

function RuleBuilder({ kinds, sources, onAdd, onCancel }) {
  const [rule, setRule] = useState({ name: '', when: { kinds: [] }, then: { action: 'keep' } });
  const [error, setError] = useState(null);
  const setWhen = (k, v) => setRule((r) => ({ ...r, when: { ...r.when, [k]: v === '' || v == null ? undefined : v } }));
  const setThen = (k, v) => setRule((r) => ({ ...r, then: { ...r.then, [k]: v || undefined } }));
  const num = (v) => (v === '' ? undefined : Number(v));
  const toggleIn = (k, v) => setWhen(k, (rule.when[k] || []).includes(v) ? rule.when[k].filter((x) => x !== v) : [...(rule.when[k] || []), v]);
  const add = () => {
    const clean = { ...rule, when: Object.fromEntries(Object.entries(rule.when).filter(([, v]) => v !== undefined && !(Array.isArray(v) && !v.length))) };
    const problem = validateRule(clean);
    if (problem) { setError(problem); return; }
    if (isDangerous(clean) && !window.confirm('This rule sends every matching file to the Recycle Bin. Are you sure?')) return;
    onAdd({ ...clean, name: clean.name || ruleSummary(clean) });
  };
  return (
    <div className="mt-3 space-y-3 rounded-xl border border-brand-600/40 bg-slate-900/60 p-4 text-sm">
      <p className="font-medium text-white">Make your own rule</p>
      <div>
        <p className="mb-1 text-xs text-slate-400">When the file is…</p>
        <div className="flex flex-wrap gap-1.5">
          {KIND_ORDER.map((k) => (
            <button key={k} type="button" onClick={() => toggleIn('kinds', k)}
              className={`rounded-full border px-2.5 py-0.5 text-xs ${(rule.when.kinds || []).includes(k) ? 'border-brand-500 bg-brand-600/30 text-white' : 'border-slate-700 text-slate-300'}`}>{kinds[k]}</button>
          ))}
        </div>
      </div>
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="text-xs text-slate-400">From folder
          <select className="mt-1 block w-full rounded bg-slate-800 p-1.5 text-slate-200" value={(rule.when.sources || [])[0] || ''}
            onChange={(e) => setWhen('sources', e.target.value ? [e.target.value] : undefined)}>
            <option value="">Any</option>{sources.map((s) => <option key={s.name}>{s.name}</option>)}
          </select>
        </label>
        <label className="text-xs text-slate-400">Name contains
          <input className="mt-1 block w-full rounded bg-slate-800 p-1.5 text-slate-200" placeholder="e.g. invoice" onChange={(e) => setWhen('name_contains', e.target.value)} />
        </label>
        <label className="text-xs text-slate-400">Older than (days)
          <input type="number" min="0" className="mt-1 block w-full rounded bg-slate-800 p-1.5 text-slate-200" onChange={(e) => setWhen('older_than_days', num(e.target.value))} />
        </label>
        <label className="text-xs text-slate-400">Bigger than (MB)
          <input type="number" min="0" className="mt-1 block w-full rounded bg-slate-800 p-1.5 text-slate-200" onChange={(e) => setWhen('larger_than_mb', num(e.target.value))} />
        </label>
        <label className="text-xs text-slate-400 sm:col-span-2">File endings (comma separated, optional)
          <input className="mt-1 block w-full rounded bg-slate-800 p-1.5 text-slate-200" placeholder=".pdf, .docx"
            onChange={(e) => setWhen('extensions', e.target.value.split(',').map((x) => x.trim()).filter(Boolean))} />
        </label>
      </div>
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="text-xs text-slate-400">Then
          <select className="mt-1 block w-full rounded bg-slate-800 p-1.5 text-slate-200" value={rule.then.action} onChange={(e) => setThen('action', e.target.value)}>
            <option value="keep">Leave it where it is</option>
            <option value="move">Move it</option>
            <option value="recycle">Send it to the Recycle Bin</option>
          </select>
        </label>
        {rule.then.action === 'move' && (
          <>
            <label className="text-xs text-slate-400">To
              <select className="mt-1 block w-full rounded bg-slate-800 p-1.5 text-slate-200" onChange={(e) => setThen('to_role', e.target.value)}>
                <option value="">The usual place</option><option value="files">The files drive</option>
                <option value="media">The media drive</option><option value="system">Stay on this drive, tidied</option>
              </select>
            </label>
            <label className="text-xs text-slate-400 sm:col-span-2">Into folder (optional; you can use {'{year}'} and {'{month}'})
              <input className="mt-1 block w-full rounded bg-slate-800 p-1.5 text-slate-200" placeholder="Tax/{year}" onChange={(e) => setThen('folder', e.target.value.trim())} />
            </label>
          </>
        )}
      </div>
      <p className="text-xs text-slate-400">Reads as: <span className="text-slate-200">{ruleSummary(rule)}</span></p>
      {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
      <div className="flex gap-2">
        <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={add}>Add rule</button>
        <button type="button" className="btn-ghost px-3 py-1.5 text-xs" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}

export default function OrganisePage() {
  const navigate = useNavigate();
  const { toast } = useToast();
  const [setup, setSetup] = useState(null);
  const [settings, setSettings] = useState(null);
  const [style, setStyle] = useState('tidy');
  const [step, setStep] = useState(0);
  const [plan, setPlan] = useState(null);
  const [planning, setPlanning] = useState(false);
  const [excluded, setExcluded] = useState(new Set());
  const [status, setStatus] = useState(null);
  const [runs, setRuns] = useState([]);
  const [building, setBuilding] = useState(false);
  const [error, setError] = useState(null);

  const loadRuns = useCallback(async () => {
    try { setRuns((await api.get('/organiser/runs')).data.runs); } catch { /* ignore */ }
  }, []);
  useEffect(() => {
    (async () => {
      try {
        const { data } = await api.get('/organiser/setup');
        setSetup(data);
        const roles = Object.fromEntries(data.drives.map((d) => [d.root, d.role]));
        setSettings({ ...data.settings, drive_roles: roles, sources: data.sources.filter((s) => s.on).map((s) => s.name) });
      } catch (err) { setError(err); }
    })();
    loadRuns();
  }, [loadRuns]);

  // progress polling
  useEffect(() => {
    if (!status?.running) return undefined;
    const t = setInterval(async () => {
      try {
        const { data } = await api.get('/organiser/status');
        setStatus(data);
        if (!data.running) loadRuns();
      } catch { /* ignore */ }
    }, 800);
    return () => clearInterval(t);
  }, [status?.running, loadRuns]);

  const patch = (path, value) => setSettings((s) => {
    const next = structuredClone(s);
    let o = next;
    for (const k of path.slice(0, -1)) o = o[k];
    o[path[path.length - 1]] = value;
    return next;
  });
  const save = async () => { try { await api.post('/organiser/settings', { settings }); } catch { /* preview still works */ } };

  const makePlan = async () => {
    setPlanning(true); setError(null); setExcluded(new Set());
    try {
      await save();
      const { data } = await api.post('/organiser/plan', { settings });
      setPlan(data); setStep(3);
    } catch (err) { setError(err); }
    finally { setPlanning(false); }
  };

  const apply = async () => {
    const text = confirmText(plan.summary, excluded.size, formatBytes);
    if (!text) { toast.info('Nothing to change'); return; }
    if (!window.confirm(text + '\n\nStart now?')) return;
    try {
      await api.post('/organiser/apply', { plan_id: plan.plan_id, confirm: true, exclude: [...excluded] });
      setStatus({ running: true, state: 'running', done: 0, total: plan.changes });
      setStep(4); setPlan(null);
    } catch (err) { toast.error(err.message); }
  };

  const undo = async (id) => {
    if (!window.confirm('Move everything from this run back to where it was?')) return;
    try {
      await api.post(`/organiser/runs/${id}/undo`);
      setStatus({ running: true, state: 'running', kind: 'undo', done: 0 });
      setStep(4);
    } catch (err) { toast.error(err.message); }
  };

  const roleCount = useMemo(() => {
    const c = {};
    Object.values(settings?.drive_roles || {}).forEach((r) => { c[r] = (c[r] || 0) + 1; });
    return c;
  }, [settings]);

  if (error && !setup) return <div className="p-6"><div role="alert" className="rounded-lg border border-rose-800 p-3 text-sm text-rose-200">{error.message}</div></div>;
  if (!setup || !settings) return <div className="space-y-3 p-6"><Skeleton className="h-10 w-64" /><Skeleton className="h-40 w-full rounded-2xl" /></div>;

  const sources = setup.sources;
  const rules = settings.rules || [];
  const canGo = (i) => i <= 2 || (i === 3 && !!plan) || (i === 4 && !!status);

  return (
    <div className="mx-auto max-w-5xl p-6">
      <h1 className="flex items-center gap-2 text-2xl font-bold text-white"><FolderTree className="h-6 w-6 text-brand-400" /> Organise my PC</h1>
      <p className="mb-4 text-sm text-slate-400">Give each drive a job, choose how you like things arranged, see every change first, then let the app do it. You can undo afterwards.</p>
      <Stepper step={step} setStep={setStep} canGo={canGo} />
      {error && <div role="alert" className="mb-3 rounded-lg border border-rose-800 p-3 text-sm text-rose-200">{error.message}</div>}

      {step === 0 && (
        <section>
          <SystemDriveCard />
          <div className="grid gap-3 md:grid-cols-2">
            {setup.drives.map((d) => {
              const role = settings.drive_roles[d.root] || 'untouched';
              const used = d.total ? (1 - d.free / d.total) * 100 : 0;
              return (
                <div key={d.root} className="card">
                  <div className="flex items-center gap-3">
                    <span className="text-2xl" aria-hidden="true">{ROLE_ICON[role]}</span>
                    <div className="min-w-0 flex-1">
                      <p className="font-semibold text-white">{d.label} <span className="text-xs font-normal text-slate-500">{d.drive_type || ''}</span></p>
                      <p className="text-xs text-slate-400">{formatBytes(d.free)} free of {formatBytes(d.total)}{d.games ? ` · ${d.games} games (${formatBytes(d.games_bytes)})` : ''}</p>
                    </div>
                  </div>
                  <div className="mt-2 h-1.5 rounded bg-slate-800"><div className="h-1.5 rounded bg-brand-500" style={{ width: used + '%' }} /></div>
                  <label className="mt-3 block text-xs text-slate-400">This drive is for
                    <select className="mt-1 block w-full rounded bg-slate-800 p-2 text-sm text-slate-100" value={role}
                      onChange={(e) => patch(['drive_roles', d.root], e.target.value)}>
                      {Object.entries(setup.roles).map(([k, v]) => <option key={k} value={k}>{ROLE_ICON[k]} {v}</option>)}
                    </select>
                  </label>
                  {d.suggested_role && d.suggested_role !== role && <p className="mt-1 text-[11px] text-slate-500">Suggested: {setup.roles[d.suggested_role]}</p>}
                </div>
              );
            })}
          </div>
          {roleCount.files == null && roleCount.media == null && (
            <p className="mt-3 text-xs text-amber-300">No drive is set for “My files”: files will be tidied into folders on the same drive.</p>
          )}
          <p className="mt-3 text-xs text-slate-500">Removable and network drives start as “Don’t use”. Installed games are never moved file by file; the preview explains how to move them with their own launcher.</p>
          <WindowsFoldersCard onStarted={() => { setStatus({ running: true, state: 'running', kind: 'windows_folders', done: 0 }); setStep(4); }} />
        </section>
      )}

      {step === 1 && (
        <section className="grid gap-4 md:grid-cols-2">
          <div className="card md:col-span-2">
            <h2 className="mb-2 text-sm font-semibold text-white">How deep should it look?</h2>
            <div className="grid gap-2 sm:grid-cols-3" role="radiogroup" aria-label="How deep">
              {SCAN_MODES.map((m) => (
                <button key={m.id} type="button" role="radio" aria-checked={settings.scan.mode === m.id}
                  onClick={() => patch(['scan', 'mode'], m.id)}
                  className={`rounded-xl border p-3 text-left ${settings.scan.mode === m.id ? 'border-brand-500 bg-brand-600/15' : 'border-slate-700 hover:border-slate-500'}`}>
                  <p className="text-sm font-medium text-white">{m.title}</p><p className="text-xs text-slate-400">{m.text}</p>
                </button>
              ))}
            </div>
            {settings.scan.mode !== 'libraries' && (
              <div className="mt-3">
                <p className="mb-1 text-xs text-slate-400">{settings.scan.mode === 'deep' ? 'Extra folders to include (optional; they must be on a drive that has a job)' : 'Folders to check (on drives that have a job)'}</p>
                <FolderList folders={settings.scan.folders} onChange={(v) => patch(['scan', 'folders'], v)}
                  empty={settings.scan.mode === 'custom' ? 'No folders yet.' : 'None: every drive with a job is checked.'} addLabel="Add folder" />
              </div>
            )}
            <p className="mt-2 text-[11px] text-slate-500">Each folder is looked at as a whole: albums go to Photos, films to Movies, series to TV Shows, courses to Courses, game installers to the games drive. Folders with installed programs or games, tools and projects stay put.</p>
          </div>
          <div className="card md:col-span-2">
            <h2 className="mb-1 flex items-center gap-2 text-sm font-semibold text-white"><Lock className="h-4 w-4" /> Private folders</h2>
            <p className="mb-2 text-xs text-slate-400">Folders you pick here move, whole and unchanged, into {settings.destination_folder}\Private on your files drive. Adukku never previews or searches them and hides that folder in File Explorer. Hidden is not locked: for real protection use the encrypted backup or BitLocker.</p>
            <FolderList folders={settings.private_folders} onChange={(v) => patch(['private_folders'], v)}
              empty="None." addLabel="Add private folder" />
          </div>
          <div className="card">
            <h2 className="mb-2 text-sm font-semibold text-white">Folders to organise</h2>
            {sources.map((s) => (
              <Switch key={s.name} label={s.name} hint={s.path} checked={settings.sources.includes(s.name)}
                onChange={(on) => patch(['sources'], on ? [...settings.sources, s.name] : settings.sources.filter((x) => x !== s.name))} />
            ))}
            <p className="mt-2 text-[11px] text-slate-500">Windows, program folders, app data and hidden folders are never touched.</p>
          </div>
          <div className="card">
            <h2 className="mb-2 text-sm font-semibold text-white">Ground rules</h2>
            <Switch label="Move my files off the system drive" hint="To the drive set for “My files”. Off: tidy into folders on the same drive."
              checked={settings.switches.move_off_system} onChange={(v) => patch(['switches', 'move_off_system'], v)} />
            <Switch label="Keep my existing folders together" hint="A folder like Documents\College moves as one piece, unchanged inside."
              checked={settings.switches.keep_folders_together} onChange={(v) => patch(['switches', 'keep_folders_together'], v)} />
            <Switch label="Use the date a photo was taken" hint="Instead of the file date, when the camera recorded it."
              checked={settings.switches.use_photo_date} onChange={(v) => patch(['switches', 'use_photo_date'], v)} />
            <Switch label="Also organise unknown file types" hint="Off: files the app doesn’t recognise stay where they are."
              checked={settings.switches.organise_other} onChange={(v) => patch(['switches', 'organise_other'], v)} />
            <Switch label="Remove folders that end up empty" hint="Only folders this run emptied."
              checked={settings.switches.remove_empty_folders} onChange={(v) => patch(['switches', 'remove_empty_folders'], v)} />
            <Switch label="Send installers older than a month to the Recycle Bin"
              checked={settings.switches.recycle_old_installers} onChange={(v) => patch(['switches', 'recycle_old_installers'], v)} />
            <label className="mt-2 flex items-center gap-2 text-sm text-slate-200">Don’t touch files changed in the last
              <select className="rounded bg-slate-800 p-1 text-sm" value={settings.switches.skip_recent_days}
                onChange={(e) => patch(['switches', 'skip_recent_days'], Number(e.target.value))}>
                {[0, 1, 7, 14, 30, 90].map((n) => <option key={n} value={n}>{n} days</option>)}
              </select>
            </label>
          </div>
        </section>
      )}

      {step === 2 && (
        <section className="space-y-4">
          <div className="card">
            <h2 className="mb-2 text-sm font-semibold text-white">Pick a style</h2>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {setup.styles.map((s) => (
                <button key={s.id} type="button" onClick={async () => {
                  setStyle(s.id);
                  try {
                    const { data } = await api.post('/organiser/settings', { settings: { drive_roles: settings.drive_roles, sources: settings.sources }, style: s.id });
                    setSettings(data);
                  } catch (err) { toast.error(err.message); }
                }}
                  className={`rounded-xl border p-3 text-left ${style === s.id ? 'border-brand-500 bg-brand-600/15' : 'border-slate-700 hover:border-slate-500'}`}>
                  <p className="text-sm font-medium text-white">{s.name}</p><p className="text-xs text-slate-400">{s.description}</p>
                </button>
              ))}
            </div>
          </div>
          <div className="card">
            <h2 className="mb-2 text-sm font-semibold text-white">How each kind is arranged</h2>
            <label className="mb-3 flex flex-wrap items-center gap-2 text-sm text-slate-300">Main folder on the target drive
              <input className="rounded bg-slate-800 p-1.5 text-sm" value={settings.destination_folder} maxLength={60}
                onChange={(e) => patch(['destination_folder'], e.target.value)} />
            </label>
            <div className="grid gap-2 sm:grid-cols-2">
              {KIND_ORDER.map((k) => (
                <label key={k} className="text-xs text-slate-400">{setup.kinds[k]}
                  <select className="mt-1 block w-full rounded bg-slate-800 p-1.5 text-sm text-slate-100" value={settings.layouts[k]}
                    onChange={(e) => patch(['layouts', k], e.target.value)}>
                    {setup.layouts[k].map((l) => <option key={l} value={l}>{LAYOUT_NAMES[l] || l}</option>)}
                  </select>
                  <span className="mt-0.5 block truncate text-[11px] text-slate-500">e.g. {settings.destination_folder}\{exampleLayoutPath(setup.layout_examples[k][settings.layouts[k]])}</span>
                </label>
              ))}
            </div>
          </div>
          <div className="card">
            <h2 className="mb-1 text-sm font-semibold text-white">Your rules <span className="font-normal text-slate-500">(checked top to bottom; the first that fits wins)</span></h2>
            {!rules.length && <p className="text-xs text-slate-500">No rules yet. Add an idea below or make your own.</p>}
            <ul className="space-y-1">
              {rules.map((r, i) => (
                <li key={i} className="flex items-center gap-2 rounded-lg bg-slate-800/60 px-3 py-2 text-sm">
                  <input type="checkbox" aria-label="Rule on" checked={r.enabled !== false} onChange={(e) => patch(['rules', i, 'enabled'], e.target.checked)} />
                  <span className={'flex-1 ' + (isDangerous(r) ? 'text-rose-200' : 'text-slate-200')}>{r.name || ruleSummary(r)}</span>
                  <button type="button" aria-label="Move rule up" disabled={!i} className="text-slate-400 disabled:opacity-30"
                    onClick={() => { const n = [...rules]; [n[i - 1], n[i]] = [n[i], n[i - 1]]; patch(['rules'], n); }}>↑</button>
                  <button type="button" aria-label="Remove rule" className="text-slate-400 hover:text-rose-300" onClick={() => patch(['rules'], rules.filter((_, j) => j !== i))}><X className="h-4 w-4" /></button>
                </li>
              ))}
            </ul>
            <p className="mb-1 mt-4 flex items-center gap-1 text-xs text-slate-400"><Sparkles className="h-3.5 w-3.5" /> Ideas (one click)</p>
            <div className="flex flex-wrap gap-1.5">
              {setup.rule_presets.map((p) => (
                <button key={p.id} type="button"
                  className={`rounded-full border px-2.5 py-1 text-xs ${p.danger ? 'border-rose-700 text-rose-200' : 'border-slate-700 text-slate-300 hover:border-brand-500'}`}
                  onClick={() => {
                    if (p.danger && !window.confirm(p.name + '?\n\nEvery matching file goes to the Recycle Bin when you apply.')) return;
                    patch(['rules'], [...rules, { name: p.name, enabled: true, when: p.when, then: p.then }]);
                  }}>
                  <Plus className="mr-0.5 inline h-3 w-3" />{p.name}
                </button>
              ))}
            </div>
            {building ? <RuleBuilder kinds={setup.kinds} sources={sources} onCancel={() => setBuilding(false)}
              onAdd={(r) => { patch(['rules'], [...rules, r]); setBuilding(false); }} /> : (
              <button type="button" className="btn-ghost mt-3 flex items-center gap-1 border border-slate-700 px-3 py-1.5 text-xs" onClick={() => setBuilding(true)}>
                <Wand2 className="h-3.5 w-3.5" /> Make your own rule
              </button>
            )}
          </div>
        </section>
      )}

      {step === 3 && plan && (
        <section className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-3">
            <div className="card"><p className="text-xs text-slate-400">Will move</p><p className="text-2xl font-bold text-white">{plan.summary.by_action.move.count}</p><p className="text-xs text-slate-500">{plan.summary.by_action.move.files} files · {formatBytes(plan.summary.by_action.move.bytes)}</p></div>
            <div className="card"><p className="text-xs text-slate-400">To the Recycle Bin</p><p className="text-2xl font-bold text-white">{plan.summary.by_action.recycle.count}</p><p className="text-xs text-slate-500">{formatBytes(plan.summary.by_action.recycle.bytes)}</p></div>
            <div className="card"><p className="text-xs text-slate-400">Stay where they are</p><p className="text-2xl font-bold text-white">{plan.summary.by_action.keep.count + plan.left_alone_count}</p>
              <p className="text-xs text-slate-500">{Object.entries(plan.summary.kept_reasons).slice(0, 2).map(([r, n]) => `${n} ${r}`).join(' · ')}</p></div>
          </div>

          <div className="card">
            <h2 className="mb-2 text-sm font-semibold text-white">Your drives after this</h2>
            {plan.summary.drives.filter((d) => d.incoming || d.outgoing).map((d) => (
              <p key={d.root} className="flex items-center gap-2 py-1 text-sm text-slate-300"><HardDrive className="h-4 w-4" /> {d.label}:
                <span className="text-slate-400">{formatBytes(d.free)} free</span> → <b className="text-white">{formatBytes(d.free_after)} free</b>
              </p>
            ))}
            {plan.summary.by_action.recycle.count > 0 && <p className="mt-1 text-[11px] text-slate-500">Space from the Recycle Bin comes back once you empty it.</p>}
          </div>

          {plan.games.to_move.length > 0 && (
            <div className="card">
              <h2 className="mb-1 flex items-center gap-2 text-sm font-semibold text-white"><Gamepad2 className="h-4 w-4" /> Games to move to {plan.games.games_drive} ({formatBytes(plan.games.move_bytes)})</h2>
              <p className="mb-2 text-xs text-slate-500">Games are moved with their own launcher so they keep working. Here’s how, for each one:</p>
              <ul className="space-y-1.5 text-sm">
                {plan.games.to_move.map((g) => <li key={g.install_path}><b className="text-slate-100">{g.name}</b> <span className="text-xs text-slate-500">({g.platform}, {formatBytes(g.size_bytes)})</span><br /><span className="text-xs text-slate-400">{g.how}</span></li>)}
              </ul>
              {plan.games.not_played.length > 0 && (
                <p className="mt-2 text-xs text-slate-400">{plan.games.not_played.length} games not played for 6 months use {formatBytes(plan.games.not_played_bytes)}.{' '}
                  <button type="button" className="text-brand-400 underline" onClick={() => navigate('/uninstaller')}>Uninstall some</button></p>
              )}
            </div>
          )}

          <div className="card">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-white">Every change ({plan.changes}){plan.changes > plan.preview.length ? `, first ${plan.preview.length} shown` : ''}</h2>
              <span className="text-xs text-slate-500">Untick anything you want to leave alone</span>
            </div>
            <ul className="max-h-[50vh] divide-y divide-slate-700/40 overflow-y-auto">
              {plan.preview.map((o) => (
                <li key={o.src} className="flex items-start gap-3 py-2 text-xs">
                  <input type="checkbox" className="mt-0.5" aria-label={'Include ' + o.name} checked={!excluded.has(o.src)}
                    onChange={() => setExcluded((s) => { const n = new Set(s); n.has(o.src) ? n.delete(o.src) : n.add(o.src); return n; })} />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-slate-200" title={o.src}>{o.action === 'recycle' ? <Trash2 className="mr-1 inline h-3 w-3 text-rose-300" /> : null}{folderBadge(o) && <span className="mr-1.5 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">{folderBadge(o)}</span>}{o.name}{o.unit ? ` (${o.file_count} files)` : ''}</p>
                    <p className="truncate text-slate-500" title={o.dst || ''}>{o.action === 'recycle' ? 'Recycle Bin · ' + o.reason : '→ ' + o.dst}</p>
                  </div>
                  <span className="w-16 flex-shrink-0 text-right text-slate-400">{formatBytes(o.size)}</span>
                </li>
              ))}
            </ul>
          </div>

          {plan.left_alone_count > 0 && (
            <details className="card text-xs text-slate-400">
              <summary className="cursor-pointer text-sm text-slate-300">{plan.left_alone_count} folders and files are left alone on purpose</summary>
              <ul className="mt-2 space-y-1">{plan.left_alone.map((x) => <li key={x.path} className="truncate" title={x.path}>{x.path} <span className="text-slate-500">· {x.reason}</span></li>)}</ul>
            </details>
          )}

          <div className="flex flex-wrap items-center gap-3">
            <button type="button" className="btn-primary flex items-center gap-2" onClick={apply} disabled={!plan.changes}><Check className="h-4 w-4" /> Organise now</button>
            <button type="button" className="btn-ghost" onClick={() => setStep(2)}>Change choices</button>
            <span className="text-xs text-slate-500">Moves can be undone. Recycled files can be restored from the Recycle Bin.</span>
          </div>
        </section>
      )}

      {step === 4 && status && (
        <section className="card">
          <h2 className="text-sm font-semibold text-white">{status.running ? (status.kind === 'undo' ? 'Putting things back…' : status.kind === 'windows_folders' ? 'Moving Windows folders…' : 'Organising…') : status.state === 'done' && !status.failed ? 'All done' : status.state === 'cancelled' ? 'Stopped' : 'Finished with problems'}</h2>
          <div className="mt-3 h-2 rounded bg-slate-800"><div className="h-2 rounded bg-brand-500 transition-all" style={{ width: progressPercent(status) + '%' }} /></div>
          <p className="mt-2 text-xs text-slate-400">{status.done || 0} of {status.total || 0} · moved {status.moved || 0}{status.recycled ? ` · recycled ${status.recycled}` : ''}{status.skipped ? ` · skipped ${status.skipped}` : ''}{status.failed ? ` · failed ${status.failed}` : ''}</p>
          {status.current && <p className="truncate text-[11px] text-slate-500">{status.current}</p>}
          {status.running && <button type="button" className="btn-ghost mt-3 text-xs" onClick={() => api.post('/organiser/cancel')}>Stop</button>}
          {status.relocated > 0 && <p className="mt-2 text-xs text-emerald-300">{status.relocated} Windows folder{status.relocated === 1 ? '' : 's'} now live on your files drive. Restart open apps (or the PC) so they notice.</p>}
          {status.kept_both > 0 && <p className="mt-2 text-xs text-amber-300">{status.kept_both} files were in use: they were copied, and the originals were kept.</p>}
          {status.errors?.length > 0 && <ul className="mt-2 list-disc pl-5 text-xs text-rose-300">{status.errors.slice(0, 5).map((e) => <li key={e}>{e}</li>)}</ul>}
        </section>
      )}

      {step < 3 && (
        <div className="mt-5 flex items-center gap-3">
          {step > 0 && <button type="button" className="btn-ghost flex items-center gap-1" onClick={() => setStep(step - 1)}><ArrowLeft className="h-4 w-4" /> Back</button>}
          {step < 2 && <button type="button" className="btn-secondary flex items-center gap-1" onClick={() => setStep(step + 1)}>Next <ArrowRight className="h-4 w-4" /></button>}
          <button type="button" className="btn-primary flex items-center gap-2" onClick={makePlan} disabled={planning}>
            {planning ? 'Looking at your files…' : 'Preview the changes'}
          </button>
          {Object.values(settings.drive_roles).filter((r) => r === 'games').length > 1 && <span className="flex items-center gap-1 text-xs text-amber-300"><AlertTriangle className="h-3.5 w-3.5" /> More than one games drive: the first is used.</span>}
        </div>
      )}

      {runs.length > 0 && (
        <section className="mt-8">
          <h2 className="mb-2 text-xs font-semibold uppercase tracking-widest text-slate-500">Past runs</h2>
          <ul className="divide-y divide-slate-700/40 rounded-xl border border-slate-700/40 text-sm">
            {runs.map((r) => (
              <li key={r.id} className="flex items-center gap-3 px-3 py-2">
                <span className="flex-1 text-slate-300">{new Date(r.created * 1000).toLocaleString()} · moved {r.moved || 0}{r.recycled ? ` · recycled ${r.recycled}` : ''}{r.failed ? ` · ${r.failed} failed` : ''}{r.status === 'interrupted' ? ' · cut off before the end' : ''}{r.undone ? ' · undone' : ''}</span>
                {!r.undone && (r.moved || 0) > 0 && (
                  <button type="button" className="btn-ghost flex items-center gap-1 border border-slate-700 px-2 py-1 text-xs" onClick={() => undo(r.id)}><RotateCcw className="h-3 w-3" /> Undo</button>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
