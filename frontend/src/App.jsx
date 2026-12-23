import React, { useEffect, useState, useCallback } from 'react';
import { HashRouter, Routes, Route, NavLink, Navigate, useNavigate, useLocation } from 'react-router-dom';
import {
  LayoutDashboard, HardDrive, Files, Copy, Trash2, Gamepad2,
  Download, FolderOpen, Settings, Rocket, RefreshCw, Shield,
  FolderSearch, Music, Share2, Search, Sparkles, Layers,
  BarChart2, Activity, Keyboard, FileSearch, Home, Bell, FolderTree, Archive,
} from 'lucide-react';

import useStore from './store';
import { ToastProvider } from './components/Toast';
import ErrorBoundary from './components/ErrorBoundary';
import CommandPalette from './components/CommandPalette';

// Pages
import Dashboard from './pages/Dashboard';
import StorageAnalyzer from './pages/StorageAnalyzer';
import FilesPage from './pages/FilesPage';
import DuplicatesPage from './pages/DuplicatesPage';
import JunkCleaner from './pages/JunkCleaner';
import UninstallerPage from './pages/UninstallerPage';
import StartupManager from './pages/StartupManager';
import GamesPage from './pages/GamesPage';
import DownloadsPage from './pages/DownloadsPage';
import SettingsPage from './pages/SettingsPage';
import OnboardingPage from './pages/OnboardingPage';
import DriveOptimizer from './pages/DriveOptimizer';
import FileExplorerPage from './pages/FileExplorerPage';
import MediaOrganizerPage from './pages/MediaOrganizerPage';
import QuickTransferPage from './pages/QuickTransferPage';
import SmartOptimizerPage from './pages/SmartOptimizerPage';
import DeepAnalyzerPage from './pages/DeepAnalyzerPage';
import ViewerPage from './pages/ViewerPage';
import SystemMonitorPage from './pages/SystemMonitorPage';
import FindPage from './pages/FindPage';
import HomePage from './pages/HomePage';
import CleanupReviewPage from './pages/CleanupReviewPage';
import ComingUpPage from './pages/ComingUpPage';
import OrganisePage from './pages/OrganisePage';
import BackupPage from './pages/BackupPage';
import useComingUpNotice from './comingup/useComingUpNotice';
import { UpdateBanner } from './settings/AppCards';
import { BackendBanner, WorkBar } from './work/WorkBar';

// ---------------------------------------------------------------------------
// Navigation: six areas in the sidebar, each with tabs along the top.
// Every older page keeps its address, so links and the command palette work.
// ---------------------------------------------------------------------------
export const AREAS = [
  { key: 'home', label: 'Home', icon: Home, tabs: [
    { to: '/home', label: 'Home' },
  ], also: ['/make-room'] },
  { key: 'files', label: 'Files', icon: FolderOpen, tabs: [
    { to: '/explorer', label: 'Browse', icon: FolderSearch },
    { to: '/find', label: 'Search inside files', icon: FileSearch },
    { to: '/view', label: 'Open a file', icon: Files },
    { to: '/transfer', label: 'Send to phone', icon: Share2 },
  ] },
  { key: 'tidy', label: 'Tidy up', icon: Sparkles, tabs: [
    { to: '/organise', label: 'Organise my PC', icon: FolderTree },
    { to: '/junk', label: 'Junk', icon: Trash2 },
    { to: '/duplicates', label: 'Duplicates', icon: Copy },
    { to: '/files', label: 'Big and old files', icon: Layers },
    { to: '/downloads', label: 'Downloads', icon: Download },
    { to: '/media', label: 'Photos and music', icon: Music },
    { to: '/optimizer', label: 'Folder clean-up', icon: Sparkles },
  ] },
  { key: 'health', label: 'PC health', icon: Activity, tabs: [
    { to: '/dashboard', label: 'Overview', icon: LayoutDashboard },
    { to: '/storage', label: 'Storage', icon: HardDrive },
    { to: '/analyzer', label: 'Deep look', icon: BarChart2 },
    { to: '/system', label: 'Live monitor', icon: Activity },
    { to: '/startup', label: 'Startup apps', icon: Rocket },
    { to: '/uninstaller', label: 'Uninstall apps', icon: FolderOpen },
    { to: '/drives/optimize', label: 'Drive advice', icon: Shield },
    { to: '/games', label: 'Games', icon: Gamepad2 },
  ] },
  { key: 'papers', label: 'Papers', icon: Archive, tabs: [
    { to: '/coming-up', label: 'Coming up', icon: Bell },
    { to: '/backup', label: 'Back up papers', icon: Archive },
  ] },
  { key: 'settings', label: 'Settings', icon: Settings, tabs: [
    { to: '/settings', label: 'Settings' },
  ] },
];

