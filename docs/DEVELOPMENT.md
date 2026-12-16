# 开发与维护

日常入口见 [README](../README.md)，完成状态与待办见 [项目进展](PROJECT_STATUS.md)。本文命令除特别说明外均从项目根目录执行。

本文描述本机开发流程，默认不启用登录。公网多人部署、账号隔离和包含全部账号的备份恢复请使用 [部署指南](DEPLOYMENT.md)，不要将本机开发服务器直接暴露到公网。

## 安装与启动

优先使用 `scripts/dev.ps1`。首次创建环境时会探测可运行的 Python 3.12，可通过 `-PythonExecutable 'C:\Path\Python312\python.exe'` 指定解释器；已有环境优先校验，不兼容或不完整时需先手动另存。手动运行时分别打开两个终端：

```powershell
# 后端
py -3.12 -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements-dev.txt
Set-Location backend
.venv/Scripts/python.exe -m uvicorn app.main:app --reload --port 8000
```

```powershell
# 前端
Set-Location frontend
npm ci
npm run dev
```

Vite 默认将 `/api` 代理到 `http://127.0.0.1:8000`，可用 `VITE_API_TARGET`、`VITE_PORT` 覆盖。`dev.ps1` 根据后端 requirements 与前端 package / lock 文件的 SHA-256 检测依赖变更；后端安装后执行 `pip check`，前端使用 `npm ci`。安装失败不写成功标记，`-SkipInstall` 跳过依赖检查。每次启动使用独立日志目录，停止时只清理本次进程树，并还原临时环境变量。同一项目已有 Vite 实例时应复用或先停止它。

## 配置与数据

配置来源：默认值 → 根目录 `.env` → `backend/.env` / 环境变量；模型设置另受数据库中已保存配置覆盖。示例见 [`.env.example`](../.env.example)，完整字段见 [`config.py`](../backend/app/config.py)。

设置页支持一个官方服务或中转站的 OpenAI 兼容 Chat Completions 渠道。填写 API 基地址（通常含 `/v1`，例如 `https://api.example.com/v1`），也可使用完整的 `/chat/completions` 地址；自定义路径前缀按服务商提供的地址填写。管理后台、充值页面等网页链接不是 API 地址。接入中转站时使用该站签发的 API Key，其他原生协议尚不支持。

「测试连接」使用当前表单，不会保存配置；点击「保存设置」后才用于后续学习任务。模型留空时自动获取接口模型列表并优先选择常见聊天模型；获取失败或需指定模型时，在「高级设置」填写渠道实际提供的模型名称。更换接口地址会清空表单模型，便于重新识别。留空 API Key 表示保持原配置；「清除密钥」先标记待清除，可撤销，保存后显式停用密钥，不再回退环境中的 Key，重新填写并保存可替换。模型与 Base URL 自动去除首尾空白，空地址或无效 HTTP(S) 地址在保存与连接测试前均拒绝，允许本机兼容端点。

模型温度范围为 0–2，默认 0.3，零值不会回退默认值。知识点抽取、出卷、主观题评分、诊断、训练计划和训练小结的请求采用有效设置温度；连接探测使用固定零温度。HTTP 200 但响应不是 JSON、结构不符、内容不是文本或为空白时，返回可读错误，不作为连接成功。

自动获取模型时会跳过名称明确表示嵌入、重排、语音或图片生成的专用模型，保留中转站的完整模型别名；这只是名称筛选，仍需测试实际调用。若兼容接口明确以 HTTP 400 / 422 拒绝 `response_format` 参数，会移除该参数重试一次，业务层仍校验返回的 JSON 结构；鉴权、余额、模型不存在及其他参数错误不会触发此兼容重试。API 地址的自定义路径前缀和查询参数会保留，不自动猜测或追加 `/v1`。

`POST /api/settings/test` 可接收与 `PUT /api/settings` 相同的可选设置字段，临时覆盖有效配置且不落库；不传请求体或传 `{}` 仍测试已保存配置。省略 / `null` 字段保持原值，显式 `api_key: ""` 清除密钥；兼容原 `__clear__` / `-` 清除值。设置页加载失败不提供默认配置保存按钮，保存失败保留编辑，修改参数后或旧请求延迟返回时不展示过期测试结果。

