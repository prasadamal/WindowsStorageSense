import axios from 'axios';

const API_BASE = 'http://127.0.0.1:8765';

const api = axios.create({
  baseURL: API_BASE,
  timeout: 60000,
  headers: { 'Content-Type': 'application/json' },
});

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

api.interceptors.request.use(
  async (config) => {
    const token = await getApiToken();
    if (token) config.headers['X-WSS-Token'] = token;
    return config;
  },
  (error) => Promise.reject(error),
);

// ---------------------------------------------------------------------------
// Response interceptor — unified error normalization
// ---------------------------------------------------------------------------
api.interceptors.response.use(
  (response) => response,
  (error) => {
    // Normalize the error message so components can rely on error.message
    const detail =
      error.response?.data?.detail?.message ||
      (typeof error.response?.data?.detail === 'string' ? error.response.data.detail : null) ||
      error.response?.data?.message ||
      error.message ||
      'Unknown error';
    error.message = detail;
    return Promise.reject(error);
  },
);

export default api;
