# 从学者身份到引用证据

[命令行](../src/citeprobe/cli.py) 接收调查配置，按五个模块生成可回查的引用结论。以 [SparseX 引用 MAD](CASE_STUDY.md) 为例，系统需要找到引用段落，再根据实验操作区分背景提及和方法采用。

```mermaid
flowchart LR
  C[学者线索或配置] --> D[M1 代表作选定]
  D --> R[M2 施引发现]
  R --> F[M3 全文切片]
  F --> V[M4 引用核查]
  V -->|上下文不足| P[段落索引]
  P -->|原文与章节| V
  V --> S[M5 审计与报告]
  S --> H[报告与证据表]
```

| 模块 | 主要职责 | 产出 |
| --- | --- | --- |
| M1 · [discovery](../src/citeprobe/discovery/) | 交叉核对学者档案、论文与合作者，选择代表作，提取方法和资源线索 | 代表作清单、身份消歧记录 |
| M2 · [retrieval](../src/citeprobe/retrieval/) | 汇总 Semantic Scholar 与 OpenAlex 施引记录，按代表作合并重复版本，在预算内挑选精查对象 | 候选池、抽样数量和检索限制 |
| M3 · [retrieval](../src/citeprobe/retrieval/) | 依次尝试网页全文、公开 PDF 和预印本，记录版本并定位引用 | 段落索引、切片及全文缺失标记 |
| M4 · [verification](../src/citeprobe/verification/) | 初判引用性质，在指代含糊时扩读，区分方法与资源，核验作者关系和引句 | 逐条证据和决策轨迹 |
| M5 · [reporting](../src/citeprobe/reporting/) | 对账候选与分类总数，复查原文和归因，生成可离线阅读的报告 | HTML 看板、Markdown 报告、证据表和审计记录 |

## 模块如何协作

[检索管线](../src/citeprobe/retrieval/pipeline.py) 执行 M1 至 M3，并将结果写入 `part_a/`。[核查管线](../src/citeprobe/verification/pipeline.py) 从这里读取数据，执行 M4 和 M5。两个阶段通过 [Pydantic 数据契约](../src/citeprobe/contracts.py) 交换 JSON 和 JSONL。`--part a` 与 `--part b` 可分开运行，原有的 `citeprobe.part_a` 和 `citeprobe.part_b` 导入入口仍然可用。

[infra](../src/citeprobe/infra/) 管理网络请求、模型调用、缓存与段落索引。核查时通过索引回到同一版本的原文。缺少全文或预算耗尽时，系统记录停止原因并保留未知状态。引用、数据集复用、方法采用和方法扩展分别统计。

## 实验复现与交付检查

[reproduction](../src/citeprobe/reproduction/) 从[实验清单](../experiments/manifest.json) 读取数据版本和预期摘要。每组实验在隔离进程内运行同一条业务管线，只读取既有缓存。[evaluation](../src/citeprobe/evaluation/) 提供独立的交付检查、历史审计和消融工具。完整复现步骤见[离线指南](REPRODUCIBILITY.md)。