| 变量 | 默认值 / 用途 |
|---|---|
| `LLM_PROVIDER` | `auto`；可选 `deepseek`、`mock` |
| `LLM_MAX_INFLIGHT` / `LLM_RETRY_BUDGET_SEC` | 每进程 4 个并发请求，每次生成的重试预算 180 秒 |
| `LLM_DAILY_CALLS` / `LLM_DAILY_OUTPUT_TOKENS` | 直接启动均默认 0，关闭对应日限额。生产 Compose 默认每日 300 次，详见[容量手册](CAPACITY.md) |
| `DEEPSEEK_API_KEY` | 空；官方服务或中转站签发的 Key，无 Key 时使用 Mock；变量名保留旧前缀 |
| `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL` | `https://api.deepseek.com` / `deepseek-chat`；可改为兼容渠道的 API 地址和模型名 |
| `LEARNPILOT_DATA_DIR` | 默认 `backend/data`，存数据库与 `uploads/` |
| `DATABASE_URL` | 未设置时使用数据目录内 `learnpilot.db`；显式 SQLite 相对路径按进程工作目录解析 |
| `UPLOAD_MAX_MB` | `25`，单文件上限 |
| `WORKER_THREADS` | `2`；`0` 表示同步运行，测试使用 |
| `JOB_LEASE_SECONDS` | `90`；租约有效期，实际至少 15 秒 |

迁移由启动过程自动升级到 `head`；旧 `create_all` 数据库会标记 baseline 后升级。手动迁移在 `backend` 目录执行 `python -m alembic -c alembic.ini upgrade head`。升级前停止服务并按下节备份；升级失败时使用升级前备份恢复到新目录，再用对应旧版代码启动，保留原目录用于排查。

依赖入口：`backend/requirements.in` 记录直接依赖，`requirements.lock` 锁定运行依赖；`requirements.txt` 和 `requirements-dev.txt` 引用该锁文件。修改依赖时同步更新锁文件并验证安装；前端使用 `package-lock.json` 与 `npm ci`。

## 扫描 PDF 识别与校对

在本地确保 `tesseract --list-langs` 包含 `chi_sim` 和 `eng`，语言包目录包含 `configs/tsv`。必要时将 `TESSDATA_PREFIX` 指向该目录。仅开发模式无登录时，在本地环境设置 `OCR_ENABLED=true` 和 `OCR_ACCOUNTS=local`，重启后端。多人部署使用[按登录名授权](DEPLOYMENT.md)。

1. 上传纯扫描 PDF。常规解析结束且未取得可用文字时，资料库显示「扫描件」筛选。已有可用文字的混合文档不自动补识缺页。
2. 点「查看扫描件与校对稿」后选择「识别扫描件」。识别在部署主机执行，草稿不会触发模型请求。可稍后回来逐页放大对照，按原页顺序编辑。注意数字、运算符、表格对齐和缺行。未识别到文字时可手动补录，空白稿页会被忽略。
3. 「保存草稿」一次保存全部页。切换站内页面前先保存，刷新或关闭时有未保存提醒。勾选全稿确认后点击「确认并解析」。之后预览记录移除，原始 PDF 保留，常规解析按已确认的稿件分段和提取知识点。使用在线模型时会按现有设置发送已确认的文字。

接口共用 `/api/materials/{id}/ocr`。GET 读取状态与草稿，POST 启动识别，GET 子路径 `/pages/{page}` 读取从 1 起算的 JPEG。PUT 提交 `revision` 和 `pages` 字符串数组保存全部页，POST 子路径 `/confirm` 还须提供布尔值 `confirmed=true`。旧版本返回 409。确认、清除预览和普通解析任务入队在同一事务，超额时回滚。草稿每页最多 12,000 字，确认须共计至少 20 字。设置 `TEST_TESSERACT=1` 可在后端测试和 Chrome 回归中启用真实引擎样本。

## SQLite 备份与恢复

先停止服务，在项目根目录执行（输出文件和恢复目录必须不存在，父目录必须已存在）：

```powershell
backend/.venv/Scripts/python.exe scripts/data_backup.py backup --data-dir backend/data --output learnpilot-backup.zip
# 自定义 DATABASE_URL 对应的 SQLite 文件需显式传入 --database <数据库文件路径>
backend/.venv/Scripts/python.exe scripts/data_backup.py restore learnpilot-backup.zip --destination backend/restored-data
```

