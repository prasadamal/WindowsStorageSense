import React, { useRef, useState } from 'react';
import api from '../api';
import { Button, Panel, Select, Status, mediaUrl, useData } from './shared';

export function ImageViewer({ file, open }) {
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
    {showMeta && meta && <pre className="my-4 max-h-64 overflow-auto rounded bg-slate-950 p-4 text-sm">{JSON.stringify(meta, null, 2)}</pre>}
  </>;
}

export function TextViewer({ file }) {
  const { value, error } = useData(async (signal) =>
    (await api.get('/view/text', { params: { p: file.path }, signal })).data, file.path);
  const [pretty, setPretty] = useState(false);
  const [needle, setNeedle] = useState('');
  if (error || !value) return <Status error={error}>Loading text…</Status>;
  const json = /\.json$/i.test(file.name);
  let text = value.text;
  let invalid = false;
  if (pretty && json) {
    try { text = JSON.stringify(JSON.parse(text), null, 2); } catch { invalid = true; }
  }
  const matching = needle ? text.split('\n').filter((line) => line.toLowerCase().includes(needle.toLowerCase())).join('\n') : text;
  return <>
    <Panel>
      <label>Filter lines <input className="rounded bg-slate-800 p-1.5" value={needle} onChange={(e) => setNeedle(e.target.value)} /></label>
      {json && <Button onClick={() => setPretty(!pretty)}>{pretty ? 'Raw JSON' : 'Format JSON'}</Button>}
      <Button onClick={() => navigator.clipboard.writeText(matching).catch(() => {})}>Copy text</Button>
    </Panel>
    {value.truncated && <Status>Preview shows the first 4 MB.</Status>}
    {invalid && <Status>The preview is not valid complete JSON.</Status>}
    <pre className="max-h-[65vh] overflow-auto whitespace-pre-wrap break-words rounded-lg bg-slate-950 p-4 text-sm">{matching || 'No matching lines.'}</pre>
  </>;
}
