export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export async function connect(match, port = 9333) {
  let t;
  for (let i = 0; i < 120 && !t; i++) {
    try { t = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((p) => p.type === 'page' && p.url.includes(match)); } catch { /* not up yet */ }
    if (!t) await sleep(500);
  }
  if (!t) throw new Error('window not found');
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = no; });
  let id = 0; const waiting = new Map(); const logs = [];
  ws.onmessage = (m) => {
    const d = JSON.parse(m.data);
    if (d.method === 'Runtime.exceptionThrown') logs.push(d.params.exceptionDetails.exception?.description || d.params.exceptionDetails.text);
    waiting.get(d.id)?.(d); waiting.delete(d.id);
  };
  const send = (method, params = {}) => new Promise((ok) => { waiting.set(++id, ok); ws.send(JSON.stringify({ id, method, params })); });
  const run = async (fn, ...args) => {
    const r = await send('Runtime.evaluate', { expression: `(${fn})(...${JSON.stringify(args)})`, awaitPromise: true, returnByValue: true });
    if (r.error || r.result.exceptionDetails) throw new Error(JSON.stringify(r.error || r.result.exceptionDetails).slice(0, 600));
    return r.result.result.value;
  };
  const until = async (fn, ...args) => { for (let i = 0; i < 400; i++) { if (await run(fn, ...args)) return; await sleep(50); } throw new Error(`timed out waiting for ${fn}`); };
  const CODES = { Enter: 13, Backspace: 8, End: 35, Home: 36, PageDown: 34, ArrowDown: 40, ArrowUp: 38, F2: 113, F5: 116, Escape: 27 };
  const key = async (k, mod = 0) => {
    const base = { key: k, code: k.length === 1 ? `Key${k.toUpperCase()}` : k, windowsVirtualKeyCode: CODES[k] || k.toUpperCase().charCodeAt(0), modifiers: mod };
    await send('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...base });
    if (k === 'Enter') await send('Input.dispatchKeyEvent', { type: 'char', ...base, text: '\r' });
    await send('Input.dispatchKeyEvent', { type: 'keyUp', ...base });
  };
  const click = async (x, y, mod = 0, count = 1) => {
    for (const type of ['mousePressed', 'mouseReleased']) await send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: count, modifiers: mod });
  };
  return { send, run, until, key, click, logs, close: () => ws.close() };
}