备份包含数据库中的资料、考试、掌握度、错题 / 复习记录及模型设置，以及 `uploads/` 文件；**数据库中保存的 API Key 也会包含在备份中**，备份请按本地敏感配置保管。`.env`、应用代码、依赖、日志和 PostgreSQL 不在备份范围内。

恢复会校验 ZIP 路径、文件清单 / SHA-256 和 SQLite 完整性，先在临时目录验证，成功后创建完整恢复目录；原数据库与已有目录均不覆盖。材料的绝对文件路径会重写到恢复目录，支持继续重新解析。备份使用 SQLite backup API 纳入已提交 WAL，并检查备份期间的数据库 / 上传文件变化；检测到变化会删除此次未完成备份，请停服后重试。

恢复后在当前终端设置以下变量，随后正常启动；若 `.env` 中有旧 `DATABASE_URL`，这里的环境变量会覆盖它：

```powershell
$env:LEARNPILOT_DATA_DIR = (Resolve-Path backend/restored-data).Path
$env:DATABASE_URL = 'sqlite:///' + (($env:LEARNPILOT_DATA_DIR -replace '\\', '/') + '/learnpilot.db')
powershell -ExecutionPolicy Bypass -File scripts/dev.ps1 -SkipInstall
```

将启动后访问的资料、报告和复习数量与备份前核对，再决定是否长期切换配置。自动回归覆盖当前版本完整记录恢复、资料重解析、WAL、自定义数据库、损坏文件与备份期间写入。

跨版本回归使用提交 `c6385aa1` 的冻结数据库代码创建旧 `create_all` 库，恢复后升级至 `0008_ocr_reviews`，逐字段核对 18 个旧表并通过当前 API 读取学习记录。旧资料的抽取报告为 `null`，旧题可以从保留的片段 ID 找到段落，不回填引文、改分历史或解析展示时间。再用升级前原备份恢复到另一个目录，验证旧 ORM 可启动、读写。来源及哈希记录于 `scripts/fixtures/legacy_c6385aa1/source.json`。覆盖范围限于该版本和测试数据，**回退须恢复升级前备份，会舍弃升级后的新写入**。

## 学习周报

首页掌握度下方的「学习周报」进入 `/weekly`。页面按需读取 `GET /api/stats/weekly?subject_id=…&weeks_ago=0&time_zone=Asia%2FShanghai`。服务端只读当前账号的学习空间，空间不存在返回 404。没有模型调用、缓存表或新迁移。认证模式下复用高开销请求额度。页面可手动刷新，切回窗口或跨周时更新。