const matches = (pathname, to) => pathname === to || pathname.startsWith(to + '/');
export function areaFor(pathname) {
  return AREAS.find((a) => a.tabs.some((t) => matches(pathname, t.to)) || (a.also || []).some((p) => matches(pathname, p)));
}

function Sidebar({ onCommandPalette }) {
  const { pathname } = useLocation();
  const current = areaFor(pathname);
  const [version, setVersion] = useState('');
  useEffect(() => { window.electron?.getVersion?.().then(setVersion).catch(() => {}); }, []);
  return (
    <aside className="w-52 flex-shrink-0 bg-surface-950 border-r border-slate-700/40 flex flex-col">
      <div className="px-4 pt-6 pb-5 border-b border-slate-700/30">
        <div className="flex items-center gap-3">
          <div className="w-9 h-9 bg-gradient-to-br from-brand-500 to-brand-700 rounded-xl flex items-center justify-center shadow-lg shadow-brand-900/50">
            <HardDrive className="w-4 h-4 text-white" />
          </div>
          <div>
            <span className="font-bold text-sm text-white tracking-tight">Adukku</span>
            {version && <p className="text-xs text-slate-500 leading-none mt-0.5">v{version}</p>}
          </div>
        </div>
      </div>

      <div className="px-2 pt-3">
        <button
          onClick={onCommandPalette}
          className="w-full flex items-center gap-2 px-3 py-2 rounded-lg bg-slate-800/60 border border-slate-700/50 text-slate-500 hover:text-slate-300 hover:border-slate-600/60 text-sm transition-all duration-150"
        >
          <Search className="w-3.5 h-3.5 flex-shrink-0" />
          <span className="flex-1 text-left text-xs">Go to anything…</span>
          <kbd className="text-[10px] bg-slate-700 border border-slate-600 px-1.5 py-0.5 rounded font-mono">⌃K</kbd>
        </button>
      </div>

      <nav className="flex-1 overflow-y-auto py-3 px-2 space-y-1" aria-label="Main">
        {AREAS.map((area) => {
          const Icon = area.icon;
          const isActive = current?.key === area.key;
          return (
            <NavLink key={area.key} to={area.tabs[0].to} aria-current={isActive ? 'page' : undefined}
              className={`flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium transition-all duration-150 ${
                area.key === 'settings' ? 'mt-4' : ''} ${
                isActive ? 'bg-brand-600/15 text-brand-400 border border-brand-600/20' : 'text-slate-400 hover:text-slate-200 hover:bg-slate-700/40'}`}>
              <Icon className={`w-4 h-4 flex-shrink-0 ${isActive ? 'text-brand-400' : ''}`} />
              {area.label}
            </NavLink>
          );
        })}
      </nav>

      <div className="p-4 border-t border-slate-700/30">
        <p className="text-xs text-slate-600">Your PC, neatly arranged</p>
      </div>
    </aside>
  );
}

function AreaTabs() {
  const { pathname } = useLocation();
  const area = areaFor(pathname);
  if (!area || area.tabs.length < 2) return null;
  return (
    <div className="flex items-center gap-1 px-4 border-b border-slate-700/40 bg-surface-950 overflow-x-auto flex-shrink-0" role="tablist" aria-label={area.label}>
      {area.tabs.map((t) => {
        const Icon = t.icon;
        const on = matches(pathname, t.to);
        return (
          <NavLink key={t.to} to={t.to} role="tab" aria-selected={on}
            className={`flex items-center gap-1.5 whitespace-nowrap px-3 py-2.5 text-xs font-medium border-b-2 -mb-px ${
              on ? 'border-brand-500 text-white' : 'border-transparent text-slate-400 hover:text-slate-200'}`}>
            {Icon && <Icon className="w-3.5 h-3.5" />}{t.label}
          </NavLink>
        );
      })}
    </div>
  );
}

function AppShell({ children, onCommandPalette }) {
  return (
    <div className="flex h-full">
      <Sidebar onCommandPalette={onCommandPalette} />
      <main className="flex-1 flex flex-col min-w-0 bg-surface-900">
        <UpdateBanner />
        <BackendBanner />
        <AreaTabs />
        <div className="flex-1 min-h-0 overflow-auto">
          <ErrorBoundary>
            {children}
          </ErrorBoundary>
        </div>
        <WorkBar />
      </main>
    </div>
  );
}

