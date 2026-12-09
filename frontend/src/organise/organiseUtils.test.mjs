import test from 'node:test';
import assert from 'node:assert/strict';
import { confirmText, exampleLayoutPath, folderBadge, isDangerous, progressPercent, ruleSummary, validateRule, windowsFoldersText } from './organiseUtils.mjs';

test('exampleLayoutPath fills placeholders', () => {
  const now = new Date(2026, 2, 9);
  assert.equal(exampleLayoutPath('Photos/{year}/{month} {month_name}', now), 'Photos\\2026\\03 March');
  assert.equal(exampleLayoutPath('Documents/{collection}', now), 'Documents\\Tax');
  assert.equal(exampleLayoutPath('Documents/{type}', now), 'Documents\\PDFs');
});

test('ruleSummary in plain words', () => {
  assert.equal(ruleSummary({ when: { kinds: ['photos', 'screenshots'], sources: ['Downloads'], older_than_days: 30 }, then: { action: 'recycle' } }),
    'Photos and screenshots, from Downloads, older than 30 days → send to the Recycle Bin');
  assert.equal(ruleSummary({ when: { extensions: ['.pdf'] }, then: { action: 'keep' } }), 'Files, ending .pdf → leave where they are');
  assert.equal(ruleSummary({ when: { collections: ['Tax'] }, then: { action: 'move', folder: 'Tax/{year}' } }), 'Files, in Tax → put in Tax\\{year}');
  assert.equal(ruleSummary({ when: { kinds: ['videos'], larger_than_mb: 1024 }, then: { action: 'move', to_role: 'media' } }),
    'Videos, over 1024 MB → put on the media drive');
});

test('dangerous rules are the broad Recycle Bin ones', () => {
  assert.ok(isDangerous({ when: { kinds: ['photos'] }, then: { action: 'recycle' } }));
  assert.ok(!isDangerous({ when: { kinds: ['photos'], older_than_days: 180 }, then: { action: 'recycle' } }));
  assert.ok(!isDangerous({ when: { kinds: ['photos'] }, then: { action: 'keep' } }));
});

test('validateRule', () => {
  assert.match(validateRule({ when: {}, then: { action: 'keep' } }), /at least one/);
  assert.equal(validateRule({ when: { kinds: ['music'] }, then: { action: 'keep' } }), null);
  assert.match(validateRule({ when: { kinds: ['music'] }, then: { action: 'move', folder: '../x' } }), /simple name/);
  assert.match(validateRule({ when: { kinds: ['music'] }, then: { action: 'move', folder: 'C:/x' } }), /simple name/);
  assert.match(validateRule({ when: { older_than_days: -1 }, then: { action: 'keep' } }), /zero or more/);
  assert.match(validateRule({ when: { kinds: ['music'] }, then: { action: 'nuke' } }), /what should happen/);
});

test('confirmText and progress', () => {
  const s = { by_action: { move: { count: 3, bytes: 300 }, recycle: { count: 1, bytes: 50 } } };
  assert.equal(confirmText(s, 2), 'This will move 3 items (300 B) and send 1 item (50 B) to the Recycle Bin. 2 items you unticked will stay. You can undo the moves afterwards.');
  assert.equal(confirmText({ by_action: { move: { count: 0 }, recycle: { count: 0 } } }), '');
  assert.equal(progressPercent({ bytes_done: 50, bytes_total: 200 }), 25);
  assert.equal(progressPercent({ state: 'done', bytes_total: 0 }), 100);
});

test('folder badges and Windows folders text', () => {
  assert.equal(folderBadge({ unit: true, folder_type: 'movie' }), '🎬 Movie');
  assert.equal(folderBadge({ unit: true }), '📁 Folder');
  assert.equal(folderBadge({ unit: false, folder_type: 'movie' }), null);
  const folders = [
    { name: 'Documents', can_move: true, target: 'E:\\My Files\\Documents' },
    { name: 'Downloads', can_move: true, target: 'E:\\My Files\\Downloads' },
    { name: 'Music', can_move: false },
  ];
  assert.equal(windowsFoldersText(folders, ['Documents', 'Downloads', 'Music']),
    'Documents and Downloads will live in E:\\My Files. They keep their names everywhere in Windows, so new files go there instead of C.');
  assert.equal(windowsFoldersText(folders, []), '');
  assert.equal(exampleLayoutPath('TV Shows/{show}'), 'TV Shows\\Breaking Bad');
  assert.match(ruleSummary({ when: { kinds: ['game_installers'] }, then: { action: 'move', to_role: 'games' } }), /^Game installers → put on the games drive$/);
});
