# CiteProbe 全局项目规划书与双轨作战手册

> 本文件由项目总负责人制定，用于统一全局技术定标、两步走敏捷节奏、双轨零冲突模块切分边界（阶段一、二由 GPT 与 DeepSeek 协作完成，自阶段三起 Part A 与 Part B 均由 GPT 承担）、Git 协作规范以及各阶段验收红线。截止日期：2026 年 12 月 20 日 23:59。

---

## 一、核心定标决策总表

| 决策维度 | 已拍板方案 | 工程与评分考量 |
| :--- | :--- | :--- |
| 主目标学者 | 上海交通大学**王瑞老师**，DBLP 唯一标识 `162/0530-15`，Google Scholar 编号 `nQv9D1YAAAAJ`，个人主页 `https://wangruinlp.github.io/` | 施引文献高度集中在 ACL Anthology 与 arXiv，公开全文获取率高；履历横跨 CNRS、NICT 与 SJTU 且 DBLP 重名超 15 人，天然具备高说服力的跨机构消歧案例；代表作兼具算法与评测基准，便于精准展示克制边界 |
| 大模型通道 | 主通道采用上海交通大学**致远一号**开放端点 `https://models.sjtu.edu.cn/api/v1`，通过 `.env` 区分快速模型与推理模型，支持校外切换至阿里云百炼兼容端点 | 零成本稳定调用，通过 `LLMClient` 内置响应缓存与 `<think>` 标签剥离逻辑，直接兼容深度推理模型结构化输出 |
| 开发推进策略 | **先用 48 小时跑通单篇 MVP 小 Demo，复盘真实边缘案例后再扩展至 4 篇代表作与三大加分项** | 避免前期在复杂细节上空转，第一时间验证端到端数据链路、全文切片质量与致远一号提示词稳定性 |
| 协作分工模式 | **总负责人**冻结契约与底座 -> **GPT-A 负责 Part A** -> **GPT-B 负责 Part B** -> 合入主分支联调 | 阶段一、二由 GPT 与 DeepSeek 分轨完成并合入；自阶段三起 Part A 与 Part B 均由 GPT 承担，物理目录严格隔离，仅通过已校验的 JSON 文件与 `CorpusStore` 交互，彻底消除合并冲突与互相等待 |

---

## 二、四阶段推进路线图（2026.12.05 – 2026.12.20）

### 阶段一：48 小时快速 MVP 小 Demo（12.05 – 12.07，已完成）

本阶段已顺利合入 `feat/part-a-gpt` 与 `feat/part-b-deepseek` 两条开发分支并清理远端旧分支，全仓库 39 项单元测试全绿，并在 `runs/mvp_stage1_raw/` 冻结产出首份真实端到端结果：

- **实际运行结果**：王瑞老师 ACL 2023 代表作 `W1` 双库采集 155 条施引，去重合并为 142 篇独立施引，分层精查 8 篇（其中 7 篇命中 `L1_arxiv_html`、1 篇 IEEE 论文合规归档 `L4_none`），最终识别 1 篇跨任务方法扩展、过滤 6 篇背景提及、归档 1 篇全文缺失未知项，`audit_report.json` 以 0 违规通过。
- **复盘暴露的四大调优项**（直接驱动阶段二双轨任务）：
  1. 共享配置与名录层面：`wang_rui_full.yaml` 中 `W2` 的旧 DOI `3046848` 与预印本 `1908.05147` 有误，且两份配置沿用旧 DBLP 标识 `162/0530-15`；静态会士快照仅 24 条种子。总负责人已在 `main` 分支先行修正配置并扩充至 70 位已核验会士与两院院士。
  2. Part A 层面：Semantic Scholar 渠道命中的候选施引缺少 OpenAlex 作者 ID 与 `h_index` 指标，导致真实样本零触发 `T4_Prestige_Verification`；L3 预印本精确标题检索对期刊改名过于敏感；四篇全量还需补齐多版本施引并集与可选 GROBID 解析。
  3. Part B 层面：提示词未附带 `[Para idx]` 导致 `evidence_table.json` 中出现相对段落序号错位及 `W1-E03` 误抽 `Pu et al., 2023` 等无关引文句；`T2_Context_Expansion` 对纯 `Related Work` 背景提及过度触发（7 篇中触发 5 次均无分类翻转）；需补齐连字符姓名归一化与受控主页核验。

