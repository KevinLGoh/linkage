import { useCallback, useState } from "react";
import type { Viewer } from "./viewer";

/**
 * What is chosen inside the page's panels, such as a tab, a sort order or an open section. It lives in the viewer rather
 * than in each component so that undo can put it back. The part of a slot's name before the first dot is its group.
 */
export type Panels = Readonly<Record<string, unknown>>;

export function withoutGroup(panels: Panels, group: string): Panels {
  return Object.fromEntries(Object.entries(panels).filter(([slot]) => !slot.startsWith(`${group}.`)));
}

/**
 * A panel choice, like `useState`, but undo restores it. Setting it makes an undo step unless `step` is false, which is
 * for typing and for changes the page makes by itself. The caller must render whenever the viewer changes.
 */
export function usePanel<T>(viewer: Viewer, slot: string, initial: T | (() => T)) {
  const [first] = useState(initial);
  const value = slot in viewer.panels ? viewer.panels[slot] as T : first;
  const set = useCallback((next: T, step = true) => { if (next !== value) viewer.setPanels({ [slot]: next }, step); }, [viewer, slot, value]);
  return [value, set] as const;
}

type Scroll = [place: string, index: number, top: number][];
const SCROLL_ROOTS = "[data-keep-scroll]";
const scrollable = (root: Element) => [root, ...root.querySelectorAll("*")];

/** How far each part of the panels is scrolled. Parts are found again by their order, which the restored view repeats. */
export function readScroll(): Scroll {
  return [...document.querySelectorAll(SCROLL_ROOTS)].flatMap((root) => scrollable(root).flatMap((element, index): Scroll =>
    element.scrollTop > 0 ? [[root.getAttribute("data-keep-scroll")!, index, element.scrollTop]] : []));
}

export function applyScroll(scroll: Scroll) {
  const saved = new Map(scroll.map(([place, index, top]) => [`${place}:${index}`, top]));
  for (const root of document.querySelectorAll(SCROLL_ROOTS)) {
    scrollable(root).forEach((element, index) => {
      const top = saved.get(`${root.getAttribute("data-keep-scroll")}:${index}`) ?? 0;
      if (element.scrollTop !== top) element.scrollTop = top;
    });
  }
}
