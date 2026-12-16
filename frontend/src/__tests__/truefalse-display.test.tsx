import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { Question } from "../api/types";
import { TrueFalseList } from "../components/question";
import { selectedKeys, studentAnswerText } from "../lib/answers";

const question: Question = {
  id: "judgment", exam_id: "exam", ordinal: 1, type: "truefalse",
  stem: "判断命题", options: [], difficulty: 2, points: 3, kp_ids: [],
};

describe("saved true/false response display", () => {
  it.each(["F", "false", "0", "错误", "错", "否", " FALSE ", 0, false])("shows the saved false response %s consistently", (value) => {
    const response = { value };
    expect(studentAnswerText(question, response)).toBe("错误");
    expect(selectedKeys(question, response)).toEqual(["F"]);
    const html = renderToString(<TrueFalseList value={response} disabled />);
    expect(html).toMatch(/aria-checked="true"[^>]*>错误<\/button>/);
  });

  it.each(["T", "true", "1", "正确", "对", "是", " TRUE ", 1, true])("selects the saved true response %s", (value) => {
    expect(selectedKeys(question, { value })).toEqual(["T"]);
    const html = renderToString(<TrueFalseList value={{ value }} disabled />);
    expect(html).toMatch(/aria-checked="true"[^>]*>正确<\/button>/);
  });

  it("keeps blank and invalid responses distinct without selecting a judgment", () => {
    for (const value of [undefined, null, "", "  "]) {
      expect(studentAnswerText(question, { value })).toBe("（未作答）");
      expect(selectedKeys(question, { value })).toEqual([]);
    }
    for (const value of ["unknown", 2, -1, [], {}]) {
      expect(studentAnswerText(question, { value })).toBe("（无效作答）");
      expect(selectedKeys(question, { value })).toEqual([]);
    }
  });
});
