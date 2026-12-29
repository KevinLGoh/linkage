import { useEffect, type RefObject } from "react";

/** Keeps a press, and the click it ends in, from reaching what is under it. */
function swallowTap(press: PointerEvent) {
  press.stopPropagation();
  const swallow = (click: MouseEvent) => { click.preventDefault(); click.stopPropagation(); };
  document.addEventListener("click", swallow, { capture: true, once: true });
  // A press that turns into a scroll has no click, so the next press ends the wait.
  document.addEventListener("pointerdown", () => document.removeEventListener("click", swallow, true), { capture: true, once: true });
}

/**
 * Closes an open `<details>` popover outside its visible summary and panel, including transparent element margins. Clicks
 * on elements that match `except` leave it open. A touch on the graph or what covers it only closes the popover.
 */
export function useCloseOnOutside(details: RefObject<HTMLDetailsElement | null>, except?: string) {
  useEffect(() => {
    const closeOutside = (event: PointerEvent) => {
      const element = details.current;
      if (!element?.open || !(event.target instanceof Node)) return;
      if (except && event.target instanceof Element && event.target.closest(except)) return;
      const summary = element.querySelector(":scope > summary");
      const panel = [...element.children].find((child) => child !== summary);
      if (summary?.contains(event.target) || panel?.contains(event.target)) return;
      element.open = false;
      if (event.pointerType !== "mouse" && event.target instanceof Element && event.target.closest(".graph-stage")) swallowTap(event);
    };
    // Capture, so the graph has not yet seen the press.
    document.addEventListener("pointerdown", closeOutside, true);
    return () => document.removeEventListener("pointerdown", closeOutside, true);
  }, [details, except]);
}
