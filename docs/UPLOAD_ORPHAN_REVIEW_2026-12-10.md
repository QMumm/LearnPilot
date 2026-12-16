# 上传中断与孤儿文件复核

上传流程需要先写入托管目录，再在同一请求中提交 `Material` 和任务记录。强制终止、容器 OOM 或宿主掉电可能发生在这两个动作之间，留下符合生成命名规则但没有数据库引用的文件。此前容量只统计 `Material.size_bytes` 和删除清理意图，因此这些文件既不会自动删除，也不会占用账号容量。

启动阶段现在在每个账号的数据库与上传目录准备完成后扫描托管目录。只有普通文件、服务端生成的 32 位 ID 加扩展名、且没有资料引用、资料 ID 或已有清理意图的文件，才会写入现有 `upload-cleanup:<material_id>` 意图；扫描不跟随链接，不处理目录或无法确认归属的路径。意图创建后沿用现有清理重试和容量统计，删除失败期间仍占用配额。

回归模拟进程中断留下无引用文件、存在引用的文件、删除权限暂时失败和同 ID 但路径不匹配的文件。合成文件只在隔离测试目录中创建，不调用模型。针对测试：`backend/.venv/Scripts/python.exe -m pytest tests/test_orphan_upload_reconciliation.py -q -p no:cacheprovider --basetemp=../logs/pytest-orphan-cleanup-green-20261210`，3 passed。

仍需在 Linux 容器中演练 SIGKILL / OOM 后重启、宿主权限和磁盘只读场景；本地 Docker daemon 未运行。
