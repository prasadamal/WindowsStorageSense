// Bounded preview of RFC 4180 CSV, or tab-delimited text. Never executes formulas.
export function parseDelimited(source, delimiter = ',', { rows = 501, columns = 80 } = {}) {
  const table = [];
  let row = [], field = '', quoted = false, rowClipped = false, clipped = false;
  function pushField() {
    if (row.length < columns) row.push(field); else rowClipped = true;
    field = '';
  }
  function pushRow() {
    pushField();
    table.push(row);
    clipped ||= rowClipped;
    row = [];
    rowClipped = false;
  }
  for (let i = 0; i < source.length; i++) {
    const c = source[i];
    if (c === '"') {
      if (quoted && source[i + 1] === '"') { field += '"'; i++; }
      else if (quoted || !field) quoted = !quoted;
      else field += c;
    } else if (!quoted && c === delimiter) {
      pushField();
    } else if (!quoted && (c === '\r' || c === '\n')) {
      pushRow();
      if (c === '\r' && source[i + 1] === '\n') i++;
      if (table.length >= rows) return { table, clipped: clipped || i + 1 < source.length };
    } else {
      field += c;
    }
  }
  if (row.length || field || (source.length && !table.length)) pushRow();
  return { table, clipped, unclosedQuote: quoted };
}
