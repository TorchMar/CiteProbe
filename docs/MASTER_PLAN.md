# CiteProbe 全局项目规划书与双轨作战手册

> 本文件由项目总负责人制定，用于统一全局技术定标、两步走敏捷节奏、GPT 与 DeepSeek 的零冲突模块切分边界、Git 协作规范以及各阶段验收红线。截止日期：2026 年 12 月 20 日 23:59。

---

## 一、核心定标决策总表

| 决策维度 | 已拍板方案 | 工程与评分考量 |
| :--- | :--- | :--- |
| 主目标学者 | 上海交通大学**王瑞老师**，DBLP 唯一标识 `162/0530-15`，Google Scholar 编号 `nQv9D1YAAAAJ`，个人主页 `https://wangruinlp.github.io/` | 施引文献高度集中在 ACL Anthology 与 arXiv，公开全文获取率高；履历横跨 CNRS、NICT 与 SJTU 且 DBLP 重名超 15 人，天然具备高说服力的跨机构消歧案例；代表作兼具算法与评测基准，便于精准展示克制边界 |
| 大模型通道 | 主通道采用上海交通大学**致远一号**开放端点 `https://models.sjtu.edu.cn/api/v1`，通过 `.env` 区分快速模型与推理模型，支持校外切换至阿里云百炼兼容端点 | 零成本稳定调用，通过 `LLMClient` 内置响应缓存与 `<think>` 标签剥离逻辑，直接兼容深度推理模型结构化输出 |
| 开发推进策略 | **先用 48 小时跑通单篇 MVP 小 Demo，复盘真实边缘案例后再扩展至 4 篇代表作与三大加分项** | 避免前期在复杂细节上空转，第一时间验证端到端数据链路、全文切片质量与致远一号提示词稳定性 |
| 协作分工模式 | **总负责人**冻结契约与底座 -> **GPT 负责 Part A** -> **DeepSeek 负责 Part B** -> 合入主分支联调 | 两个功能分区物理目录隔离，仅通过已校验的 JSON 文件与 `CorpusStore` 交互，彻底消除合并冲突与互相等待 |

---

## 二、四阶段推进路线图（2026.12.05 – 2026.12.20）

### 阶段一：48 小时快速 MVP 小 Demo（12.05 – 12.07，当前最高优先级）

本阶段唯一目标是**以最短时间端到端跑通一条真实闭环**，先见真实产出，再集中打磨小细节。

- **锁定范围**：配置文件 `configs/wang_rui_mvp.yaml`。仅核查王瑞老师 **1 篇旗舰代表作**：
  - `W1`：*Element-aware Summarization with Large Language Models: Expert-aligned Evaluation and Chain-of-Thought Method*，ACL 2023，`DOI: 10.18653/v1/2023.acl-long.482`，`arXiv: 2305.13412`。
  - 选型理由：该论文同时包含核心方法 `SumCoT` 与配套专家对齐评测数据集，且 2023–2026 年后续施引开放获取率极高，单篇即可完整检验全部核心机制。
- **抽样规模**：分层抽样精查 **8 篇**施引文献，调用上限设为 60 次大模型请求。
- **阶段验收标准**：
  1. GPT 在 `feat/part-a-gpt` 跑通 `python -m citeprobe run --config configs/wang_rui_mvp.yaml --part a`，产出通过 Pydantic 校验的 `representative_works.json`、`citing_candidates.json`、`parsed_citations.json` 与 `part_a_traces.jsonl`。
  2. DeepSeek 在 `feat/part-b-deepseek` 先在 `tests/fixtures/mvp_mock` 上 100% 通过 6 篇全场景基准测试与审计零报错。
  3. 总负责人将两条分支合入 `main`，一键跑通 `--part all`，在 `runs/<run_id>_raw/` 中产出首份基于王瑞老师真实施引文献的证据表、闭合覆盖漏斗、至少包含 3 类自主触发动作的决策日志、审计报告及中文调研报告。

### 阶段二：Demo 复盘调优与 4 篇代表作全量冻结（12.08 – 12.11）

在拿到 MVP 真实输出后，团队围绕实际暴露出的具体细节集中完善，随后切换到全量配置 `configs/wang_rui_full.yaml`：

- **重点细化清单**（根据 Demo 结果按需勾选）：
  - 优化 `PyMuPDF` 对跨栏段落、数字区间角标如 `[10-14]` 与参考文献映射的召回率，必要时为本地 Docker 环境接入可选 `GROBID` 解析适配。
  - 扩充 `data/fellows_snapshot_seed.json` 为更完整的 ACL、IEEE、ACM、AAAI、ISCA 会士与两院院士静态快照，并补充对未命中高潜学者的受控官方主页核验分支。
  - 根据真实误判案例微调 `T2` 扩读触发条件与 `T5` 方法/资源边界提示词。
