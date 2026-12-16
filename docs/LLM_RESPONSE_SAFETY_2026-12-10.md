# 2026-12-10 上游模型响应资源复核

模型列表发现和 Chat Completions 原来使用 HTTPX 默认 `get` / `post`，读取完整响应后才解析或截短错误。上游即使忽略输出配额、漏报长度或返回很大的错误页，程序也会先把全部内容装入内存。仅改成 `iter_bytes(chunk_size=...)` 仍不足：HTTPX 先解压一个完整传输块，再将结果分片，单个高压缩比块仍可能大量分配内存。

本轮使用真实 HTTPX `MockTransport` 与可追踪 `SyncByteStream` 构造响应，初次定向回归得到 **21 failed / 4 passed**，未调用真实模型或付费网络。

## 修改

- 模型列表、聊天成功 / 错误响应及 JSON 模式兼容重发共用受限的流式读取。
- 解压后的响应最多 **4MiB**；未压缩传输同限，压缩传输另限 **8MiB**。Content-Length 仅用于提前拒绝，实际逐块字节继续累计。
- 仅协商 `gzip, deflate`，使用 zlib 的 `max_length` 限制每次解压分配，不先生成无界解压结果。支持 zlib 包装 / 原始 deflate、分片头与连续 gzip 成员；所有成员共享预算。
- 未协商的压缩算法与叠加编码直接拒绝；gzip / deflate 截断或损坏由现有通信错误路径处理。若中转站仅支持其他算法，应允许 gzip、deflate 或不压缩输出。
- 超限立即关闭响应、停止读取、不重试或 JSON 模式降级，避免重复消耗流量或模型费用；只返回固定错误，不回显上游载荷或密钥。
- 隐私回归原有手写 `Client.get/post` 测试替身改为实际 HTTPX transport，保留凭据 / URL 查询脱敏断言。

## 验证

新增响应资源测试 **35 项**，覆盖模型列表、成功 / 错误、缺少 / 伪报 / 超限 Content-Length、压缩预算、精确边界、连续 gzip、未协商编码、截断流、兼容重发及真实设置测试 API 的安全错误响应。所有超限流验证关闭连接、不读取尾部、不发起额外模型请求。

受影响的资源、中转兼容、设置、Provider 响应、隐私与数据完整性测试共 **163 passed**，仍有原有 Starlette / httpx TestClient 弃用提示。命令在 `backend` 目录执行：

```powershell
.venv/Scripts/python.exe -m pytest tests/test_llm_response_limits.py tests/test_deepseek.py tests/test_relay.py tests/test_audit_second_pass.py tests/test_audit_data_integrity.py tests/test_settings.py tests/test_generation_error_privacy.py -q -p no:cacheprovider --basetemp=../logs/pytest-llm-budget-contract-final-20261210
```

该预算限制单次响应大小，不代表已验证公网并发容量、真实模型语义质量或目标容器网络行为。
