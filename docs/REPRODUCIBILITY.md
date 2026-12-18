# 离线复现手册

首次联网安装见 [README](../README.md)。精确复现首版可以在安装前执行 `git switch --detach v1.0.0`。请保留虚拟环境和仓库下的 `.cache/v1.0.0/`。在另一台机器上应重新安装依赖，不要复制虚拟环境。

## 按需下载

```sh
uv run --frozen citeprobe data fetch --scholar wang_rui
uv run --offline --frozen citeprobe doctor --scholar wang_rui
uv run --offline --frozen citeprobe reproduce --scholar wang_rui
```

将学者参数换成 `chen_lu` 可单独复现陈露组。使用 `--all` 处理两组。下载命令跳过校验通过的包。检查全部缓存可执行 `uv run --offline --frozen citeprobe data verify`。

## 判断是否成功

每组先核验 SQLite 大小和 SHA-256，再在单独的 Python 进程中执行原始流水线。子进程不加载 .env，阻止 DNS 解析与套接字连接。HTTP 404、429、连接失败等警告可能来自当年的缓存，需结合退出码及 PASS 行判断。

对代表作、候选、切片、证据表做 JSON 排序后逐文件核对 SHA-256。王瑞历史组的生态指标仅略去每次变化的生成时间。完整报告组还检查方法计数及审计结果。报告生成日期和目录可变，不比较整份 HTML 字节。

在输出目录里，`part_a/` 留存检索数据，`evidence_table.json` 提供逐条判定，`coverage_stats.json` 记录覆盖率，`audit_report.json` 提供审计结论。陈露历史组只生成检索数据。

## 故障排查

| 现象 | 处理 |
|---|---|
| GitHub 404 或权限不足 | 检查 `gh auth status` 和仓库邀请，确保当前账户能查看私有 Release |
| 提示缺包或摘要不符 | 联网重跑 data fetch。不要手改 manifest 或数据库 |
| uv 离线找不到依赖 | 在同一目录联网重跑 `uv sync --locked --python 3.13` |
| Regression 或 CacheMiss | 记录案例名与文件名，核对 Git 版本和配置，使用干净检出再试。不要联网补写冻结库 |
| Windows 控制台乱码 | PowerShell 中设置 `$env:PYTHONUTF8="1"` 后重试 |