- **全量 4 篇代表作覆盖王瑞老师三阶段研究脉络**：
  - `W1`：*Instance Weighting for Neural Machine Translation Domain Adaptation*，EMNLP 2017（验证 NICT 时期跨机构消歧与国际机器翻译领军团队正向引用）。
  - `W2`：*SG-Net: Syntax Guided Transformer for Language Representation*，IEEE TPAMI / AAAI 2020（验证 IEEE 付费墙受阻后触发 `T3` 回退公开预印本）。
  - `W3`：*Element-aware Summarization with Large Language Models: Expert-aligned Evaluation and Chain-of-Thought Method*，ACL 2023（验证方法采用与仅资源复用的克制分流）。
  - `W4`：*Exploring Human-Like Translation Strategy with Large Language Models*，TACL 2024（验证大模型时代高频开放获取施引）。
- **阶段交付物**：每篇精查 15–18 篇施引，总计约 65–72 篇全文精读，冻结保存不可修改的原始系统运行目录 `runs/final_raw/`。

### 阶段三：三大加分项落地与人工误差审计（12.12 – 12.16）

- **加分项 2（高性价比优先）**：将单文件 HTML 报告升级为离线交互式证据溯源看板，内置覆盖漏斗图表、高声望学者团队引文关系图以及点击正文 `[W1-E01]` 标签展开右侧原文与决策轨迹抽屉。
- **加分项 1（延伸生态独立章节）**：调用 GitHub 与 HuggingFace 公开接口统计王瑞老师相关开源项目与数据集生态（如 `SumCoT`、`R-Judge`、`DeepMath-103k`），在报告末尾单列章节呈现，不与论文正文引用混算。
- **加分项 3（定量对照实验）与人工复核**：从原始输出抽取 35–40 条样本完成逐条人工核验，单独生成 `human_audit_diff.json` 剖析真实误判原因，并对比“纯大模型直接问答”、“仅用 Semantic Scholar 短句”与“本系统完整版”三组对照实验指标。

### 阶段四：设计报告、跨学者冒烟验证与封版提交（12.17 – 12.20）

- 使用另一位授课老师的 1 篇代表作执行配置级冒烟测试，证明系统具备跨学者泛化能力。
- 完成 6–8 页课程设计报告 PDF，围绕 1 个完整案例串联汇报答辩四问（判断依据所在、原文支撑理由、下一步动作依据、缺少该材料时结论如何调整）。
- 验证 `--replay-from-cache` 断网演示流畅运行并录制备用录像；彻底清理密钥与临时缓存后打包提交。

---

## 三、双轨零冲突分工与文件所有权矩阵

为确保并行开发绝对零冲突，任何成员或编程助手严禁越界修改非本人领地的文件：

| 角色 | 独占可修改目录 | 核心职责 | 严禁触碰的文件 |
| :--- | :--- | :--- | :--- |
| **总负责人（老大）** | `src/citeprobe/contracts.py`、`src/citeprobe/infra/`、`src/citeprobe/cli.py`、`configs/`、`data/`、`tests/fixtures/`、`docs/` | 契约冻结、基础设施维护、分支合并、端到端联调与最终审计 | 合并前不擅自覆写 Part A/B 内部实现 |
| **Part A（GPT 负责）** | `src/citeprobe/part_a/`、`tests/part_a/` | M1 学者跨机构消歧与锚点建档、M2 双库正向施引采集与多版本去重抽样、M3 四级公开全文瀑布流与正文切片 | `contracts.py`、`infra/`、`cli.py`、`part_b/`、`tests/fixtures/` |
| **Part B（DeepSeek 负责）** | `src/citeprobe/part_b/`、`tests/part_b/` | 高声望学者顺位核验、M4 六类引用性质状态机与 `T2`/`T4`/`T5`/`T6` 触发、M5 闭合统计、独立克制性审计器与中文字报及 HTML 渲染 | `contracts.py`、`infra/`、`cli.py`、`part_a/`、`tests/fixtures/` |

### 模块间唯一通信契约

Part A 与 Part B 之间**不产生任何跨目录函数直接调用**，全部通过以下 4 个经 `contracts.py` 强类型校验的文件完成交接：

1. `representative_works.json`：对应模型 `WorkSelectionResult`，携带代表作清单以及拆分后的 `core_method_anchors` 与 `resource_anchors`。
2. `citing_candidates.json`：对应模型 `CandidatePoolResult`，携带去重合并后的施引候选与初始漏斗计数。
3. `parsed_citations.json`：对应模型 `ParsedCorpusResult`，携带每篇施引的 `version_read`、有序自然段列表 `paragraphs` 及初步定位切片 `initial_slices`；Part B 通过共享的 `CorpusStore` 实现 `expand_context` 与 `search_sections` 按需扩读。
4. `part_a_traces.jsonl`：对应模型 `DecisionTraceEvent`，记录 Part A 产生的 `T1_Disambiguation` 与 `T3_Preprint_Fallback` 轨迹，由 Part B 读取并合并进最终 `decision_trace.jsonl`。

