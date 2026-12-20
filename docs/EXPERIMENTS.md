# 实验结果与证据索引

下载并完整解压 [CiteProbe-Results-v1.0.1.zip](https://github.com/TorchMar/CiteProbe/releases/download/v1.0.1/CiteProbe-Results-v1.0.1.zip)。每个实验目录中的 `survey_report.html` 都可以离线查看。包内的 `SHA256SUMS.txt` 列出了文件摘要。结果包提供报告、短引和判定依据，完整重放另需[授权快照](REPRODUCIBILITY.md)。

## 自主选文与固定选文

两组使用同一学者的身份配置、检索策略和预算。自主组根据身份、作品和研究阶段选出三篇代表作。固定组读取此前保存的三篇代表作，重新核验身份后检索施引论文。两组的目标作品和精查对象可能不同。两种模型角色均使用 `deepseek-chat`。

| 结果目录 | 精查 | 取得全文 | 有引句 | 引句数 | 方法采用 | 方法扩展 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `wang_rui_auto` | 36 | 34 | 33 | 66 | 1 | 2 |
| `wang_rui_same3` | 36 | 35 | 33 | 60 | 0 | 7 |
| `chen_lu_auto` | 36 | 36 | 32 | 93 | 1 | 3 |
| `chen_lu_same3` | 36 | 35 | 34 | 68 | 1 | 0 |

精查以代表作与施引论文组成的论文对为单位。一条记录可能包含多条引句。获取全文后仍可能找不到明确引句，缺少全文时保留未知状态。王瑞自主组有 15 条记录只复用了数据集，单独统计。

四组共 144 条记录，组间存在重复论文对。系统按使用线索定向选样，规则开发也参考了这批样本。上述数字不能用于推断全部施引论文的采用率或独立盲测准确率。论文中的团队行为也不能直接归为某一位作者的评价。

## 如何核对一条结论

从[王瑞自主组的 W1-E07](CASE_STUDY.md) 开始。证据编号只在对应实验内有效。

| 需要核对的内容 | 结果包内的文件 |
| --- | --- |
| 调查对象和选文 | `input.yaml`、固定组的 `selection.json`、`part_a/representative_works.json` |
| 身份消歧与检索轨迹 | `part_a/part_a_traces.jsonl` |
| 报告和交互式看板 | `survey_report.md`、`survey_report.html` |
| 引句、版本、分类和作者关系 | `evidence_table.json`、`evidence_table.csv` |
| 触发复查的原因及判断变化 | `decision_trace.jsonl` |
| 各阶段数量和程序审计 | `coverage_stats.json`、`audit_report.json`、`defense_and_report_pack.json` |

检索存在覆盖限制。王瑞两组都遇到部分 Semantic Scholar 请求返回 404，自主组的 MAD 检索还受到分页上限和 OpenAlex 连接失败的影响。陈露自主组曾遇到限流。联网重新采集时，数据源和模型的变化都可能影响结果。

## 两组历史实验

[复现清单](../experiments/manifest.json) 另含两组历史实验。王瑞旧基线 `wang_rui_old` 覆盖四篇代表作和 72 条精查记录，其中 9 条采用或扩展方法。结果包 `evaluation/` 下的 `human_audit_diff.json` 和 `ablation_metrics.json` 仅对应这套基线中的 40 条分层样本。六组重放不会重新调用模型生成消融结果。

陈露历史样例 `chen_lu_old` 只验证选文、检索和正文切片，不产生完整的核查报告。