- `weeks_ago` 为 0–52，0 代表本周。使用该空间计划时区，即使计划暂停也保留。无计划时前端传设备时区，省略时接口默认上海时区。当地周一零点至下周一零点，左闭右开，按两个边界分别换算 UTC 以适应夏令时。本周仅计截至查询时的活动。
- 有效自测新题按交卷时间归周。多知识点题计一次，覆盖按当前仍存在的知识点去重，包括有效的新题复测。返回实际覆盖数、当前总数和按名称排序的前 20 项。同题重做、人工评分、专项练习、错题复习和本人确认完成的章节分别统计。普通训练只计有真实提交时间和评分的练习，讲解不计。没有依据的旧时间不推断。未完整评分卷单列，已判卷中待人工复核的题不计入独立样本。
- 配对按复测提交时间归周，允许首答跨周。改分会移除依赖该首答的配对，历史删除和计划时区变化也会改变结果。只报告单题满分与失分变化。到期任务和按权重排序的薄弱点始终按当前状态计算，最多展示 5 个薄弱点。
- 可选的 `pair_page` 从 1 开始，默认第一页。按复测时间升序返回 `pairs`，每页最多 20 组。响应包含页码和 `pair_page_size`。`pair_total`、`pair_improved`、`pair_lost` 分别是整周配对、失分转满分、满分转失分的组数。旧客户端若根据数组长度统计整周表现，应同步升级。超出末页返回空数组，保留整周总数。切换周次或学习空间从第一页开始。每次翻页检查数据库版本，改分或删除可能改变页数。
- [学习记录缓存](../backend/app/services/history_cache.py)只用于只读周报和复测列表。SQLite 新会话显式开启读事务，同一份报告使用同一快照。键包含账号、学习空间、物理连接标记、该连接读到的 `data_version` 和自身 `total_changes`。其他连接提交、本连接写入或重连均重新读取。已开启事务的调用、非 SQLite 连接和无连接池的账号跳过缓存。训练调级和出题前检查始终直接重放。无需变更数据库版本。
- 周报还按本地周界对应的两个 UTC 时刻和每 10 页一组的偏移量区分。每组最多 200 个配对，只返回所请求的 20 个。周报按请求时间重新统计到期复测，重新读取错题、待判卷、已完成章节和薄弱点。已存未来活动到达统计边界或系统时间回拨时重算。复测列表每次按首答后 168 小时更新到期状态。见[缓存及并发写入测试](../backend/tests/test_history_cache.py)。
- [周报服务](../backend/app/services/weekly.py)复用[证据重放](../backend/app/services/learning_evidence.py)。先读取已展示解析的题干和最早展示时间，再按作答时间、题号、作答或训练会话 ID 归并两条有序结果流，每批 256 行。保留规范化题干的 SHA-256 二进制摘要和有复测引用的首答，用整段历史计算重复题、跨周配对和当前到期项。错题复习在周报中由数据库计数，仅复测列表需要逐条归入知识点。见[长历史实验](capacity/README.md)、[统计与时区测试](../backend/tests/test_learning_evidence.py)、[账号隔离测试](../backend/tests/test_public_deployment.py)和[浏览器交互测试](../frontend/e2e/learning.pw.mjs)。

## 七天复测与自适应难度

- `GET /api/training/retests?subject_id=…` 按空间从考试、训练和错题记录重放。仅在专项训练页查询，首页和自动保存不加载历史。使用常数次批量查询，排序和临时内存随空间历史增长。删除历史或修改评分会改变统计。
- 首答按该空间题干首次提交识别，仅纳入已判分、非空、自动或模型评分且无需复核的自测。空答、待判、人工改分不作为独立成绩，不用其重做替代首答。讲解后的练习不算独立样本。错题本和同题重做单列。`POST /api/attempts/{id}/solutions-shown` 在报告展示时记录整卷，错题本传 `question_id` 仅记录该题。仅存首次时间。展示不代表阅读，离线、旧客户端、接口直接访问和外部资料均可能漏记。
- 每个知识点从首个有效自测答案起等待 168 小时。`POST /api/training/sessions` 提交一个 `kp_ids` 和该行 `baseline_id` 对应的 `retest_answer_id`，复用原有 `request_id` 机制。相同考点和来源已有未完成会话则继续或重试，完成后等待下次独立自测开启新周期。仅生成一道同级客观题，无讲解、无额外 AI 总结。首答和新题按相同样本配对展示满分次数，原答被改分后不再计入配对。题干在入库前与空间中现存试卷和训练做规范化比对，忽略常见题号、空白、大小写和部分标点。无法判定语义改写，亦可能误拦相同题干配不同选项的题目。
- 普通训练传 `difficulty`（1–5）和 `adaptive`。薄弱点页默认开启、默认 3 级，旧客户端均省略时保持原模式。每个考点按最近两个独立有效样本（含成功配对的新题）决策。同级连续满分升一级，连续失分降一级，限制在 1–5。样本不足或级别不同时按所选难度，关闭自动调整则固定。讲解在前，记录生成时的决策与原因。难度取题目标签，模拟模型仅用于流程测试，未做真实难度校准。见[重放测试](../backend/tests/test_learning_evidence.py)。

### 备考计划与生成重试

