"use client";

import type { ReactNode } from "react";

/* ── Form row (Line B `.field` — stacked: label/hint on top, control below) ─ */
export function FormRow({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <div className="mb-6 last:mb-0">
      <div className="mb-2.5">
        <div className="text-[0.875rem] font-semibold text-foreground leading-snug">{label}</div>
        {hint && <div className="text-[0.75rem] text-text-muted mt-1 leading-relaxed">{hint}</div>}
      </div>
      <div className="atelier-field min-w-0">{children}</div>
    </div>
  );
}

/* ── Toggle switch (Line A `.toggle`) ───────────────────────────── */
export function Toggle({
  checked,
  onChange,
  label,
  sub,
  ariaLabel,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  label: string;
  sub?: string;
  ariaLabel?: string;
}) {
  return (
    <div className="flex items-center gap-3.5">
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={ariaLabel ?? label}
        onClick={() => onChange(!checked)}
        className={`relative w-[42px] h-6 rounded-full border flex-shrink-0 transition-colors ${
          checked ? "bg-primary/25 border-primary" : "bg-input-bg border-glass-border"
        }`}
      >
        <span
          className={`absolute top-0.5 h-[18px] w-[18px] rounded-full transition-all ${
            checked ? "left-[21px] bg-primary" : "left-0.5 bg-text-muted"
          }`}
        />
      </button>
      <div className="flex-1">
        <div className="text-[0.9375rem] font-semibold text-foreground">{label}</div>
        {sub && <div className="text-[0.75rem] text-text-muted mt-1 leading-relaxed">{sub}</div>}
      </div>
    </div>
  );
}

/* ── Provider mode segmented buttons ────────────────────────────── */
export function ModeSegment({
  value,
  onChange,
  options,
}: {
  value: string;
  onChange: (v: string) => void;
  options: { id: string; label: string }[];
}) {
  return (
    <div className="inline-flex gap-1.5 flex-wrap">
      {options.map((o) => {
        const active = value === o.id;
        return (
          <button
            key={o.id}
            type="button"
            onClick={() => onChange(o.id)}
            aria-pressed={active}
            className={`px-3 py-1.5 text-xs rounded-md border font-medium transition-colors ${
              active
                ? "bg-primary text-on-accent border-primary"
                : "border-glass-border bg-surface text-text-secondary hover:text-foreground"
            }`}
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}
