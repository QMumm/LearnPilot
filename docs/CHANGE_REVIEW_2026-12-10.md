# 优化成果复核与补充修复（2026-12-10）

对照用户提供的优化记录与当前工作区，确认并修复以下 7 类遗漏。保留此前所有未提交成果。本轮新增 8 项后端回归与 1 项浏览器回归，均先复现失败，再验证修复后通过。

| 问题及实际影响 | 修复位置与行为 |
| --- | --- |
| P1：中转服务返回含非法端口或畸形 IPv6 的 URL 时，脱敏函数解析失败会返回原文，暴露 URL 内的账号密码和查询凭据。 | [deepseek.py](../backend/app/services/llm/deepseek.py)：解析失败统一替换该 URL，保留其他可读错误信息；使用内存 HTTP transport 验证真实 Provider 错误链路。 |
| P1：JSON 尾逗号修复采用全局替换，字符串内的 `,}`、`,]` 也被删改，悄悄改变模型反馈、答案或公式。 | [service.py](../backend/app/services/llm/service.py)：匹配并保留完整字符串及转义，仅修复字符串外的尾逗号。 |
| P1：DOCX 先读取全部段落，再读取全部表格，导致表格被移到文末且归属最后一个章节。 | [docx.py](../backend/app/parsers/docx.py)：按正文中的段落与表格顺序遍历，表格采用当前位置的章节；保留合并单元格去重。 |
| P1：不同章节含有相同正文时，全局去重删除后一个章节的内容，造成原文与知识点覆盖缺失。 | [common.py](../backend/app/parsers/common.py)：按章节与正文共同去重，保留跨章节重复内容。 |
| P2：切分阶段将不足 160 字的新章节并入前一章节，丢失新章节标题并混淆检索关联。 | [ingest.py](../backend/app/services/ingest.py)：仅在章节相同时合并短段落，并保留原大小限制。 |
| P1：XLSX 过滤所有空单元格，稀疏题库中的选项与答案向左错位。 | [xlsx.py](../backend/app/parsers/xlsx.py)：保留行首和行内空列，仅裁去行尾空列。 |
| P1：保存复习计划时继续编辑，较慢的旧保存响应会回填并覆盖新输入，且错误清除草稿状态。 | [review-settings.tsx](../frontend/src/components/review-settings.tsx)：提交记录草稿版本，响应仅确认对应版本；保留后续输入，并提示新的修改尚未保存。 |

后端新增回归位于 [test_audit_data_integrity.py](../backend/tests/test_audit_data_integrity.py)，覆盖 DOCX 顺序与章节、重复正文、短段切分、XLSX 空列、JSON 字符串及转义、两类畸形 URL。浏览器新增回归位于 [review-settings.pw.mjs](../frontend/e2e/review-settings.pw.mjs)，模拟延迟 PUT、等待期间继续输入、返回后保留草稿及再次保存。

## 验证

| 检查 | 本轮结果 |
| --- | --- |
| 后端完整 pytest | **560 passed**，含新增 8 项；原有 552 项基线也已独立通过 |
| 备份、质量与 PDF 脚本 unittest | **42 tests OK** |
| 前端 Vitest | **78 passed** |
| TypeScript 与生产构建 | 通过 |
| Playwright 全量 E2E | **37 passed**，使用本机 Edge，含新增 1 项 |
| `git diff --check` | 通过 |

后端命令：在 `backend` 运行 `.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider --basetemp=../logs/pytest-review-20261210-complete`。重跑时为 `--basetemp` 选择新的独立目录；当前账户无法使用系统原有 pytest 临时目录，因此不能将默认命令的临时目录权限报错误计为业务失败。

脚本命令：根目录运行 `backend/.venv/Scripts/python.exe -m unittest discover -s scripts -p 'test_*.py' -q`。前端命令：`npm run typecheck`、`npm test`、`npm run build`，设置 `E2E_BROWSER_CHANNEL=msedge` 后运行 `npm run test:e2e`。

## 使用影响与待验收项

解析修复适用于新导入或重新解析的资料。历史解析结果不会自动重写；需要更新其顺序、章节与空列信息时，应在资料页重新解析。本轮测试使用隔离数据库、合成文件及离线或受控模型，没有对用户学习数据执行重解析。

真实在线模型的命题、评分与复习语义质量，以及真实复杂数学资料的排版，仍需专门验收。本轮未调用真实付费模型或进行逐页视觉审计。现有 Starlette/httpx 测试客户端弃用提示仍保留，未影响本轮测试。