| 接口 | 行为 |
|---|---|
| `GET /api/stats/overview?subject_id=…` | `study_plan` 返回当前日期、下次本地午夜的 UTC 时刻、已确认分钟数、章节状态及安排日期。未设目标或无空间参数时返回 `null` |
| `GET /api/subjects/{id}/study-plan/chapters` | 按资料和标题分组，首段 ID 为章节锚点，空标题使用资料名。可用 `q` 搜索及 `offset` 翻页，每次最多 50 条，省略正文 |
| `PUT /api/subjects/{id}/study-plan` | 提交 `exam_date`、`daily_minutes`（5–480）、`time_zone`、排序后的 `chapter_ids`（0–40 条）、`paused`、`expected_revision`（首次为 0） |
| `PATCH /api/subjects/{id}/study-plan/chapters/{chunk_id}` | 提交 `action`（`complete`、`skip`、`defer`、`restore`）、概览中的 `today` 和 `expected_revision`。版本或日期不符返回 409，重新读取概览再由用户操作 |

每章分配 5–20 分钟，按优先顺序填充从今天到考试前一天的可用时间，每天余量小于 5 分钟时移到下一天。已完成分钟取确认时分配的时长，调整每日预算不追改历史。跳过后需主动恢复，延期最早安排在明天。删除或重解析资料会级联清除旧章节，需重新选择。计划只关联阅读任务，不会改动掌握度或自动出卷。见[跨天和并发测试](../backend/tests/test_study_calendar.py)。

`POST /api/exams` 和 `POST /api/training/sessions` 支持可选 `request_id`，长度 16–64 个字母、数字、下划线或短横线。同账号、空间、操作类型和标识仅接受一种参数，重复请求返回同一资源。结果删除或参数不符返回 409。学习空间删除时同步清理标识。旧客户端省略标识依旧可创建。服务端使用同一事务提交请求摘要、资源和任务。该机制只覆盖创建，不保证供应商对超时调用只计费一次。

浏览器在结果不确定时保留请求摘要和随机标识。相同参数在同一标签页重试时复用，成功后清除。缺少 Web Crypto 摘要或标签页存储时，只能在当前页面复用。见[并发请求测试](../backend/tests/test_generation_request.py)和[响应丢失回归](../frontend/e2e/learning.pw.mjs)。

### 逐题复核接口

交卷后从 `GET /api/attempts/{attempt_id}/report` 的每个题目项读取 `issue` 和 `revision`。原题在存在作答后禁止重新生成。以下相对路径均基于 `/api/attempts/{attempt_id}`。

| 请求 | 行为 |
|---|---|
| `GET /questions/{question_id}/sources` | 同一试卷、学习空间、选定资料内按引用顺序去重。新题只存位置、长度和校验值，按当前片段核实后返回 `quote`。失效段落只计入 `missing`，不按序号猜测替换 |
| `PUT /questions/{question_id}/issue` | `category` 取 `unsupported`、`ambiguous`、`answer`、`grading`，可带 500 字内的 `note`。同次作答每题保留一个标记，可以修改。`DELETE` 可重复撤销 |
| `POST /answers/{question_id}/grade` | 传 `score`、500 字内的非空 `feedback` 和报告中的 `expected_revision`。重复请求与上次已提交记录一致时返回当前成绩，版本冲突返回 409。兼容旧客户端省略版本和原因，旧客户端无法检测过期编辑 |
| `GET /questions/{question_id}/revisions` | 最新记录在前，每页最多 20 条。下一页传 `before` 为本页最小版本号。首次补分以 `previous_pending` 区分尚未评分和真实零分 |

主观题人工改分和更正记录在同一事务提交，旧试卷缺少原始掌握度样本位置时保留原累计值。重新诊断在事务外执行，旧诊断不能覆盖更新的分数。删除试卷时关联标记和历史一并删除。

## 代码导航与约束

| 位置 | 职责 |
|---|---|
| `backend/app/routers/`、`schemas.py` | REST API、请求与响应模型；接口详情以运行中的 `/docs` 为准 |
| `backend/app/parsers/`、`services/ingest.py` | 文档解析、清洗切分、知识点抽取 |
| `services/retrieval.py`、`exam_gen.py`、`pdf_export.py` | BM25 检索、命题校验、题目版 PDF |
| `services/grading.py`、`analytics.py`、`report.py` | 判分、掌握度更新、统计与报告 |
| `services/training.py`、`review.py` | 专项训练、错题卡与复习记录 |
| `services/llm/`、`app/prompts/` | Provider、结构化输出契约、提示词；提示词是运行资源，不作普通说明文档精简 |
| `services/jobs.py`、`backend/migrations/` | 后台队列、租约、数据库版本 |
| `frontend/src/api/`、`pages/`、`components/` | API 类型与查询、业务页面、UI 与图表 |

