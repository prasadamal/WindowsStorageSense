/**
 * The line at the bottom that shows slow work, with a Stop button, and the line
 * at the top that says when Adukku's background part had to be started again or
 * was cut off in the middle of something.
 */
import React, { useCallback, useEffect, useState } from 'react';
import { AlertTriangle, RefreshCw, X } from 'lucide-react';
import api from '../api';
import useWork from './workStore';
import { backendMessage, elapsed, visibleWork, workLine } from './workUtils.mjs';

export function WorkBar() {
  const all = useWork((s) => s.works);
  const works = visibleWork(all);
  if (!works.length) return null;
  return (
    <div className="flex-shrink-0 space-y-1 border-t border-slate-700/60 bg-slate-900/80 px-4 py-2" role="status" aria-label="Still working">
      {works.slice(0, 4).map((w) => {
        const { text, detail } = workLine(w);
        const silent = w.silent_drives?.length > 0;
        return (
          <div key={w.id} className="flex items-center gap-2 text-xs text-slate-300">
            {silent ? <AlertTriangle className="h-3.5 w-3.5 flex-shrink-0 text-amber-400" />
              : <RefreshCw className="h-3.5 w-3.5 flex-shrink-0 animate-spin text-slate-500" />}
            <span className="min-w-0 truncate"><span className="font-medium">{text}</span>{detail && <span className="text-slate-500"> · {detail}</span>}</span>
            <span className="ml-auto flex-shrink-0 tabular-nums text-slate-500">{elapsed(w.seconds)}</span>
            {w.can_stop && w.stop && (
              <button type="button" className="btn-ghost flex-shrink-0 px-2 py-0.5 text-xs" disabled={w.state === 'stopping'} onClick={() => w.stop()}>Stop</button>
            )}
          </div>
        );
      })}
      {works.length > 4 && <p className="text-xs text-slate-500">and {works.length - 4} more</p>}
    </div>
  );
}

const TONES = {
  warn: 'bg-amber-900/30 border-amber-700/50 text-amber-200',
  bad: 'bg-red-900/30 border-red-700/50 text-red-200',
};

export function BackendBanner() {
  const [state, setState] = useState(null);
  const [cutOff, setCutOff] = useState([]);

  const look = useCallback(() => {
    api.get('/work').then((r) => setCutOff(r.data.cut_off || [])).catch(() => {});
  }, []);
  useEffect(() => {
    look();
    const b = window.electron?.backend;
    if (!b) return undefined;
    b.get().then(setState).catch(() => {});
    return b.onState((s) => { setState(s); if (s.status === 'ok') look(); });
  }, [look]);

  const dismiss = (id) => {
    setCutOff((l) => l.filter((c) => c.id !== id));
    api.post(`/work/cut-off/${id}/dismiss`).catch(() => {});
  };
  const message = backendMessage(state);
  return (
    <>
      {message && (
        <div role="alert" className={`flex flex-shrink-0 items-center gap-3 border-b px-4 py-2 text-sm ${TONES[message.tone]}`}>
          {state.status === 'restarting' ? <RefreshCw className="h-4 w-4 flex-shrink-0 animate-spin" /> : <AlertTriangle className="h-4 w-4 flex-shrink-0" />}
          <span className="flex-1">{message.text}</span>
          {message.action && <button type="button" className="btn-secondary flex-shrink-0 px-3 py-1 text-xs" onClick={() => window.electron.backend.restart()}>{message.action}</button>}
        </div>
      )}
      {cutOff.map((c) => (
        <div key={c.id} role="alert" className={`flex flex-shrink-0 items-center gap-3 border-b px-4 py-2 text-sm ${TONES.warn}`}>
          <AlertTriangle className="h-4 w-4 flex-shrink-0" />
          <span className="flex-1">{c.message}{c.leftover && ` One unfinished copy could not be removed: ${c.leftover}`}</span>
          <button type="button" aria-label="Close this message" onClick={() => dismiss(c.id)}><X className="h-4 w-4" /></button>
        </div>
      ))}
    </>
  );
}
