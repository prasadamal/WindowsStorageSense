import axios from 'axios';
import useWork from './work/workStore';
import { pollDelay, stillWorking } from './work/workUtils.mjs';

const API_BASE = 'http://127.0.0.1:8765';

// The backend answers within about a second, if only with "still working" and a
// number to ask about (backend/work.py). So a request that hears nothing for
// this long means the background process itself hangs; electron/keeper.js deals
// with that.
const settings = {
  baseURL: API_BASE,
  timeout: 30000,
  headers: { 'Content-Type': 'application/json', 'X-Adukku-Work': '1' },
};
const api = axios.create(settings);
const plain = axios.create(settings); // the same, without following "still working"

// ---------------------------------------------------------------------------
// Request interceptor: attach the per-launch API token
// ---------------------------------------------------------------------------
// The backend rejects requests without the token that the Electron shell
// generated for this launch (see electron/main.js).
let tokenPromise = null;

export function getApiToken() {
  if (!tokenPromise) {
    tokenPromise = Promise.resolve(window.electron?.getApiToken?.() ?? null)
      .then((token) => {
        if (!token) tokenPromise = null; // retry on the next request
        return token;
      })
      .catch(() => {
        tokenPromise = null;
        return null;
      });
  }
  return tokenPromise;
}

async function withToken(config) {
  const token = await getApiToken();
  if (token) config.headers['X-WSS-Token'] = token;
  return config;
}
api.interceptors.request.use(withToken, (error) => Promise.reject(error));
plain.interceptors.request.use(withToken, (error) => Promise.reject(error));

// ---------------------------------------------------------------------------
// Slow work: ask how it is going until there is an answer
// ---------------------------------------------------------------------------
const pause = (ms, signal) => new Promise((resolve, reject) => {
  const stop = () => { clearTimeout(timer); reject(new axios.CanceledError()); };
  const timer = setTimeout(() => { signal?.removeEventListener?.('abort', stop); resolve(); }, ms);
  if (signal?.aborted) stop(); else signal?.addEventListener?.('abort', stop, { once: true });
});

const stopWork = (id) => plain.post(`/work/${id}/stop`).catch(() => {});

/** Pages see one ordinary answer, however long it took. `config.onSlow(info)` is
 * called when it is slow. Aborting a request that only reads also stops the work. */
async function follow(first) {
  const { config } = first;
  const { put, remove } = useWork.getState();
  let info = stillWorking(first);
  const { id } = info;
  const show = () => put({ ...info, stop: () => { put({ id, state: 'stopping' }); return stopWork(id); } });
  show();
  config.onSlow?.(info);
  try {
    for (let n = 0; ; n++) {
      await pause(pollDelay(n), config.signal);
      let response;
      try {
        response = await plain.get(`/work/${id}`);
      } catch (error) {
        if (error.response || !(await backAgain())) throw error;
        continue; // the background process was restarted: the next answer says what became of it
      }
      const still = stillWorking(response);
      if (!still) return { ...response, config };
      info = still;
      show();
      config.onSlow?.(info);
    }
  } catch (error) {
    if (axios.isCancel(error) && !info.changes) stopWork(id);
    error.onlyRead = !info.changes;
    throw error;
  } finally {
    remove(id);
  }
}

/** After a lost connection: wait until the background process answers again. */
let waiting = null;
function backAgain() {
  waiting ||= (async () => {
    for (let i = 0; i < 90; i++) {
      await pause(i ? 700 : 250);
      try { await plain.get('/health', { timeout: 2000 }); return true; } catch { /* not yet */ }
    }
    return false;
  })().finally(() => { waiting = null; });
  return waiting;
}

const CUT_OFF = 'Adukku’s background part stopped in the middle of this. What was already finished stays; look at the folder before you do it again.';

function clear(error) {
  // Normalize the error message so components can rely on error.message
  const detail =
    error.response?.data?.detail?.message ||
    (typeof error.response?.data?.detail === 'string' ? error.response.data.detail : null) ||
    error.response?.data?.message ||
    error.message ||
    'Unknown error';
  error.message = detail;
  error.stopped = error.response?.status === 499; // the person pressed Stop
  return error;
}

api.interceptors.response.use(
  async (response) => {
    if (!stillWorking(response)) return response;
    try {
      return await follow(response);
    } catch (error) {
      if (error.response?.status === 410) return again(response.config, error);
      throw clear(error);
    }
  },
  (error) => {
    if (axios.isCancel(error) || error.response || !error.config) return Promise.reject(clear(error));
    return again(error.config, error);
  },
);

/** The background process went away under this request. Looking again is safe; changing something twice is not. */
async function again(config, error) {
  const onlyRead = config.method === 'get' || error.onlyRead;
  if (onlyRead && !config.secondTry && (await backAgain())) {
    return api.request({ ...config, secondTry: true });
  }
  error.message = onlyRead ? 'Adukku’s background part is not answering. Try again in a moment.' : CUT_OFF;
  if (error.response?.data) error.response.data.detail = error.message;
  throw error;
}

export default api;