- AI 输出经过 JSON 提取、Pydantic 校验与一次修复重试；调用结果记入 `ai_calls`。结构合法不等于题目语义正确。
- 各题型批次收到当前配额、全卷 `paper_specs` 及本轮已归一化题目的 `previous_questions`（题号、题型、题干、选项、答案和评分点）；后续批次据此比较两个方向的答案提示与具体所测事实。每轮首批为空，修订轮重新累计，旧完整卷和原因仍单独放在修订要求中。上述数据属于私有命题输入，不进入公开试卷配置；全部序列化后纳入 60000 字符输入预算，超限不截断。
- 在线出卷在所有题型归一化完成后，用相同原文与完整试卷进行整卷复核，检查跨题提示、重复事实、答案、歧义和评分范围；审查必须完整覆盖全部题号。整卷没有报告问题时，再把主观题的 `rubric.point`、`rubric.keywords` 与 `answer.key_points` 逐项对照题干，不发送完整参考答案、解析或原文作为范围依据。要求同题去重并保留全部来源位置，每批最多 16 项、每卷最多 160 项；每项必须有对应题干或额外要求的逐字引用，缺项、重复 ID、错误引用和服务故障均拒绝保存。超过本地上限明确提示减少题量或精简评分标准，不丢项。
- 任一阶段报告问题时，携带完整旧卷与原因重新生成全部题型一次；修订卷重新执行两阶段检查，再次失败则不写入题目。B 个题型批次、S 批逐项检查的正常卷需要 B+1+S 次逻辑模型调用；S 为去重要求数除以 16 向上取整（客观题为 0，最多 10），修订时累计最多 2B+2+S₁+S₂ 次，另有格式修复 / HTTP 重试。Mock 跳过两阶段语义复核。各阶段及修订输入按渲染后 system + user 全文预检 60000 字符，并预留 800 字符给格式修复；超限明确失败，不截断内容，也不保证所有模型都支持该长度。逐项结果还限制 compact JSON 为 4096 字符，超限修复而非截断覆盖。
- 质量报告版本 6 分开保存 `review_rounds` 与 `rubric_batches`，记录评分范围提示指纹、每批题干 / 要求 / 决策，以及各阶段的模型尝试次数；`generation_batches[].input` 保留实际跨批配额和已有题，`normalization` 记录生成 / 已检查 / 接受 / 拒绝 / 未检查数量与拒绝原因。结构拒绝只记该候选遇到的首个原因，达到配额后的候选记为未检查；`returned` 只说明模型结构可解析，不表示题目可用。共享校验器与薄包装同时保留整卷复核所需的原文编号、引用和知识点。格式修复计入尝试次数；后续阶段失败不会把已完成的前一阶段标为失败，完成也不表示语义合格。没有远程批次记为 `not_reached`，本地预检失败原因见样例 `error`。报告含答案，只作本地审题，`semantic_status` 继续由独立验收决定。
- 资料 `extraction_report` 随知识点关联和 `ready` 状态在同一事务保存；`complete` 表示各批均有有效模型结果，`partial` / `fallback` 表示部分 / 全部批次使用了本地关键词补充。空结果和无有效引用也会触发补充。处理段数表示尝试范围，`linked_chunks` 才是最终保留知识点关联的原文段数，不代表知识点穷尽；超出 40 项的数量另行记录。重新解析会清空旧报告并替换原文关联，保留同名知识点与掌握度。
- 掌握度使用 EMA（α=0.3），保存最近 24 次趋势。人工更正新评分时按样本重算；旧评分缺少样本序号时保留聚合掌握度，避免重复累计。
- 未交卷的报告不返回参考答案；交卷后禁止改答案；存在作答的试卷禁止重新生成。
- 考试答案在 450ms 防抖前先写入当前浏览器草稿，按作答记录隔离；同一题的保存请求串行，保存成功后取消在途旧查询、删除该草稿并更新查询缓存。退出与交卷等待所有待保存答案，失败保留输入并显示重试入口；限时到零锁定答案，保存恢复后继续自动交卷，交卷接口失败可手动重试。侧栏离开会继续保存，刷新后恢复未保存草稿；浏览器拒绝本地存储时仅保留内存输入并提示保持页面打开。草稿不跨浏览器同步。
- 数值 / 表达式填空保留正负号、分数线、小数点、括号及上下标，只与整条答案别名比较；支持全角字符、Unicode 负号、空白及大小写归一。纯中文知识术语保留原有说明文字命中规则。系统不推导代数等价，`1/2` 与 `0.5` 等形式需在标准答案中列为别名；此规则不会追溯重算旧成绩。
- 恢复训练后提交会固定当前题，末题也先显示反馈，再由“下一项”进入小结；草稿按题目隔离，提交期间禁止编辑及切换训练路径，会话切换重置游标与输入。
- 错题复习独立于原考试记录：默认满分后间隔 1 天、3 天，连续三次满分掌握；失分次日再练。设置页可调整三次满分间隔及失分间隔，新配置从下次提交生效，不移动已有到期时间；一天按 24 小时计，UTC 保存、设备本地时间显示，新考试失分会重新激活卡片。
- 资源与 Job 同事务保存，定期扫描待执行任务；每次认领分配独立令牌，业务写事务先锁定有效 Job，再按学习空间串行更新共享掌握度。已完成资源重放跳过，租约丢失后拒绝旧执行者写入；真实进程中断回归覆盖四类任务。失败任务可通过 `POST /api/jobs/{id}/retry` 重试，训练与评分页面有重试按钮，资料 / 试卷保留重新解析 / 生成入口。多机与 PostgreSQL 尚未验收。

