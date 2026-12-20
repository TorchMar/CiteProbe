# 更新记录

## [v1.0.1](https://github.com/TorchMar/CiteProbe/releases/tag/v1.0.1)

- 联网调查的两个模型角色默认使用 `deepseek-chat`。显式配置仍优先，历史基线重放保留原推理模型。
- 提供四组实验结果包、联网调查指南和 SparseX 引文核查案例。离线复现继续使用 v1.0.0 快照。

## [v1.0.0](https://github.com/TorchMar/CiteProbe/releases/tag/v1.0.0)

- 按选文、检索、核验、报告和评测组织代码，保留命令行入口和数据契约。
- 支持四份授权快照的下载、校验与隔离执行，覆盖王瑞和陈露的六组实验。
- 引入 uv 锁文件、Ruff、类型检查和三平台持续集成。