### 阶段二：Demo 复盘调优与 4 篇代表作全量冻结（12.08 – 12.11，已完成）

本阶段已合入双轨调优并在主分支 `main` 完成集成修复与回归验证，基于全量配置 `configs/wang_rui_full.yaml` 冻结生成不可变全量运行目录 `runs/final_raw/`：

- **实际运行与冻结结果**：4 篇代表作 `W1` 至 `W4` 累计采集 1145 条施引记录，去重合并为 671 篇独立施引，按配额分层精查 72 篇（每篇 18 篇），其中 60 篇成功解析全文（总体全文率 83.3%：`L1_arxiv_html` 32 篇、`L2_acl_pdf` 16 篇、`L3_preprint_fallback` 12 篇），12 篇全文缺失合规归档为未知项。最终认定 9 篇正向实质影响（3 篇 `Method_Adoption`、6 篇 `Method_Extension`）、4 篇仅资源复用 `Resource_Reuse_Only`、2 篇负面评价与局限 `Negative_Or_Limitation`、45 篇泛泛背景提及 `Background_Mention`；`decision_trace.jsonl` 共 141 条轨迹完整覆盖 `T1` 至 `T6` 全部 6 类触发器（依次为 1、9、12、103、4、12 条）；`survey_report.md` 与 `survey_report.html` 的 `合计` 行严格闭合，72 条证据引文通过 `CorpusStore` 全文回查，`audit_report.json` 以 0 违规通过，85 项单元测试与零外网 `--replay-from-cache` 重放一致通过。

- **总负责人前置底座已就绪**（位于 `main`）：
  - `configs/wang_rui_mvp.yaml` 与 `configs/wang_rui_full.yaml` 已更新为真实 DBLP 标识 `w/RuiWang15` 与 ORCID `0000-0001-8007-2503`；
  - `configs/wang_rui_full.yaml` 中 `W2` 已修正为 IEEE TPAMI 真实 DOI `10.1109/TPAMI.2020.3046683` 与预印本 `2012.13915`，总 HTTP 预算上调至 `900`；
  - `data/fellows_snapshot_seed.json` 已由 24 条扩充至 70 条经官方名录核验的 ACL、IEEE、ACM、AAAI、ISCA 会士与两院院士（覆盖 2025 年 ACL Fellow `Yue Zhang` 等关键学者）。
- **双轨分工与阶段二实验指导书**：
  - **Part A（GPT，分支 `feat/stage2-part-a-gpt`）**：严格按 [docs/LAB_STAGE2_PART_A_GPT.md](LAB_STAGE2_PART_A_GPT.md) 执行——补齐四篇代表作双锚点、落地 OpenAlex 单作品免费补全与 Semantic Scholar `POST /author/batch` 双通道作者声望补齐、合并代表作双版本 OpenAlex 施引、增强 L2/L3 预印本二次检索与可选 GROBID 解析适配器。
  - **Part B（DeepSeek，分支 `feat/stage2-part-b-deepseek`）**：严格按 [docs/LAB_STAGE2_PART_B_DEEPSEEK.md](LAB_STAGE2_PART_B_DEEPSEEK.md) 执行——修复 `[Para idx]` 段落真值绑定与无关引文句过滤、收敛 `T2` 触发阈值并聚焦长文扩读、升级连字符与中间名归一化及受控 `official_homepage` 核验、为四篇全量报告增加确定性漏斗合计行与合著者别名审计。
- **全量 4 篇代表作覆盖王瑞老师三阶段研究脉络**：
  - `W1`：*Instance Weighting for Neural Machine Translation Domain Adaptation*，EMNLP 2017，`DOI: 10.18653/v1/D17-1155`（验证 NICT 时期跨机构消歧与国际机器翻译领军团队正向引用）。
  - `W2`：*SG-Net: Syntax Guided Transformer for Language Representation*，IEEE TPAMI，`DOI: 10.1109/TPAMI.2020.3046683`，`arXiv: 2012.13915`（验证 IEEE 付费墙受阻后触发 `T3` 回退公开预印本）。
  - `W3`：*Element-aware Summarization with Large Language Models: Expert-aligned Evaluation and Chain-of-Thought Method*，ACL 2023，`DOI: 10.18653/v1/2023.acl-long.482`，`arXiv: 2305.13412`（验证方法采用与仅资源复用的克制分流）。
  - `W4`：*Exploring Human-Like Translation Strategy with Large Language Models*，TACL 2024，`DOI: 10.1162/tacl_a_00642`，`arXiv: 2305.04118`（验证大模型时代高频开放获取施引）。
