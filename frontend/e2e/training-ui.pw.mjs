import { test, expect } from "@playwright/test";

test("训练记录加载失败显示错误并可重试，不误报为空列表", async ({ page }) => {
  let failing = true;
  await page.route("**/api/training/sessions**", async (route) => {
    if (failing) {
      return route.fulfill({ status: 503, json: { detail: "测试训练记录暂不可用" } });
    }
    return route.fulfill({ json: [] });
  });

  await page.goto("/training");
  await expect(page.getByText("测试训练记录暂不可用", { exact: true })).toBeVisible();
  await expect(page.getByText("还没有训练记录", { exact: true })).toHaveCount(0);

  failing = false;
  await page.getByRole("button", { name: "重试", exact: true }).click();
  await expect(page.getByText("还没有训练记录", { exact: true })).toBeVisible();
});
