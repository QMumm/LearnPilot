import { randomUUID } from "node:crypto";
import { test as base, expect } from "@playwright/test";

const test = base.extend({
  subject: async ({ request, context }, use) => {
    const created = await request.post("/api/subjects", { data: { name: `试卷配置回归-${randomUUID()}` } });
    expect(created.status()).toBe(201);
    const subject = await created.json();
    try {
      const material = await request.post("/api/materials/paste", { data: {
        subject_id: subject.id, title: "函数与数列资料",
        text: "函数是两个非空集合之间满足唯一对应条件的映射。一次函数的图像是一条直线，斜率表示函数值随自变量变化的快慢。二次函数的图像是一条抛物线，对称轴经过顶点。等差数列相邻两项的差是同一个常数，称为公差。等比数列从第二项起每一项与前一项的比是同一个常数，称为公比。概率是描述随机事件发生可能性大小的数值，取值介于零和一之间。",
      } });
      expect(material.status()).toBe(201);
      expect((await material.json()).status).toBe("ready");
      await context.addInitScript((id) => localStorage.setItem("learnpilot.activeSubject", id), subject.id);
      await use(subject);
    } finally {
      expect((await request.delete(`/api/subjects/${subject.id}`)).status()).toBe(204);
    }
  },
});

const edits = [
  { name: "题数", count: 19, points: 5, singleCount: 7, edit: async (page) => {
    await page.getByRole("button", { name: "减少单选题", exact: true }).click();
  } },
  { name: "分值", count: 20, points: 4, singleCount: 8, edit: async (page) => {
    const singleRow = page.locator("div.divide-y > div").filter({ has: page.getByText("单选题", { exact: true }) });
    await singleRow.getByRole("spinbutton").fill("4");
  } },
  { name: "题型", count: 12, points: null, singleCount: 0, edit: async (page) => {
    const singleRow = page.locator("div.divide-y > div").filter({ has: page.getByText("单选题", { exact: true }) });
    await singleRow.getByRole("button", { pressed: true }).click();
  } },
];

for (const edit of edits) {
  test(`高考模板手改${edit.name}后，确认配置与服务端采用的配置一致`, async ({ page, subject }) => {
    await page.goto("/exams/new");
    await page.getByRole("button", { name: "下一步", exact: true }).click();
    await page.getByRole("radio", { name: "高考数学（新高考）", exact: true }).click();
    await edit.edit(page);
    await page.getByRole("button", { name: "下一步", exact: true }).click();
    await expect(page.getByText("题量", { exact: true }).first().locator("..").getByText(String(edit.count), { exact: true })).toBeVisible();

    const created = page.waitForResponse((response) => response.request().method() === "POST"
      && new URL(response.url()).pathname === "/api/exams");
    await page.getByRole("button", { name: "开始生成", exact: true }).click();
    const response = await created;
    expect(response.status()).toBe(201);
    const submitted = response.request().postDataJSON();
    const exam = await response.json();
    expect(submitted.subject_id).toBe(subject.id);
    expect(submitted.exam_preset).toBe("custom");
    expect(exam.config.exam_preset).toBe("custom");
    expect(exam.config.specs.reduce((sum, spec) => sum + spec.count, 0)).toBe(edit.count);
    const single = exam.config.specs.find((spec) => spec.type === "single");
    if (edit.singleCount) {
      expect(single).toMatchObject({ count: edit.singleCount, points: edit.points });
    } else {
      expect(single).toBeUndefined();
    }
    expect(exam.config.specs).toEqual(submitted.specs.map((spec) => ({ ...spec, difficulty: null })));
  });
}
