import React, { useEffect, useState } from 'react';
import api from '../api';

export const mediaUrl = (route, signed, query = {}) =>
  new URL(route + '?' + signed + '&' + new URLSearchParams(query), api.defaults.baseURL).href;
export const askForFile = () => window.electron?.pickFile();
export const askForFolder = () => window.electron?.pickFolder();
export const timeLabel = (seconds) => {
  seconds = Math.max(0, Math.floor(seconds || 0));
  const clock = [Math.floor(seconds / 60) % 60, seconds % 60].map((v) => String(v).padStart(2, '0')).join(':');
  return seconds >= 3600 ? Math.floor(seconds / 3600) + ':' + clock : clock;
};

export function useData(load, key) {
  const [response, setResponse] = useState(null);
  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    load(controller.signal).then(
      (value) => { if (!controller.signal.aborted) setResponse({ key, value }); },
      (error) => { if (!controller.signal.aborted) setResponse({ key, error }); },
    );
    return () => controller.abort();
  }, [key]);
  return response && response.key === key ? response : {};
}

export function Status({ error, children }) {
  return <div role={error ? 'alert' : 'status'} className={'my-3 rounded-lg border p-3 text-sm ' + (error ? 'border-rose-800 text-rose-200' : 'border-slate-700 text-slate-300')}>
    {error?.message || String(error || children)}
  </div>;
}
export function Button({ children, ...props }) {
  return <button type="button" className="btn-ghost border border-slate-700 px-3 py-1.5 disabled:opacity-40" {...props}>{children}</button>;
}
export function Panel({ children }) {
  return <div className="my-3 flex flex-wrap items-center gap-2">{children}</div>;
}
export function Select({ label, children, ...props }) {
  return <label className="inline-flex items-center gap-2 text-sm">{label}
    <select className="rounded border border-slate-600 bg-slate-900 p-1.5" {...props}>{children}</select>
  </label>;
}
