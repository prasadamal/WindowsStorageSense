import React, { Suspense, lazy, useEffect, useState } from 'react';
import { useLocation } from 'react-router-dom';
import api from '../api';
import { askForFile, Button, Panel, Status, useData } from '../viewers/shared';
import { ArchiveViewer } from '../viewers/ArchiveViewer';
import { ImageViewer, TextViewer } from '../viewers/SimpleViewers';
import { MediaViewer } from '../viewers/MediaViewer';

const PdfViewer = lazy(() => import('../viewers/PdfViewer'));
const RECENTS = 'wss.viewer.recent.v1';
function loadRecent() {
  try {
    const list = JSON.parse(localStorage.getItem(RECENTS));
    return Array.isArray(list) ? list.filter((item) => typeof item?.path === 'string' && typeof item?.name === 'string').slice(0, 10) : [];
  } catch { return []; }
}

export default function ViewerPage() {
  const { state, key } = useLocation();
  const [choice, setChoice] = useState(null);
  const [recent, setRecent] = useState(loadRecent);
  const [error, setError] = useState(null);
  const [creating, setCreating] = useState(false);
  const [slideshow, setSlideshow] = useState(false);
  const path = choice?.key === key ? choice.path : state?.path;
  const { value: file, error: failed } = useData(async (signal) =>
    (await api.get('/view/info', { params: { p: path }, signal })).data, path);
  useEffect(() => {
    if (!file) return;
    setRecent((existing) => {
      const next = [{ name: file.name, path: file.path }, ...existing.filter((item) => item.path !== file.path)].slice(0, 10);
      localStorage.setItem(RECENTS, JSON.stringify(next));
      return next;
    });
  }, [file]);
  function open(path) {
    if (!path) return;
    setError(null);
    setCreating(false);
    setChoice({ key, path });
  }
  async function pick() {
    setSlideshow(false);
    try { open(await askForFile()); } catch (err) { setError(err); }
  }
  async function external() {
    try {
      const message = await window.electron.openFile(file.path);
      if (message) throw new Error(message);
    } catch (err) { setError(err); }
  }
  return <section className="mx-auto max-w-6xl p-6 text-slate-100"
    onDragOver={(event) => { event.preventDefault(); }}
    onDrop={(event) => {
      event.preventDefault();
      const dropped = event.dataTransfer.files[0];
      try { if (dropped) open(window.electron?.filePathForDrop(dropped)); } catch (err) { setError(err); }
    }}>
    <p className="text-xs font-semibold uppercase tracking-widest text-brand-400">File viewer</p>
    <h1 className="mt-2 break-all text-2xl font-bold">{creating ? 'Create archive' : file?.name || 'Open a file'}</h1>
    <Panel>
      <Button onClick={pick} disabled={!window.electron?.pickFile}>Choose file</Button>
      <Button onClick={() => { setError(null); setCreating(true); }} disabled={!window.electron?.pickFile}>Create archive</Button>
      {file && !creating && <Button onClick={external}>Open in another app</Button>}
      {file && !creating && <Button onClick={() => window.electron?.showInFolder(file.path)}>Show in folder</Button>}
      {(path || creating) && <Button onClick={() => { setChoice({ key, path: null }); setCreating(false); setSlideshow(false); setError(null); }}>Back to recent files</Button>}
    </Panel>
    {error && <Status error={error} />}
    {creating ? <ArchiveViewer key="create" createOnly /> : !path ? <>
      <div className="my-5 rounded-xl border-2 border-dashed border-slate-600 p-12 text-center text-slate-300">
        Drop a video, audio file, photo, PDF, text file or archive here.
      </div>
      {!!recent.length && <><Panel><h2 className="font-semibold">Recent files</h2><Button onClick={() => { localStorage.removeItem(RECENTS); setRecent([]); }}>Clear history</Button></Panel>
        <ul className="space-y-1">{recent.map((item) => <li key={item.path}>
          <button type="button" className="w-full truncate rounded bg-slate-800 px-3 py-2 text-left hover:bg-slate-700" title={item.path} onClick={() => open(item.path)}>{item.name}</button>
        </li>)}</ul></>}
    </> : failed ? <Status error={failed} /> : !file ? <Status>Opening file…</Status> :
      <Suspense fallback={<Status>Loading viewer…</Status>}>
        {(file.kind === 'audio' || file.kind === 'video') && <MediaViewer key={file.path} file={file} open={open} />}
        {file.kind === 'image' && <ImageViewer key={file.path} file={file} open={open} slideshow={slideshow} setSlideshow={setSlideshow} />}
        {file.kind === 'pdf' && <PdfViewer key={file.path} file={file} initialPage={path === state?.path ? state?.page : undefined} />}
        {file.kind === 'text' && <TextViewer key={file.path} file={file} />}
        {file.kind === 'archive' && <ArchiveViewer key={file.path} file={file} open={open} />}
        {file.kind === 'other' && <Status>No built-in preview for this file type. Choose “Open in another app” to open it.</Status>}
      </Suspense>}
  </section>;
}
