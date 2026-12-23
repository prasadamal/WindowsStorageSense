import test from 'node:test';
import assert from 'node:assert/strict';
import { stillWorking, silentText, elapsed, workLine, visibleWork, pollDelay, backendMessage } from './workUtils.mjs';

test('only the "still working" answer is followed, not every 202', () => {
  assert.equal(stillWorking({ status: 202, data: { status: 'extracting' } }), null);
  assert.equal(stillWorking({ status: 200, data: { adukku_work: { id: '1' } } }), null);
  assert.deepEqual(stillWorking({ status: 202, data: { adukku_work: { id: '1' } } }), { id: '1' });
});

test('names the drive that is silent', () => {
  assert.equal(silentText(['Z:']), 'Drive Z: is not answering');
  assert.equal(silentText(['Y:', 'Z:']), 'Drive Y: and Drive Z: are not answering');
  assert.equal(silentText(['\\\\nas\\films']), '\\\\nas\\films is not answering');
  assert.equal(workLine({ label: 'Opening photos', silent_drives: ['Z:'], state: 'running' }).text, 'Opening photos: drive Z: is not answering');
});

test('says how far a change is, and that it stops between files', () => {
  assert.equal(workLine({ label: 'Moving files to D', done: 3, total: 40, state: 'running' }).text, 'Moving files to D: 3 of 40');
  assert.equal(workLine({ label: 'Moving files to D', changes: true, state: 'stopping' }).text, 'Moving files to D: stopping after the current file');
  assert.equal(workLine({ label: 'Working', state: 'running' }).text, 'Working on it');
});

test('quick work never flashes up', () => {
  const works = [{ id: 1, seconds: 1.1 }, { id: 2, seconds: 5 }, { id: 3, seconds: 60 }];
  assert.deepEqual(visibleWork(works).map((w) => w.id), [3, 2]);
});

test('time and polling', () => {
  assert.deepEqual([elapsed(4.4), elapsed(75), elapsed(3720)], ['4 s', '1 min 15 s', '1 h 2 min']);
  assert.ok(pollDelay(0) < 200 && pollDelay(50) === 500);
});

test('the window says what the background part is doing', () => {
  assert.equal(backendMessage({ status: 'ok' }), null);
  assert.equal(backendMessage(null), null);
  assert.match(backendMessage({ status: 'restarting', why: 'crashed' }).text, /stopped/);
  assert.equal(backendMessage({ status: 'failed' }).action, 'Try again');
});
