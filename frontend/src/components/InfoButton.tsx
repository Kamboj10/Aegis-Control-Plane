import { useId } from "react";

interface InfoButtonProps {
  description: string;
  label?: string;
  className?: string;
}

/** Small info button with a hover/focus tooltip describing the function. */
export function InfoButton({ description, label = "More information", className = "" }: InfoButtonProps) {
  const tooltipId = useId();

  return (
    <span className={`group relative inline-flex ${className}`}>
      <button
        type="button"
        aria-label={label}
        aria-describedby={tooltipId}
        title={description}
        className="grid h-4 w-4 shrink-0 place-items-center rounded-full border border-stroke bg-abyss/60 text-[9px] font-serif italic leading-none text-muted transition-colors hover:border-signal/40 hover:text-signal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal/40"
      >
        <span aria-hidden="true">i</span>
      </button>
      <span
        id={tooltipId}
        role="tooltip"
        className="invisible pointer-events-none absolute bottom-full left-1/2 z-30 mb-2 w-max max-w-[16rem] -translate-x-1/2 rounded-lg border border-stroke bg-panel px-2.5 py-1.5 text-left text-[11px] leading-relaxed text-muted opacity-0 shadow-panel transition-opacity group-hover:visible group-hover:opacity-100 group-focus-within:visible group-focus-within:opacity-100"
      >
        {description}
      </span>
    </span>
  );
}
