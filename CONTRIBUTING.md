# 贡献指南

感谢你愿意改进 LearnPilot AI。提交代码或文档前，可先查看[项目进展](docs/PROJECT_STATUS.md)和[开发与维护指南](docs/DEVELOPMENT.md)，了解当前实现、已知边界和本地工作流程。

## 开发环境

项目本地开发环境为 Python 3.12 和 Node.js 22。Windows PowerShell 可从仓库根目录启动：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
```

如需分别运行前后端、配置 OCR 或使用其他系统，请按[开发指南](docs/DEVELOPMENT.md)操作。

## 提交前检查

按改动范围运行适用的验证。CI 当前包含后端测试、维护脚本测试、前端类型检查与测试、前端构建，以及浏览器端到端测试。具体命令和环境要求见[开发指南](docs/DEVELOPMENT.md)及 [CI 工作流](.github/workflows/ci.yml)。

## 文档与隐私

- 面向使用者的改动请同步更新 README 或对应的 `docs/` 页面。
- 保留相对路径和可复现的命令，不写入个人机器的绝对路径。
- 示例使用虚构账号和数据。不要提交 API 密钥、密码、个人信息、真实学习资料、数据库、备份、运行日志或真实数据截图。
- 提交前检查 `git status` 和暂存差异，确认没有意外加入本地数据或生成文件。

## 拉取请求

请说明改动目的、主要影响和已运行的检查。界面变更可附上不含个人信息或真实学习数据的截图。发现安全问题时，请遵循[安全问题报告说明](.github/SECURITY.md)，不要在公开讨论中粘贴漏洞利用细节或凭证。
