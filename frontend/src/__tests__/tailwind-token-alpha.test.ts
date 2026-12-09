import postcss from "postcss";
import tailwindcss from "tailwindcss";
import { describe, expect, it } from "vitest";

import baseConfig from "../../tailwind.config";

// Compile the real config so these assertions cover generated CSS rather than
// the presence of class names in source.
const sample = [
  "border-primary/25",
  "border-primary/20",
  "bg-primary/10",
  "bg-primary/5",
  "border-glass-border/50",
  "text-foreground/60",
  "bg-primary",
  "bg-primary/100",
  "bg-primary/0",
].join(" ");

async function compileTailwind() {
  const config = {
    ...baseConfig,
    content: [{ raw: `<div class="${sample}"></div>` }],
  };
  const result = await postcss([tailwindcss(config)]).process("@tailwind utilities;", { from: undefined });
  return result.css;
}

function declarations(css: string, selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const start = css.search(new RegExp(`${escaped}(?=[\\s,{])`));
  expect(start, `missing rule for ${selector}`).toBeGreaterThanOrEqual(0);
  const open = css.indexOf("{", start);
  const close = css.indexOf("}", open);
  return css.slice(open + 1, close).replace(/\s+/g, "");
}

describe("semantic token opacity modifiers", () => {
  it("compiles slash modifiers into valid alpha colors", async () => {
    const css = await compileTailwind();
    expect(declarations(css, ".border-primary\\/25"))
      .toContain("border-color:color-mix(insrgb,var(--color-primary)25%,transparent)");
    expect(declarations(css, ".border-primary\\/20"))
      .toContain("border-color:color-mix(insrgb,var(--color-primary)20%,transparent)");
    expect(declarations(css, ".bg-primary\\/10"))
      .toContain("background-color:color-mix(insrgb,var(--color-primary)10%,transparent)");
    expect(declarations(css, ".bg-primary\\/5"))
      .toContain("background-color:color-mix(insrgb,var(--color-primary)5%,transparent)");
    expect(declarations(css, ".border-glass-border\\/50"))
      .toContain("border-color:color-mix(insrgb,var(--color-border-default)50%,transparent)");
    expect(declarations(css, ".text-foreground\\/60"))
      .toContain("color:color-mix(insrgb,var(--color-text-primary)60%,transparent)");
  });

  it("keeps the original token without a modifier and at 100%, and goes transparent at 0%", async () => {
    const css = await compileTailwind();
    const plain = declarations(css, ".bg-primary");
    expect(plain).toContain("background-color:var(--color-primary)");
    expect(plain).not.toContain("color-mix");
    expect(declarations(css, ".bg-primary\\/100")).toContain("background-color:var(--color-primary)");
    expect(declarations(css, ".bg-primary\\/0")).toContain("background-color:transparent");
  });
});
