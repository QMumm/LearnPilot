# 2026-12-07 隔离安装复现

本轮在工作区 `logs/` 创建独立环境，未修改现有 `backend/.venv`、前端 `node_modules` 或真实学习数据。以下均为本地结果，不代表远端 CI 或所有操作系统的兼容性。

## 后端

Windows x64，Python 3.12.14。使用项目可运行的 Python 3.12 创建新 venv，`include-system-site-packages = false`，再由该环境安装 `backend/requirements-dev.txt`，其中包含完整锁定的运行依赖。

安装使用公开 PyPI、pip 隔离模式、单次请求 12 秒超时和零次网络重试。首次安装在下载完成后的包安装阶段达到 180 秒总时限；保留该失败记录后，在同一独立新 venv 中续装，77 秒完成。此次验证证明新环境可安装并运行，但不是一次无中断安装，也不是禁用缓存的冷安装。

| 检查 | 结果 |
|---|---|
| 创建独立 venv | 通过 |
| 锁文件安装续跑 | 通过，未修改依赖版本 |
| `python -m pip check` | 通过：No broken requirements found |
| `python -m pytest -q -p no:cacheprovider` | 321 passed；包含本轮抽取报告与 `0003_extraction_report` 迁移改动 |
| 警告 | 1 条既存 Starlette/httpx 测试客户端弃用警告 |

测试在 `backend` 目录执行，临时目录位于本次验证目录，conftest 使用隔离数据库与 Mock 模型。结果、命令和锁文件 SHA-256 位于 `logs/environment-repro-20261207-7e6a2896/verification.json`；具体输出见同目录 `create-venv.log`、`install.log`、`install-retry.log`、`pip-check.log` 和 `pytest.log`。

## 前端

Windows x64，Node.js 24.14.0、npm 11.18.0。复制当时的源码、配置和 package-lock 到独立目录，使用 `npm ci --ignore-scripts=false --prefer-offline --fetch-retries=0 --fetch-timeout=12000 --no-audit --no-fund` 安装。

安装脚本明确启用，允许使用已有 npm 缓存；这不是冷缓存或 Node 22 复现。

| 检查 | 结果 |
|---|---|
| 独立目录 `npm ci` | 通过，34 秒 |
| `npm test` | 56 passed |
| `npm run build` | 类型检查及生产构建通过 |

源码逐文件 SHA-256、命令与结果位于 `logs/frontend-install-20261207-c70916c9/verification.json`。该快照用于安装复现，时间早于本轮资料抽取提示的后续前端修改；最新业务页面的验证以当前工作区测试记录为准。

## 尚未覆盖

可发现的 Node 版本为 24.14.0 和 24.22.3，没有 Node 22；未安装系统运行时。Node 22 标准安装、冷缓存安装、Linux 环境和远端 CI 仍需各自验证。安装日志未记录模型密钥或完整 pip 配置，也未调用真实模型。
