import { forwardRef, type SelectHTMLAttributes } from "react";

export type SelectProps = SelectHTMLAttributes<HTMLSelectElement>;

/** Shared native select primitive. */
export const Select = forwardRef<HTMLSelectElement, SelectProps>(({ className = "", ...props }, ref) =>
  <select ref={ref} className={`ui-select ${className}`.trim()} {...props} />);

Select.displayName = "Select";
