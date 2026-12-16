# 公网多人部署

适用目标：单台 Linux 服务器、管理员邀请账号、每账号独立学习。公网入口为 Caddy HTTPS，Nginx 提供构建后的前端与 API 反向代理，FastAPI 使用一个进程及共享的受限后台线程池。数据库及上传文件放在持久卷。

本机 Linux 容器已通过 [Caddy、Nginx 与备份恢复演练](capacity/README.md#linux-容器-https-恢复演练)。测试使用本机临时 CA 和模拟模型。对真实用户开放前，仍需在预发布环境核对公网证书签发及续期、持续负载和异机备份恢复。分档负载测试、运行指标、故障处理和多机改造见[容量与运维手册](CAPACITY.md)。

## 1. 账号与隔离方式

**已有安装升级至 `0008_ocr_reviews`**　先停写、备份整个数据卷并在新目录试恢复。启动时逐个升级主库与账号学习库。0004 增加报告复核记录，0005 增加备考目标和章节进度，0006 保存创建请求标识与摘要。0007 新增题目首次展示解析时间与训练提交时间，旧值留空。0008 在学习库新增识别稿和临时原页预览表，旧资料不自动识别。升级后在两个账号上检查原成绩、资料定位、章节进度、复测隔离和重放生成请求。确认交卷后最终成绩可回读且没有积压再放量。迁移失败时保留现场，使用旧镜像和升级前备份在新目录恢复。直接降级会丢失新增记录。

**扫描件识别默认关闭**　重新构建的后端镜像包含 Tesseract 和中英文语言包。试点时在部署环境文件设置 `OCR_ENABLED=true` 和 `OCR_ACCOUNTS=alice,bob`，将示例名换为授权登录名后重建后端容器。空名单不开放，管理员也需要列入。上线前用名单内外账号验证隔离、草稿恢复与确认后的资料检索。若拖慢交卷或占用过多内存，先关闭开关并重建后端容器。已确认的稿件仍能用于重新解析，未确认草稿保留，重新开放后可继续校对。备份包含识别稿及未确认的预览图，与原始资料同等保护。参考[容量与运维手册](CAPACITY.md)。

**上线前核对模型额度**　生产 Compose 默认每进程并发 4，每账号每天 300 次在线对话请求，重试预算 180 秒。每日申请输出量默认不设上限。额度用完会影响在线出卷和评分。先按试卷题量、重试率和实际渠道限额校准，查看[模型预算及故障处理](CAPACITY.md)。恢复旧备份也会恢复当时的计数，恢复服务前请与渠道用量核对。

- 本机开发默认 `AUTH_ENABLED=false`；生产 Compose 固定启用认证、Secure Cookie 和 HTTPS 来源。生产配置缺失这些条件会拒绝启动。
- 初始管理员继承原本机数据库与上传目录。其他账号使用 `data/users/<随机账号 ID>/learnpilot.db` 和独立 `uploads/`。用户名不用于拼接文件路径。
- `accounts.db` 仅保存账号、scrypt 密码哈希、会话令牌哈希与登录限流状态。登录 Cookie 为 HttpOnly / Secure / SameSite=Strict；写请求须有与 `PUBLIC_ORIGIN` 完全一致的 `Origin`。API 脚本也须提供该请求头。
- 浏览器业务请求绑定页面已确认的账号 ID，服务端发现与 Cookie 身份不符时拒绝请求并要求刷新，避免标签切换漏通知后误改另一个账号的设置。重新聚焦会复查会话，同一账号的未提交表单保留。
- 管理员在设置页创建及停用账号；不开放自助注册。停用、退出和改密撤销相应会话；改密后需重新登录。账号间不共享资料、试卷、统计、复习设置、模型 Key 或后台任务。
- 创建账号失败时，仅在确认账号记录未提交后回收本次新建的独立目录和引擎；已有目录、管理员本地数据及提交结果无法确认的目录均保留。强制终止可能遗留未注册目录，应先核对账号库和备份再人工处理。
- 已建立的任务进度 SSE 在每次读取和发送快照前复核会话，注销、过期、停用或改密后发出失效提示并关闭连接。
- 普通账号须配置自己的模型 Key，不继承管理员环境密钥。`LLM_ALLOWED_HOSTS` 是运营方控制的精确域名白名单，默认 `api.deepseek.com`；仅允许 HTTPS 443，禁止重定向跟随。不要将不可信或解析到内部网络的域名加入白名单；服务器出口防火墙应禁止元数据服务和内部管理网。
- 模型列表、成功及错误响应共用 4MiB 解压后上限，压缩传输另限 8MiB；只协商 gzip / deflate，逐块限制解压输出。超限关闭响应且不重试；中转站须允许这两种压缩或未压缩响应。
- 模型正文 JSON 提取另限 4Mi 字符 / 64 层嵌套，各恢复阶段最多 64 个候选；超限走有限格式修订及安全错误提示。对象和数组按外层结构保留，不从带说明的数组中只取第一项。

此方案支持单服务器上的独立账号，不提供账号间课程共享、组织权限、多实例调度或横向扩容。默认账号上限 100 是资源保护配置，**不代表已承诺 100 人并发容量**；扩容前需要压测并评估 PostgreSQL / 专用队列方案。

## 2. 首次部署

准备有 Docker Engine 和 Docker Compose v2 的 Linux 服务器、Python 3.12（运行初始化及验收脚本）、域名及其 DNS。建议测试起点为 2 核 / 4GB，实际容量以压测为准。域名 A / AAAA 应正确指向服务器，防火墙放行 TCP 80 / 443。仅这两个端口对公网发布。

在项目根目录执行，替换示例域名与邮箱：

```bash
python3 scripts/deploy_init.py --domain learn.example.com --email ops@example.com
docker compose config --quiet
docker compose build --pull
docker compose up -d --wait --wait-timeout 180
docker compose ps
curl --fail https://learn.example.com/api/health/ready
```

初始化创建 `.env` 与随机初始密码 `runtime/admin_password.txt`，已有配置不会被覆盖。通过安全终端私下查看该文件，用默认用户名 `admin` 登录，随后在设置页修改密码。环境中的初始密码只在空账号库第一次启动时生效，重启不会重置已修改的密码。

Linux 上初始化将 `runtime/` 设为 0700、文件设为 0644。私有父目录阻止宿主其他用户读取，文件本身允许容器 UID 10001 读取 bind mount 型 secret；不要把父目录改成可公开遍历。`.env`、runtime、backups 和数据库不进入 Git 或构建上下文。备份可能含各账号模型 Key，须同等保管。

初始 `LLM_PROVIDER=mock` 用于免费验收。用户保存自己的模型渠道和 Key 后可切换在线模型。运营方增加可信渠道时修改 `.env` 的 `LLM_ALLOWED_HOSTS`（逗号分隔）并重建后端容器；不要开放任意 URL。

如要迁入已有本机资料，先按 [开发指南](DEVELOPMENT.md#sqlite-备份与恢复) 生成单用户备份，再使用 `data_backup.py restore`，通过 `--material-root /app/data` 指定容器内最终位置，使用下文恢复 override 挂载完整目录。首次认证启动会将其归初始管理员。不要只复制 `.db` 而遗漏 uploads 或 WAL。

## 3. 发布前验收

在**独立测试安装**运行（会创建两个合成账号和一份资料，不应对真实用户数据卷重复运行）：

```bash
python3 scripts/deploy_smoke.py --base-url https://learn.example.com \
  --username admin --password-file runtime/admin_password.txt
```

如果管理员已改密，请用受保护的临时密码文件提供当前密码；不要把密码写进命令行参数或日志。

脚本核验登录、Cookie、注销、Origin 拒绝、两个账号资料读写隔离、后台解析及 SSE、SPA 路由、静态资源缓存和 API 禁缓存。[部署 CI](../.github/workflows/deploy.yml)用独立 HTTP 配置验证 Linux 宿主目录挂载，再用单独的 HTTPS 演练检查 Caddy 证书、HSTS、Secure Cookie 和就绪告警。两套配置只用于隔离测试，适用范围见[复现步骤](capacity/README.md#linux-容器-https-恢复演练)。

[部署 CI](../.github/workflows/deploy.yml)还会用[恢复验收脚本](../scripts/recovery_drill.py)在停写前生成一份旧成绩、一份有已保存答案的草稿和一份资料。重启后先检查容器确实以读写方式挂载新目录，再用原学员账号逐题核对旧成绩、继续答题并提交、等待新成绩和重解析原资料。手动运行时，参考工作流中的 `prepare` 和 `verify` 命令。远程 HTTPS 预发布需显式指定 `--allow-remote-test-origin`。两阶段使用同一份合成记录清单和单独的学员密码文件，管理员密码只在准备阶段使用。请在隔离的模拟模型安装上执行。

上线前还须在实际服务器核对 HTTPS 证书及续期、Cookie Secure、停机恢复演练，以及并发用户、慢模型、长文档下的 CPU / 内存 / 磁盘与等待时间。真实命题和判分质量继续参照 [质量验收记录](QUALITY_REVIEW_2026-12-07.md)。

## 4. 配额、运行与观测

| 配置 / 行为 | 默认值 |
|---|---|
| 每账号资料容量 `UPLOAD_TOTAL_MB` | 256MB；待清理文件继续占用配额，文件删除成功后释放 |
| 单文件 `UPLOAD_MAX_MB` | 25MB；Nginx 对整次请求另限 128MB |
| 每批文件 `MAX_UPLOAD_FILES` | 10；仍受剩余后台任务名额约束 |
| 公网普通请求 `REQUEST_JSON_MAX_MB` | 2MiB（可设 1–32）；认证接口固定 16KiB；超限 413，不回显内容 |
| 公网上传请求 `REQUEST_UPLOAD_MAX_MB` | 128MiB（可设 1–128），计实际分块字节；Nginx 总上限同为 128MiB；粘贴另按单文件额度 + 64KiB JSON 开销，受整次请求上限约束 |
| 每账号活动任务 `MAX_ACTIVE_JOBS_PER_ACCOUNT` | 常规上限 4，判分可用 `GRADING_RESERVE_PER_ACCOUNT` 额外 1 个名额。超出返回 429，批上传整批拒绝 |
| 进程并发 `MAX_INFLIGHT_*` | 一般请求 24，考试写入 12，登录 2，导入 2，高开销请求 4，SSE 48。考试写入另有 24 个等待名额，最多等约 2 秒。超出额度返回 503 和重试时间 |
| 学习历史 | `HISTORY_CACHE_MB=8` 限制每进程缓存的摘要字节，设 0 关闭。`HISTORY_READ_SLOTS=1` 限制同时计算数，`HISTORY_READ_WAIT_MS=5000` 限制等候计算名额的时间。考试写入满载时可用 `HISTORY_YIELD_MS` 控制查询让行时间，详见[容量手册](CAPACITY.md) |
| 管理员负载面板 | 设置 → 账号与安全 → 服务器负载。展开后每 15 秒读取统计，关闭后浏览器停止轮询。认证服务仍约每 2 秒采样，可回看近 5 分钟 CPU 和内存采样峰值、临时盘最低可用空间。采样延迟和持续内存告警见[容量手册](CAPACITY.md) |
| 全站后台线程 `WORKER_THREADS` | 2；不要通过增加 Uvicorn 进程或容器副本扩容 |
| 后台故障处理 | 线程不可用时任务继续留在数据库队列，不回退为 HTTP 同步执行；相同账号 / 任务的通知去重，重启后可重新发现 |
| 登录失败限流 | 账号 8 次 / 15 分钟，来源 IP 60 次 / 15 分钟 |
| 修改密码验证限流 | 每账号 5 次失败 / 15 分钟；不影响已有会话读取 |
| 会话期限 `AUTH_SESSION_HOURS` | 8 小时；每账号最多 10 个活动会话 |
| 公网文档预算 | Office 解压总量 100MB / 5000 项；PDF / PPT 300 页；清洗前文字累计 200 万字符（含标题 / 表格）；Excel 累计 50 万格 / 空行遍历单位，PPT 分组最多 64 层 |
| 容器限制 | 后端 2GB / 256 PID；前端及网关各 256MB / 128 PID；日志每服务最多 3 × 10MB |

HTTP `/api/health/live` 检查存活，`/api/health/ready` 检查数据库、账号库和配置数量的全部后台线程；部分消费者退出或正在停机时返回 503，均不返回模型、Key 或账号信息。容器 healthcheck 不调用付费模型。Docker 对退出进程自动重启，**unhealthy 状态本身不会自动重启**；运行平台应对持续失败、磁盘不足和证书异常告警。

在独立主机上可运行以下探针，使用系统信任链校验证书，无需管理员账号。

~~~bash
python3 scripts/readiness_monitor.py --base-url https://learn.example.com --interval 15
~~~

连续三次检查失败输出一条 `readiness_failed`，随后连续两次就绪输出一条 `readiness_recovered`。事件为标准输出上的 JSON 行，包含 UTC 时间。探针重启后重新计数。添加 `--once` 可执行一次检查，并在未就绪时返回退出码 1。外部通知、进程保活与日志采集由部署方配置。

任务异常或最终记录失败时，心跳均会停止，未完成 claim 可按租约恢复。停机后不新派发工作，数据库 claim 等待跨越停机时会回滚或按本 token 归还；慢外部调用仍可能未退出，原线程保留记录并受已有写入 token 保护，不能在其存活时重新启动同一运行器造成线程池叠加。

API 代理按流转发请求，后端在 JSON 解码或 multipart 文件写入前限制大小。无 Content-Length 或伪报长度仍按已收到的实际字节限制，超限时关闭部分上传的临时文件。调整普通 JSON 预算不改变资料粘贴额度。本机容器已验证带长度和分块发送的超限登录请求均返回 413。目标环境仍需检查大文件上传和超时行为。

资料 / 学习空间删除会同时持久化源文件清理意图。文件被占用或权限失败时业务删除仍完成，其字节保留在账号配额中；后台及启动恢复继续按每批 32 项、5–300 秒失败退避重试。日志提示 `Uploaded file cleanup will retry` 持续出现时，应检查磁盘、权限及占用。清理记录保存在账号库中且只含相对文件名，完整备份恢复后仍可继续；损坏或手工外部路径会拒绝业务删除，需要先核对原记录与备份。
上传若在资料记录提交前被强制终止，启动时会扫描当前账号 `uploads/` 中符合服务端生成名称、但没有资料引用的普通文件，先写入同一清理意图再按原有退避删除。软链接、目录、外部路径和仍被资料记录引用的文件不会被扫描删除；清理成功前的实际字节继续计入账号容量。

TXT / Markdown 在读取和建立文本块前限制预算；Word / PPT 标题及空白内容也计入文字量。Excel 按实际内容读取，避免声明范围错误导致后续行列静默丢失；缺少范围的空行同样消耗预算。具体证据和编码猜测限制见 [资料解析与删除复核](DOCUMENT_AND_CLEANUP_REVIEW_2026-12-10.md)。

```bash
docker compose ps
docker compose logs --tail 100 backend frontend gateway
docker stats --no-stream
```

禁止将后端 8000 或前端 8080 单独发布。后端仅在受控容器网络内信任代理头，Caddy 清理来源信息再由 Nginx 转发，以便按真实来源 IP 限流。直接暴露后端会破坏这一信任条件。

## 5. 全站备份、恢复与升级

可先用[隔离压测与恢复演练](CAPACITY.md)核对模拟账号的学习记录。`--verify-restore` 会停写、备份并恢复到新目录，核对旧会话清空、关键表逐行一致和原文件校验值。`--verify-restart` 会再用新进程启动该目录并执行真实 HTTP 续答和文件重解析。准备草稿、重启与演练用时单独记录，压测的请求数和延迟不包含这些操作。实际发布仍需在目标环境验证卷挂载、权限、HTTPS 和异机取回备份。

生产使用 [server_backup.py](../scripts/server_backup.py)，打包账号库、管理员数据库、所有账号数据库和上传文件。原单用户 `data_backup.py` 不包含账号库，不能代替全站备份。

以下示例用于未启用用户映射的 Linux Docker 主机。后端镜像使用 UID/GID 10001，Compose 移除了额外权限。备份、恢复与后端使用同一用户。先在宿主机分配新的私有目录，只调整这个空目录的属主，记录输出的绝对路径。使用 rootless Docker 或用户映射时，先在预发布环境核对宿主机对应的 UID/GID。

```bash
set -eu
mkdir -p -m 0700 backups
BACKUP_DIR=$(mktemp -d "$PWD/backups/upgrade-XXXXXXXX")
sudo chown 10001:10001 "$BACKUP_DIR"
printf '%s\n' "$BACKUP_DIR"
docker compose stop frontend backend
docker compose run --rm --no-deps \
  -v "$BACKUP_DIR:/backups" --entrypoint python backend \
  /app/scripts/server_backup.py backup --data-dir /app/data \
  --output /backups/server-before-upgrade.zip
docker compose up -d --wait --wait-timeout 180
```

备份检查数据库与上传文件是否在过程中变化，检测到变化会删除不完整输出。临时快照放在备份所在磁盘，避免容器 `/tmp` 512MB 限制；磁盘须同时容纳快照与最终归档。两类归档独占创建时请求 0600，恢复根目录及账号目录请求 0700；Linux 真实权限仍需目标环境核对。归档包含密码哈希、模型 Key 等敏感数据；请使用加密的异机存储保存并定期演练恢复，计划任务应由部署环境定时调用停写备份流程。

恢复到**新目录**，原数据卷保持完整。沿用上面的 `BACKUP_DIR`，更换终端时重新指定记录的绝对路径。确认其中已有归档且 `restored-data` 尚不存在，再停写恢复。若使用异机或旧版归档，将其副本存放在新私有目录，确保容器运行用户能读取。

```bash
set -eu
sudo test -f "$BACKUP_DIR/server-before-upgrade.zip"
sudo test ! -e "$BACKUP_DIR/restored-data"
docker compose stop frontend backend
docker compose run --rm --no-deps \
  -v "$BACKUP_DIR:/backups" --entrypoint python backend \
  /app/scripts/server_backup.py restore /backups/server-before-upgrade.zip \
  --destination /backups/restored-data --material-root /app/data
export RESTORED_DATA_DIR="$BACKUP_DIR/restored-data"
docker compose -f compose.yaml -f deploy/compose.restore.yaml \
  up -d --wait --wait-timeout 180
```

恢复先限制各层清单为 64MiB，并在解压载荷之前核对所有 ZIP 成员与清单尺寸；生成备份使用相同清单上限，超限不产出归档。随后核对文件哈希、数据库完整性与路径，验证完成才发布目录，重写资料路径为 `/app/data`，并撤销全部浏览器会话。重新登录后核对各账号资料、试卷和复习记录，重新解析一份资料。恢复后继续启动、备份、更新时均须使用上述两个 Compose 文件与同一个 `RESTORED_DATA_DIR`，防止误切回旧数据卷。

升级前保留旧代码版本、镜像标签和完整备份，再构建并 `up -d --wait`。启动会迁移每个账号学习数据库；账号库通过 SQLite `user_version` 标记 v1，无版本的上一轮账号库可原地登记，保留用户、密码与会话；更高版本拒绝启动，避免旧代码误读。未来结构修改也须提供显式迁移。生产 `DATABASE_URL` 如显式配置，必须指向 `LEARNPILOT_DATA_DIR/learnpilot.db`；建议留空自动解析，避免主库不进入备份或落到临时盘。升级失败时使用旧代码 / 旧镜像与升级前备份恢复到新目录，**不对已升级数据库直接运行旧代码，不使用 `down -v` 删除生产数据**。回退会舍弃备份时间后的新写入，须明确恢复点。
