import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseDelimited } from './csv.mjs';

test('CSV quotes, multiline fields, CRLF, and empty columns', () => {
  assert.deepEqual(parseDelimited('a,b,c\r\n"a,b","a""b","a\nb"\r\n,,\r\n').table,
    [['a','b','c'], ['a,b','a"b','a\nb'], ['','','']]);
});
test('TSV and preview limits', () => {
  const out = parseDelimited('a\tb\tc\nsecond\nthird', '\t', { rows: 2, columns: 2 });
  assert.deepEqual(out, { table: [['a','b'],['second']], clipped: true });
});
test('unclosed quote is surfaced without rendering executable cells', () => {
  const out = parseDelimited('=NOW(),"partial');
  assert.equal(out.unclosedQuote, true);
  assert.deepEqual(out.table, [['=NOW()', 'partial']]);
});
