import React, { useEffect, useRef, useState } from 'react';
import api from '../api';
import { parseDelimited } from './csv.mjs';
import { Button, Panel, Select, Status, mediaUrl, useData } from './shared';

export function ImageViewer({ file, open, slideshow, setSlideshow }) {
  const stage = useRef(null);
  const drag = useRef(null);
  const [page, setPage] = useState(0);
  const [zoom, setZoom] = useState(null);
  const [angle, setAngle] = useState(0);
  const [failed, setFailed] = useState(false);
  const [error, setError] = useState(null);
  const [showMeta, setShowMeta] = useState(false);
  const { value: meta } = useData(async (signal) => (await api.get('/view/image/meta', { params: { p: file.path }, signal })).data, file.path);
  const { value: siblings } = useData(async (signal) => (await api.post('/view/siblings', { path: file.path }, { signal })).data.items, file.path);
  const index = siblings?.findIndex((item) => item.path === file.path) ?? -1;
  const nextImage = index >= 0 && siblings?.[index + 1];
  const previousImage = index > 0 && siblings?.[index - 1];
  useEffect(() => {
    if (!slideshow || !siblings?.length || index < 0) return;
    if (siblings.length < 2) { setSlideshow(false); return; }
    const timer = setTimeout(() => open((nextImage || siblings[0]).path), slideshow * 1000);
    return () => clearTimeout(timer);
  }, [slideshow, file.path, siblings]);
  useEffect(() => {
    const handleKey = (e) => {
      if (/INPUT|TEXTAREA|SELECT/.test(e.target?.tagName || '')) return;
      if (e.key === 'ArrowLeft' && previousImage) open(previousImage.path);
      if (e.key === 'ArrowRight' && nextImage) open(nextImage.path);
      if (e.key === 'Escape') setSlideshow(false);
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [previousImage, nextImage, open]);
  const thumbnailStart = Math.max(0, index - 7);
  const filmstrip = siblings?.slice(thumbnailStart, thumbnailStart + 15) || [];
  const preview = meta?.native && !failed ? mediaUrl('/view/file', file.signed) :
    mediaUrl('/view/image', file.signed, { page, max: 4096 });
  async function wallpaper() {
    if (!window.confirm('Set this image as your Windows desktop background?')) return;
    try { await api.post('/view/wallpaper', { path: file.path }); } catch (err) { setError(err); }
  }
  return <>
    <Panel>
      <Button disabled={index <= 0} onClick={() => open(siblings[index - 1].path)}>Previous</Button>
      <Button disabled={index < 0 || index + 1 >= siblings.length} onClick={() => open(siblings[index + 1].path)}>Next</Button>
      <Button onClick={() => setZoom(null)}>Fit</Button>
      <Button onClick={() => setZoom(1)}>Actual size</Button>
      <Button onClick={() => setZoom(Math.max(.25, (zoom ?? 1) - .25))}>Zoom out</Button>
      <Button onClick={() => setZoom(Math.min(4, (zoom ?? 1) + .25))}>Zoom in</Button>
      <Button onClick={() => setAngle((angle + 90) % 360)}>Rotate</Button>
      <Button onClick={() => stage.current.requestFullscreen().catch(setError)}>Fullscreen</Button>
      <Button onClick={() => setShowMeta(!showMeta)}>Image details</Button>
      <Select label="Slideshow" value={slideshow || ''} disabled={!slideshow && (siblings?.length ?? 0) < 2} onChange={(e) => setSlideshow(+e.target.value || false)}>
        <option value="">Off</option><option value="3">Every 3 seconds</option><option value="5">Every 5 seconds</option><option value="10">Every 10 seconds</option>
      </Select>
      <Button onClick={async () => {
        try {
          if (!window.ClipboardItem || !navigator.clipboard?.write) throw new Error('Image clipboard is unavailable.');
          const result = await fetch(mediaUrl('/view/image', file.signed, { page, max: 2048 }));
          if (!result.ok && !meta?.native) throw new Error('This image could not be copied.');
          const fallback = !result.ok ? await fetch(mediaUrl('/view/file', file.signed)) : result;
          if (!fallback.ok) throw new Error('This image could not be copied.');
          const decoded = await createImageBitmap(await fallback.blob());
          try {
            const canvas = document.createElement('canvas');
            canvas.width = decoded.width; canvas.height = decoded.height;
            canvas.getContext('2d').drawImage(decoded, 0, 0);
            const png = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
            if (!png) throw new Error('PNG conversion failed.');
            await navigator.clipboard.write([new ClipboardItem({ 'image/png': png })]);
          } finally { decoded.close(); }
        } catch (err) { setError(err); }
      }}>Copy image</Button>
      {window.electron?.platform === 'win32' && <Button onClick={wallpaper}>Set wallpaper</Button>}
      {meta?.frames > 1 && !meta.animated && <Select label="Page" value={page} onChange={(e) => setPage(+e.target.value)}>
        {Array.from({ length: Math.min(meta.frames, 500) }, (_, i) => <option key={i} value={i}>{i + 1}</option>)}
      </Select>}
    </Panel>
    {error && <Status error={error} />}
    <div ref={stage} className="flex h-[60vh] overflow-auto rounded-lg bg-slate-950"
      onPointerDown={(e) => {
        if (zoom === null || e.button !== 0) return;
        const el = e.currentTarget; el.setPointerCapture(e.pointerId);
        drag.current = [e.clientX, e.clientY, el.scrollLeft, el.scrollTop];
      }}
      onPointerUp={() => { drag.current = null; }} onPointerCancel={() => { drag.current = null; }}
      onPointerMove={(e) => {
        if (!drag.current) return;
        const [x, y, left, top] = drag.current;
        e.currentTarget.scrollTo(left + x - e.clientX, top + y - e.clientY);
      }}>
      <img alt={file.name} src={preview} draggable={false} className={'m-auto object-contain ' + (zoom === null ? 'max-h-full max-w-full' : 'max-w-none shrink-0 cursor-grab')}
        style={{ rotate: angle + 'deg', width: zoom && meta?.width ? Math.min(4096, meta.width) * zoom : undefined }}
        onError={() => { if (meta?.native && !failed) setFailed(true); else setError(new Error('This image could not be rendered.')); }} />
    </div>
    {filmstrip.length > 1 && <div className="my-3 flex gap-2 overflow-x-auto" aria-label="Image filmstrip">
      {filmstrip.map((item) => <button key={item.path} type="button" title={item.name} aria-label={item.name}
        aria-current={item.path === file.path ? 'true' : undefined} onClick={() => open(item.path)}
        className={'h-16 w-20 shrink-0 overflow-hidden rounded border ' + (item.path === file.path ? 'border-brand-400' : 'border-slate-700')}>
        <img loading="lazy" alt="" src={mediaUrl('/view/thumb', item.signed, { w: 128 })} className="h-full w-full object-cover" />
      </button>)}
    </div>}
    {showMeta && meta && <pre className="my-4 max-h-64 overflow-auto rounded bg-slate-950 p-4 text-sm">{JSON.stringify(meta, null, 2)}</pre>}
  </>;
}

export function TextViewer({ file }) {
  const { value, error } = useData(async (signal) =>
    (await api.get('/view/text', { params: { p: file.path }, signal })).data, file.path);
  const [pretty, setPretty] = useState(false);
  const [needle, setNeedle] = useState('');
  const [showTable, setShowTable] = useState(true);
  if (error || !value) return <Status error={error}>Loading text…</Status>;
  const json = /\.json$/i.test(file.name);
  const sheet = /\.(csv|tsv)$/i.test(file.name);
  const parsed = sheet && showTable ? parseDelimited(value.text, /\.tsv$/i.test(file.name) ? '\t' : ',') : null;
  let text = value.text;
  let invalid = false;
  if (pretty && json) {
    try { text = JSON.stringify(JSON.parse(text), null, 2); } catch { invalid = true; }
  }
  const matching = needle ? text.split('\n').filter((line) => line.toLowerCase().includes(needle.toLowerCase())).join('\n') : text;
  return <>
    <Panel>
      <label>Filter lines <input className="rounded bg-slate-800 p-1.5" value={needle} onChange={(e) => setNeedle(e.target.value)} /></label>
      {sheet && <Button onClick={() => setShowTable(!showTable)}>{showTable ? 'Raw text' : 'Table view'}</Button>}
      {json && <Button onClick={() => setPretty(!pretty)}>{pretty ? 'Raw JSON' : 'Format JSON'}</Button>}
      <Button onClick={() => navigator.clipboard.writeText(matching).catch(() => {})}>Copy text</Button>
    </Panel>
    {value.truncated && <Status>Preview shows the first 4 MB.</Status>}
    {invalid && <Status>The preview is not valid complete JSON.</Status>}
    {parsed ? <>
      {(parsed.clipped || parsed.unclosedQuote) && <Status>Showing a limited preview of the table.</Status>}
      <div className="max-h-[65vh] overflow-auto rounded-lg bg-slate-950">
        <table className="text-left text-sm"><thead className="sticky top-0 bg-slate-800">
          <tr>{parsed.table[0]?.map((cell, i) => <th scope="col" className="border border-slate-700 px-3 py-2" key={i}>{cell || 'Column ' + (i + 1)}</th>)}</tr>
        </thead><tbody>{parsed.table.slice(1).filter((row) => !needle || row.some((cell) => cell.toLowerCase().includes(needle.toLowerCase()))).map((row, i) => <tr key={i}>
          {row.map((cell, j) => <td className="whitespace-pre-wrap border border-slate-700 px-3 py-2" key={j}>{cell}</td>)}
        </tr>)}</tbody></table>
      </div>
    </> : <pre className="max-h-[65vh] overflow-auto whitespace-pre-wrap break-words rounded-lg bg-slate-950 p-4 text-sm">{matching || 'No matching lines.'}</pre>}
  </>;
}
