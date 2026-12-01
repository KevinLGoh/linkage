import { forwardRef, type InputHTMLAttributes } from "react";

export type InputProps = InputHTMLAttributes<HTMLInputElement>;

/** Shared text input primitive. */
export const Input = forwardRef<HTMLInputElement, InputProps>(({ className = "", ...props }, ref) =>
  <input ref={ref} className={`ui-input ${className}`.trim()} {...props} />);

Input.displayName = "Input";
