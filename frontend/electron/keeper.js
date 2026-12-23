/**
 * Keeps the background process alive.
 *
 * It asks "are you there?" every few seconds. The background process answers
 * that without touching any drive, so silence means the process itself hangs:
 * first the window is told, then, if it stays silent, the process is ended and
 * started again. The same happens at once when it crashes. A process that keeps
 * failing is not restarted for ever; the window then offers to try again.
 *
 * No Electron in here, so the rules can be tested (keeper.test.js).
 */

const RULES = {
  every: 5000,          // ask this often
  patience: 5000,       // one answer may take this long
  tellAfter: 2,         // silent this many times: tell the window
  endAfter: 6,          // silent this many times (about a minute): end it and start again
  restarts: 3,          // this many restarts...
  within: 10 * 60 * 1000, // ...in this long, then stop trying
};

/**
 * start(): start the process; its end must be reported with keeper.ended().
 * ready(): promise, resolves once a newly started process answers.
 * ask(patience): promise of true (it answered) or false.
 * end(): end the process.
 * tell(state): { status: 'ok' | 'silent' | 'restarting' | 'failed', why }
 */
function createKeeper({ start, ready, ask, end, tell, now = Date.now, rules = {} }) {
  const r = { ...RULES, ...rules };
  let state = { status: 'ok', why: null, restarts: 0 };
  let silent = 0;
  let last = 0;
  let timer = null;
  let active = false;
  let restarting = false;
  let recent = [];

  const set = (status, why = null) => {
    if (state.status === status && state.why === why) return;
    state = { ...state, status, why };
    tell({ ...state });
  };

  async function restart(why, byHand = false) {
    if (!active || restarting) return;
    restarting = true;
    silent = 0;
    if (byHand) recent = [];
    recent = recent.filter((t) => now() - t < r.within);
    if (recent.length >= r.restarts) {
      restarting = false;
      set('failed', why);
      return;
    }
    recent.push(now());
    set('restarting', why);
    let ok = false;
    try {
      await end();
      await start();
      await ready();
      ok = true;
    } catch { /* tried again below */ }
    restarting = false;
    if (!active) return;
    if (ok) {
      state.restarts += 1;
      last = now();
      set('ok');
    } else {
      await restart(why);
    }
  }

  async function look() {
    if (!active || restarting || state.status === 'failed') return;
    // The PC slept, or this process was held up itself: that silence says nothing.
    if (last && now() - last > r.every * 3 + r.patience) silent = 0;
    last = now();
    const answered = await ask(r.patience);
    if (!active || restarting || state.status === 'failed') return;
    if (answered) {
      silent = 0;
      set('ok');
      return;
    }
    silent += 1;
    if (silent >= r.endAfter) await restart('hung');
    else if (silent >= r.tellAfter) set('silent', 'hung');
  }

  const loop = () => {
    timer = setTimeout(async () => {
      try { await look(); } finally { if (active) loop(); }
    }, r.every);
    timer.unref?.();
  };

  return {
    /** Call once the first start is up. */
    watch() { active = true; last = now(); loop(); },
    stop() { active = false; clearTimeout(timer); },
    /** The process ended by itself. */
    ended() { if (active && !restarting) restart('crashed'); },
    /** The PC woke up. */
    woke() { silent = 0; last = now(); },
    restartNow() { return restart('asked', true); },
    get state() { return { ...state }; },
    look,
  };
}

module.exports = { createKeeper, RULES };