function AppInner() {
  const { onboardingComplete, setOnboardingComplete, fetchDrives, fetchSettings } = useStore();
  const [checking, setChecking] = useState(true);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const navigate = useNavigate();
  useComingUpNotice(!checking && onboardingComplete);
  useEffect(() => {
    const bridge = window.electron;
    if (checking || !onboardingComplete || !bridge?.onOpenViewer) return;
    const open = (path) => { if (path) navigate('/view', { state: { path } }); };
    const off = bridge.onOpenViewer(open);
    bridge.takePendingViewer?.().then(open).catch(() => {});
    // A folder (or Win+E, when that setting is on) opens the Files page.
    const openFolder = (folder) => navigate('/explorer', { state: folder ? { path: folder, newTab: true } : null });
    const offFolder = bridge.onOpenFolder?.(openFolder);
    bridge.takePendingFolder?.().then((f) => { if (f !== null && f !== undefined) openFolder(f); }).catch(() => {});
    return () => { off(); offFolder?.(); };
  }, [checking, onboardingComplete, navigate]);

  useEffect(() => {
    const done = localStorage.getItem('onboarding_complete') === 'true';
    setOnboardingComplete(done);
    setChecking(false);
    fetchDrives();
    fetchSettings();
    // Zustand actions are stable references — deps array is intentionally empty.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Global Ctrl+K / Cmd+K shortcut for command palette
  useEffect(() => {
    const handler = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'k') {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
      // Ctrl+Shift+F: Find by what's inside
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'f') {
        e.preventDefault();
        setPaletteOpen(false);
        navigate('/find');
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [navigate]);

  if (checking) {
    return (
      <div className="flex h-full items-center justify-center bg-surface-900">
        <div className="flex items-center gap-3 text-slate-400">
          <RefreshCw className="w-5 h-5 animate-spin" />
          <span>Starting…</span>
        </div>
      </div>
    );
  }

  const wrap = (el) => (
    <AppShell onCommandPalette={() => setPaletteOpen(true)}>
      {el}
    </AppShell>
  );

  return (
    <>
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
      <Routes>
        {!onboardingComplete ? (
          <>
            <Route path="/onboarding" element={(
              <div className="flex h-full flex-col">
                <BackendBanner />
                <div className="min-h-0 flex-1 overflow-auto"><OnboardingPage /></div>
                <WorkBar />
              </div>
            )} />
            <Route path="*" element={<Navigate to="/onboarding" replace />} />
          </>
        ) : (
          <>
            <Route path="/home"            element={wrap(<HomePage />)} />
            <Route path="/make-room/:ruleId" element={wrap(<CleanupReviewPage />)} />
            <Route path="/coming-up"       element={wrap(<ComingUpPage />)} />
            <Route path="/organise"        element={wrap(<OrganisePage />)} />
            <Route path="/backup"          element={wrap(<BackupPage />)} />
            <Route path="/dashboard"       element={wrap(<Dashboard />)} />
            <Route path="/analyzer"        element={wrap(<DeepAnalyzerPage />)} />
            <Route path="/system"          element={wrap(<SystemMonitorPage />)} />
            <Route path="/view"            element={wrap(<ViewerPage />)} />
            <Route path="/find"            element={wrap(<FindPage />)} />
            <Route path="/explorer"        element={wrap(<FileExplorerPage />)} />
            <Route path="/optimizer"       element={wrap(<SmartOptimizerPage />)} />
            <Route path="/media"           element={wrap(<MediaOrganizerPage />)} />
            <Route path="/downloads"       element={wrap(<DownloadsPage />)} />
            <Route path="/junk"            element={wrap(<JunkCleaner />)} />
            <Route path="/duplicates"      element={wrap(<DuplicatesPage />)} />
            <Route path="/files"           element={wrap(<FilesPage />)} />
            <Route path="/transfer"        element={wrap(<QuickTransferPage />)} />
            <Route path="/storage"         element={wrap(<StorageAnalyzer />)} />
            <Route path="/drives/optimize" element={wrap(<DriveOptimizer />)} />
            <Route path="/startup"         element={wrap(<StartupManager />)} />
            <Route path="/uninstaller"     element={wrap(<UninstallerPage />)} />
            <Route path="/games"           element={wrap(<GamesPage />)} />
            <Route path="/settings"        element={wrap(<SettingsPage />)} />
            <Route path="*"                element={<Navigate to="/home" replace />} />
          </>
        )}
      </Routes>
    </>
  );
}

export default function App() {
  return (
    <HashRouter>
      <ToastProvider>
        <AppInner />
      </ToastProvider>
    </HashRouter>
  );
}
