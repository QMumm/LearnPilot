import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { MathText } from "../components/math-text";

describe("mathematical question text", () => {
  it.each(["$x^2$", "$$x^2$$", "\\(x^2\\)", "\\[x^2\\]"])("renders a closed formula with delimiter %s", (text) => {
    const html = renderToString(<MathText text={text} />);
    expect(html).toContain('class="katex"');
    expect(html).toContain("<math");
    expect(html).not.toContain("math-error");
  });

  it.each(["$$x", "\\[x", "\\(x"])("preserves an unclosed leading formula: %s", (text) => {
    const html = renderToString(<MathText text={text} />);
    expect(html).toContain(text);
    expect(html).not.toContain('class="math-formula');
  });

  it("preserves an unclosed double-dollar prefix before a valid inline formula", () => {
    const html = renderToString(<MathText text="$$x 未闭合，再看 $y$。" />);
    expect(html).toContain("$$x 未闭合，再看 ");
    expect(html.match(/class="math-formula"/g)).toHaveLength(1);
    expect(html).toContain('encoding="application/x-tex">y</annotation>');
  });

  it("renders inline and multiline display LaTeX with accessible MathML", () => {
    const html = renderToString(<MathText text={"求 $\\frac{1}{2}$，再计算：\n\\[\nx^2 + \\sqrt{4}\n\\]"} />);
    expect(html).toContain('class="katex"');
    expect(html).toContain("katex-display");
    expect(html).toContain("<math");
  });

  it("escapes arbitrary HTML and marks unsupported expressions visibly", () => {
    const html = renderToString(<MathText text={"<img src=x onerror=alert(1)> $\\unsupported{1}$"} />);
    expect(html).toContain("&lt;img");
    expect(html).not.toContain("<img");
    expect(html).toContain("math-error");
  });

  it("keeps escaped currency as plain text beside a formula", () => {
    const html = renderToString(<MathText text={"费用 \\$5，计算 $x^2$。"} />);
    expect(html).toContain("费用 $5");
    expect(html.match(/class="math-formula"/g)).toHaveLength(1);
  });
});
