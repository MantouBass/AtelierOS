import type { Config } from "tailwindcss";

type OpacityOptions = { opacityValue?: string | number };

function alphaPercent(value: string | number): string {
  const raw = String(value).trim();
  if (raw.endsWith("%")) return raw;
  const numeric = Number(raw);
  return Number.isFinite(numeric) ? `${Number((numeric * 100).toFixed(4))}%` : `calc(${raw} * 100%)`;
}

// Tailwind 3 cannot append alpha to a bare CSS variable. Function colors get
// the slash modifier, so emit color-mix only when one is present and keep the
// original var() for an unmodified utility.
function tokenColor(variable: string) {
  return (options?: OpacityOptions): string => {
    const opacity = options?.opacityValue;
    // withAlphaVariable passes var(--tw-*-opacity, 1) when no modifier is set.
    if (opacity == null || opacity === "" || String(opacity).startsWith("var(--tw-")) return `var(${variable})`;
    const percent = alphaPercent(opacity);
    if (percent === "0%") return "transparent";
    if (percent === "100%") return `var(${variable})`;
    // color-mix: Chromium 111+, Safari 16.2+, Firefox 113+.
    return `color-mix(in srgb, var(${variable}) ${percent}, transparent)`;
  };
}

const colors = {
  background: tokenColor("--color-bg-base"),
  foreground: tokenColor("--color-text-primary"),
  surface: tokenColor("--color-bg-surface"),
  elevated: tokenColor("--color-bg-elevated"),
  "input-bg": tokenColor("--color-bg-input"),
  "hover-bg": tokenColor("--color-bg-hover"),
  glass: tokenColor("--color-glass"),
  "glass-border": tokenColor("--color-border-default"),
  border: tokenColor("--color-border-default"),
  "border-subtle": tokenColor("--color-border-subtle"),
  "text-secondary": tokenColor("--color-text-secondary"),
  "text-muted": tokenColor("--color-text-muted"),
  overlay: tokenColor("--color-overlay"),
  "surface-inset": tokenColor("--color-bg-inset"),
  primary: tokenColor("--color-primary"),
  "primary-hover": tokenColor("--color-primary-hover"),
  secondary: tokenColor("--color-primary-hover"),
  accent: tokenColor("--color-accent"),
  "accent-hover": tokenColor("--color-accent-hover"),
  "on-accent": tokenColor("--color-on-accent"),
  // Storyboard R2V workbench status semantic tokens. Replaces
  // 30+ scattered amber/emerald/red/blue arbitrary tints. Each
  // status carries -fg / -border / -bg variants; starred also
  // has -solid for chip backgrounds. Defined in globals.css per
  // theme.
  "status-pending-fg": tokenColor("--color-status-pending-fg"),
  "status-pending-border": tokenColor("--color-status-pending-border"),
  "status-pending-bg": tokenColor("--color-status-pending-bg"),
  "status-processing-fg": tokenColor("--color-status-processing-fg"),
  "status-processing-border": tokenColor("--color-status-processing-border"),
  "status-processing-bg": tokenColor("--color-status-processing-bg"),
  "status-completed-fg": tokenColor("--color-status-completed-fg"),
  "status-completed-border": tokenColor("--color-status-completed-border"),
  "status-completed-bg": tokenColor("--color-status-completed-bg"),
  "status-failed-fg": tokenColor("--color-status-failed-fg"),
  "status-failed-border": tokenColor("--color-status-failed-border"),
  "status-failed-bg": tokenColor("--color-status-failed-bg"),
  "status-starred-fg": tokenColor("--color-status-starred-fg"),
  "status-starred-border": tokenColor("--color-status-starred-border"),
  "status-starred-bg": tokenColor("--color-status-starred-bg"),
  "status-starred-solid": tokenColor("--color-status-starred-solid"),
  "on-warm": tokenColor("--color-on-warm"),
  // Tailwind types colours as strings; function colours are supported at
  // runtime and are what makes the /opacity modifiers compile.
} as unknown as Record<string, string>;

const config: Config = {
  darkMode: 'class',
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors,
      fontFamily: {
        sans: ["var(--font-inter)", "sans-serif"],
        mono: ["var(--font-jetbrains-mono)", "monospace"],
        display: ["var(--font-display)", "var(--font-space-grotesk)", "sans-serif"],
      },
      fontSize: {
        // 3-tier type scale for the Storyboard R2V workbench (and
        // anything else that needs a coherent product hierarchy).
        // - chrome: terminal-aesthetic JetBrains Mono uppercase
        //   tracking, used by section headers, status badges, metadata.
        //   Two sizes (sm/base) so dense rows can compress without
        //   inventing more arbitrary [9px]/[9.5px] values.
        // - body: Inter regular for input values, current selections,
        //   inline meta. The "you can read this" tier.
        // - display: Space Grotesk semibold for primary CTAs and
        //   focal headings. Reserved.
        "chrome-sm":  ["0.625rem", { lineHeight: "1.4", letterSpacing: "0.18em" }],
        "chrome":     ["0.6875rem", { lineHeight: "1.4", letterSpacing: "0.18em" }],
        "body-sm":    ["0.75rem", { lineHeight: "1.45" }],
        "body":       ["0.8125rem", { lineHeight: "1.5" }],
        "display-sm": ["0.875rem", { lineHeight: "1.3", letterSpacing: "-0.005em" }],
        "display":    ["1rem", { lineHeight: "1.25", letterSpacing: "-0.01em" }],
      },
      transitionTimingFunction: {
        // Ease-out-quart everywhere per impeccable shared laws:
        // exponential ease-out, no bounce, no elastic.
        "out-quart": "cubic-bezier(0.22, 1, 0.36, 1)",
        "out-expo":  "cubic-bezier(0.16, 1, 0.3, 1)",
      },
      transitionDuration: {
        // 3 motion tokens. fast = state feedback (hover, focus,
        // toggle), base = enter/exit (panel mount, modal open),
        // slow = orchestrated reveals.
        "fast": "150ms",
        "base": "250ms",
        "slow": "400ms",
      },
      keyframes: {
        shimmer: {
          "0%": { backgroundPosition: "200% 0" },
          "100%": { backgroundPosition: "-200% 0" },
        },
      },
      animation: {
        shimmer: "shimmer 2s infinite linear",
      },
      backgroundImage: {
        "gradient-radial": "radial-gradient(var(--tw-gradient-stops))",
        "gradient-conic":
          "conic-gradient(from 180deg at 50% 50%, var(--tw-gradient-stops))",
      },
    },
  },
  plugins: [],
};
export default config;
