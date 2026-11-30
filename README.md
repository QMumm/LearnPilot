# LearnPilot AI

> 把学习资料变成会做的题：导入资料 → AI 出卷 → 在线作答与判分 → 定位薄弱点 → 生成专项训练 → 回写掌握度。

一个可以本地跑起来的 AI 辅助学习平台。前后端 + 数据库完整，**不配置任何 API Key 也能跑通全流程**（内置离线模拟引擎），配置 DeepSeek Key 后即切换为真实模型。

---

## 它解决什么问题

自学最大的痛点不是「找不到资料」，而是：

1. 看完就忘，不知道自己会不会；
2. 做了题，不知道错在哪、下一步练什么；
3. 想针对某个知识点补，却要自己找题、自己找解析。

LearnPilot AI 把这条链路做成闭环：

```
资料导入 → 解析切分 → 抽取知识点
                          ↓
                    依据原文命题 → 在线作答 → 自动判分
                          ↓                        ↓
                    薄弱点画像 ← 逐题归因 ← 知识点统计
                          ↓
                    专项训练（讲解 + 变式题 + 即时反馈）
                          ↓
                    掌握度回写 → 下一轮出卷更有针对性
```

## 功能一览

| 模块 | 能力 |
|---|---|
| 资料库 | PDF / DOCX / PPTX / XLSX / TXT / Markdown / 直接粘贴；后台解析、清洗、按标题切分；AI 抽取知识点并建立「文本块 ↔ 知识点」关联 |
| 出卷 | 三步向导选择资料与知识点、题型配额（单选/多选/判断/填空/简答/计算）、难度倾向、限时、附加要求；AI 依据检索到的原文命题，并校验题面与答案一致性 |
| 作答 | 单题聚焦 + 答题卡、限时倒计时、自动保存、键盘 ← → 切题；主观题与客观题分别作答 |
| 判分 | 客观题即时判定（多选全对才计分、填空按空给分）；主观题 AI 按评分要点给分，失败可手动补分 |
| 报告 | 得分环、正确率、逐题解析、参考答案、评分要点命中情况、知识点得分率、错误类型分布、改进建议 |
| 诊断 | 每个知识点的掌握度（指数移动平均）、趋势、错误归因分布、优先处理清单 |
| 专项训练 | 针对薄弱知识点生成「概念讲解 → 变式题 → 即时反馈」，模式可选重讲解 / 讲练结合 / 重刷题，训练结果回写掌握度并生成小结 |
| 错题本与复习 | 确认失分的题目自动收录，按学习空间、到期状态和关键词筛选；独立重新作答、自动判分、保存复习记录并回写掌握度，连续三次满分后标记掌握 |
| 设置 | Provider（自动 / DeepSeek / 离线）、模型、Base URL、温度、连通性测试；学习空间的增删 |

## 技术栈

- **前端**：React 19 + TypeScript + Vite + Tailwind CSS v4 + React Router + TanStack Query；图表与图形为手写 SVG
- **后端**：FastAPI + SQLAlchemy 2.0 + Pydantic v2 + uvicorn
- **数据库**：SQLite（WAL 模式；`DATABASE_URL` 可切 PostgreSQL）
- **AI**：可插拔 Provider —— `deepseek`（OpenAI 兼容）与 `mock`（离线、确定性）
- **解析**：pdfplumber / python-docx / python-pptx / openpyxl
- **检索**：自研字符 bigram BM25 倒排（中文友好、零外部依赖），不使用向量库

## 快速开始

环境要求：Windows + PowerShell，Python 3.12，Node 18+。

```powershell
# 一条命令启动（首次会自动装依赖，较慢）
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
```

启动后打开 <http://127.0.0.1:5173>。终端会打印实际使用的端口、模型模式与日志目录。

手动启动：

```powershell
# 后端
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000

# 前端（另开一个终端）
cd frontend
npm install
npm run dev
```

Vite 会把 `/api` 代理到 `http://127.0.0.1:8000`；可用 `VITE_API_TARGET` / `VITE_PORT` 覆盖。

> 脚本以 UTF-8 with BOM 保存，以便 Windows PowerShell 5.1 正确解析中文；用 PowerShell 7 运行同样没问题。

## 配置 AI

默认 `LLM_PROVIDER=auto`：**没有 Key 就用离线模拟，有 Key 就用 DeepSeek**，无需改代码。

```powershell
Copy-Item .env.example .env
# 编辑 .env，填入 DEEPSEEK_API_KEY=sk-...
```

也可以启动后在「设置」页里填 Key、换模型、调温度并测试连通性（配置存数据库，优先级高于环境变量）。

`.env` 关键项：

