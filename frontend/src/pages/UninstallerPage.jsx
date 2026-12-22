import React, { useEffect, useState } from 'react';
import { RefreshCw, Trash2, Clock, Search } from 'lucide-react';
import api from '../api';
import { formatBytes, formatRelativeDate, reportDeleteResult } from '../utils';
import { useToast } from '../components/Toast';

export default function UninstallerPage() {
  const { toast } = useToast();
  const [apps, setApps] = useState([]);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState('all'); // all | 30 | 60 | 90
  const [uninstalling, setUninstalling] = useState(null);
  const [uninstallJob, setUninstallJob] = useState(null);
  const [leftovers, setLeftovers] = useState(null);
  const [selected, setSelected] = useState(new Set());

  const loadApps = async () => {
    setLoading(true);
    try {
      const res = await api.get('/apps');
      setApps(res.data.apps || []);
      if (res.data.error) toast.error(res.data.error);
    } catch {}
    setLoading(false);
  };

  useEffect(() => {
    loadApps();
  }, []);

  const filteredApps = apps.filter((app) => {
    if (search && !app.name.toLowerCase().includes(search.toLowerCase())) return false;
    if (filter !== 'all' && app.last_used) {
      const days = Math.floor((Date.now() - new Date(app.last_used).getTime()) / 86400000);
      if (days < parseInt(filter, 10)) return false;
    }
    return true;
  });

  const loadLeftovers = async (appName, installLocation, publisher) => {
    const res = await api.get('/apps/leftovers', {
      params: { app_name: appName, install_location: installLocation || '', publisher: publisher || '' },
    });
    setLeftovers({ ...res.data, install_location: installLocation || '', publisher: res.data.publisher || publisher || '' });
    setSelected(new Set((res.data.leftover_files || []).map((f) => f.path)));
  };

  // The app's own uninstaller runs in the background; this follows it until it ends.
  const waitForUninstall = async (jobId) => {
    for (;;) {
      await new Promise((r) => setTimeout(r, 1500));
      const res = await api.get(`/apps/uninstall/${jobId}`);
      if (res.data.status !== 'running') return res.data;
    }
  };

  const handleUninstall = async (app) => {
    if (!window.confirm(`Uninstall "${app.name}"?\n\nThe app's own uninstaller will open.`)) return;
    setUninstalling(app.name);
    try {
      const res = await api.post('/apps/uninstall', { app_name: app.name });
      if (res.data.error) {
        toast.error(res.data.error);
      } else {
        setUninstallJob(res.data.job_id);
        const done = await waitForUninstall(res.data.job_id);
        if (done.status === 'timed_out') toast.error('The uninstaller took too long and was stopped');
        else if (done.status === 'failed' && done.error) toast.error(done.error);
      }
      await loadLeftovers(app.name, app.install_location, app.publisher);
    } catch (err) {
      toast.error(err.message);
    }
    setUninstallJob(null);
    setUninstalling(null);
    loadApps();
  };

  const handleStopUninstall = async () => {
    if (!uninstallJob) return;
    if (!window.confirm("Close this app's uninstaller?\n\nIf it is part way through, the app may be left half removed.")) return;
    try {
      await api.post(`/apps/uninstall/${uninstallJob}/cancel`);
    } catch (err) {
      toast.error(err.message);
    }
  };

  const toggleLeftover = (path) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path); else next.add(path);
      return next;
    });
  };

  const handleDeleteLeftovers = async () => {
    const paths = Array.from(selected);
    if (!paths.length) return;
    if (!window.confirm(`Send ${paths.length} leftover item(s) to the Recycle Bin?`)) return;
    try {
      const res = await api.post('/apps/leftovers/delete', {
        app_name: leftovers.app_name,
        install_location: leftovers.install_location,
        publisher: leftovers.publisher,
        paths,
      });
      reportDeleteResult(toast, res.data);
      if (!res.data.errors?.length) setLeftovers(null);
    } catch (err) {
      toast.error(err.message);
    }
  };

  return (
    <div className="p-6 space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-white">Smart Uninstaller</h1>
        <p className="text-slate-400 text-sm">Uninstall apps and clean up leftover files</p>
      </div>

      {/* Leftover review panel */}
      {leftovers && (
        <div className="card border-yellow-500/30 bg-yellow-500/10">
          <h2 className="font-semibold text-white mb-2">Leftovers: "{leftovers.app_name}"</h2>
          {leftovers.still_installed && (
            <p className="text-sm text-yellow-300 mb-3">
              This app is still installed. If its uninstaller is still open, finish it first, then rescan.
            </p>
          )}
          <p className="text-sm text-slate-400 mb-3">
            {leftovers.leftover_files?.length || 0} folder(s)/file(s) · {formatBytes(leftovers.total_leftover_bytes)}.
            Review the list and untick anything you want to keep.
          </p>
          <div className="space-y-1 max-h-48 overflow-y-auto mb-3">
            {leftovers.leftover_files?.map((f) => (
              <label key={f.path} className="flex items-center gap-2 text-xs text-slate-300 px-2 cursor-pointer">
                <input
                  type="checkbox"
                  className="w-3.5 h-3.5 accent-brand-600"
                  checked={selected.has(f.path)}
                  disabled={leftovers.still_installed}
                  onChange={() => toggleLeftover(f.path)}
                />
                <span className="truncate flex-1">{f.path}</span>
                <span className="text-slate-500 flex-shrink-0">{formatBytes(f.size_bytes)}</span>
              </label>
            ))}
            {leftovers.leftover_registry_keys?.map((r) => (
              <div key={`${r.hive}-${r.path}`} className="text-xs text-slate-500 truncate px-2">
                Registry (not removed): {`${r.hive}\\${r.path}`}
              </div>
            ))}
            {!leftovers.leftover_files?.length && (
              <p className="text-xs text-slate-400 px-2">No leftover files found.</p>
            )}
          </div>
          <div className="flex gap-3">
            <button
              onClick={handleDeleteLeftovers}
              disabled={leftovers.still_installed || selected.size === 0}
              className="btn-danger text-sm disabled:opacity-50"
            >
              Move {selected.size} to Recycle Bin
            </button>
            <button
              onClick={() => loadLeftovers(leftovers.app_name, leftovers.install_location, leftovers.publisher)}
              className="btn-secondary text-sm"
            >
              Rescan
            </button>
            <button onClick={() => setLeftovers(null)} className="btn-secondary text-sm">Dismiss</button>
          </div>
        </div>
      )}

      {/* Filters */}
      <div className="flex flex-wrap gap-3">
        <div className="flex items-center gap-2 flex-1 min-w-48 bg-slate-800 border border-slate-700 rounded-lg px-3 py-2">
          <Search className="w-4 h-4 text-slate-400" />
          <input
            type="text"
            placeholder="Search apps…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="bg-transparent text-slate-200 text-sm flex-1 outline-none placeholder-slate-500"
          />
        </div>
        <div className="flex gap-2">
          {[['all', 'All'], ['30', 'Unused 30d'], ['60', 'Unused 60d'], ['90', 'Unused 90d']].map(([v, l]) => (
            <button
              key={v}
              onClick={() => setFilter(v)}
              className={`px-3 py-2 rounded-lg text-sm transition-colors
                ${filter === v ? 'bg-brand-600 text-white' : 'bg-slate-800 text-slate-400 hover:text-white border border-slate-700'}`}
            >
              {l}
            </button>
          ))}
        </div>
      </div>

      <div className="card">
        {loading ? (
          <div className="flex items-center justify-center py-12">
            <RefreshCw className="w-5 h-5 animate-spin text-slate-400" />
          </div>
        ) : filteredApps.length === 0 ? (
          <p className="text-slate-500 text-center py-8">No apps found.</p>
        ) : (
          <div className="divide-y divide-slate-700/50">
            {filteredApps.map((app) => (
              <div key={app.name} className="flex items-center gap-4 py-3">
                <div className="flex-1 min-w-0">
                  <p className="font-medium text-white text-sm truncate">{app.name}</p>
                  <p className="text-xs text-slate-500 truncate">{app.install_location || 'Unknown location'}</p>
                  {app.publisher && <p className="text-xs text-slate-600">{app.publisher}</p>}
                </div>
                <div className="text-right flex-shrink-0 min-w-20">
                  <p className="text-sm font-semibold text-slate-300">{formatBytes(app.real_size_bytes)}</p>
                  <p className="text-xs text-slate-500 flex items-center gap-1 justify-end">
                    <Clock className="w-3 h-3" />
                    {formatRelativeDate(app.last_used)}
                  </p>
                </div>
                <button
                  onClick={() => handleUninstall(app)}
                  disabled={uninstalling === app.name}
                  className="btn-danger text-xs px-3 py-1.5 flex items-center gap-1.5 flex-shrink-0"
                >
                  {uninstalling === app.name
                    ? <RefreshCw className="w-3 h-3 animate-spin" />
                    : <Trash2 className="w-3 h-3" />}
                  Uninstall
                </button>
                {uninstalling === app.name && uninstallJob && (
                  <button
                    onClick={handleStopUninstall}
                    className="btn-secondary text-xs px-3 py-1.5 flex-shrink-0"
                  >
                    Stop
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
