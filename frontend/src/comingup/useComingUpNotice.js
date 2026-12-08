import { useEffect } from 'react';
import api from '../api';
import { dateString, notificationText, shouldNotify } from './comingUpUtils.mjs';

const KEY_DAY = 'wss.comingup.notified';
export const KEY_ENABLED = 'wss.comingup.notify';

export function noticesEnabled() {
  try { return localStorage.getItem(KEY_ENABLED) !== 'off'; } catch { return true; }
}

/**
 * Once a day (while the app is running, also from the tray) shows one Windows
 * notification when something needs attention. It never names a file.
 */
export default function useComingUpNotice(ready) {
  useEffect(() => {
    if (!ready || typeof Notification === 'undefined') return undefined;
    let stopped = false;
    const check = async () => {
      try {
        const { data } = await api.get('/coming-up');
        const today = dateString(new Date());
        let lastDay = null;
        try { lastDay = localStorage.getItem(KEY_DAY); } catch { /* ignore */ }
        if (stopped || !shouldNotify({ summary: data.summary, lastDay, today, enabled: noticesEnabled() })) return;
        if (Notification.permission === 'default') await Notification.requestPermission();
        if (Notification.permission !== 'granted') return;
        new Notification('StorageSense', { body: notificationText(data.summary), silent: false }); // eslint-disable-line no-new
        try { localStorage.setItem(KEY_DAY, today); } catch { /* ignore */ }
      } catch { /* backend not ready: try again later */ }
    };
    const first = setTimeout(check, 15000);
    const timer = setInterval(check, 3 * 3600 * 1000);
    return () => { stopped = true; clearTimeout(first); clearInterval(timer); };
  }, [ready]);
}
