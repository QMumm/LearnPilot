import { Check } from "lucide-react";
import type { ReactNode } from "react";

import type { Question, QuestionDetail } from "../api/types";
import { blankCount, correctKeys, selectedKeys, studentAnswerText } from "../lib/answers";
import { cn, difficultyDots, formatNumber } from "../lib/utils";
import { Badge } from "./ui";

export function QuestionStem({ text, className }: { text: string; className?: string }) {
  const blocks = (text ?? "").split(/\n+/).filter(Boolean);
  return (
    <div className={cn("space-y-2 font-serif-cn text-[16.5px] leading-[1.85] text-ink", className)}>
      {blocks.map((block, index) => (
        <p key={index} className="whitespace-pre-wrap">
          {block}
        </p>
      ))}
    </div>
  );
}

export function DifficultyDots({ value }: { value: number }) {
  const dots = difficultyDots(value);
  return (
    <span className="inline-flex items-center gap-[3px]" title={`难度 ${dots}/5`} aria-label={`难度 ${dots}/5`}>
      {Array.from({ length: 5 }).map((_, index) => (
        <span
          key={index}
          className={cn(
            "h-1.5 w-1.5 rounded-full",
            index < dots ? "bg-ink-soft" : "bg-line",
          )}
        />
      ))}
    </span>
  );
}

interface OptionListProps {
  question: Question;
  value: Record<string, unknown>;
  onChange?: (next: Record<string, unknown>) => void;
  disabled?: boolean;
  correct?: string[];
  showCorrectness?: boolean;
}

export function OptionList({
  question,
  value,
  onChange,
  disabled = false,
  correct = [],
  showCorrectness = false,
}: OptionListProps) {
  const selected = selectedKeys(question, value);
  const multi = question.type === "multiple";

  const toggle = (key: string) => {
    if (disabled || !onChange) return;
    if (multi) {
      const next = selected.includes(key)
        ? selected.filter((item) => item !== key)
        : [...selected, key];
      onChange({ values: next });
    } else {
      onChange({ value: key });
    }
  };

  return (
    <div
      className="mt-4 space-y-2"
      role={multi ? "group" : "radiogroup"}
      aria-label={multi ? "多选题选项" : "单选题选项"}
    >
      {question.options.map((option) => {
        const isSelected = selected.includes(option.key);
        const isCorrect = showCorrectness && correct.includes(option.key);
        const isWrongPick = showCorrectness && isSelected && !correct.includes(option.key);

        return (
          <button
            key={option.key}
            type="button"
            role={multi ? "checkbox" : "radio"}
            aria-checked={isSelected}
            disabled={disabled}
            onClick={() => toggle(option.key)}
            className={cn(
              "group flex w-full items-start gap-3 rounded-md border px-3.5 py-3 text-left transition-colors",
              "disabled:cursor-default",
              !showCorrectness && isSelected
                ? "border-ink bg-ink/[0.035]"
                : "border-line bg-paper-soft",
              !showCorrectness && !disabled && !isSelected && "hover:border-line-strong hover:bg-paper-deep/40",
              isCorrect && "border-jade/60 bg-jade-soft/70",
              isWrongPick && "border-danger/50 bg-danger-soft/60",
            )}
          >
            <span
              className={cn(
                "mt-0.5 flex h-[22px] w-[22px] shrink-0 items-center justify-center border text-[12px] font-medium",
                multi ? "rounded-[5px]" : "rounded-full",
                isCorrect
                  ? "border-jade bg-jade text-white"
                  : isWrongPick
                    ? "border-danger bg-danger text-white"
                    : isSelected
                      ? "border-ink bg-ink text-paper-soft"
                      : "border-line-strong text-ink-soft",
              )}
            >
              {isCorrect ? <Check size={13} strokeWidth={3} /> : option.key}
            </span>
            <span
              className={cn(
                "text-[14px] leading-[1.6]",
                isSelected || isCorrect ? "text-ink" : "text-ink-soft",
              )}
            >
              {option.text}
            </span>
          </button>
        );
      })}
    </div>
  );
}

