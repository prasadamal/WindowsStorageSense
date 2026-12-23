/**
 * The list of items in the file browser, drawn a screenful at a time.
 *
 * Only the rows (or picture tiles) on screen, plus a few either side, exist in
 * the page. Empty space of the right height stands in for the rest, so the
 * scroll bar covers the whole folder and any part of it can be reached at once.
 */
import React, { forwardRef, useCallback, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { visibleLines, linePieces, scrollForLine } from './explorerUtils.mjs';

const ROW = 28;          // first guess; the real height is measured
const TILE = 167;        // a picture tile with a two-line name
const TILE_GAP = 8;      // gap-2
const ALL_TILES = 400;   // smaller picture folders are laid out by the browser

const GRID = 'grid grid-cols-[repeat(auto-fill,minmax(128px,1fr))] gap-2 p-1';

function EntryList({ scroller, items, view, header, renderRow, renderTile, pinned = -1, resetKey, onRange }, ref) {
  const grid = view === 'grid';
  const fixed = grid && items.length > ALL_TILES;
  const body = useRef(null);
  const [rowSize, setRowSize] = useState(ROW);
  const [columns, setColumns] = useState(1);
  const [range, setRange] = useState({ start: 0, end: 48 });

  const size = grid ? TILE + TILE_GAP : rowSize;
  const per = grid ? columns : 1;
  const count = Math.ceil(items.length / per);
  const whole = grid && !fixed;

  // Where the first line starts, measured from the top of the scrolled content.
  const lead = useCallback(() => (
    body.current.getBoundingClientRect().top - scroller.current.getBoundingClientRect().top + scroller.current.scrollTop
      + (grid ? 4 : 0)
  ), [scroller, grid]);

  // The real row height and number of columns, read from the page.
  const layout = useCallback(() => {
    if (grid) return { size: TILE + TILE_GAP, per: getComputedStyle(body.current).gridTemplateColumns.split(' ').length };
    const row = body.current.querySelector('[data-path]:not([data-renaming])'); // the name box makes its row taller
    return { size: row?.getBoundingClientRect().height || rowSize, per: 1 };
  }, [grid, rowSize]);

  const measure = useCallback(() => {
    const box = scroller.current;
    if (!box || !body.current) return;
    const real = layout();
    if (grid) setColumns(real.per);
    else setRowSize((old) => (Math.abs(old - real.size) > 0.05 ? real.size : old));
    const next = visibleLines({ offset: box.scrollTop - lead(), viewport: box.clientHeight, size, count });
    setRange((old) => (old.start === next.start && old.end === next.end ? old : next));
  }, [scroller, grid, size, count, lead, layout]);

  // A new folder or a new search starts at the top.
  useLayoutEffect(() => { if (scroller.current) scroller.current.scrollTop = 0; }, [scroller, resetKey]);

  useLayoutEffect(measure, [measure, items]);

  useLayoutEffect(() => {
    const box = scroller.current;
    if (!box) return undefined;
    // Scroll events arrive just before the screen is painted: drawing the new
    // rows right away puts them in the same frame.
    const onScroll = () => flushSync(measure);
    box.addEventListener('scroll', onScroll, { passive: true });
    const resized = new ResizeObserver(measure);
    resized.observe(box);
    return () => { box.removeEventListener('scroll', onScroll); resized.disconnect(); };
  }, [scroller, measure]);

  useImperativeHandle(ref, () => ({
    scrollToIndex(index, block = 'nearest') {
      const box = scroller.current;
      if (index < 0 || !box || !body.current) return;
      if (whole) { body.current.children[index]?.scrollIntoView({ block }); return; }
      const real = layout();
      const cover = grid ? 0 : body.current.parentElement.tHead.getBoundingClientRect().height;
      box.scrollTop = scrollForLine({
        line: Math.floor(index / real.per), scrollTop: box.scrollTop, viewport: box.clientHeight,
        size: real.size, lead: lead(), cover, block,
      });
    },
  }), [scroller, grid, whole, lead, layout]);

  const pieces = useMemo(
    () => linePieces(whole
      ? { start: 0, end: count, count }
      : { ...range, count, pinned: pinned < 0 ? -1 : Math.floor(pinned / per) }),
    [whole, range, count, pinned, per],
  );

  // Tell the page which items are drawn (it asks for their previews).
  const from = whole ? 0 : range.start * per;
  const to = whole ? items.length : Math.min(items.length, range.end * per);
  useLayoutEffect(() => { onRange?.(from, to); }, [onRange, from, to]);

  if (grid) {
    return (
      <div ref={body} className={GRID}>
        {/* One flat list, so a tile keeps its place on the page while the lines around it change. */}
        {pieces.flatMap((piece) => (typeof piece === 'object'
          ? <div key={`gap-${piece.before === count ? 'end' : piece.before === Math.floor(pinned / per) ? 'pin' : 'top'}`}
              aria-hidden="true" style={{ gridColumn: '1 / -1', height: piece.gap * size - TILE_GAP }} />
          : items.slice(piece * per, (piece + 1) * per).map((entry) => renderTile(entry, fixed ? { height: TILE } : undefined))))}
      </div>
    );
  }
  return (
    <table className="w-full text-sm border-collapse table-fixed" aria-rowcount={items.length + 1}>
      {header}
      <tbody ref={body}>
        {pieces.map((piece) => (typeof piece === 'object'
          ? <tr key={`gap-${piece.before === count ? 'end' : piece.before === pinned ? 'pin' : 'top'}`} aria-hidden="true">
              <td colSpan={4} style={{ height: piece.gap * size, padding: 0 }} />
            </tr>
          : renderRow(items[piece], piece)))}
      </tbody>
    </table>
  );
}

export default forwardRef(EntryList);
