import type { InputHTMLAttributes } from "react";

type Props = InputHTMLAttributes<HTMLInputElement> & {
  /** Trailing slot, e.g. an inline action button. */
  trailing?: React.ReactNode;
};

export function Input({ className = "", trailing, ...rest }: Props) {
  return (
    <div className="relative flex items-center">
      <input
        className={
          "h-10 w-full rounded-md border border-border-base bg-surface px-3 text-sm " +
          "text-foreground placeholder:text-muted/80 outline-none " +
          "focus:border-accent focus:ring-2 focus:ring-ring/25 " +
          "disabled:opacity-60 " +
          (trailing ? "pr-11" : "") +
          ` ${className}`
        }
        {...rest}
      />
      {trailing ? (
        <div className="absolute right-1.5 flex items-center">{trailing}</div>
      ) : null}
    </div>
  );
}