---

## 四、六大验收红线速查（全员必守）

| 编号 | 红线要求 | 代码层强制落点 |
| :--- | :--- | :--- |
| R1 | 严格锁定正向施引方向，绝不把目标论文参考文献当施引 | `CitingCandidate` 校验年份约束，Part A 仅查 `citations` 与 `cites` 方向 |
| R2 | 方法采用与仅资源复用严格切分 | Part A 预拆双锚点清单；Part B 触发 `T5_Resource_Downgrade`；`EvidenceRecord` 强制 `Resource_Reuse_Only` 不计入正向影响 |
| R3 | 共同作者表述严格克制 | `NotableAuthor` 强制非独作论文 `team_phrasing_required=True`；审计器校验报告须写作“某学者所在团队” |
| R4 | 核查状态与引用性质正交分离 | `EvidenceRecord` 强制 `Unverified_No_FullText` 仅配对 `Unknown_No_FullText`，缺全文严禁臆测 |
| R5 | 多版本与同篇多处提及严格去重 | Part A 合并预印本与正式版至 `merged_versions`；Part B 同篇多处引用收纳至单一证据的 `mentions` 数组 |
| R6 | 真实由中间证据触发的自主决策 | 每次 `T1` 至 `T6` 触发均须写入包含反事实说明 `conclusion_delta` 的 `DecisionTraceEvent` |

---

## 五、Git 分支协作与联调制度

1. `main` 分支始终保持可运行、测试全绿状态。
2. GPT 切出独立分支 `git checkout -b feat/part-a-gpt`，完成后执行 `python -m unittest discover -s tests -v` 与真实 `--part a` 冒烟运行并推送分支。
3. DeepSeek 切出独立分支 `git checkout -b feat/part-b-deepseek`，无需等待 GPT，直接使用 `--from-dir tests/fixtures/mvp_mock` 跑通 `--part b` 并确保全部自测与审计规则通过后推送分支。
4. 总负责人审阅两条分支的变更范围（确认无越界改动），依次合入 `main` 并执行 `python -m citeprobe run --config configs/wang_rui_mvp.yaml --part all` 完成 MVP 小 Demo 联调验收。

---

## 六、可直接复制给两位开发助手的启动指令

### 发给 GPT 的 Part A 启动指令

```text
你是 CiteProbe 项目的 Part A 核心工程师。请先完整阅读仓库内的 `docs/LAB_PART_A_GPT.md` 和 `src/citeprobe/contracts.py`。
你的任务是在第一阶段 48 小时内完成 MVP 小 Demo 的确定性学术检索与正文切片管线（王瑞老师 ACL 2023 代表作 W1 + 8 篇分层抽样施引文献）。
严格约束：
1. 新建并在 `feat/part-a-gpt` 分支开发，只允许修改 `src/citeprobe/part_a/` 和 `tests/part_a/`，严禁修改 `contracts.py`、`infra/`、`cli.py` 与 `part_b/`。
2. 复用 `citeprobe.infra.SQLiteCache`、`RateLimiter` 和 `LLMClient`，所有返回对象必须通过 `contracts.py` 强校验。
3. 严格按照 `docs/LAB_PART_A_GPT.md` 的 Task 1 到 Task 4 逐步实现并补全 `tests/part_a/` 单元测试，最后运行指导书中的全部验收命令确认通过并汇总产出路径与触发的 T1/T3 案例。
```

### 发给 DeepSeek 的 Part B 启动指令

```text
你是 CiteProbe 项目的 Part B 核心工程师。请先完整阅读仓库内的 `docs/LAB_PART_B_DEEPSEEK.md` 和 `src/citeprobe/contracts.py`。
你的任务是在第一阶段 48 小时内完成 MVP 小 Demo 的证据驱动核查状态机、高声望学者核验器、独立克制性审计器以及中文 Markdown/单文件 HTML 调研报告生成器。
严格约束：
1. 新建并在 `feat/part-b-deepseek` 分支开发，只允许修改 `src/citeprobe/part_b/` 和 `tests/part_b/`，严禁修改 `contracts.py`、`infra/`、`cli.py` 与 `part_a/`。
2. 无需等待 Part A，直接使用内置黄金测试集 `tests/fixtures/mvp_mock/` 和 `CorpusStore` 开发调试，确保 6 篇基准样本全部命中预期分类与 T2/T4/T5/T6 触发器，且通过 `RestraintAuditor` 零错误校验。
3. 严格遵守中文学术表述克制规则与无英文括注排版习惯，完成后运行指导书中的全部验收命令并汇报每个样本的分类结果、覆盖漏斗闭合情况及审计报告摘要。
```