- **阶段二合入与封版验收红线**：
  1. 两条分支各自满足零领地越界与全套单元测试通过；
  2. 合入 `main` 后一键执行 `python -m citeprobe run --config configs/wang_rui_full.yaml --part all --run-id final`，在 `runs/final_raw/` 冻结 4 篇代表作总计约 65–72 篇全文精查原始产物；
  3. `runs/final_raw/` 须满足：四篇漏斗与合计行 100% 闭合；真实触发 `T1`–`T6` 中至少 5 类高质量自主决策（必含 `T1`、`T2`、`T3`、`T4`、`T6`，并力争覆盖真实 `T5`）；每条证据的 `para_idx` 与 `verbatim_quote` 精确可回查；`audit_report.json` 中 `passed` 为 `true` 且支持 `--replay-from-cache` 零外网完整重放。

### 阶段三：三大加分项落地与人工误差审计（12.12 – 12.16，当前执行）

- **加分项 2（高性价比优先）**：将单文件 HTML 报告升级为离线交互式证据溯源看板，内置覆盖漏斗图表、高声望学者团队引文关系图以及点击正文 `[W1-E01]` 标签展开右侧原文与决策轨迹抽屉，并对自引及核心合作者合著样本进行透明独立性披露。
- **加分项 1（延伸生态独立章节）**：调用 GitHub 与 HuggingFace 公开接口统计王瑞老师相关开源项目与数据集生态（如 `SG-Net`、`SumCoT`、`MAPS-mt`、`R-Judge`、`DeepMath-103K`、`DeepMath-Zero-7B`），在报告末尾单列章节呈现，不与论文正文引用混算。
- **加分项 3（定量对照实验）与人工复核**：从冻结全量输出 `runs/final_raw/` 分层抽取 40 条样本（`W1`–`W4` 每篇 10 条）完成逐条人工核验，单独生成 `human_audit_diff.json` 剖析真实误判原因（重点剖析 `W4-E18`、`W4-E04`、`W4-E06`、`W4-E08`、`W3-E15` 等边界），并对比纯大模型直接问答、仅用 Semantic Scholar 短句与本系统完整版三组对照实验指标。

- **总负责人前置底座已就绪**（位于 `main`）：
  - `src/citeprobe/contracts.py` 已增量冻结 `EcosystemTargetHint`、`EcosystemImpactResult`、`ErrorCauseCode`、`HumanAuditItem`、`HumanAuditDiffResult`、`AblationSystemMetrics` 与 `AblationBenchmarkResult`；
  - `src/citeprobe/cli.py` 已新增 `audit-ablation` 子命令入口并扩展 `verify-fixtures` 对生态夹具与 40 样本审计种子的校验；
  - `configs/wang_rui_full.yaml` 已增补 `ECO-01` 至 `ECO-07` 共 7 项经核实的 GitHub 与 HuggingFace 生态目标；`configs/wang_rui_mvp.yaml` 保持空列表以确保既有单篇单测零额外网络请求；
  - `tests/fixtures/mvp_mock/ecosystem_impact.json` 模拟夹具与 40 条分层冻结审计种子 `data/final_raw_audit_sample_40.json` 已就位。
- **双轨 GPT 分工与阶段三实验指导书**：
  - **Part A（GPT-A，分支 `feat/stage3-part-a-gpt`）**：严格按 [docs/LAB_STAGE3_PART_A_GPT.md](LAB_STAGE3_PART_A_GPT.md) 执行——实现 GitHub 与 HuggingFace 开源生态采集器、40 样本逐条人工误差审计 `human_audit_diff.json` 与三组定量消融对照评测 `ablation_metrics.json`。
  - **Part B（GPT-B，分支 `feat/stage3-part-b-gpt`）**：严格按 [docs/LAB_STAGE3_PART_B_GPT.md](LAB_STAGE3_PART_B_GPT.md) 执行——升级单文件零外链离线交互式证据溯源看板、补充目标学者与核心合作者重叠透明标注、渲染延伸生态隔离章节并落盘 `AUD-ECOSYSTEM` 审计红线。
