import { useEffect, type RefObject } from "react";

/**
 * Closes an open `<details>` popover outside its visible summary and panel, including transparent element margins. Clicks
 * on elements that match `except` leave it open.
 */
export function useCloseOnOutside(details: RefObject<HTMLDetailsElement | null>, except?: string) {
  useEffect(() => {
    const closeOutside = (event: PointerEvent) => {
      const element = details.current;
      if (!element?.open || !(event.target instanceof Node)) return;
      if (except && event.target instanceof Element && event.target.closest(except)) return;
      const summary = element.querySelector(":scope > summary");
      const panel = [...element.children].find((child) => child !== summary);
      if (!summary?.contains(event.target) && !panel?.contains(event.target)) element.open = false;
    };
    document.addEventListener("pointerdown", closeOutside);
    return () => document.removeEventListener("pointerdown", closeOutside);
  }, [details, except]);
}
