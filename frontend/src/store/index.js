import { create } from 'zustand';
import api from '../api';
import useWork from '../work/workStore';

/** A scan runs in the background: show it in the bar, with Stop, until it ends. */
function showScan(sessionId) {
  const { put, remove } = useWork.getState();
  const id = `scan-${sessionId}`;
  const began = Date.now();
  let info = { id, label: 'Scanning your drives', state: 'running', changes: false, can_stop: true,
    stop: () => { info.state = 'stopping'; put(info); api.post(`/scan/${sessionId}/stop`).catch(() => {}); } };
  let missed = 0;
  const look = async () => {
    let status = 'running';
    try {
      const { data } = await api.get(`/scan/${sessionId}/status`);
      status = data.status;
      info = { ...info, found: data.files_found, silent_drives: data.silent_drives };
      missed = 0;
    } catch { missed += 1; }
    if (status !== 'running' || missed > 20) { remove(id); return; }
    put({ ...info, seconds: (Date.now() - began) / 1000 });
    setTimeout(look, 1500);
  };
  look();
}

const useStore = create((set, get) => ({
  // Session / scan
  sessionId: null,
  scanStatus: null,
  isScanning: false,

  // Dashboard
  dashboard: null,
  dashboardLoading: false,

  // Drives
  drives: [],

  // Settings
  settings: {},

  // Onboarding
  onboardingComplete: false,
  selectedDrives: [],

  // ----------------------------------------------------------------
  setSessionId: (id) => set({ sessionId: id }),
  setScanStatus: (s) => set({ scanStatus: s }),
  setDrives: (drives) => set({ drives }),
  setSettings: (settings) => set({ settings }),
  setOnboardingComplete: (v) => set({ onboardingComplete: v }),
  setSelectedDrives: (drives) => set({ selectedDrives: drives }),

  // ----------------------------------------------------------------
  fetchDrives: async () => {
    try {
      const res = await api.get('/drives');
      set({ drives: res.data.drives || [] });
    } catch {}
  },

  fetchDashboard: async () => {
    set({ dashboardLoading: true });
    try {
      const res = await api.get('/dashboard');
      set({ dashboard: res.data, dashboardLoading: false });
    } catch {
      set({ dashboardLoading: false });
    }
  },

  startScan: async (drivePaths) => {
    set({ isScanning: true, scanStatus: 'running' });
    try {
      const res = await api.post('/scan/start', { drive_paths: drivePaths });
      const sessionId = res.data.session_id;
      set({ sessionId });
      showScan(sessionId);
      return sessionId;
    } catch {
      set({ isScanning: false });
      throw new Error('Scan failed to start');
    }
  },

  pollScanStatus: async (sessionId) => {
    try {
      const res = await api.get(`/scan/${sessionId}/status`);
      const { status, files_found } = res.data;
      set({ scanStatus: status });
      if (status !== 'running') {
        set({ isScanning: false });
      }
      return res.data;
    } catch {
      return null;
    }
  },

  fetchSettings: async () => {
    try {
      const res = await api.get('/settings');
      set({ settings: res.data });
    } catch {}
  },

  updateSetting: async (key, value) => {
    try {
      await api.post('/settings', { key, value });
      set((state) => ({ settings: { ...state.settings, [key]: value } }));
    } catch {}
  },
}));

export default useStore;