- **阶段三合入与验收红线**：
  1. 两条分支各自保持零领地越界与全套单元测试通过，绝不改写或删除 `runs/final_raw/`、`runs/mvp_stage1_raw/`、`.cache/citeprobe_cache.sqlite3` 与 `.env`；
  2. `survey_report.html` 在断网离线条件下流畅运行交互漏斗图、团队关系图、多维筛选与右侧 `[W1-E01]` 原文及反事实抽屉溯源，零外链 CDN 依赖；
  3. 开源生态数据严格隔离于报告末尾独立章节，绝不混入正文正向施引篇数，并完整兼容 `--replay-from-cache` 断网重放；
  4. `citeprobe audit-ablation` 稳定输出符合契约的 `human_audit_diff.json`、`ablation_metrics.json` 与 `ablation_summary.md`，清晰展现完整系统在引用真实性、资源切分与克制合规上的定量优势。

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
| **Part A（GPT-A 负责）** | `src/citeprobe/part_a/`、`tests/part_a/` | M1 学者跨机构消歧与锚点建档、M2 双库正向施引采集与多版本去重抽样、M3 四级公开全文瀑布流与正文切片、阶段三开源生态采集与 40 样本审计消融评测 | `contracts.py`、`infra/`、`cli.py`、`part_b/`、`tests/fixtures/` |
| **Part B（阶段三起由 GPT-B 负责，前两阶段由 DeepSeek 完成）** | `src/citeprobe/part_b/`、`tests/part_b/` | 高声望学者顺位核验、M4 六类引用性质状态机与 `T2`/`T4`/`T5`/`T6` 触发、M5 闭合统计、独立克制性审计器、自引边界标注、延伸生态隔离渲染与交互式 HTML 看板 | `contracts.py`、`infra/`、`cli.py`、`part_a/`、`tests/fixtures/` |

### 模块间唯一通信契约

Part A 与 Part B 之间**不产生任何跨目录函数直接调用**，全部通过以下经 `contracts.py` 强类型校验的文件完成交接：

1. `representative_works.json`：对应模型 `WorkSelectionResult`，携带代表作清单以及拆分后的 `core_method_anchors` 与 `resource_anchors`。
2. `citing_candidates.json`：对应模型 `CandidatePoolResult`，携带去重合并后的施引候选与初始漏斗计数。
3. `parsed_citations.json`：对应模型 `ParsedCorpusResult`，携带每篇施引的 `version_read`、有序自然段列表 `paragraphs` 及初步定位切片 `initial_slices`；Part B 通过共享的 `CorpusStore` 实现 `expand_context` 与 `search_sections` 按需扩读。
4. `part_a_traces.jsonl`：对应模型 `DecisionTraceEvent`，记录 Part A 产生的 `T1_Disambiguation` 与 `T3_Preprint_Fallback` 轨迹，由 Part B 读取并合并进最终 `decision_trace.jsonl`。
5. `ecosystem_impact.json`（阶段三可选，对应模型 `EcosystemImpactResult`）：当配置包含 `ecosystem_targets` 时由 Part A 生成，由 Part B 在报告末尾单列隔离章节渲染并受 `AUD-ECOSYSTEM` 审计。

此外，阶段三独立子命令 `audit-ablation` 读取只读种子 `data/final_raw_audit_sample_40.json`，输出 `human_audit_diff.json`（`HumanAuditDiffResult`）、`ablation_metrics.json`（`AblationBenchmarkResult`）与 `ablation_summary.md`。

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
2. GPT-A 从最新 `main` 切出独立分支 `git checkout -b feat/stage3-part-a-gpt`，完成后执行全套单测、`--part a` 与 `audit-ablation` 验收并推送分支。
3. GPT-B 从最新 `main` 切出独立分支 `git checkout -b feat/stage3-part-b-gpt`，无需等待 GPT-A，直接使用已包含 `ecosystem_impact.json` 的 `tests/fixtures/mvp_mock` 跑通 `--part b` 并确保全部自测与审计规则通过后推送分支。
4. 总负责人审阅两条分支的变更范围（确认无越界改动且未破坏冻结的 `runs/final_raw/` 与缓存基线），依次合入 `main` 并完成阶段三端到端联调与 `--replay-from-cache` 离线复核验收。

---

## 六、可直接复制给两位 GPT 开发助手的阶段三启动指令（当前执行）

### 发给 GPT-A 的阶段三 Part A 启动指令

