# 系统架构

```mermaid
flowchart LR
  C[CLI / YAML] --> D[discovery 身份消歧与选文]
  D --> R[retrieval 检索与全文切片]
  R --> J[part_a JSON 契约]
  J --> V[verification 证据与身份核验]
  V --> S[reporting 统计与审计]
  S --> H[HTML / Markdown / CSV]
  P[reproduction 数据校验与隔离执行] --> C
  H --> E[evaluation 发布检查与消融]
```

源码位于 `src/citeprobe/`。入口 `cli.py` 解析参数，`contracts.py` 定义 Pydantic 契约。共享网络客户端、模型客户端、SQLite 键值缓存和段落索引归入 `infra/`。重放以只读方式查询缓存。采集与重放共用业务代码。

`retrieval/pipeline.py` 编排 M1–M3，`verification/pipeline.py` 编排 M4–M5。选文、候选池、切片和决策轨迹仍沿用原有文件名。报告模块将数值守恒检查放在 `coverage.py`，引句、独立性与措辞检查放在 `audit.py`，HTML 模板与静态资源随包安装。

保留 `from citeprobe.part_a import run_part_a` 和 `from citeprobe.part_b import run_part_b`。直接引用旧内部子模块的外部脚本需要改用上述业务包。历史兼容规则保存在 `_legacy_baseline.py`，不要将其用于新学者。
