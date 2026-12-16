# 2026-12-10 多人部署实施记录

用户明确选择公网多人使用。本轮在已有未提交优化上增量修改，未重置原有工作，也未操作真实用户学习数据或调用付费模型。

## 实施顺序与结果

| 优先级 | 原有缺口 | 本轮落实 |
|---|---|---|
| P0 | 无账号，所有学习与模型接口公开 | 管理员初始密码 secret、邀请账号、scrypt 密码、随机会话及令牌哈希、会话期限、改密 / 停用 / 注销撤销、同源 Origin 检查、持久化登录限流 |
| P0 | 所有账号读取同一个学习库、上传目录与配置 | ContextVar 账号上下文、每账号 SQLite 与 uploads；默认本机数据归初始管理员；普通账号不继承环境模型 Key；检索缓存含账号标识 |
| P0 | 后台线程及心跳不继承 HTTP 上下文 | 队列项携带 namespace、执行 / 租约 / 心跳绑定账号、逐账号恢复与迁移；后台线程全站受限，避免每账号新建线程池 |
| P1 | 任意模型地址、无使用配额 | 运营方 HTTPS 域名白名单；账号任务数与上传容量；Office 展开 / PDF 页数 / 字符 / 表格范围预算；容器内存与 PID 限制 |
| P1 | 生产启动仅有开发脚本 | 前后端 Dockerfile、非 root 与只读根目录、Caddy HTTPS、Nginx SPA / API / SSE、持久卷、健康检查、日志轮转、私有服务端口 |
| P1 | 原备份不含账号库与其他账号 | 全站离线备份、双层清单及哈希、新目录原子恢复、最终容器路径重写、恢复撤销会话、保留旧卷的 override |
| P2 | 本地检查不能覆盖部署链 | 初始化脚本、原生 HTTP 冒烟、Linux 容器构建 / 路由 / 账号隔离 / 备份恢复 CI、Windows + Linux 后端 CI 矩阵及部署运维说明 |

选择每账号独立 SQLite 而非向全部旧表追加 owner_id，是因为现有产品是独立个人学习闭环，账号间没有共享课程需求；独立数据库将历史接口、聚合统计、设置与任务一起隔离，并降低遗漏某条过滤条件的风险。该实现面向单服务器，不宣称多实例或高并发能力。

交叉复核发现并修正：代理 IP 导致全站共用登录限流桶；批量上传超过任务名额时的部分入库；后台恢复被新任务配额阻断；容器内 512MB 临时盘不足以保存全站快照；恢复后的资料路径必须指向最终挂载位置；密钥 bind mount 必须允许 UID 10001 读取。账号库只保存凭据哈希，学习数据库仍包含用户配置的模型 Key，须依赖磁盘及备份访问控制保护。

## 验证证据

- 后端完整 `pytest`：**580 passed**（原 560 + 本轮 20），含真实 HTTP Cookie / 账号、会话过期、退出 / 改密 / 停用撤销、匿名访问拒绝、Origin、模型白名单、资料与试卷 / 作答 / PDF 跨账号拒绝、同 ID 检索缓存、独立后台线程上下文、整批配额拒绝无残留、压缩 Office 及稀疏表预算。保留一条既有 Starlette / httpx 弃用警告。
- 前端 Vitest：**82 passed**；Edge Playwright：**42 passed**；类型检查与生产构建通过。新增浏览器场景覆盖登录 / 管理账号、服务不可用、业务 401 清草稿、跨标签退出和改密。账号 UI 浏览器测试使用受控路由，不代替真实 TLS 测试。
- 维护脚本完整 unittest：**50 tests OK**，包含本轮 6 项全站备份恢复与 2 项初始化检查；真实新建管理员与普通账号 → 备份 → 新目录恢复 → 各账号登录 / 资料隔离 / 重解析已通过。
- `deploy_smoke.py` 已针对原生隔离后端及临时标准库代理完成 5 组 HTTP 检查，包含真实 Cookie、两个独立账号、异步任务和 SSE；仅用合成资料与 Mock。临时代理验证脚本与接口契约，**不能代替实际 Nginx**。
- 生产 Compose、CI override 与恢复 override 的 `config --quiet` 通过；5 份 YAML 可解析；`pip check` 与 `git diff --check` 通过。

复跑命令（项目根目录；pytest 的 basetemp 每次用新目录）：

```powershell
Push-Location backend
.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider --basetemp=../logs/pytest-public-release-final-20261210
Pop-Location
backend/.venv/Scripts/python.exe -m unittest discover -s scripts -p 'test_*.py' -q
Push-Location frontend
npm run typecheck
npm test
npm run build
$env:E2E_BROWSER_CHANNEL = 'msedge'
npm run test:e2e
Pop-Location
docker compose --env-file deploy/.env.example config --quiet
```

## 尚待目标环境验收

本机 Docker 客户端存在，但 daemon 未运行；未构建或启动实际镜像，未签发 HTTPS 证书，也未触发远端 CI。Linux 锁依赖新增 uvicorn 标准功能的 uvloop 条件 pin，其实际安装由 Linux / 容器 CI 验证。真实命题与判分质量、复杂真实资料、并发容量、费用和磁盘增长仍待实际样例及服务器验证。

部署入口为 [部署指南](DEPLOYMENT.md)。本轮实现是可部署、可复核的代码和运行配置，实际公网开放应以目标环境验收为准。
