/** Long lists in a popup, a popup's worth at a time, so nothing in it scrolls (the kit's Pages
 * does this on a page). How many rows fit is what's left of the window after everything else in
 * the popup, so it changes with the window. */

import { Pager } from '@studioapps/ui';
import type { ComponentChildren, RefObject } from 'preact';
import { useLayoutEffect, useRef, useState } from 'preact/hooks';

const PAGER = 52;

/** How many of `count` rows, each about `row` pixels high, fit: the ones showing plus the room
 * left. Worked out as if there were no page buttons, so showing or hiding them can't change it. */
function useBoxFit(row: number, showing: number, count: number): [RefObject<HTMLDivElement | null>, number] {
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState(8);
  useLayoutEffect(() => {
    const at = box.current!;
    const dialog = at.closest('dialog');
    const pane = at.closest<HTMLElement>('.ui-modal__body');
    if (!dialog || !pane) return;
    const measure = () => {
      if (!at.offsetParent) return; // in a tab that isn't showing
      if (innerWidth <= 760) return setSize(10);
      const tallest = parseFloat(getComputedStyle(dialog).maxHeight) || innerHeight * 0.92;
      const top = pane.getBoundingClientRect().top;
      let bottom = top;
      for (const child of Array.from(pane.children)) bottom = Math.max(bottom, child.getBoundingClientRect().bottom);
      const pager = at.querySelector<HTMLElement>(':scope > .ui-pager');
      const used = bottom - top + pane.scrollTop + parseFloat(getComputedStyle(pane).paddingBottom) - (pager ? pager.offsetHeight + 12 : 0);
      const spare = tallest - dialog.offsetHeight + (pane.clientHeight - used);
      // The rows' real height, once there are some: `row` is only a first guess.
      const rows = Array.from(at.querySelectorAll<HTMLElement>('tbody > tr'));
      const each = rows.length ? rows.reduce((total, r) => total + r.offsetHeight, 0) / rows.length : row;
      const all = showing + Math.floor(spare / each);
      const next = count <= all ? Math.max(count, 3) : Math.max(3, showing + Math.floor((spare - PAGER) / each));
      // Still scrolling (a margin not counted): one fewer for every row it's over by.
      const over = pane.scrollHeight - pane.clientHeight;
      const fits = over > 1 ? Math.max(3, Math.min(next, showing - Math.ceil(over / each))) : next;
      setSize((now) => (now === fits ? now : fits));
    };
    // The box, and everything in it: a message appearing above the list leaves less room.
    const watch = new ResizeObserver(measure);
    const follow = () => {
      watch.disconnect();
      watch.observe(dialog);
      for (const child of Array.from(pane.children)) watch.observe(child);
    };
    const added = new MutationObserver(follow);
    added.observe(pane, { childList: true });
    addEventListener('resize', measure);
    follow();
    measure();
    return () => {
      watch.disconnect();
      added.disconnect();
      removeEventListener('resize', measure);
    };
  }, [row, showing, count]);
  return [box, size];
}

/** `items` a page at a time. With `followNew`, a row added at the end opens its page. */
export function BoxPages<T>({ items, row, followNew = false, children }: {
  items: T[];
  row: number;
  followNew?: boolean;
  children: (shown: T[], first: number) => ComponentChildren;
}) {
  const [page, setPage] = useState(0);
  const [showing, setShowing] = useState(Math.min(items.length, 8));
  const [box, size] = useBoxFit(row, showing, items.length);
  const pages = Math.max(1, Math.ceil(items.length / size));
  const count = useRef(items.length);
  const here = Math.min(page, pages - 1);
  const shown = items.slice(here * size, (here + 1) * size);
  useLayoutEffect(() => {
    // A new line at the end: show its page.
    if (followNew && items.length > count.current) setPage(Math.ceil(items.length / size) - 1);
    count.current = items.length;
  }, [items.length]);
  useLayoutEffect(() => {
    if (page !== here) setPage(here);
  }, [page, here]);
  useLayoutEffect(() => setShowing(shown.length), [shown.length]);
  return (
    <div ref={box}>
      {children(shown, here * size)}
      <Pager page={here} pages={pages} total={items.length} onPage={setPage} />
    </div>
  );
}