```text
你是 CiteProbe 项目的 Part A 核心工程师，代号 GPT-A。阶段二四篇代表作全量已合入 main 并在 runs/final_raw/ 冻结产出，现在正式进入阶段三（开源生态扩展采集、40 样本人工误差审计与三组定量消融对照实验）。
请先完整阅读仓库内的 `docs/LAB_STAGE3_PART_A_GPT.md`、`docs/MASTER_PLAN.md`、`src/citeprobe/contracts.py` 和 `src/citeprobe/cli.py`。
严格约束：
1. 从最新 `main` 切出新分支 `feat/stage3-part-a-gpt`，只允许修改或新增 `src/citeprobe/part_a/` 与 `tests/part_a/`，严禁触碰 `contracts.py`、`infra/`、`cli.py`、`configs/`、`data/`、`part_b/` 与 `tests/fixtures/`。
2. 严禁读取、修改或提交 `.env`，严禁修改或删除 `runs/final_raw/`、`runs/mvp_stage1_raw/` 与 `.cache/citeprobe_cache.sqlite3`；始终保持 `M1 -> M2 -> M3` 原有 HTTP 预算与缓存键完全兼容 `--replay-from-cache`。
3. 按 `docs/LAB_STAGE3_PART_A_GPT.md` 的 Task 1 到 Task 3 逐项落实：
   - 扩展 `part_a/_http.py` 的受控 GitHub 与 HuggingFace 白名单与可选令牌隔离，新建 `part_a/ecosystem_collector.py` 采集 `configs/wang_rui_full.yaml` 中的 7 项生态目标（`ecosystem_targets` 为空时零请求），并在 `part_a/pipeline.py` 于 `M3` 之后独立落盘 `ecosystem_impact.json`；
   - 新建 `part_a/ablation_benchmark.py` 实现 `run_audit_and_ablation`，读取 `data/final_raw_audit_sample_40.json` 逐条完成 40 样本人工金标准审计 `human_audit_diff.json`（重点标注 `W4-E18`、`W4-E04`、`W4-E06`、`W4-E08`、`W3-E15`、`W3-E07` 的综述过判、基线对比、资源切分与自引合著边界），并运行 `direct_llm_qa`、`s2_snippet_only`、`citeprobe_full` 与 `citeprobe_full_third_party` 定量对照评测输出 `ablation_metrics.json` 与纯中文总结 `ablation_summary.md`（中文名词后禁加英文括号注释）；
   - 新建 `tests/part_a/test_stage3_part_a.py` 补全离线单元测试。
4. 完成后使用 `python -B` 运行 `verify-fixtures`、全套 `unittest`、`--config configs/wang_rui_full.yaml --part a --run-id stage3_part_a` 与 `audit-ablation --out-dir runs/stage3_ablation_raw`（含 `--replay-from-cache` 验证），清理 `__pycache__` 与临时目录（不提交 `runs/`），推送 `origin feat/stage3-part-a-gpt` 并发起 PR 汇报生态指标摘要、40 样本审计准确率与三组消融对比结果。
```

### 发给 GPT-B 的阶段三 Part B 启动指令