export function TrueFalseList({
  value,
  onChange,
  disabled,
  correct,
  showCorrectness,
}: {
  value: Record<string, unknown>;
  onChange?: (next: Record<string, unknown>) => void;
  disabled?: boolean;
  correct?: string[];
  showCorrectness?: boolean;
}) {
  const raw = value.value;
  const current = typeof raw === "boolean" ? (raw ? "T" : "F") : typeof raw === "string" ? raw : "";
  const options = [
    { key: "T", label: "正确", hint: "T" },
    { key: "F", label: "错误", hint: "F" },
  ];
  return (
    <div className="mt-4 grid grid-cols-2 gap-2.5" role="radiogroup" aria-label="判断题选项">
      {options.map((option) => {
        const isSelected = current === option.key;
        const isCorrect = Boolean(showCorrectness) && (correct ?? []).includes(option.key);
        const isWrongPick = Boolean(showCorrectness) && isSelected && !(correct ?? []).includes(option.key);
        return (
          <button
            key={option.key}
            type="button"
            role="radio"
            aria-checked={isSelected}
            disabled={disabled}
            onClick={() => onChange?.({ value: option.key === "T" })}
            className={cn(
              "flex items-center justify-center gap-2 rounded-md border px-4 py-3 text-[14.5px] transition-colors",
              !showCorrectness && isSelected
                ? "border-ink bg-ink text-paper-soft"
                : "border-line bg-paper-soft text-ink-soft",
              !showCorrectness && !disabled && !isSelected && "hover:border-line-strong hover:bg-paper-deep/40",
              isCorrect && "border-jade bg-jade-soft text-jade",
              isWrongPick && "border-danger bg-danger-soft text-danger",
            )}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}

export function FillInputs({
  question,
  value,
  onChange,
  disabled,
  answer,
  showCorrectness,
}: {
  question: Question;
  value: Record<string, unknown>;
  onChange?: (next: Record<string, unknown>) => void;
  disabled?: boolean;
  answer?: QuestionDetail["answer"];
  showCorrectness?: boolean;
}) {
  const total = showCorrectness && answer?.blanks && Array.isArray(answer.blanks)
    ? (answer.blanks as string[][]).length
    : blankCount(question);
  const current = Array.isArray(value.blanks) ? (value.blanks as unknown[]).map(String) : [];
  const blanks = Array.from({ length: total }, (_, index) => current[index] ?? "");

  return (
    <div className="mt-4 space-y-2.5">
      {blanks.map((text, index) => {
        const expected = showCorrectness && answer?.blanks && Array.isArray(answer.blanks)
          ? ((answer.blanks as string[][])[index] ?? []).join(" / ")
          : "";
        const matched = Boolean(showCorrectness) && expected
          ? expected.split(" / ").some((candidate) => candidate.trim() === text.trim())
          : false;
        return (
          <label key={index} className="flex flex-wrap items-center gap-2.5">
            <span className="num w-12 shrink-0 text-[12px] text-muted">第 {index + 1} 空</span>
            <input
              value={text}
              disabled={disabled}
              onChange={(event) => {
                const next = [...blanks];
                next[index] = event.target.value;
                onChange?.({ blanks: next });
              }}
              placeholder="填写关键词"
              className={cn(
                "h-10 min-w-0 flex-1 rounded-md border bg-paper-soft px-3 text-sm text-ink",
                "placeholder:text-muted focus:border-ink/40 focus:bg-white focus:outline-none",
                "disabled:bg-paper-deep/60",
                matched ? "border-jade/50 bg-jade-soft/40" : "border-line-strong",
              )}
            />
            {showCorrectness && expected ? (
              <span className={cn("text-[12px]", matched ? "text-jade" : "text-ink-soft")}>
                参考：{expected}
              </span>
            ) : null}
          </label>
        );
      })}
    </div>
  );
}

export function AnswerEditor({
  question,
  value,
  onChange,
  disabled = false,
}: {
  question: Question;
  value: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
  disabled?: boolean;
}) {
  switch (question.type) {
    case "single":
    case "multiple":
      return (
        <OptionList question={question} value={value} onChange={onChange} disabled={disabled} />
      );
    case "truefalse":
      return <TrueFalseList value={value} onChange={onChange} disabled={disabled} />;
    case "fill":
      return (
        <FillInputs question={question} value={value} onChange={onChange} disabled={disabled} />
      );
    default:
      return (
        <div className="mt-4">
          <textarea
            value={typeof value.text === "string" ? value.text : ""}
            disabled={disabled}
            onChange={(event) => onChange({ text: event.target.value })}
            placeholder="按评分要点分条作答，先写结论再写理由。"
            rows={6}
            className="w-full resize-y rounded-md border border-line-strong bg-paper-soft px-3.5 py-3 text-[14px] leading-relaxed text-ink placeholder:text-muted focus:border-ink/40 focus:bg-white focus:outline-none disabled:bg-paper-deep/60"
          />
          <p className="mt-1.5 text-[11.5px] text-muted">
            评分按要点覆盖度计算，建议 3–5 句话，覆盖到关键术语。
          </p>
        </div>
      );
  }
}

export function AnswerFeedback({
  question,
  answer,
}: {
  question: QuestionDetail;
  answer: { response: Record<string, unknown>; is_correct: boolean | null; score: number | null; feedback: Record<string, unknown>; needs_review: boolean; grading_source: string };
}) {
  const feedback = answer.feedback ?? {};
  const hits = Array.isArray(feedback.rubric_hits)
    ? (feedback.rubric_hits as { point: string; hit: boolean; comment?: string }[])
    : [];
  const tag = typeof feedback.error_tag === "string" ? feedback.error_tag : "";
  const correct = correctKeys(question);

  return (
    <div className="mt-5 space-y-4 rounded-md border border-line bg-paper-deep/40 p-4">
      <div className="flex flex-wrap items-center gap-2">
        {answer.needs_review ? (
          <Badge tone="gold">待人工评分</Badge>
        ) : answer.is_correct ? (
          <Badge tone="jade">作答正确</Badge>
        ) : (
          <Badge tone="danger">作答有误</Badge>
        )}
        <span className="num text-[12px] text-muted">
          得分 {answer.score === null ? "—" : formatNumber(answer.score)} / {formatNumber(question.points)}
        </span>
        {answer.grading_source === "fallback" ? (
          <span className="text-[11.5px] text-muted">AI 判分未完成</span>
        ) : null}
        {tag ? <Badge tone="gold">归因：{tag}</Badge> : null}
      </div>

      <div className="grid gap-3 md:grid-cols-2">
        <div>
          <p className="mb-1 text-[11px] uppercase tracking-[0.14em] text-muted">你的作答</p>
          <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-ink-soft">
            {studentAnswerText(question, answer.response)}
          </p>
        </div>
        <div>
          <p className="mb-1 text-[11px] uppercase tracking-[0.14em] text-muted">参考答案</p>
          <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-ink-soft">
            {correct.length > 0 || question.answer ? renderCorrect(question) : "—"}
          </p>
        </div>
      </div>

      {hits.length > 0 ? (
        <div>
          <p className="mb-1.5 text-[11px] uppercase tracking-[0.14em] text-muted">评分要点</p>
          <ul className="space-y-1.5">
            {hits.map((hit, index) => (
              <li key={index} className="flex items-start gap-2 text-[12.5px]">
                <span
                  className={cn(
                    "mt-1 h-1.5 w-1.5 shrink-0 rounded-full",
                    hit.hit ? "bg-jade" : "bg-danger/70",
                  )}
                />
                <span className={hit.hit ? "text-ink-soft" : "text-muted"}>
                  {hit.point}
                  {hit.comment ? <span className="text-muted"> · {hit.comment}</span> : null}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {typeof feedback.comment === "string" && feedback.comment ? (
        <p className="rounded border-l-2 border-ink/30 bg-paper-soft px-3 py-2 text-[12.5px] leading-relaxed text-ink-soft">
          {feedback.comment}
        </p>
      ) : null}

      {question.explanation ? (
        <div>
          <p className="mb-1 text-[11px] uppercase tracking-[0.14em] text-muted">解析</p>
          <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-ink-soft">
            {question.explanation}
          </p>
        </div>
      ) : null}
    </div>
  );
}

function renderCorrect(question: QuestionDetail): string {
  const answer = question.answer ?? {};
  switch (question.type) {
    case "single": {
      const key = String(answer.value ?? "");
      const option = question.options.find((item) => item.key === key);
      return option ? `${key}. ${option.text}` : key;
    }
    case "multiple": {
      const keys = Array.isArray(answer.values) ? answer.values.map(String) : [];
      return keys
        .map((key) => {
          const option = question.options.find((item) => item.key === key);
          return option ? `${key}. ${option.text}` : key;
        })
        .join("\n");
    }
    case "truefalse":
      return answer.value ? "正确" : "错误";
    case "fill": {
      const blanks = Array.isArray(answer.blanks) ? (answer.blanks as string[][]) : [];
      return blanks.map((candidates, index) => `第 ${index + 1} 空：${candidates.join(" / ")}`).join("\n");
    }
    default: {
      const lines: string[] = [];
      if (typeof answer.model_answer === "string" && answer.model_answer) lines.push(answer.model_answer);
      if (Array.isArray(answer.key_points) && answer.key_points.length > 0) {
        lines.push(`要点：${answer.key_points.map(String).join("；")}`);
      }
      return lines.join("\n");
    }
  }
}

export function MetaRow({ children }: { children: ReactNode }) {
  return <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[12px] text-muted">{children}</div>;
}
