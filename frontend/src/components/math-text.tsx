import katex from "katex";
import "katex/dist/katex.min.css";

import { cn } from "../lib/utils";

const MATH = /(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|(?<![\\$])\$(?!\$)(?:\\.|[^$\n])+?(?<!\\)\$)/g;

/** Only KaTeX's generated HTML is inserted; arbitrary source HTML stays text. */
export function MathText({ text, className }: { text: string; className?: string }) {
  return (
    <span className={cn("math-text whitespace-pre-wrap", className)}>
      {(text ?? "").split(MATH).map((part, index) => {
        // Only the captured, fully closed matches are formulas; unmatched delimiters stay text.
        if (index % 2 === 0) return <span key={index}>{part.replace(/\\\$/g, "$")}</span>;
        const display = part.startsWith("$$") || part.startsWith("\\[");
        const expression = part.slice(display || part.startsWith("\\(") ? 2 : 1, display || part.startsWith("\\(") ? -2 : -1);
        try {
          const html = katex.renderToString(expression, {
            displayMode: display, throwOnError: true, strict: "ignore", trust: false,
            maxExpand: 1000, maxSize: 20, output: "htmlAndMathml",
          });
          return <span key={index} className={cn("math-formula", display && "math-display")} dangerouslySetInnerHTML={{ __html: html }} />;
        } catch {
          return <span key={index} className="math-error" title="公式格式有误，请检查 LaTeX 写法">{part}</span>;
        }
      })}
    </span>
  );
}
