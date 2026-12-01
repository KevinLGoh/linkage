import { useEffect, type RefObject } from "react";

/** Closes an open `<details>` popover outside its visible summary and panel, including transparent element margins. */
export function useCloseOnOutside(details: RefObject<HTMLDetailsElement | null>) {
  useEffect(() => {
    const closeOutside = (event: PointerEvent) => {
      const element = details.current;
      if (!element?.open || !(event.target instanceof Node)) return;
      const summary = element.querySelector(":scope > summary");
      const panel = [...element.children].find((child) => child !== summary);
      if (!summary?.contains(event.target) && !panel?.contains(event.target)) element.open = false;
    };
    document.addEventListener("pointerdown", closeOutside);
    return () => document.removeEventListener("pointerdown", closeOutside);
  }, [details]);
}