```text
你是 CiteProbe 项目的 Part B 核心工程师，代号 GPT-B（阶段三起由你接手维护 Part B）。阶段二已合入 main 且总负责人已预先就位阶段三契约、模拟生态夹具 `tests/fixtures/mvp_mock/ecosystem_impact.json` 与 40 样本种子，现在正式进入阶段三（离线交互式溯源看板、自引边界透明标注与延伸生态隔离渲染）。
请先完整阅读仓库内的 `docs/LAB_STAGE3_PART_B_GPT.md`、`docs/MASTER_PLAN.md`、`src/citeprobe/contracts.py`、`src/citeprobe/part_b/pipeline.py` 和 `src/citeprobe/part_b/auditor_and_reporter.py`。
严格约束：
1. 从最新 `main` 切出新分支 `feat/stage3-part-b-gpt`，只允许修改或新增 `src/citeprobe/part_b/` 与 `tests/part_b/`，严禁触碰 `contracts.py`、`infra/`、`cli.py`、`configs/`、`data/`、`part_a/` 与 `tests/fixtures/`。
2. 无需等待 GPT-A，直接使用 `tests/fixtures/mvp_mock/`（已自带 `ecosystem_impact.json`）并行开发调试；绝不修改或删除 `runs/final_raw/`、`runs/mvp_stage1_raw/`、`.cache/citeprobe_cache.sqlite3` 与 `.env`。
3. 严格保持既有 `run_part_b_m5`、`_render_html`、`RestraintAuditor.audit` 的向后兼容签名与全部既有测试断言（包括单文件 HTML 零外链 CDN、无英文括号夹注等红线）。
4. 按 `docs/LAB_STAGE3_PART_B_GPT.md` 的 Task 1 到 Task 4 逐项落实：
   - 升级 `_render_html` 为单文件自包含离线交互式看板（安全内联状态 JSON 防 `</script>` 注入、顶部代表作切换与 KPI 卡片、内联 SVG 覆盖漏斗图与 7 类柱状图联动筛选、内联 SVG 高声望学者团队引文关系图、可点击 `[W1-E01]` 正文标签与多维过滤表，以及右侧滑出原文邻接段落 `<mark>` 高亮与 `T1`–`T6` 反事实决策抽屉）；
   - 新增 `_detect_coauthor_overlap` 识别目标学者与核心合作者合著施引，在 `survey_report.md` 漏斗表下方补充确定性 `独立性口径说明` 并在证据表与交互看板中清晰标注独立第三方与合著团队；
   - 在 `part_b/pipeline.py` 容错读取可选 `ecosystem_impact.json`（及可选审计消融产物），在 `survey_report.md` 与 `survey_report.html` 末尾单列隔离展示，并在 `RestraintAuditor` 新增 `AUD-ECOSYSTEM` 规则严防开源指标混入论文正向结论；
   - 新建 `tests/part_b/test_stage3_part_b.py` 补全离线单元测试。
5. 完成后使用 `python -B` 运行 `verify-fixtures`、全套 `unittest` 与 `--config configs/wang_rui_mvp.yaml --part b --from-dir tests/fixtures/mvp_mock --run-id stage3_part_b_mock`，本地浏览器核验交互 HTML 无误后清理 `__pycache__` 与临时运行目录，推送 `origin feat/stage3-part-b-gpt` 并发起 PR 汇报验收摘要。
```

---

## 七、阶段二归档启动指令（已完成，仅留档参考）

### 阶段二 Part A 启动指令（已归档）

```text
你是 CiteProbe 项目的 Part A 核心工程师。阶段一 MVP 已合入 main 并清理旧分支，现在正式进入阶段二（Demo 复盘调优与王瑞老师 4 篇代表作全量检索）。
请先完整阅读仓库内的 `docs/LAB_STAGE2_PART_A_GPT.md`、`docs/MASTER_PLAN.md` 和 `src/citeprobe/contracts.py`。
严格约束：
1. 从最新 `main` 切出新分支 `feat/stage2-part-a-gpt`，只允许修改 `src/citeprobe/part_a/` 和 `tests/part_a/`，严禁触碰 `contracts.py`、`infra/`、`cli.py`、`configs/`、`data/`、`part_b/` 与 `tests/fixtures/`（`configs/` 与 `data/` 已由总负责人更新完毕）。
2. 按 `docs/LAB_STAGE2_PART_A_GPT.md` 的 Task 1 到 Task 4 逐项落实：补齐 W1–W4 四篇代表作互斥双锚点、落地 OpenAlex 单作品补全加 Semantic Scholar `POST /author/batch` 双通道作者声望指标补齐（彻底解决阶段一真实样本零触发 T4 的短板）、合并目标代表作双版本 OpenAlex 施引、增强 L2/L3 预印本二次检索与可选 GROBID TEI-XML 适配，并补齐离线单元测试。
3. 所有新增外部 HTTP 请求必须通过 `PublicHTTP` 接入 `SQLiteCache` 与限流重试，严格兼容 `--replay-from-cache` 断网重放。
4. 完成后运行全套单元测试与 `configs/wang_rui_full.yaml --part a` 真实检索验收，清理临时缓存文件后推送 `origin feat/stage2-part-a-gpt` 并发起 PR，汇报 4 篇代表作的施引漏斗、作者指标补全覆盖率、全文获取率与真实触发的 T1/T3 案例。
```

### 阶段二 Part B 启动指令（已归档，DeepSeek 执行）