| 变量 | 默认 | 说明 |
|---|---|---|
| `LLM_PROVIDER` | `auto` | `auto` / `deepseek` / `mock` |
| `DEEPSEEK_API_KEY` | 空 | 留空即离线模式 |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | 可换成任意 OpenAI 兼容端点 |
| `DEEPSEEK_MODEL` | `deepseek-chat` | 也可用 `deepseek-reasoner` |
| `DATABASE_URL` | `sqlite:///backend/data/learnpilot.db` | 切换 PostgreSQL 时填写 |
| `UPLOAD_MAX_MB` | `25` | 单文件上限 |
| `WORKER_THREADS` | `2` | 后台任务线程数；`0` 表示同步执行（测试用） |

## 目录结构

```
LearnPilot_AI/
├─ backend/
│  ├─ app/
│  │  ├─ main.py            FastAPI 入口（lifespan 启动任务队列）
│  │  ├─ config.py          配置（env > 默认）
│  │  ├─ db.py              引擎 / 会话 / 初始化
│  │  ├─ models.py          ORM 定义（含独立错题卡与复习记录）
│  │  ├─ schemas.py         API DTO
│  │  ├─ constants.py       状态机、题型、错误归因枚举
│  │  ├─ serializers.py     ORM → API 载荷
│  │  ├─ prompting.py       提示词加载与渲染
│  │  ├─ prompts/*.md       6 个结构化提示词（可编辑）
│  │  ├─ parsers/           五类文档解析器
│  │  ├─ routers/           REST 路由
│  │  └─ services/
│  │     ├─ llm/            Provider 协议、DeepSeek、Mock、修复与校验
│  │     ├─ ingest.py       解析 → 切分 → 知识点
│  │     ├─ retrieval.py    BM25 检索 + 邻块扩充
│  │     ├─ exam_gen.py     命题与题面校验
│  │     ├─ grading.py      判分、掌握度、归因
│  │     ├─ report.py       报告组装
│  │     ├─ analytics.py    诊断与总览
│  │     ├─ training.py     专项训练闭环
│  │     ├─ review.py       错题收录、历史回填与间隔复习
│  │     ├─ jobs.py         DB 支撑的后台任务队列
│  │     └─ settings_service.py
│  ├─ tests/                后端测试（含学习闭环、评分边界与复习回归）
│  └─ requirements.txt
├─ frontend/
│  ├─ src/
│  │  ├─ api/               client / types / TanStack Query hooks
│  │  ├─ components/        UI 基础件、布局、图表、题目视图
│  │  ├─ pages/             资料、考试、诊断、专项训练与错题复习页面
│  │  ├─ lib/               工具函数、答案格式化、学习空间上下文
│  │  └─ styles/index.css   设计令牌（Tailwind v4 @theme）
│  └─ vite.config.ts
├─ scripts/
│  ├─ dev.ps1               一键启动（自动装依赖、探测端口、清理进程）
│  ├─ smoke.ps1             端到端冒烟（真实 HTTP + 临时数据库）
│  ├─ smoke_client.py       冒烟流程脚本
│  ├─ seed_demo.py          生成演示数据（资料、试卷、已完成作答与错题卡）
│  ├─ audit_pages.mjs       无头 Chrome 页面审计（报错、溢出、空白页）
│  ├─ diagnose_layout.mjs   单页版式定位（找出越过视口的元素）
│  └─ cleanup_demo.py       清掉临时作答，打印演示库现状
└─ .env.example
```

## 核心设计

### 1. 结构化输出 + 自愈

每个 AI 任务都有对应的 Pydantic 契约（`services/llm/contracts.py`）：知识点、试卷、主观题评分、诊断、训练计划、训练小结。调用链是：

```
提示词渲染 → Provider 调用 → JSON 提取（去围栏 / 括号配平 / 去尾逗号）
          → Schema 校验 → 失败则带错误信息重试一次 → 仍失败则抛出可降级异常
```

模型输出永远不会直接进入数据库；`ai_calls` 表记录每次调用的 provider、耗时、是否成功与错误摘要，便于排查。

### 2. 命题必须可溯源

出卷前先用 BM25 检索与该组知识点相关的原文片段，把片段作为唯一事实来源放进提示词，并硬性要求：单选恰好 4 项且答案在选项内、多选不得全选、填空空白数与答案组数一致、主观题必须给出评分要点。`_normalise_question` 会重新校验并丢弃不合格题目。

### 3. 离线模拟也是「真」的

MockProvider 不是返回假字符串：它会做关键词抽取、完形挖空、生成干扰项、判断正误改编、按要点覆盖度打分。因此没有 Key 时演示的流程、页面、数据与真实模型完全一致，且**结果确定性可测**（用内容哈希做种子）。

### 4. 掌握度不是平均分

