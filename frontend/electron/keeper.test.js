const test = require('node:test');
const assert = require('node:assert/strict');
const { createKeeper } = require('./keeper');

function setup(opts = {}) {
  const log = [];
  const told = [];
  let clock = 1000;
  const world = { answers: true, starts: true };
  const keeper = createKeeper({
    start: async () => { log.push('start'); },
    ready: async () => { if (!world.starts) throw new Error('no'); },
    ask: async () => { clock += 100; return world.answers; },
    end: async () => { log.push('end'); },
    tell: (s) => told.push(s.status + (s.why ? ':' + s.why : '')),
    now: () => clock,
    rules: { every: 1000 * 3600, ...opts },     // the timer never fires: the tests call look()
  });
  keeper.watch();
  return { keeper, log, told, world, pass: (ms) => { clock += ms; } };
}
const settle = () => new Promise((r) => { setTimeout(r, 5); });

test('says nothing while all is well', async () => {
  const { keeper, told, log } = setup();
  for (let i = 0; i < 20; i++) await keeper.look();
  assert.deepEqual([told, log], [[], []]);
});

test('a crash starts it again at once', async () => {
  const { keeper, told, log } = setup();
  keeper.ended();
  await settle();
  assert.deepEqual(told, ['restarting:crashed', 'ok']);
  assert.deepEqual(log, ['end', 'start']);
  assert.equal(keeper.state.restarts, 1);
});

test('a hang is told first, ended later', async () => {
  const { keeper, told, log, world } = setup();
  world.answers = false;
  await keeper.look();
  assert.deepEqual(told, []);
  await keeper.look();
  assert.deepEqual([told, log], [['silent:hung'], []]);
  for (let i = 0; i < 3; i++) await keeper.look();
  assert.deepEqual(log, []);
  world.answers = true;
  await keeper.look();
  assert.deepEqual(told, ['silent:hung', 'ok']);      // it came back by itself: nothing ended
  world.answers = false;
  for (let i = 0; i < 6; i++) await keeper.look();
  assert.deepEqual(log, ['end', 'start']);
});

test('sleep is not mistaken for a hang', async () => {
  const { keeper, log, world, pass } = setup({ every: 10 });
  keeper.stop();                                       // no timer
  const k = keeper; k.watch(); k.stop(); k.watch();
  world.answers = false;
  for (let i = 0; i < 12; i++) { pass(3600 * 1000); await k.look(); }
  k.stop();
  assert.deepEqual(log, []);
});

test('it does not restart for ever, and can be asked to try again', async () => {
  const { keeper, told, log, world } = setup();
  world.starts = false;
  keeper.ended();
  await settle();
  assert.equal(told.at(-1), 'failed:crashed');
  assert.equal(log.filter((l) => l === 'start').length, 3);
  await keeper.look();
  assert.equal(log.length, 6);
  world.starts = true;
  await keeper.restartNow();
  assert.equal(told.at(-1), 'ok');
});

test('crashes far apart are each repaired', async () => {
  const { keeper, told, pass } = setup();
  for (let i = 0; i < 8; i++) { keeper.ended(); await settle(); pass(11 * 60 * 1000); }
  assert.equal(told.filter((t) => t === 'ok').length, 8);
});

test('closing Adukku does not start it again', async () => {
  const { keeper, log } = setup();
  keeper.stop();
  keeper.ended();
  await settle();
  assert.deepEqual(log, []);
});