```text
你是 CiteProbe 项目的 Part B 核心工程师。阶段一 MVP 已合入 main 并清理旧分支，现在正式进入阶段二（Demo 复盘调优与 4 篇代表作全量核查报告）。
请先完整阅读仓库内的 `docs/LAB_STAGE2_PART_B_DEEPSEEK.md`、`docs/MASTER_PLAN.md` 和 `src/citeprobe/contracts.py`。
严格约束：
1. 从最新 `main` 切出新分支 `feat/stage2-part-b-deepseek`，只允许修改 `src/citeprobe/part_b/` 和 `tests/part_b/`，严禁触碰 `contracts.py`、`infra/`、`cli.py`、`configs/`、`data/`、`part_a/` 与 `tests/fixtures/`（`data/fellows_snapshot_seed.json` 已由总负责人扩充至 70 位已核验学者）。
2. 无需等待 Part A，直接使用 `tests/fixtures/mvp_mock/` 与第一阶段真实切片 `runs/mvp_stage1_raw/part_a/` 并行开发调试。
3. 按 `docs/LAB_STAGE2_PART_B_DEEPSEEK.md` 的 Task 1 到 Task 4 逐项落实：在送入模型的片段中显式注入 `[Para idx]` 并在 `_build_mentions` 做段落级归位与无关引文句过滤（彻底修复 `W1-E03` 误抽 `Pu et al., 2023` 与 `para_idx` 失真问题）、收敛 `T2_Context_Expansion` 触发条件避免纯相关工作背景提及空转推理模型、聚焦长文档扩读上下文、增强 `prestige_verifier.py` 的连字符与中间名归一化及缓存受控 `official_homepage` 分支、为多篇代表作漏斗表增加确定性合计行并补齐回归单测。
4. 保持既有 `mvp_mock` 6 篇真值表 100% 命中、`RestraintAuditor` 零违规及中文正文零括号英文译注规范；完成后运行全套单元测试及 `mvp_mock`、`runs/mvp_stage1_raw/part_a` 两套验收，清理临时缓存后推送 `origin feat/stage2-part-b-deepseek` 并发起 PR，汇报修复前后对比与测试结果。
```

---

## 八、阶段一归档启动指令（已完成，仅留档参考）

### 阶段一 Part A 启动指令（已归档）

```text
你是 CiteProbe 项目的 Part A 核心工程师。请先完整阅读仓库内的 `docs/LAB_PART_A_GPT.md` 和 `src/citeprobe/contracts.py`。
你的任务是在第一阶段 48 小时内完成 MVP 小 Demo 的确定性学术检索与正文切片管线（王瑞老师 ACL 2023 代表作 W1 + 8 篇分层抽样施引文献）。
严格约束：
1. 新建并在 `feat/part-a-gpt` 分支开发，只允许修改 `src/citeprobe/part_a/` 和 `tests/part_a/`，严禁修改 `contracts.py`、`infra/`、`cli.py` 与 `part_b/`。
2. 复用 `citeprobe.infra.SQLiteCache`、`RateLimiter` 和 `LLMClient`，所有返回对象必须通过 `contracts.py` 强校验。
3. 严格按照 `docs/LAB_PART_A_GPT.md` 的 Task 1 到 Task 4 逐步实现并补全 `tests/part_a/` 单元测试，最后运行指导书中的全部验收命令确认通过并汇总产出路径与触发的 T1/T3 案例。
```

### 阶段一 Part B 启动指令（已归档）

```text
你是 CiteProbe 项目的 Part B 核心工程师。请先完整阅读仓库内的 `docs/LAB_PART_B_DEEPSEEK.md` 和 `src/citeprobe/contracts.py`。
你的任务是在第一阶段 48 小时内完成 MVP 小 Demo 的证据驱动核查状态机、高声望学者核验器、独立克制性审计器以及中文 Markdown/单文件 HTML 调研报告生成器。
严格约束：
1. 新建并在 `feat/part-b-deepseek` 分支开发，只允许修改 `src/citeprobe/part_b/` 和 `tests/part_b/`，严禁修改 `contracts.py`、`infra/`、`cli.py` 与 `part_a/`。
2. 无需等待 Part A，直接使用内置黄金测试集 `tests/fixtures/mvp_mock/` 和 `CorpusStore` 开发调试，确保 6 篇基准样本全部命中预期分类与 T2/T4/T5/T6 触发器，且通过 `RestraintAuditor` 零错误校验。
3. 严格遵守中文学术表述克制规则与无英文括注排版习惯，完成后运行指导书中的全部验收命令并汇报每个样本的分类结果、覆盖漏斗闭合情况及审计报告摘要。
```
