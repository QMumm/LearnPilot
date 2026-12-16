# 当前改动复核（2026-12-09）

对照用户提供的改动总结、当前工作区差异与实际接口/浏览器行为检查，确认并修复以下 6 项问题。保留原有未提交改动；新增回归均先验证失败，再验证修复后通过。

| 问题与复现结果 | 修正 |
| --- | --- |
| 学习空间重命名弹窗逐字输入 `Renamed subject` 只留下 `R`。内联关闭回调随输入变化，触发 Modal 重复聚焦容器。 | [ui.tsx](../frontend/src/components/ui.tsx)：将打开时的聚焦、滚动锁与 Escape 监听拆开；父表单更新不再夺走输入焦点。 |
| 主观题尚未判分时，报告内部反馈仍显示红色“作答有误”。 | [question.tsx](../frontend/src/components/question.tsx)：显式识别空分数或空正确性状态，显示“待评分”。 |
| 报告轮询显示判分完成后，侧栏到期错题数仍保持提交前的值。 | [queries.ts](../frontend/src/api/queries.ts)：观察到判分结束后刷新统计、错题、诊断与试卷/作答缓存。 |
| 100 分试卷仅得 1 分时，离线诊断声称“正确率 100%”和“整体掌握扎实”。 | [mock.py](../backend/app/services/llm/mock.py)：按调用方固定的 0–100 百分比单位换算，移除按数值大小猜测单位的分支。 |
| 训练模型返回格式错误的答案时，创建响应、列表、详情与重试后的详情返回含参考答案的校验信息。 | [serializers.py](../backend/app/serializers.py)：训练输出复用已有公开错误过滤器；数据库与模型调用日志保留完整诊断。 |
| 按知识点名称搜索错题时，仅采用前 20 个匹配知识点；第 25 个知识点关联的错题实际返回 0 条。 | [review.py](../backend/app/services/review.py)：改为关联存在性查询，覆盖所有匹配知识点并保持空间隔离及分页。 |

回归位置：

- [后端百分比接口回归](../backend/tests/test_audit_followup.py)：1%、40%、99% 的真实提交与诊断链路。
- [训练错误输出回归](../backend/tests/test_generation_error_privacy.py)：实际模型返回值经过 Pydantic 校验失败，检查公开响应不包含参考答案，内部诊断仍可用。
- [知识点检索回归](../backend/tests/test_reviews.py)：超过 20 个匹配项，分别覆盖指定空间与全局查询。
- [前端反馈组件回归](../frontend/src/__tests__/reviews.test.tsx)及[浏览器交互回归](../frontend/e2e/audit-interactions.pw.mjs)：待评分标签、逐键输入焦点、异步判分后的角标刷新。

本次验证：后端 **538 passed**；前端 **77 passed**；Edge 浏览器 E2E **33 passed**；备份、质量与 PDF 脚本 **42 tests OK**；TypeScript 检查、生产构建与差异空白检查通过。后端测试使用项目内独立临时目录，避开当前运行账户对默认 pytest 临时目录的权限限制；浏览器使用已安装的 Edge。

关键命令：后端目录运行 `.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider --basetemp=../logs/pytest-audit-20261209-complete`；前端目录运行 `npm run typecheck`、`npm test`、`npm run build`，设置 `E2E_BROWSER_CHANNEL=msedge` 后运行 `npm run test:e2e`；根目录运行 `backend/.venv/Scripts/python.exe -m unittest discover -s scripts -p 'test_*.py' -q`。复跑后端全量测试时应为 `--basetemp` 选择新的独立目录。

原总结有一处事实误述：Git 基线中的占位符正则是 `[a-z_0-9]+`，已经包含下划线；找不到变量时也保留原占位符，而非静默丢弃。实际成立的修复是系统提示词段原先没有参与变量替换，`render_parts()` 现在同时渲染系统与用户段。现有“下划线变量被全部静默丢弃”的 P0 描述缺乏代码依据。

以上验证使用隔离数据及离线/受控模型，未进行真实在线模型语义质量验收，也未重新逐页执行视觉截图审计。
