import React, { useEffect, useRef, useState } from 'react';
import api from '../api';
import { askForFile, Button, Panel, Select, Status, mediaUrl, timeLabel, useData } from './shared';

const nativeMime = { mp4: 'video/mp4', m4v: 'video/mp4', mov: 'video/quicktime', webm: 'video/webm', mkv: 'video/x-matroska', ogv: 'video/ogg', mp3: 'audio/mpeg', m4a: 'audio/mp4', m4b: 'audio/mp4', aac: 'audio/aac', ogg: 'audio/ogg', opus: 'audio/ogg', wav: 'audio/wav', flac: 'audio/flac' };
const vCodec = { h264: 'avc1.42E01E', hevc: 'hvc1.1.6.L93.B0', vp9: 'vp9', vp8: 'vp8', av1: 'av01.0.05M.08', theora: 'theora' };
const aCodec = { aac: 'mp4a.40.2', mp3: 'mp3', opus: 'opus', vorbis: 'vorbis', flac: 'flac' };
const label = (stream) => [stream.title, stream.language, stream.codec].filter(Boolean).join(' · ') || 'Track ' + (stream.ord + 1);

export function MediaViewer({ file, open }) {
  const { value, error } = useData(async (signal) => (await api.get('/view/probe', { params: { p: file.path }, signal })).data, file.path);
  if (error || !value) return <Status error={error}>Reading media…</Status>;
  return <Player info={value} file={file} open={open} />;
}

