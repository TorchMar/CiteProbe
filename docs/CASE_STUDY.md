# SparseX 是否实际使用了 MAD？

在[实验结果包](EXPERIMENTS.md)中打开 `wang_rui_auto/survey_report.html`，定位 **W1-E07**。以下是对原始记录的人工导读，未修改系统分类。编号只在王瑞自主组内有效。

## 输入和选文

`input.yaml` 使用王瑞、上海交通大学及历史机构、ORCID 和主页进行消歧。查看 `part_a/representative_works.json` 的 W1，系统选中 [Encouraging Divergent Thinking in Large Language Models through Multi-Agent Debate](https://doi.org/10.18653/v1/2024.emnlp-main.992)。原始记录综合了出版年份、署名顺位、被引情况与阶段覆盖。王瑞为九位作者中的第六位，不能据此把整项成果归于个人。

## 证据与动作

后续论文 [SparseX](https://arxiv.org/html/2606.01751v2) 在第 5.3 节 Multi-Agent System 描述了把 SparseX 接入 AutoGen 和 MAD 的实验。打开 `evidence_table.json`，搜索 W1-E07，核对引用标记 [35]、解析段落 108 和原文中的 Table 3。段落号为解析器编号，阅读网页时以章节和引文定位。

在 `decision_trace.jsonl` 依次搜索以下编号。

| 过程编号 | 触发原因 | 行动与判定 |
|---|---|---|
| TR-B2-W1-C07 | 初始短句有指代歧义 | 扩读前后文和实验章节，先将方法采用降为背景提及 |
| TR-B2-USE-W1-C07 | 仍需确认引文对应的具体实验操作 | 对照框架名称和接入实验，将背景提及改回方法采用 |

## 判断边界

依据是施引论文把 MAD 用作实验框架。只确认框架层面的使用，不能推出 SparseX 的提升来自 MAD，也不能推出某位作者亲自认可或采用了该方法。若缺少接入实验的原文，只剩相关工作中的提及，就应撤回方法采用结论，保留背景提及或待核验状态。
