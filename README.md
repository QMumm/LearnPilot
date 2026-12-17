# LearnPilot AI

本地 AI 辅助学习平台，覆盖资料导入、知识点整理、试卷生成、作答判分、薄弱点诊断、专项训练和错题复习。

项目目前支持本机运行，以及单台 Linux 服务器上的多账号隔离部署。项目文档从[文档索引](docs/README.md)开始。公网部署前请阅读[部署指南](docs/DEPLOYMENT.md)。

## 功能

| 模块 | 支持内容 |
|---|---|
| 资料库 | 导入 PDF、DOCX、PPTX、XLSX、TXT、Markdown 或粘贴文本，解析内容并关联知识点 |
| 出卷 | 按资料、知识点、题型、配额、难度和时长创建试卷，检查题目与答案结构 |
| 作答与报告 | 自动保存、计时答题、客观题判分、AI 主观题评分、逐题解析和人工更正 |
| 学习分析 | 掌握度、薄弱点、学习周报、备考计划和到期错题复习 |
| 专项训练 | 知识点讲解、变式练习、即时反馈和训练小结 |
| 账号与数据 | 学习空间隔离、模型渠道设置、PDF 导出和 SQLite 备份恢复 |

## 快速开始

本机运行需要 Windows PowerShell、Python 3.12 和 Node.js 22 或更高版本。在项目根目录运行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
```

首次运行会安装依赖。按终端提示打开前端地址。默认前端端口为 `5173`，API 文档通常位于 `http://127.0.0.1:8000/docs`。按 `Ctrl+C` 停止服务。

本机开发配置默认关闭登录并绑定本地地址，请勿将开发服务器直接暴露到公网。公网服务的安全配置和验收方式见[部署指南](docs/DEPLOYMENT.md)。

## AI 模型

应用可离线运行，便于体验流程和执行确定性测试。需要在线生成和评分时，在「设置」→「AI 渠道」配置兼容 OpenAI Chat Completions 协议的服务地址、API Key 和模型名称。请确认所选服务支持该协议，并妥善保管 API Key。

也可通过环境变量配置模型。参考 [`.env.example`](.env.example)。在线模型的生成质量和评分结果取决于所用模型与资料内容，主观题评分应结合原题和评分标准复核。

## 技术栈与使用边界

- 前端使用 React、TypeScript、Vite 和 Tailwind CSS。
- 后端使用 FastAPI、SQLAlchemy、Pydantic 和 SQLite。
- 服务器部署为单机架构，每个账号使用独立数据库和上传目录。当前不支持多机横向扩容、跨账号共享课程或 PostgreSQL。
- 扫描 PDF 识别需要管理员显式配置并授权。公式和表格内容应人工核对，当前不支持手写答案判分。
- 高考数学结构预设用于辅助组卷，不代表官方命题或评分标准。

## 文档与安全

- [项目文档索引](docs/README.md)
- [使用指南](docs/USER_GUIDE.md)
- [系统架构概览](docs/ARCHITECTURE.md)
- [公网部署指南](docs/DEPLOYMENT.md)
- [安全问题报告说明](.github/SECURITY.md)

提交或发布前请确认 `.env`、`backend/data/`、`logs/`、`backups/`、上传资料、数据库和真实用户数据未进入 Git。项目采用 [MIT 许可证](LICENSE)。
