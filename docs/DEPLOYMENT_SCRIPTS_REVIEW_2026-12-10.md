# 2026-12-10 部署脚本增量复核

本轮只使用临时合成数据，未变更真实账号或学习数据。保留现有备份格式及新目录恢复流程。

## 修复

| 问题 | 修正与依据 |
|---|---|
| 单账号及全站恢复仅在载荷写入后核对尺寸；明显不符合清单的压缩成员仍会先被解压到磁盘 | 在读取任何载荷之前统一检查全部文件的清单属性、SHA-256 格式及 ZIP 未压缩尺寸；解压后的实际尺寸与哈希核对继续保留。两个真实 ZIP 回归先失败，修复后确认只读取清单即拒绝损坏归档，且没有发布恢复目录 |
| 清单本身通过无界 `archive.read` 解压，可能在尺寸核对前耗尽内存 | 两类恢复共享 64 MiB 清单上限，先检查 ZIP 声明大小，再以最多上限加一字节读取兜底；两类备份在创建输出前按相同 UTF-8 字节预算编码，超限不产出不可恢复的归档。4 个小预算回归先失败后通过，包含全站外层清单和拒绝时不解压清单 |
| 备份文件以默认权限创建；普通 Linux umask 022 下可能允许其他宿主用户读取模型 Key 和密码哈希。恢复目录也依赖操作者事先保护父目录 | 两类归档通过独占创建直接请求 0600，恢复根目录、全站 users 目录和各账号恢复根目录请求 0700。保留禁止覆盖已有文件的行为。Windows 测试核对传入 OS 的创建权限，POSIX 环境另核对真实权限；本轮未宣称已在 Linux 验证权限 |
| 初始化接受合法邮箱中的 `$`，直接写入 `.env` 后会被 Compose 当作变量插值，改变 ACME 联系邮箱 | 邮箱写为单引号 dotenv 字面量并正确转义邮箱中的单引号。真实 Compose CLI 复现 `o'hara+$DOMAIN@example.net` 被宿主 DOMAIN 替换；修复后 `config --environment` 保留原值 |

## 验证

- 备份相关完整回归 **23 tests OK**，包含旧版本升级与原备份回退、真实应用重新打开和重解析、双账号隔离、会话撤销、容器最终路径及本轮 8 个回归。
- 初始化 **3 tests OK**，包括真实 Docker Compose CLI 的 dotenv 插值检查。此项在缺少 CLI 或 Compose 插件的环境明确跳过，不需要 Docker daemon。
- 修改的 Python 文件编译及差异空白检查通过。

命令在项目根目录执行：

```powershell
backend/.venv/Scripts/python.exe -m unittest discover -s scripts -p 'test_*backup.py' -v
backend/.venv/Scripts/python.exe -m unittest discover -s scripts -p 'test_deploy_init.py' -v
```

本轮对 ZIP 尺寸的预检用于提前拒绝明显损坏的归档；它不代替恢复磁盘容量规划或归档来源核对。Linux 实际文件权限、容器 UID、Nginx 和 TLS 的部署验收仍需在目标环境完成。
