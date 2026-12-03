import { useState } from "react";
import { Icon } from "./icons";

export function CopyButton({ value, label = "Copy", className = "" }: { value: string; label?: string; className?: string }) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // clipboard unavailable; user can select manually
    }
  }

  return (
    <button type="button" onClick={() => void copy()} className={`btn-ghost px-2.5 py-1.5 text-xs ${className}`}>
      {copied ? <Icon.Check width={13} height={13} className="text-lime" /> : <Icon.Copy width={13} height={13} />}
      {copied ? "Copied" : label}
    </button>
  );
}
