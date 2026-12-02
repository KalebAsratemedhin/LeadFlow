import { cx } from "./ui";

/** Two lead streams merging into one forward arrow. Same drawing as src/app/icon.svg. */
export function LogoMark({ className }: { className?: string }) {
  return (
    <div
      className={cx(
        "grid size-8 shrink-0 place-items-center rounded-lg bg-gradient-to-br from-indigo-500 to-violet-600 shadow-sm",
        className,
      )}
    >
      <svg viewBox="0 0 24 24" fill="none" className="size-5 text-white" aria-hidden="true">
        <path
          d="M4 6.5c5 0 6.5 5.5 11 5.5M4 17.5c5 0 6.5-5.5 11-5.5"
          stroke="currentColor"
          strokeWidth="2.2"
          strokeLinecap="round"
        />
        <path
          d="m14.5 8.5 4 3.5-4 3.5"
          stroke="currentColor"
          strokeWidth="2.2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <circle cx="4" cy="6.5" r="1.6" fill="currentColor" />
        <circle cx="4" cy="17.5" r="1.6" fill="currentColor" />
      </svg>
    </div>
  );
}

export function Logo({ subtitle }: { subtitle?: string }) {
  return (
    <div className="flex items-center gap-2.5">
      <LogoMark />
      <div className="leading-tight">
        <p className="text-sm font-semibold tracking-tight text-white">
          Lead<span className="text-indigo-300">Flow</span>
        </p>
        {subtitle && <p className="text-xs text-zinc-500">{subtitle}</p>}
      </div>
    </div>
  );
}