function Player({ info, file, open }) {
  const player = useRef(null);
  const stage = useRef(null);
  const seekRequest = useRef(0);
  const lastSaved = useRef(-1);
  const autoplay = useRef(false);
  const initialSeek = useRef(0);
  const [speed, setSpeed] = useState(1);
  const [time, setTime] = useState(0);
  const [hover, setHover] = useState(null);
  const [hoverThumb, setHoverThumb] = useState(null);
  const [error, setError] = useState(null);
  const [audio, setAudio] = useState('');
  const [subtitle, setSubtitle] = useState('');
  const [external, setExternal] = useState(null);
  const [caption, setCaption] = useState('');
  const [range, setRange] = useState([]);
  const [autoNext, setAutoNext] = useState(() => localStorage.getItem('wss.media.autoNext') === 'true');
  const [resume] = useState(() => {
    try { return Number(localStorage.getItem('wss.media:' + file.path)) || 0; } catch { return 0; }
  });
  const video = info.kind === 'video';
  const ext = file.name.split('.').pop().toLowerCase();
  const codecs = [info.video[0] ? vCodec[info.video[0].codec] || 'unsupported' : null,
    info.audio[0] ? aCodec[info.audio[0].codec] || 'unsupported' : null].filter(Boolean);
  const canPlay = (mime) => Boolean(document.createElement(video ? 'video' : 'audio').canPlayType(mime));
  const compat = video ? ['h264', 'hevc', 'av1', 'vp9'].includes(info.video[0]?.codec) &&
    canPlay('video/mp4; codecs="' + vCodec[info.video[0].codec] + '"') ? 'remux' : 'transcode' : 'audio';
  const [source, setSource] = useState(() => ({
    mode: nativeMime[ext] && canPlay(nativeMime[ext] + (codecs.length ? '; codecs="' + codecs.join(', ') + '"' : '')) ? 'direct' : compat,
    start: 0, offset: 0, audio: '', burn: '', revision: 0,
  }));
  const { value: playlist } = useData(async (signal) =>
    (await api.post('/view/siblings', { path: file.path, kinds: [info.kind] }, { signal })).data.items, file.path);
  const index = playlist?.findIndex((item) => item.path === file.path) ?? -1;
  const next = index >= 0 && playlist?.[index + 1];
  const previous = index > 0 && playlist[index - 1];
  const duration = info.duration || 0;

  async function start(mode, point, track = audio, burn = source.burn) {
    const request = ++seekRequest.current;
    setError(null);
    point = Math.max(0, Math.min(point, duration || point));
    if (mode === 'direct' && source.mode === 'direct' && player.current) {
      player.current.currentTime = point; setTime(point); return;
    }
    let offset = mode === 'direct' ? 0 : point;
    try {
      if (mode === 'remux' && point > 0) {
        offset = (await api.get('/view/keyframe', { params: { p: file.path, t: point } })).data.start;
      }
      if (request !== seekRequest.current) return;
      autoplay.current = Boolean(player.current && !player.current.paused) || autoplay.current;
      initialSeek.current = Math.max(0, point - offset);
      setTime(point);
      setSource((old) => ({ mode, start: point, offset, audio: track, burn, revision: old.revision + 1 }));
    } catch (err) {
      if (request === seekRequest.current) setError(err);
    }
  }
  function onMediaError() {
    if (source.mode === 'direct') start(compat, time);
    else if (source.mode === 'remux') start('transcode', time);
    else setError(new Error('Playback failed. Try opening this file in another app.'));
  }
  useEffect(() => {
    const el = player.current;
    if (el) el.playbackRate = speed;
  }, [speed, source.revision]);
  useEffect(() => {
    if (hover === null) { setHoverThumb(null); return; }
    const timer = setTimeout(() => setHoverThumb(hover), 130);
    return () => clearTimeout(timer);
  }, [hover]);
  const subtitleStream = subtitle.startsWith('e:') ? info.subtitles.find((s) => String(s.ord) === subtitle.slice(2)) : null;
  const sidecar = subtitle === 'custom' ? external : subtitle.startsWith('s:') ? info.external_subtitles[+subtitle.slice(2)] : null;
  const captionPath = subtitleStream?.text && !subtitleStream?.styled ? file.path : sidecar?.path;
  const captionOrdinal = sidecar ? null : subtitleStream?.ord;
  const [cueList, setCueList] = useState([]);
  useEffect(() => {
    setCueList([]); setCaption('');
    if (!captionPath) return;
    const controller = new AbortController();
    let timer;
    async function read() {
      try {
        const r = await api.get(captionOrdinal == null ? '/view/subtitles/file' : '/view/subtitles/embedded', {
          params: { p: captionPath, index: captionOrdinal }, signal: controller.signal, responseType: 'text',
        });
        if (controller.signal.aborted) return;
        if (r.status === 202) timer = setTimeout(read, 800);
        else setCueList(parseVtt(r.data));
      } catch (err) { if (!controller.signal.aborted) setError(err); }
    }
    read();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [captionPath, captionOrdinal]);
  function selectSubtitle(value) {
    setSubtitle(value);
    const track = value.startsWith('e:') ? info.subtitles.find((s) => String(s.ord) === value.slice(2)) : null;
    const burn = track && (track.bitmap || track.styled) ? String(track.ord) : '';
    if (burn !== source.burn) start(burn ? 'transcode' : compat, time, audio, burn);
  }
  async function loadSubtitle() {
    try {
      const path = await askForFile();
      if (path) { setExternal({ path, label: path.split(/[\\/]/).pop() }); selectSubtitle('custom'); }
    } catch (err) { setError(err); }
  }
  const updateTime = (el) => {
    const point = el.currentTime + source.offset;
    if (range.length === 2 && point >= range[1]) { start(source.mode, range[0]); return; }
    setTime(point);
    setCaption(cueList.filter((cue) => cue.start <= point && cue.end > point).map((cue) => cue.text).join('\n'));
    if (Math.floor(point / 5) !== lastSaved.current && point > 1) {
      lastSaved.current = Math.floor(point / 5);
      try { localStorage.setItem('wss.media:' + file.path, String(point)); } catch {}
    }
  };
  async function saveFrame() {
    try {
      const el = player.current;
      if (!el?.videoWidth) throw new Error('Wait until a video frame is ready.');
      const canvas = document.createElement('canvas');
      canvas.width = el.videoWidth;
      canvas.height = el.videoHeight;
      canvas.getContext('2d').drawImage(el, 0, 0);
      const png = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
      if (!png) throw new Error('Could not capture the frame.');
      const url = URL.createObjectURL(png);
      const a = document.createElement('a');
      a.href = url;
      a.download = file.name.replace(/\.[^.]+$/, '') + '-frame-' + Math.floor(time) + 's.png';
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) { setError(err); }
  }
  function frameStep(delta) {
    autoplay.current = false;
    player.current?.pause();
    start(source.mode, time + delta / (info.video[0]?.fps || 25));
  }
  const mediaActions = useRef({});
  mediaActions.current = {
    play: () => player.current?.play().catch(setError),
    pause: () => player.current?.pause(),
    seekbackward: (d) => start(source.mode, time - (d.seekOffset || 10)),
    seekforward: (d) => start(source.mode, time + (d.seekOffset || 10)),
    seekto: (d) => start(source.mode, d.seekTime),
    previoustrack: () => { if (previous) open(previous.path); },
    nexttrack: () => { if (next) open(next.path); },
  };
  useEffect(() => {
    const session = navigator.mediaSession;
    if (!session || !window.MediaMetadata) return;
    session.metadata = new MediaMetadata({ title: info.tags?.title || file.name, artist: info.tags?.artist || '' });
    const actions = Object.keys(mediaActions.current);
    for (const action of actions) {
      try { session.setActionHandler(action, (detail) => mediaActions.current[action]?.(detail)); } catch {}
    }
    return () => {
      session.metadata = null;
      for (const action of actions) {
        try { session.setActionHandler(action, null); } catch {}
      }
    };
  }, [file.path]);
  const tag = video ? 'video' : 'audio';
  const Element = tag;
  const url = source.mode === 'direct' ? mediaUrl('/view/file', file.signed) :
    mediaUrl('/view/stream', file.signed, { mode: source.mode, start: source.start, ...(source.audio === '' ? {} : { a: source.audio }), ...(source.burn === '' ? {} : { burn: source.burn }) });
  return <>
    {error && <Status error={error} />}
    <div ref={stage} className="relative rounded bg-slate-950 px-3 py-4 text-center" onKeyDown={(e) => {
      if (e.target !== stage.current) return;
      if (e.key === ' ') { e.preventDefault(); player.current.paused ? player.current.play().catch(setError) : player.current.pause(); }
      if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') { e.preventDefault(); start(source.mode, time + (e.key === 'ArrowRight' ? 5 : -5)); }
    }} tabIndex={0} aria-label="Media player. Space plays or pauses; arrows seek five seconds.">
      <Element ref={player} key={source.revision} src={url} crossOrigin="anonymous" controls preload="metadata" className={video ? 'mx-auto max-h-[54vh] w-full' : 'mx-auto w-full'}
        onPlay={() => { autoplay.current = true; }} onPause={(e) => { if (!e.currentTarget.ended && e.currentTarget.readyState > 0) autoplay.current = false; }}
        onLoadedMetadata={(e) => {
          const el = e.currentTarget;
          el.playbackRate = speed;
          if (initialSeek.current > 0) { el.currentTime = initialSeek.current; initialSeek.current = 0; }
          if (autoplay.current) el.play().catch(() => {});
        }}
        onTimeUpdate={(e) => updateTime(e.currentTarget)}
        onEnded={() => { localStorage.removeItem('wss.media:' + file.path); if (autoNext && next) open(next.path); }}
        onError={onMediaError} />
      {caption && <p className="pointer-events-none absolute inset-x-8 bottom-20 whitespace-pre-line rounded bg-black/75 px-3 text-center text-white">{caption}</p>}
    </div>
    <Panel>
      <span>{timeLabel(time)} / {duration ? timeLabel(duration) : 'Unknown'}</span>
      <span className="text-xs uppercase text-slate-400">{source.mode}</span>
      {resume > 5 && (!duration || resume < duration - 5) && <Button onClick={() => start(source.mode, resume)}>Resume {timeLabel(resume)}</Button>}
    </Panel>
    {!!duration && <div className="relative">
      {video && hoverThumb !== null && <div className="pointer-events-none absolute bottom-full mb-1 w-40 rounded border border-slate-700 bg-slate-950 text-center text-xs"
        style={{ left: 'clamp(0px, ' + (hoverThumb / duration * 100) + '%, calc(100% - 160px))' }}>
        <img alt="" className="w-full" src={mediaUrl('/view/thumb', file.signed, { t: hoverThumb.toFixed(1), w: 256 })} />{timeLabel(hoverThumb)}
      </div>}
      <input type="range" min="0" max={duration} step=".1" value={Math.min(time, duration)} aria-label="Seek"
        className="w-full" onPointerMove={(e) => { const rect = e.currentTarget.getBoundingClientRect();
          setHover(Math.max(0, Math.min(duration, (e.clientX - rect.left) / rect.width * duration))); }}
        onPointerLeave={() => setHover(null)}
        onChange={(e) => { const point = +e.target.value; if (source.mode === 'direct') start('direct', point); else setTime(point); }}
        onPointerUp={(e) => { if (source.mode !== 'direct') start(source.mode, +e.currentTarget.value); }}
        onKeyUp={(e) => { if (source.mode !== 'direct' && ['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(e.key)) start(source.mode, +e.currentTarget.value); }} />
    </div>}
    <Panel>
      <Select label="Speed" value={speed} onChange={(e) => setSpeed(+e.target.value)}>{[.25,.5,.75,1,1.25,1.5,2,3,4].map((r) => <option key={r} value={r}>{r}×</option>)}</Select>
      {info.audio.length > 1 && <Select label="Audio" value={audio} onChange={(e) => { setAudio(e.target.value); start(compat, time, e.target.value); }}>
        <option value="">Default</option>{info.audio.map((stream) => <option key={stream.ord} value={stream.ord}>{label(stream)}</option>)}
      </Select>}
      <Select label="Subtitles" value={subtitle} onChange={(e) => selectSubtitle(e.target.value)}>
        <option value="">Off</option>{info.subtitles.filter((stream) => stream.text || stream.bitmap).map((stream) => <option key={stream.ord} value={'e:' + stream.ord}>{label(stream)}</option>)}
        {info.external_subtitles.map((sub, i) => <option key={sub.path} value={'s:' + i}>{sub.label}</option>)}
        {external && <option value="custom">{external.label}</option>}
      </Select>
      <Button onClick={loadSubtitle}>Load subtitles…</Button>
      {video && <><Button onClick={() => frameStep(-1)}>Previous frame</Button><Button onClick={() => frameStep(1)}>Next frame</Button><Button onClick={saveFrame}>Save frame</Button></>}
      {video && <Button onClick={() => player.current.requestPictureInPicture().catch(setError)}>Picture in picture</Button>}
      <Button onClick={() => stage.current.requestFullscreen().catch(setError)}>Fullscreen</Button>
      <Button onClick={() => setRange(range.length === 0 ? [time] : range.length === 1 && time > range[0] ? [range[0], time] : [])}>
        {range.length === 0 ? 'Set loop start' : range.length === 1 ? 'Set loop end' : 'Clear loop'}
      </Button>
    </Panel>
    <Panel>
      <Button disabled={!previous} onClick={() => open(previous.path)}>Previous file</Button>
      <Button disabled={!next} onClick={() => open(next.path)}>Next file</Button>
      <label><input type="checkbox" checked={autoNext} onChange={(e) => { setAutoNext(e.target.checked); localStorage.setItem('wss.media.autoNext', String(e.target.checked)); }} /> Auto-next</label>
      {!!info.chapters.length && <Select label="Jump to chapter" value="" onChange={(e) => { if (e.target.value !== '') start(source.mode, +e.target.value); }}>
        <option value="">Choose</option>{info.chapters.map((c, i) => <option key={i} value={c.start}>{c.title || timeLabel(c.start)}</option>)}
      </Select>}
    </Panel>
  </>;
}

function parseVtt(data) {
  if (typeof data !== 'string') return [];
  const sec = (time) => time.split(':').reduce((a, v) => a * 60 + Number(v), 0);
  return data.replace(/\r/g, '').split(/\n\n+/).flatMap((block) => {
    const lines = block.split('\n');
    const index = lines.findIndex((line) => line.includes(' --> '));
    if (index < 0) return [];
    const [start, end] = lines[index].split(' --> ');
    return [{ start: sec(start.trim()), end: sec(end.trim().split(/\s+/)[0]), text: lines.slice(index + 1).join('\n').replace(/<[^>]+>/g, '') }];
  });
}
