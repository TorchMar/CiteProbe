# CiteProbe 系统输出与证据

下载 [CiteProbe-Results-v1.0.1.zip](https://github.com/TorchMar/CiteProbe/releases/download/v1.0.1/CiteProbe-Results-v1.0.1.zip) 后完整解压。直接打开各目录的 `survey_report.html` 即可查看，浏览本地报告无需 Python、模型密钥或联网。访问论文原文链接需要网络。

建议先读王瑞自主组，再按 CASE_STUDY.md 核查其中一条引用决策。下表统计方法采用或扩展，四组定向筛选的论文对存在重叠。

| 目录 | 输入方式 | 精查记录 | 方法采用或扩展 |
|---|---|---:|---:|
| wang_rui_auto | 王瑞自主选文 | 36 | 3 |
| wang_rui_same3 | 王瑞固定三篇 | 36 | 7 |
| chen_lu_auto | 陈露自主选文 | 36 | 4 |
| chen_lu_same3 | 陈露固定三篇 | 36 | 1 |

## 文件索引

| 文件 | 核查内容 |
|---|---|
| input.yaml、固定组另附 selection.json | 实际使用的配置及对照选文 |
| part_a/representative_works.json、part_a/part_a_traces.jsonl | 代表作、身份消歧与检索过程 |
| survey_report.html、survey_report.md | 原始系统报告与看板 |
| evidence_table.csv、evidence_table.json | 表格浏览、逐字引句、来源版本及分类理由 |
| coverage_stats.json、audit_report.json | 各代表作的覆盖统计和程序审计 |
| decision_trace.jsonl | 触发补查的证据、后续动作与结论变化 |
| defense_and_report_pack.json | 系统生成的汇报与结果核对材料 |

四组报告和记录来自 2026 年 12 月 18 日的 v3 原始实验，模型两个角色均使用 deepseek-chat。未对提交的原始输出作人工改写。说明文档与案例导读独立存放。规则调整曾参考这些样本，结果不能视作独立盲测。未获取全文的记录不能作为明确负面证据。

`evaluation/` 的人工核查与消融仅对应王瑞历史 72 条基线中的 40 条样本，不能用于评估本次 v3 分类。`SHA256SUMS.txt` 列出包内文件摘要。结果包含短引文和来源链接，不含原论文文件、全文切片库或个人凭证。

## 复现入口

- [代码与安装](https://github.com/TorchMar/CiteProbe/tree/v1.0.1) · [联网运行](https://github.com/TorchMar/CiteProbe/blob/v1.0.1/docs/ONLINE.md)
- [离线复现](https://github.com/TorchMar/CiteProbe/blob/v1.0.1/docs/REPRODUCIBILITY.md) 另需授权访问 v1.0.0 的四份冻结缓存。首次下载后执行 `uv run --offline --frozen citeprobe reproduce --all`。
- [实验清单](https://github.com/TorchMar/CiteProbe/blob/v1.0.1/experiments/manifest.json) 记录算法基线、数据摘要与预期结果。联网重新采集可能因模型、数据库或限流变化而产生不同结果。
