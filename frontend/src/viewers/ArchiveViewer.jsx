import React, { useEffect, useState } from 'react';
import api from '../api';
import { askForFile, askForFolder, Button, Panel, Select, Status } from './shared';

export function ArchiveViewer({ file, open, createOnly }) {
  const [entries, setEntries] = useState(null);
  const [password, setPassword] = useState('');
  const [selected, setSelected] = useState(new Set());
  const [prefix, setPrefix] = useState('');
  const [source, setSource] = useState([]);
  const [format, setFormat] = useState('zip');
  const [job, setJob] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const live = job?.status === 'running';
  async function run(action) {
    setBusy(true); setError(null);
    try { await action(); } catch (err) {
      setError(err);
      if (err.response?.data?.detail?.needs_password) setShowPassword(true);
    } finally { setBusy(false); }
  }
  const credentials = () => ({ path: file.path, password: password || null });
  const list = (signal) => api.post('/archive/list', credentials(), { signal }).then(({ data }) => {
    setEntries(data.entries); setSelected(new Set()); setShowPassword(data.encrypted || Boolean(password));
  });
  useEffect(() => {
    if (createOnly) return;
    const controller = new AbortController();
    setBusy(true);
    list(controller.signal).catch((err) => {
      if (!controller.signal.aborted) {
        setError(err);
        setShowPassword(Boolean(err.response?.data?.detail?.needs_password));
      }
    }).finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [createOnly, file?.path]);
  useEffect(() => {
    if (!live) return;
    let cancelled = false;
    let timer;
    async function poll() {
      try {
        const { data } = await api.get('/archive/jobs/' + job.id);
        if (cancelled) return;
        setJob(data);
        if (data.needs_password) setShowPassword(true);
        if (data.status === 'running') timer = setTimeout(poll, 450);
      } catch (err) { if (!cancelled) { setError(err); timer = setTimeout(poll, 1500); } }
    }
    timer = setTimeout(poll, 300);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [job?.id, live]);
  async function extract(onlySelection) {
    const dest = await askForFolder();
    if (!dest) return;
    const { data } = await api.post('/archive/extract', {
      ...credentials(), dest, items: onlySelection ? [...selected] : null, overwrite: 'rename',
    });
    setJob(data);
  }
  async function addSource(folder) {
    const path = await (folder ? askForFolder() : askForFile());
    if (path) setSource((paths) => [...new Set([...paths, path])]);
  }
  async function create() {
    const archive_path = await window.electron?.pickArchiveDestination(format);
    if (!archive_path) return;
    const { data } = await api.post('/archive/create', {
      paths: source, archive_path, format, password: format === 'tar' ? null : password || null,
    });
    setJob(data);
  }
  const visible = entries?.filter((entry) => {
    if (!entry.path.startsWith(prefix) || entry.path === prefix.slice(0, -1)) return false;
    return !entry.path.slice(prefix.length).includes('/');
  });
  const toggle = (path) => setSelected((old) => {
    const next = new Set(old);
    if (next.has(path)) next.delete(path); else next.add(path);
    return next;
  });
  return <>
    {createOnly ? <>
      <Panel>
        <Button disabled={busy || live} onClick={() => run(() => addSource(false))}>Add file</Button>
        <Button disabled={busy || live} onClick={() => run(() => addSource(true))}>Add folder</Button>
        <Select label="Format" value={format} disabled={live} onChange={(e) => setFormat(e.target.value)}>
          {['zip', '7z', 'tar'].map((type) => <option key={type}>{type}</option>)}
        </Select>
        <Button disabled={!source.length || busy || live} onClick={() => run(create)}>Save archive…</Button>
      </Panel>
      <ul>{source.map((path) => <li key={path} className="mb-1 flex items-center gap-2 break-all text-sm">
        <Button disabled={live} aria-label={'Remove ' + path} onClick={() => setSource(source.filter((item) => item !== path))}>Remove</Button>{path}
      </li>)}</ul>
    </> : <Panel>
      <Button disabled={busy || live || !entries} onClick={() => run(() => extract(false))}>Extract all…</Button>
      <Button disabled={busy || live || !selected.size} onClick={() => run(() => extract(true))}>Extract selected ({selected.size})…</Button>
      <Button disabled={busy || live} onClick={() => run(async () => setJob((await api.post('/archive/test', credentials())).data))}>Check integrity</Button>
      <Button disabled={busy || live} onClick={() => setShowPassword(!showPassword)}>Password</Button>
    </Panel>}
    {(createOnly ? format !== 'tar' : showPassword) && <Panel>
      <label>Archive password <input autoComplete="off" className="rounded bg-slate-800 p-1.5" type="password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
      {!createOnly && <Button disabled={busy || live} onClick={() => run(() => list())}>Open with password</Button>}
    </Panel>}
    {error && <Status error={error} />}
    {busy && <Status>Working…</Status>}
    {job && <Panel>
      <Status error={job.error}>{job.status === 'done' ? 'Done. ' + (job.result?.destination || job.result?.path || '') : job.status}</Status>
      {live && <><progress value={job.percent || 0} max={100} aria-label="Archive progress" />
        <Button onClick={() => run(() => api.post('/archive/jobs/' + job.id + '/cancel'))}>Cancel operation</Button></>}
    </Panel>}
    {!createOnly && entries && <>
      <Panel><Button disabled={!prefix} onClick={() => setPrefix(prefix.split('/').slice(0, -2).map((x) => x + '/').join(''))}>Up a folder</Button>
        <span className="break-all text-slate-300">{prefix || '/'} ({visible.length} items)</span></Panel>
      <div className="max-h-[55vh] overflow-auto rounded bg-slate-950 p-2">
        {visible.slice(0, 1500).map((entry) => <div key={entry.path} className="flex items-center gap-2 border-b border-slate-800 p-1 text-sm">
          {!entry.dir && <input type="checkbox" aria-label={'Select ' + entry.name} checked={selected.has(entry.path)} onChange={() => toggle(entry.path)} />}
          <button type="button" className="min-w-0 flex-1 truncate text-left underline-offset-4 hover:underline" title={entry.name} disabled={busy || live}
            onClick={() => entry.dir ? setPrefix(entry.path + '/') : run(async () => {
              const { data } = await api.post('/archive/preview', { ...credentials(), item: entry.path });
              open(data.path);
            })}>{entry.dir ? 'Folder · ' : ''}{entry.name}</button>
          {!entry.dir && <span className="text-slate-400">{entry.size.toLocaleString()} B</span>}
        </div>)}
        {visible.length > 1500 && <p className="p-2 text-slate-400">Only the first 1,500 entries in this folder are displayed. Extract all is still available.</p>}
      </div>
    </>}
  </>;
}
