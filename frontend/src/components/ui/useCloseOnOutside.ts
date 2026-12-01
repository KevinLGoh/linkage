import { useEffect, type RefObject } from "react";

/** Closes an open `<details>` popover when the pointer goes down anywhere outside it, as menus usually do. */
export function useCloseOnOutside(details: RefObject<HTMLDetailsElement | null>) {
  useEffect(() => {
    const closeOutside = (event: PointerEvent) => {
      const element = details.current;
      if (element?.open && event.target instanceof Node && !element.contains(event.target)) element.open = false;
    };
    document.addEventListener("pointerdown", closeOutside);
    return () => document.removeEventListener("pointerdown", closeOutside);
  }, [details]);
}
