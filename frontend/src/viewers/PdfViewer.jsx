import React, { useEffect, useRef, useState } from 'react';
import { getDocument, GlobalWorkerOptions, PDFWorker } from 'pdfjs-dist';
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
import api from '../api';
import { Button, Panel, Status, mediaUrl } from './shared';

GlobalWorkerOptions.workerSrc = workerUrl;


function PdfPage({ pdf, number, zoom, setError, onVisible }) {
  const anchor = useRef(null);
  const canvas = useRef(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const observer = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting), { rootMargin: '700px' });
    observer.observe(anchor.current);
    const track = new IntersectionObserver(([entry]) => { if (entry.isIntersecting) onVisible(number); }, { threshold: .35 });
    track.observe(anchor.current);
    return () => { observer.disconnect(); track.disconnect(); };
  }, []);
  useEffect(() => {
    if (!visible) return;
    let active = true;
    let task;
    pdf.getPage(number).then((page) => {
      if (!active || !canvas.current) return;
      const el = canvas.current;
      const viewport = page.getViewport({ scale: zoom });
      const scale = Math.min(devicePixelRatio || 1, 2, 8000 / Math.max(viewport.width, viewport.height));
      el.width = Math.max(1, Math.floor(viewport.width * scale));
      el.height = Math.max(1, Math.floor(viewport.height * scale));
      el.style.width = viewport.width + 'px';
      el.style.height = viewport.height + 'px';
      task = page.render({ canvas: el, viewport, transform: [scale, 0, 0, scale, 0, 0] });
      return task.promise;
    }).catch((err) => { if (active && err.name !== 'RenderingCancelledException') setError(err); });
    return () => { active = false; task?.cancel(); };
  }, [pdf, number, zoom, visible, setError]);
  return <div id={'pdf-page-' + number} ref={anchor} className="min-h-80 scroll-m-4 text-center">
    <p className="mb-2 text-sm text-slate-400">Page {number}</p>
    {visible && <canvas ref={canvas} aria-label={'PDF page ' + number} className="mx-auto bg-white shadow" />}
  </div>;
}
export default function PdfViewer({ file, initialPage }) {
  const [doc, setDoc] = useState(null);
  const [error, setError] = useState(null);
  const [password, setPassword] = useState('');
  const [challenge, setChallenge] = useState(null);
  const [zoom, setZoom] = useState(1);
  const [dark, setDark] = useState(false);
  const [find, setFind] = useState('');
  const [matches, setMatches] = useState(null);
  const [searching, setSearching] = useState(false);
  const positionKey = 'wss.pdf:' + file.path;
  const [savedPage] = useState(() => Math.max(1, Number(localStorage.getItem(positionKey)) || 1));
  const [page, setPage] = useState(String(savedPage));
  const [outline, setOutline] = useState([]);
  const [showOutline, setShowOutline] = useState(false);
  const scroller = useRef(null);
  const pendingResume = useRef(savedPage > 1);
  const remember = (number) => {
    if (!pendingResume.current) localStorage.setItem(positionKey, String(number));
  };
  const query = useRef(0);
  useEffect(() => {
    let active = true;
    let port, worker;
    if (window.location.protocol === 'app:') {
      try {
        port = new Worker(workerUrl, { type: 'module' });
        worker = new PDFWorker({ port });
      } catch { port?.terminate(); }
    }
    const task = getDocument({ ...(worker ? { worker } : {}), url: mediaUrl('/view/file', file.signed), isEvalSupported: false, stopAtErrors: false });
    task.onPassword = (update, reason) => { if (active) setChallenge({ update, reason }); };
    task.promise.then((pdf) => { if (active) { setChallenge(null); setDoc(pdf);
      pdf.getOutline().then((items) => { if (active) setOutline(items || []); }).catch(() => {}); } },
      (err) => { if (active) setError(err); });
    return () => { active = false; query.current++; task.destroy().catch(() => {}).finally(() => { worker?.destroy(); port?.terminate(); }); };
  }, [file.signed]);
  async function openOutline(dest) {
    try {
      const target = typeof dest === 'string' ? await doc.getDestination(dest) : dest;
      if (!target?.length) return;
      const index = typeof target[0] === 'number' ? target[0] : await doc.getPageIndex(target[0]);
      jump(index + 1);
    } catch (err) { setError(err); }
  }
  function renderOutline(items, depth = 0) {
    if (depth > 12) return null;
    return <ul className={depth ? 'ml-4' : ''}>{items.map((item, i) => <li key={i}>
      <button type="button" disabled={!item.dest} className="px-1 py-1 text-left hover:underline" onClick={() => openOutline(item.dest)}>{item.title}</button>
      {!!item.items?.length && renderOutline(item.items, depth + 1)}
    </li>)}</ul>;
  }
  async function search(event) {
    event.preventDefault();
    const needle = find.trim().toLowerCase();
    const run = ++query.current;
    if (!needle) { setMatches(null); setSearching(false); return; }
    setSearching(true);
    const found = [];
    try {
      for (let i = 1; i <= doc.numPages; i++) {
        if (run !== query.current) return;
        const p = await doc.getPage(i);
        const { items } = await p.getTextContent();
        if (items.map((item) => item.str || '').join(' ').toLowerCase().includes(needle)) found.push(i);
      }
      if (run === query.current) setMatches(found);
    } catch (err) { if (run === query.current) setError(err); }
    finally { if (run === query.current) setSearching(false); }
  }
  // Opened from a search result: go straight to the matching page.
  useEffect(() => {
    if (!doc || !initialPage) return;
    const target = Math.max(1, Math.min(doc.numPages, Number(initialPage) || 1));
    const t = setTimeout(() => jump(target), 50);
    return () => clearTimeout(t);
  }, [doc, initialPage]);
  function jump(number) {
    document.getElementById('pdf-page-' + number)?.scrollIntoView({ block: 'start' });
    pendingResume.current = false;
    remember(number);
    setPage(String(number));
  }
  return <>
    {error && <Status error={error} />}
    {challenge && <form onSubmit={(e) => { e.preventDefault(); challenge.update(password); setPassword(''); setChallenge(null); }}>
      <label>{challenge.reason === 2 ? 'Incorrect password; try again' : 'PDF password'} <input className="rounded bg-slate-800 p-2" autoComplete="off" type="password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
      <button className="btn-ghost p-2" type="submit">Unlock</button>
    </form>}
    {!doc && !challenge && !error && <Status>Loading PDF…</Status>}
    {doc && <>
      <Panel>
        <Button onClick={() => setZoom(Math.max(.5, zoom - .15))}>Zoom out</Button>
        <Button onClick={() => setZoom(1)}>100%</Button>
        <Button onClick={() => setZoom(Math.min(3, zoom + .15))}>Zoom in</Button>
        {savedPage > 1 && savedPage <= doc.numPages && <Button onClick={() => jump(savedPage)}>Resume page {savedPage}</Button>}
        {outline.length > 0 && <Button onClick={() => setShowOutline(!showOutline)}>{showOutline ? 'Hide outline' : 'Show outline'}</Button>}
        <Button onClick={() => setDark(!dark)}>{dark ? 'Light pages' : 'Dark pages'}</Button>
        {window.electron?.platform === 'win32' && <Button onClick={() => api.post('/view/print', { path: file.path }).catch(setError)}>Print via Windows</Button>}
        <form onSubmit={(e) => { e.preventDefault(); jump(Math.max(1, Math.min(doc.numPages, Number(page) || 1))); }}>
          <label>Page <input className="w-20 rounded bg-slate-800 p-1.5" type="number" min="1" max={doc.numPages} value={page} onChange={(e) => setPage(e.target.value)} /> / {doc.numPages}</label>
          <button className="btn-ghost p-1.5" type="submit">Go</button>
        </form>
        <form onSubmit={search}><label>Find <input className="rounded bg-slate-800 p-1.5" value={find} onChange={(e) => setFind(e.target.value)} /></label>
          <button className="btn-ghost p-1.5" type="submit">{searching ? 'Searching…' : 'Search'}</button>
        </form>
      </Panel>
      {matches && <Panel>{matches.length ? matches.slice(0, 100).map((i) => <Button key={i} onClick={() => jump(i)}>Page {i}</Button>) : 'No matches in the PDF text.'}</Panel>}
      {showOutline && <nav className="my-2 max-h-48 overflow-auto rounded bg-slate-800 p-3" aria-label="PDF outline">{renderOutline(outline)}</nav>}
      <div ref={scroller} onWheel={() => { pendingResume.current = false; }} className={'max-h-[68vh] space-y-6 overflow-auto rounded bg-slate-950 p-3 ' + (dark ? '[&_canvas]:invert' : '')}>
        {Array.from({ length: doc.numPages }, (_, i) => <PdfPage key={i} pdf={doc} number={i + 1} zoom={zoom} setError={setError} onVisible={remember} />)}
      </div>
    </>}
  </>;
}
