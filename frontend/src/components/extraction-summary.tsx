import { CircleAlert, CircleCheck } from "lucide-react";

import type { ExtractionReport } from "../api/types";
import { cn } from "../lib/utils";
import { Card } from "./ui";

export function ExtractionSummary({ report }: { report: ExtractionReport }) {
  const needsRetry = report.status !== "complete";
  const Icon = needsRetry ? CircleAlert : CircleCheck;
  const title = report.status === "partial"
    ? "部分 AI 抽取未完成，已尝试本地关键词补充"
    : report.status === "fallback"
      ? "AI 抽取未完成，已尝试本地关键词整理"
      : "知识点抽取完成";

  return (
    <Card className={cn("p-4", needsRetry && "border-gold/30 bg-gold-soft/40")}>
      <section aria-label="知识点抽取结果" className="space-y-2 text-[12.5px] leading-relaxed text-ink-soft">
        <h2 className="flex items-start gap-2 text-[13px] font-medium text-ink">
          <Icon size={16} className={cn("mt-0.5 shrink-0", needsRetry ? "text-gold" : "text-jade")} />
          {title}
        </h2>
        <p>
          AI 已处理 {report.ai_processed_chunks}/{report.total_chunks} 段原文
          {report.fallback_processed_chunks > 0 ? `，本地关键词补充已处理 ${report.fallback_processed_chunks} 段` : ""}。
        </p>
        <p>
          已保留 {report.knowledge_point_count} 个知识点，关联 {report.linked_chunks}/{report.total_chunks} 段原文。
          关联范围仅表示知识点引用的原文，不代表全部知识点均已识别。
        </p>
        {report.omitted_knowledge_point_count > 0 ? (
          <p className="text-gold">
            另有 {report.omitted_knowledge_point_count} 个知识点因数量上限未保留。可按章节拆分资料后重新导入。
          </p>
        ) : null}
        {needsRetry ? (
          <p className="text-muted">原文仍可用于出卷；检查 AI 连接后，可点击「重新解析」重试抽取。</p>
        ) : null}
      </section>
    </Card>
  );
}