## 数学题与 PDF

题干、选项及反馈支持 `$...$`、`$$...$$`、`\(...\)`、`\[...\]`，未闭合的标记保留原文。前端使用 KaTeX；PDF 使用 mathtext，支持常见分数、根式和上下标，尚不支持完整 TeX（例如部分矩阵 / 宏包命令）。缺少字形的字符、超页高公式及缩放后低于 8pt 等效字号的长公式会拒绝导出并提示调整，避免静默替换或生成难读内容；中文可移到公式外。

打印卷不含答案、解析或评分要点。长题可利用当前页空间分段，节标题与题首保持同页，普通简答 / 计算题与作答区整组排版。下载期间按钮禁用，失败时原页显示具体原因并可重试，成功保留中文文件名。

高考数学预设为练习模板：总分 150（单选 40、多选 18、填空 15、解答 77），6 道解答均分 77 分；多选仍按全对才得分。该分值分配和评分规则不代表官方标准。

## 验证命令

```powershell
# 后端（临时目录无权限时，可追加 --basetemp=../logs/pytest-<唯一目录名>）
Push-Location backend
.venv/Scripts/python.exe -m pytest -q
Pop-Location

# 离线命题质量基线：输出 JSON 和同名 .review.md 人工复核表
backend/.venv/Scripts/python.exe scripts/quality_baseline.py --output logs/quality-baseline.json
# 配置 DEEPSEEK_API_KEY 后才传 --provider deepseek；该命令会调用外部模型
# 可选 --temperature 0（有限 0–2）；仅作用于本次隔离基线库，报告记录实际请求温度
# 重跑请选择新 --output；显式 --overwrite 会替换旧报告及已填写的人工复核表

# PDF 合成排版基线：每次使用新输出目录；不调用模型或访问已有学习数据
backend/.venv/Scripts/python.exe scripts/pdf_baseline.py --output-dir logs/pdf-baseline-check
# 加 --render 生成每页 PNG；需要 Poppler 的 pdftoppm，可用 --renderer 指定其完整路径

# 前端
Push-Location frontend
npm run typecheck
npm test
npm run build
Pop-Location

# 浏览器交互：隔离 Mock 数据库，自动启动并关闭 API/Vite
Push-Location frontend
npx playwright install chromium
$env:E2E_HTTP_SMOKE = '1' # 浏览器测试前额外运行真实 HTTP 冒烟
npm run test:e2e
Pop-Location

# 真实 HTTP 冒烟：临时数据库 + Mock，不依赖已有学习数据
powershell -ExecutionPolicy Bypass -File scripts/smoke.ps1

# Windows 启动脚本与备份恢复回归
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test_process_helpers.ps1
backend/.venv/Scripts/python.exe -m unittest discover -s scripts -p test_data_backup.py -v
backend/.venv/Scripts/python.exe -m unittest discover -s scripts -p test_quality_baseline.py -v
backend/.venv/Scripts/python.exe -m unittest discover -s scripts -p test_pdf_baseline.py -v

# 页面审计：需先启动前后端并安装 Chrome；默认 8000 / 5173
node scripts/audit_pages.mjs
node scripts/diagnose_layout.mjs --path /exams --width 1440
```