每个知识点的掌握度用指数移动平均（α=0.3）更新：新样本占三成，避免一次超常发挥把弱项「洗白」；趋势保留最近 24 次，用于绘制迷你曲线。归因标签是封闭集合（概念混淆 / 计算失误 / 审题偏差 / 记忆遗忘 / 知识缺口 / 方法不熟），保证统计口径一致。

### 5. 中文检索不用向量库

SQLite 的 `unicode61` 分词对中文按整串聚合、`trigram` 对两字词失效，因此改为字符 bigram + ASCII 词的 BM25。几百到几千个文本块规模下毫秒级返回，且完全可单测。

### 6. 长任务不阻塞请求

解析、命题、判分、训练计划都走 DB 支撑的后台队列（`jobs` 表），前端轮询资源状态；`GET /api/jobs/{id}/events` 另外提供 SSE 进度流。服务重启时会把中断的任务标记为失败；相关资源状态的自动恢复仍待完善。

### 7. 错题复习独立保存

交卷评分后，已确认且未满分的题目自动进入错题本；AI 评分失败或等待人工补分的题目暂不收录。同一道题多次失分只保留一张复习卡，并统计考试失分次数。启动时会自动补入已有考试中的错题，无需清空或重建数据库。人工改分后会重算收录情况；若历史失分均被更正为满分，卡片随之移除。

复习从空白作答开始，可主动展开原答案与解析。满分后先间隔 1 天、再间隔 3 天复习，连续三次满分标记为已掌握；中途失分则重新累计，并安排次日再练。新一次考试再答错会重新激活卡片。复习只更新独立记录和知识点掌握度，不覆盖原考试答案或分数。接口使用复习次数校验，拒绝重复或提前提交；AI 判分失败会保留进度，支持重试。

未交卷时报告不返回参考答案，交卷后答案锁定；已有作答的试卷禁止重新生成，避免覆盖学习记录。需要新题时请新建试卷。

## API 速览

统一前缀 `/api`，交互式文档见 <http://127.0.0.1:8000/docs>。

```
GET    /health                     GET/PUT /settings        POST /settings/test
GET/POST /subjects                 DELETE /subjects/{id}    GET /subjects/{id}/knowledge-points
GET/POST /materials                POST /materials/paste    GET/DELETE /materials/{id}
POST   /materials/{id}/reparse
GET/POST /exams                    GET/DELETE /exams/{id}   POST /exams/{id}/regenerate
GET    /exams/{id}/review          POST /exams/{id}/attempts
GET    /attempts/{id}              PATCH /attempts/{id}/answers/{qid}
POST   /attempts/{id}/submit       GET /attempts/{id}/report
POST   /attempts/{id}/answers/{qid}/grade
GET    /diagnostics?subject_id=    GET /stats/overview
GET/POST /training/sessions        GET /training/sessions/{id}
POST   /training/sessions/{id}/items/{item_id}/answer
GET    /reviews?subject_id=&status=due|active|mastered|all&query=&page=&page_size=
GET    /reviews/{id}               POST /reviews/{id}/answer
GET    /jobs/{id}                  GET /jobs/{id}/events
```

## 测试

```powershell
# 后端：文本工具、解析器、判分规则、JSON 修复、完整 API 闭环
cd backend
.\.venv\Scripts\python.exe -m pytest -q

# 前端：类型检查、构建、全部路由的服务端渲染冒烟
cd frontend
npm run typecheck
npm run build
npm test

# 端到端：真实 HTTP + 临时数据库，跑完整学习闭环
powershell -File scripts\smoke.ps1

# 页面审计：无头 Chrome 逐页检查控制台报错、失败请求、横向溢出与空白页
# 需要后端 (8000) 与前端 (5173) 都在运行
node scripts/audit_pages.mjs
node scripts/diagnose_layout.mjs --path /exams --width 1440
```

## 已知限制

- 单用户、无登录：数据库即本机单库，多人使用需要自行加账号与数据隔离。
- 扫描版 PDF 无 OCR，解析不出文字时会给出明确报错。
- 离线模式只做关键词级理解，语义质量有限；复杂推理仍建议接真实模型。
- AI 主观题评分是「参考评分」，报告页保留手动补分入口，不把模型判断当成绝对结论。
- 升级前的旧评分缺少掌握度样本序号，人工改分会同步成绩、诊断与错题，但保留原有聚合掌握度，避免重复累计；新评分支持样本级更正，后续训练和复习照常更新。

## 下一步可以做什么

- 账号体系与云端同步；复习提醒与自定义间隔
- 服务重启后同步恢复任务与资源状态，完善中断任务的重试入口
- 向量检索 / 混合检索，换更长的资料
- 试卷导出 PDF、错题导出 Anki
- 多模态：图片公式与手写答案的识别