浏览器测试默认使用 Playwright Chromium；Windows 已安装 Chrome 时可改设 `$env:E2E_BROWSER_CHANNEL = 'chrome'`，跳过浏览器下载。默认独占 `8137 / 5187`，端口冲突会失败，可用 `E2E_BACKEND_PORT` / `E2E_FRONTEND_PORT` 调整。测试只使用 `logs/` 内新建的临时库与独立学习空间，结束时停止本次进程并删除临时库；不会复用已运行的开发服务。Vite 默认保护同项目的开发实例；确需与开发服务共存时，先确认独立测试端口空闲，再显式设置 `$env:E2E_VITE_BYPASS_LOCK = '1'`，仅测试启动附加 `--bypass-lock`，普通开发入口仍保留锁保护。失败截图、trace 和 HTML 报告在 `logs/e2e-results` / `logs/e2e-report`，服务日志在 `logs/e2e-*.log`。

浏览器回归覆盖学习闭环、路由延迟 / 失败恢复、PDF 下载、考试保存、训练恢复、模型设置与资料抽取报告。正常学习流程走真实 Mock 后端；路由和错误态检查使用受控响应。保存检查用冻结时钟、延迟响应与 503 重放验证离开、请求串行、交卷等待、草稿恢复、不同作答隔离、旧查询覆盖及限时恢复；训练检查保留本题及末题反馈并覆盖会话切换。设置检查使用合成密钥和模拟端点，验证当前表单测试、密钥清除、零温度、读取 / 保存失败、过期结果作废和本地校验。抽取报告检查覆盖部分模型失败、全本地补充、处理与实际关联范围、数量上限、刷新、重试失败和旧资料兼容，含 390px 窄屏溢出检查。

质量基线在调用模型前校验整批样例，空样例或无效配置以退出码 `2` 拒绝；自动检查失败仍输出复核材料并返回 `1`，通过返回 `0`。版本 4 JSON 记录原文、分值、样例快照、命题及审查提示词指纹；逐样例记录审查调用次数、有效 / 失败响应、模型和跳过状态。`generation_batches` 保存归一化前的完整模型题目或脱敏异常，便于检查未达配额与引用失败；`review_rounds` 保存每轮最终题面、同次来源和审查问题，即使整卷被拒绝仍保留。批次返回和格式有效不表示内容通过，调用数包含 JSON 修复请求，也不等于语义复核轮次。JSON 与 Markdown 诊断包含参考答案，仅用于本地审题，不经公共试卷接口返回。结构或模型复核通过不代表语义已验收，报告始终标记 `semantic_status=pending`，人工结论填写于复核表。默认保留已有报告，只有显式 `--overwrite` 才覆盖。

PDF 基线覆盖混合题型、长题 / 长选项、高考练习模板、未闭合标记，以及不支持 / 缺字 / 超高 / 超宽公式。自动检查 A4、页码、边界、题目尾部、节标题和答案隔离，输出 `report.json` 与 `visual-review.md`；`--render` 还校验每页都有非空 PNG。自动通过后仍须逐页检查文字、公式、重叠及作答区，生成器不会自动宣称视觉验收通过。

GitHub Actions 配置在 `.github/workflows/ci.yml`：Windows 后端测试、依赖一致性、新库迁移、启动助手、备份恢复、质量报告及 PDF 布局自动检查；前端类型检查、测试与构建；独立 Linux job 安装 Chromium，执行 HTTP 冒烟与浏览器交互。PDF / 浏览器失败诊断保留 7 天；CI 的 PDF 检查不代替本地渲染后的视觉复核。

`scripts/seed_demo.py` 生成演示数据，`scripts/cleanup_demo.py` 清理部分临时作答；它们会写入所连接的数据库，运行前确认使用演示数据目录。
