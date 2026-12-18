# CiteProbe 全局项目规划书与双轨作战手册

> 2026 年 12 月 18 日更新。最新五组实验见[主动发现复核](ACTIVE_DISCOVERY.md)，本机逐条记录为 `runs/v3_final/review.md`。旧自主结果仅供历史对照。40 条人工样本和消融指标仅适用于冻结基线，不能用于评价本轮分类。

> 本文件由项目总负责人制定，用于统一全局技术定标、两步走敏捷节奏、双轨零冲突模块切分边界、版本协作规范以及各阶段验收红线。第一阶段与第二阶段由 `GPT` 与 `DeepSeek` 协作完成，自第三阶段起 `Part A` 与 `Part B` 均由 `GPT` 承担。项目截止日期：`2026` 年 `12` 月 `20` 日 `23:59`。

---

## 一、核心定标决策总表

| 决策维度 | 已拍板方案 | 工程与评分考量 |
| :--- | :--- | :--- |
| 主目标学者与跨学者验证 | 主目标学者为上海交通大学**王瑞老师**，`DBLP` 唯一标识 `w/RuiWang15`、`ORCID` `0000-0001-8007-2503`、`Google Scholar` 编号 `nQv9D1YAAAAJ`、个人主页 `https://wangruinlp.github.io/`；阶段四跨学者泛化验证对象为本课程授课教师**陈露老师**，`DBLP` 唯一标识 `69/157-2`、`ORCID` `0000-0001-8687-4806`、主页 `https://coai-sjtu.github.io/` | 王瑞老师施引文献集中在 `ACL Anthology` 与 `arXiv`，履历横跨 `CNRS`、`NICT` 与 `SJTU`，代表作兼具算法与评测基准；陈露老师在 `OpenAlex` 重名逾 `3,100` 人且 `ACL 2021` 代表作 `LGESQL` 由学生任第一作者、会士俞凯老师任合著者，可高强度检验跨学者非一作切片与合著边界泛化 |
| 大模型通道 | 主通道采用上海交通大学**致远一号**开放端点 `https://models.sjtu.edu.cn/api/v1`，通过 `.env` 区分快速模型与推理模型，支持校外切换至阿里云百炼兼容端点 | 零成本稳定调用，通过 `LLMClient` 内置响应缓存与 `<think>` 标签剥离逻辑，直接兼容深度推理模型结构化输出 |
| 开发推进策略 | **先用 48 小时跑通单篇小样，复盘真实边缘案例后扩展至 4 篇代表作全量冻结、三大加分项闭环与跨学者收官封版** | 避免前期在复杂细节上空转，第一时间验证端到端数据链路、全文切片质量与提示词克制边界 |
| 协作分工模式 | **总负责人**冻结契约与底座 -> **`GPT-A` 负责 `Part A`** -> **`GPT-B` 负责 `Part B`** -> 合入主分支联调与交叉审计 | 物理目录严格隔离，仅通过经 `contracts.py` 强校验的结构化文件与 `CorpusStore` 交互，彻底消除合并冲突与互相等待 |

---

## 二、四阶段推进路线图（2026.12.05 – 2026.12.20）

### 阶段一：48 小时快速最小可行小样（12.05 – 12.07，已完成）

本阶段已顺利合入 `feat/part-a-gpt` 与 `feat/part-b-deepseek` 两条开发分支并清理远端旧分支，全仓库 `39` 项单元测试全绿，并在 `runs/mvp_stage1_raw/` 冻结产出首份真实端到端结果：

- **实际运行结果**：王瑞老师 `ACL 2023` 代表作 `W1` 双库采集 `155` 条施引，去重合并为 `142` 篇独立施引，分层精查 `8` 篇，其中 `7` 篇命中 `L1_arxiv_html`、`1` 篇 `IEEE` 论文合规归档 `L4_none`，最终识别 `1` 篇跨任务方法扩展、过滤 `6` 篇背景提及、归档 `1` 篇全文缺失未知项，`audit_report.json` 以 `0` 违规通过。
- **复盘暴露的四大调优项**：
  1. 共享配置与名录层面：`wang_rui_full.yaml` 中 `W2` 的旧 `DOI` 与预印本号需订正，静态会士快照由 `24` 条扩充至 `70` 位已核验会士与两院院士。
  2. `Part A` 层面：`Semantic Scholar` 渠道候选缺少 `OpenAlex` 作者标识与 `h_index` 指标，导致真实样本未触发 `T4_Prestige_Verification`；四篇全量需补齐双通道作者指标补全与预印本二次检索。
  3. `Part B` 层面：提示词未附带 `[Para idx]` 导致段落序号偏移及无关引文句混入；`T2_Context_Expansion` 对纯相关工作背景枚举过度触发；需补齐连字符姓名归一化与受控主页核验。

### 阶段二：复盘调优与 4 篇代表作全量冻结（12.08 – 12.11，已完成）

本阶段已合入双轨调优并在主分支 `main` 完成集成修复与回归验证，基于全量配置 `configs/wang_rui_full.yaml` 冻结生成不可变全量运行目录 `runs/final_raw/`：

- **实际运行与冻结结果**：`4` 篇代表作 `W1` 至 `W4` 累计采集 `1,145` 条施引记录，去重合并为 `671` 篇独立施引，按配额分层精查 `72` 篇，每篇 `18` 篇；其中 `60` 篇成功解析公开全文，总体全文获取率 `83.3%`——含 `L1_arxiv_html` `32` 篇、`L2_acl_pdf` `16` 篇、`L3_preprint_fallback` `12` 篇，另有 `12` 篇全文缺失合规归档为未知项。最终认定 `9` 篇正向实质影响——含 `3` 篇 `Method_Adoption`、`6` 篇 `Method_Extension`，以及 `4` 篇仅资源复用 `Resource_Reuse_Only`、`2` 篇负面评价与局限 `Negative_Or_Limitation`、`45` 篇泛泛背景提及 `Background_Mention`；`decision_trace.jsonl` 共 `141` 条轨迹完整覆盖 `T1` 至 `T6` 全部 `6` 类触发器，依次为 `1`、`9`、`12`、`103`、`4`、`12` 条；`72` 条证据引文全部通过 `CorpusStore` 全文回查，`audit_report.json` 以 `0` 违规通过，`85` 项单元测试与零外网 `--replay-from-cache` 重放一致通过。
- **全量 4 篇代表作覆盖王瑞老师三阶段研究脉络**：
  - `W1`：*Instance Weighting for Neural Machine Translation Domain Adaptation*，`EMNLP 2017`，`DOI: 10.18653/v1/D17-1155`——验证跨机构消歧与国际机器翻译领军团队正向引用。
  - `W2`：*SG-Net: Syntax Guided Transformer for Language Representation*，`IEEE TPAMI`，`DOI: 10.1109/TPAMI.2020.3046683`，`arXiv: 2012.13915`——验证付费墙受阻后触发 `T3` 回退公开预印本。
  - `W3`：*Element-aware Summarization with Large Language Models: Expert-aligned Evaluation and Chain-of-Thought Method*，`ACL 2023`，`DOI: 10.18653/v1/2023.acl-long.482`，`arXiv: 2305.13412`——验证方法采用与仅资源复用的克制分流。
  - `W4`：*Exploring Human-Like Translation Strategy with Large Language Models*，`TACL 2024`，`DOI: 10.1162/tacl_a_00642`，`arXiv: 2305.04118`——验证大模型时代高频开放获取施引与综述复述边界。

### 阶段三：三大加分项落地与人工误差审计（12.12 – 12.13，已完成）

本阶段已顺利合并远端合并请求 `#5` 提交 `a2f468a`、`#6` 提交 `58b4b6f` 及跨模块集成与视觉精修提交 `dd8df3e` 至 `origin/main`，全仓 `111` 项单元测试原生全绿，冻结资产 `runs/final_raw/` 与缓存基线保持字节级无损：

- **实际交付与定量复核成果**：
  1. **加分项 1 —— 延伸开源生态独立采集与 `AUD-ECOSYSTEM` 隔离审计**：受控采集 `SG-Net`、`SumCoT`、`MAPS-mt`、`R-Judge`、`DeepMath` 共 `5` 个 `GitHub` 仓库及 `DeepMath-103K`、`DeepMath-Zero-7B` 共 `2` 个 `HuggingFace` 目标，全部 `7/7` 项指标采集成功——其中 `DeepMath-103K` 近三十日下载 `84,536` 次、点赞 `386` 次、公开衍生模型 `77` 个，单列于报告末尾全宽隔离区，绝不混入论文正向施引计数。
  2. **加分项 2 —— 学术出版级单文件离线交互溯源看板与自引边界披露**：零外链自包含 `survey_report.html` 集成五阶渐进收敛漏斗 `SVG`、七类语义分组柱状图 `SVG`、同一代表作内自动去重归并的高声望学者团队引文关系图 `SVG`、正文全分支可点击 `[W1-E01]` 证据芯片及右侧去重段落 `<mark>` 高亮与 `T1`–`T6` 反事实时间轴抽屉；跨模块严格统一三规则合作者姓名归一化算法，在 `9` 篇正向影响中透明拆显独立第三方团队 `7` 篇、含目标学者或核心合作者延续工作 `2` 篇。
  3. **加分项 3 —— `40` 样本人工金标准误差审计与四系统定量消融基准**：基于 `data/final_raw_audit_sample_40.json` 与完整冻结全文逐条复核，原系统七类精确一致率达 `34/40 = 85.0%`（剔除 `7` 条合著样本后的独立第三方子集一致率达 `29/33 = 87.9%`），深度剖析 `W4-E18`、`W4-E04`、`W4-E06`、`W4-E08`、`W4-E09`、`W3-E15` 共 `6` 条真实边界误差；定量消融显示完整系统在七类准确率 `85.0%`、正向调和分 `62.5%`（第三方 `71.4%`）、资源切分调和分 `66.7%`、原句全文回查率 `98.4%`（第三方 `100.0%`）、高声望核验准确率 `100.0%` 与克制合规率 `90.0%`（第三方 `93.9%`）上全面显著优于纯大模型直接问答基线（准确率 `2.5%`、未核实率 `95.0%`、克制合规 `0.0%`）与仅索引短句基线（准确率 `17.5%`、资源切分 `0.0%`、克制合规 `5.0%`）。

### 阶段四：跨学者泛化冒烟验证、答辩四问固化、设计报告对账与封版提交（12.14 – 12.20，当前执行）

#### 12 月 17 日更新

主要演示采用 `citeprobe survey` 和两套 `*_auto.yaml` 自主调研配置。王瑞、陈露分别自动选出 3 篇代表作，每组共精查 36 条，按线索密度动态分配，单篇最高 18 条。原王瑞四篇固定代表作和陈露 LGESQL 单篇实验保留作历史对照。不同运行之间用目标作与施引作的 DOI 或题名对应，证据编号只在所属运行内有效。

验收覆盖选文时的署名顺位、逐字引句、综述与基线比较、引用者身份、报告编号和覆盖统计。复现命令见 [README](../README.md)，原文复核和未解决事项见[五组复核](ACTIVE_DISCOVERY.md)。下文保留原阶段的分工与开发记录。

围绕课程最终评分细则与四大必交材料包，阶段四聚焦跨学者零硬编码泛化验证、出版级报告与附录交付、课堂汇报“答辩四问”端到端串联以及封版去密钥自检：

- **总负责人前置底座已就绪**，位于 `main`：
  - `src/citeprobe/contracts.py` 已在 `RepresentativeWork` 模型增量添加可选字段 `first_author_surname: str = ""`，并新增封版自检契约 `ReleaseCheckItem` 与 `ReleaseCheckResult`；
  - `configs/chen_lu_smoke.yaml` 已就位，配置本课程授课教师**陈露老师**，含 `dblp_pid: "69/157-2"`、`orcid: "0000-0001-8687-4806"` 及 `ACL 2021` 代表作 `LGESQL`，第一作者为学生 `Ruisheng Cao`、合著者含会士俞凯老师 `Kai Yu`，同步检验非一作导师切片召回、`OpenAlex` 逾三千同名学者 `T1` 消歧与合著会士独立性克制归因；
  - `src/citeprobe/cli.py` 已新增 `check-release` 封版只读自检子命令入口并扩展 `verify-fixtures`；
  - [docs/STAGE4_REPORT_AND_DEFENSE_GUIDE.md](STAGE4_REPORT_AND_DEFENSE_GUIDE.md) 已提供 `6–8` 页课程设计报告七大章节精确页数预算、冻结真值速查账本与课堂答辩四问逐字脚本。
- **双轨 `GPT` 分工与阶段四实验指导书**：
  - **`Part A`**，由 `GPT-A` 在分支 `feat/stage4-part-a-gpt` 负责：严格按 [docs/LAB_STAGE4_PART_A_GPT.md](LAB_STAGE4_PART_A_GPT.md) 执行——实现代表作第一作者真实姓氏自动提取、配置 `ORCID` 时 `OpenAlex` 精确并集消歧、无预设字典或缺失摘要时的标题双锚点确定性兜底，以及只读封版脱敏与可复现自检器 `src/citeprobe/part_a/release_checker.py`，严格保持王瑞老师既有缓存键零变动。
  - **`Part B`**，由 `GPT-B` 在分支 `feat/stage4-part-b-gpt` 负责：严格按 [docs/LAB_STAGE4_PART_B_GPT.md](LAB_STAGE4_PART_B_GPT.md) 执行——升级五级动态一作姓氏解析修复非一作编号引用保留、新增合著会士延续工作克制归因与 `AUD-INDEPENDENCE` 审计红线、向后兼容扩展 `20` 列 `evidence_table.csv`、落地 `@media print` 出版级离线 `PDF` 打印排版、内嵌跨学者“答辩四问”标杆走查卡 `#defense-case` 并导出七章报告确定性对账包 `defense_and_report_pack.json`。
- **阶段四合入与四大提交材料包封版验收红线**：
  1. 两条分支各自保持零领地越界与全仓单测 `100%` 全绿，严禁触碰 `runs/final_raw/`、`runs/mvp_stage1_raw/` 与 `.env`，王瑞老师全量链路保持 `--replay-from-cache` 零外网一致重放；
  2. 陈露老师跨学者单篇冒烟配置 `configs/chen_lu_smoke.yaml` 端到端真实跑通并支持缓存离线重放，准确触发 `T1` 同名消歧、召回 `Cao et al.` 一作引文切片、严格遵守合著会士克制表述且 `audit_report.json` 以 `0` 违规通过；
  3. 单文件 `survey_report.html` 内置 `#defense-case` 完整回应答辩四问，涵盖主案例 `W3-E11` / `W3-E18` 与资源剥离对照 `W3-E13`，无头浏览器打印导出的 `survey_report.pdf` 完整保留漏斗图、分布图、重点关系图与自动展开的数据总表且零横向截断；
  4. `citeprobe check-release` 在安全脱敏、账目守恒、交付物齐备与离线可复现四个维度全部 `passed=true`，最终打包完成四大交付材料：`6–8` 页课程设计报告 `PDF`（含七大规定章节与附录）、系统原始输出与人工审计说明、去密钥可复现代码包、课堂汇报幻灯片与离线演示录像。

---

## 三、双轨零冲突分工与文件所有权矩阵

为确保并行开发绝对零冲突，任何成员或编程助手严禁越界修改非本人领地的文件：

| 角色 | 独占可修改目录 | 核心职责 | 严禁触碰的文件 |
| :--- | :--- | :--- | :--- |
| **总负责人** | `src/citeprobe/contracts.py`、`src/citeprobe/infra/`、`src/citeprobe/cli.py`、`configs/`、`data/`、`tests/fixtures/`、`docs/` | 契约冻结、基础设施与冻结写保护维护、跨学者配置核准、分支合并、端到端联调、课程设计报告统稿与封版签字 | 合并前不擅自覆写 `Part A` 或 `Part B` 内部实现 |
| **`Part A` 核心工程师 `GPT-A`** | `src/citeprobe/part_a/`、`tests/part_a/` | `M1` 学者跨机构消歧与第一作者姓氏/双锚点建档、`M2` 双库正向施引采集与多版本去重抽样、`M3` 四级公开全文瀑布流与正文切片、阶段三开源生态采集与 `40` 样本审计消融、阶段四 `release_checker.py` 封版脱敏与重放自检 | `contracts.py`、`infra/`、`cli.py`、`part_b/`、`tests/fixtures/`、`docs/` |
| **`Part B` 核心工程师 `GPT-B`** | `src/citeprobe/part_b/`、`tests/part_b/` | 高声望学者顺位核验、`M4` 引用性质状态机与跨学者一作姓氏锚定、`M5` 闭合统计、含 `AUD-ECOSYSTEM` 与 `AUD-INDEPENDENCE` 的独立克制性审计器、`20` 列证据表导出、交互式 `HTML` 看板、出版级 `PDF` 打印样式与答辩四问对账包导出 | `contracts.py`、`infra/`、`cli.py`、`part_a/`、`tests/fixtures/`、`docs/` |

### 模块间唯一通信契约

`Part A` 与 `Part B` 之间**不产生任何跨目录函数直接调用**，全部通过以下经 `contracts.py` 强类型校验的文件完成交接：

1. `representative_works.json`：对应模型 `WorkSelectionResult`，携带代表作清单、可选 `first_author_surname` 以及拆分后的 `core_method_anchors` 与 `resource_anchors`。
2. `citing_candidates.json`：对应模型 `CandidatePoolResult`，携带去重合并后的施引候选与初始漏斗计数。
3. `parsed_citations.json`：对应模型 `ParsedCorpusResult`，携带每篇施引的 `version_read`、有序自然段列表 `paragraphs` 及初步定位切片 `initial_slices`；`Part B` 通过共享的 `CorpusStore` 实现 `expand_context` 与 `search_sections` 按需扩读。
4. `part_a_traces.jsonl`：对应模型 `DecisionTraceEvent`，记录 `Part A` 产生的 `T1_Disambiguation` 与 `T3_Preprint_Fallback` 轨迹，由 `Part B` 读取并合并进最终 `decision_trace.jsonl`。
5. `ecosystem_impact.json`：阶段三起可选产物，对应模型 `EcosystemImpactResult`；当配置包含 `ecosystem_targets` 时由 `Part A` 生成，由 `Part B` 在报告末尾单列隔离章节渲染并受 `AUD-ECOSYSTEM` 审计。

此外，独立子命令 `audit-ablation` 读取只读种子 `data/final_raw_audit_sample_40.json`，输出 `human_audit_diff.json`、`ablation_metrics.json` 与 `ablation_summary.md`；阶段四独立子命令 `check-release` 只读扫描仓库与运行目录，输出符合 `ReleaseCheckResult` 契约的 `release_check_report.json` 与 `release_check_summary.md`。

---

## 四、六大核心验收红线与扩展审计规则速查

| 编号 | 红线要求 | 代码层强制落点 |
| :--- | :--- | :--- |
| `R1` | 严格锁定正向施引方向，绝不把目标论文参考文献当施引 | `CitingCandidate` 校验年份约束，`Part A` 仅查 `citations` 与 `cites` 正向关系 |
| `R2` | 方法采用与仅资源复用严格切分 | `Part A` 预拆双锚点清单；`Part B` 触发 `T5_Resource_Downgrade`；`EvidenceRecord` 强制 `Resource_Reuse_Only` 不计入正向影响，受 `AUD-RESOURCE` 审计 |
| `R3` | 共同作者与合著延续边界严格克制 | `NotableAuthor` 强制非独作论文 `team_phrasing_required=True` 受 `AUD-COAUTHOR` 审计；目标学者或核心合作者合著正向施引须明确披露合作延续属性，受 `AUD-INDEPENDENCE` 审计 |
| `R4` | 核查状态与引用性质正交分离 | `EvidenceRecord` 强制 `Unverified_No_FullText` 仅配对 `Unknown_No_FullText`，缺全文触发 `T6` 合规停判、严禁臆测 |
| `R5` | 多版本与同篇多处提及严格去重 | `Part A` 合并预印本与正式版至 `merged_versions`；`Part B` 同篇多处引用收纳至单一证据的 `mentions` 数组并按段落去重展示 |
| `R6` | 真实由中间证据触发的自主决策与生态隔离 | 每次 `T1` 至 `T6` 触发均写入含 `conclusion_delta` 的 `DecisionTraceEvent`；开源生态指标独立呈现受 `AUD-ECOSYSTEM` 审计；全中文报告严守 `AUD-CNFORMAT` 零英文括号夹注与 `AUD-HYPE` 零浮夸词 |

---

## 五、版本分支协作与联调制度

1. `main` 分支始终保持可运行、全套单元测试全绿、冻结产物只读保护状态。
2. `GPT-A` 从最新 `main` 切出独立分支 `git checkout -b feat/stage4-part-a-gpt`，完成后执行 `verify-fixtures`、全套单测、陈露老师 `--part a` 冒烟与 `check-release` 自测并推送分支。
3. `GPT-B` 从最新 `main` 切出独立分支 `git checkout -b feat/stage4-part-b-gpt`，无需等待 `GPT-A`，直接使用 `tests/fixtures/mvp_mock` 与只读 `runs/final_raw/part_a` 完成全部功能与单测验证后推送分支。
4. 总负责人组织独立审计与跨模块复核，确认两条分支零越界改动且未破坏冻结的 `runs/final_raw/` 与缓存基线后，依次合入 `main`，完成陈露老师端到端跨学者冒烟联调、导出出版级 `survey_report.pdf`、运行 `citeprobe check-release` 并完成最终设计报告与答辩材料封版。

---

## 六、可直接复制给两位 GPT 开发助手的阶段四启动指令（当前执行）

### 发给 GPT-A 的阶段四 Part A 启动指令

```text
你是 CiteProbe 项目的 Part A 核心工程师，代号 GPT-A。阶段三开源生态采集、40 样本误差审计与定量消融已全部合入 main，现在正式进入阶段四收官冲刺：跨学者泛化加固与封版脱敏可复现自检器开发。
请先完整阅读仓库内的 `docs/LAB_STAGE4_PART_A_GPT.md`、`docs/STAGE4_REPORT_AND_DEFENSE_GUIDE.md`、`docs/MASTER_PLAN.md`、`src/citeprobe/contracts.py`、`src/citeprobe/cli.py` 和 `configs/chen_lu_smoke.yaml`。
严格约束：
1. 从最新 `main` 切出新分支 `feat/stage4-part-a-gpt`，只允许修改或新增 `src/citeprobe/part_a/` 与 `tests/part_a/`，严禁触碰 `contracts.py`、`infra/`、`cli.py`、`configs/`、`data/`、`docs/`、`part_b/` 与 `tests/fixtures/`。
2. 严禁读取、修改或提交 `.env`，严禁修改或删除 `runs/final_raw/`、`runs/mvp_stage1_raw/` 与既有王瑞老师缓存记录；所有跨学者新增检索分支不得改变王瑞老师 `wang_rui_full.yaml` 与 `wang_rui_mvp.yaml` 的原有请求序列与 `budget_900` 缓存键。
3. 按 `docs/LAB_STAGE4_PART_A_GPT.md` 的 Task 1 到 Task 3 逐项落实：
   - 在 `scholar_profiler.py` 与 `fulltext_slicer.py` 动态提取代表作真实第一作者姓氏写入 `RepresentativeWork.first_author_surname`，消除对王瑞 4 篇 DOI 硬编码字典的依赖，确保陈露老师任通讯作者的代表作 `LGESQL` 在施引文按一作 `Cao et al., 2021` 引用时精准召回切片；
   - 在 `_resolve_openalex` 针对配置了 `orcid` 的新学者支持 `filter=orcid:...` 并集消歧，记录排除海量同名学者的 `T1_Disambiguation` 轨迹；加固无预设字典或缺失摘要时的标题简称与方法/资源双锚点确定性兜底，并扩充 `citation_collector.py` 资源词表；
   - 新建 `src/citeprobe/part_a/release_checker.py` 实现 `run_release_check`，覆盖安全脱敏——零 `.env`、零令牌明文、零本机私有绝对路径、零 `__pycache__`，以及漏斗与引句守恒、交付物齐备性及离线重放四维只读自检，输出 `release_check_report.json` 与纯中文无英文括号夹注的 `release_check_summary.md`；
   - 新建 `tests/part_a/test_stage4_part_a.py` 补齐离线单元测试。
4. 完成后使用 `python -B` 运行 `verify-fixtures`、全套 `unittest`、`--config configs/chen_lu_smoke.yaml --part a --run-id _stage4_chen_lu_a` 及 `check-release`，清理全部 `__pycache__` 与临时测试目录且绝不提交 `runs/`，推送 `origin feat/stage4-part-a-gpt` 并发起 PR 汇报验收结果。
```

### 发给 GPT-B 的阶段四 Part B 启动指令

```text
你是 CiteProbe 项目的 Part B 核心工程师，代号 GPT-B。阶段三单文件离线交互看板、合著边界披露与生态隔离渲染已合入 main，现在正式进入阶段四收官冲刺：跨学者非一作与合著会士克制加固、二十列证据表、出版级 PDF 打印样式与答辩四问对账模块开发。
请先完整阅读仓库内的 `docs/LAB_STAGE4_PART_B_GPT.md`、`docs/STAGE4_REPORT_AND_DEFENSE_GUIDE.md`、`docs/MASTER_PLAN.md`、`src/citeprobe/contracts.py`、`src/citeprobe/part_b/verification_agent.py`、`src/citeprobe/part_b/auditor_and_reporter.py`、`src/citeprobe/part_b/dashboard.py` 与 `configs/chen_lu_smoke.yaml`。
严格约束：
1. 从最新 `main` 切出新分支 `feat/stage4-part-b-gpt`，只允许修改或新增 `src/citeprobe/part_b/` 与 `tests/part_b/`，严禁触碰 `contracts.py`、`infra/`、`cli.py`、`configs/`、`data/`、`docs/`、`part_a/` 与 `tests/fixtures/`。
2. 无需等待 GPT-A，直接使用 `tests/fixtures/mvp_mock/` 与本地只读 `runs/final_raw/part_a/` 并行开发调试；严禁读取 `.env`，严禁修改或删除 `runs/final_raw/`、`runs/mvp_stage1_raw/` 与 `.cache/citeprobe_cache.sqlite3`。
3. 严格保持既有 `run_part_b_m5`、`RestraintAuditor.audit`、`_render_html`、`write_evidence_csv` 的向后兼容签名与全部 `111` 项既有测试断言，严守单文件 HTML 零外链与中文文案零括号英文夹注铁律。
4. 按 `docs/LAB_STAGE4_PART_B_GPT.md` 的 Task 1 到 Task 4 逐项落实：
   - 升级 `verification_agent.py` 的 `_target_surnames` 支持五级动态一作姓氏解析——优先 `work.first_author_surname`、回退 `bib_entry_matched` 首作者解析并剥离 DBLP 四位数字尾号，并增补基准型代表作 `Resource_Reuse_Only` 判据；在 `auditor_and_reporter.py` 对合著延续正向记录区分内部合作者与外部独立高声望团队，并新增 `AUD-INDEPENDENCE` 审计规则拦截将自引或合作者合著包装成独立第三方背书；
   - 向后兼容升级 `part_b/pipeline.py` 的 `write_evidence_csv` 至 20 列，规范化第 13 列中文顺位团队格式并追加 `version_read_tier`、`source_independence`、`overlapping_coauthors`、`notable_author_verifications` 四列；
   - 升级 `dashboard.css` 与 `dashboard.js` 的 `@media print` + `beforeprint`/`afterprint` 出版级 A4 打印样式（原色保真、保留漏斗图/分布图/重点脉络关系图、双保险自动展开折叠总表且零横向截断）；在看板新增跨学者零硬编码的 `#defense-case`“答辩四问”标杆走查卡，并在 `run_part_b_m5` 同步落盘七章报告确定性对账包 `defense_and_report_pack.json`；
   - 新建 `tests/part_b/test_stage4_part_b.py` 补全 5 组离线单元测试。
5. 完成后使用 `python -B` 运行 `verify-fixtures`、全套 `unittest` 与 `--config configs/wang_rui_mvp.yaml --part b --from-dir tests/fixtures/mvp_mock --run-id _stage4_part_b_mock`，核验无误后彻底清理 `__pycache__` 与临时运行目录，推送 `origin feat/stage4-part-b-gpt` 并发起 PR 汇报验收摘要。
```

---

## 七、阶段三归档启动指令（已完成，仅留档参考）

### 阶段三 Part A 启动指令（已归档）

```text
你是 CiteProbe 项目的 Part A 核心工程师，代号 GPT-A。阶段二四篇代表作全量已合入 main 并在 runs/final_raw/ 冻结产出，现在正式进入阶段三：开源生态扩展采集、40 样本人工误差审计与三组定量消融对照实验。
请先完整阅读仓库内的 `docs/LAB_STAGE3_PART_A_GPT.md`、`docs/MASTER_PLAN.md`、`src/citeprobe/contracts.py` 和 `src/citeprobe/cli.py`。
严格约束：
1. 从最新 `main` 切出新分支 `feat/stage3-part-a-gpt`，只允许修改或新增 `src/citeprobe/part_a/` 与 `tests/part_a/`，严禁触碰 `contracts.py`、`infra/`、`cli.py`、`configs/`、`data/`、`part_b/` 与 `tests/fixtures/`。
2. 严禁读取、修改或提交 `.env`，严禁修改或删除 `runs/final_raw/`、`runs/mvp_stage1_raw/` 与 `.cache/citeprobe_cache.sqlite3`；始终保持 `M1 -> M2 -> M3` 原有 HTTP 预算与缓存键完全兼容 `--replay-from-cache`。
3. 按 `docs/LAB_STAGE3_PART_A_GPT.md` 的 Task 1 到 Task 3 逐项落实开源生态采集器、40 样本人工金标准审计 `human_audit_diff.json`、四系统定量消融 `ablation_metrics.json` 与纯中文总结 `ablation_summary.md` 以及离线单元测试。
```

### 阶段三 Part B 启动指令（已归档）

```text
你是 CiteProbe 项目的 Part B 核心工程师，代号 GPT-B。阶段二已合入 main 且总负责人已预先就位阶段三契约、模拟生态夹具 `tests/fixtures/mvp_mock/ecosystem_impact.json` 与 40 样本种子，现在正式进入阶段三：离线交互式溯源看板、自引边界透明标注与延伸生态隔离渲染。
请先完整阅读仓库内的 `docs/LAB_STAGE3_PART_B_GPT.md`、`docs/MASTER_PLAN.md`、`src/citeprobe/contracts.py`、`src/citeprobe/part_b/pipeline.py` 和 `src/citeprobe/part_b/auditor_and_reporter.py`。
严格约束：
1. 从最新 `main` 切出新分支 `feat/stage3-part-b-gpt`，只允许修改或新增 `src/citeprobe/part_b/` 与 `tests/part_b/`，严禁触碰 `contracts.py`、`infra/`、`cli.py`、`configs/`、`data/`、`part_a/` 与 `tests/fixtures/`。
2. 严格保持既有 `run_part_b_m5`、`_render_html`、`RestraintAuditor.audit` 向后兼容签名与单文件 HTML 零外链、无英文括号夹注等全部红线，按 Task 1 到 Task 4 逐项落实交互看板、合作者重叠标注、`AUD-ECOSYSTEM` 隔离审计与离线单测。
```

---

## 八、阶段二归档启动指令（已完成，仅留档参考）

### 阶段二 Part A 启动指令（已归档）

```text
你是 CiteProbe 项目的 Part A 核心工程师。阶段一 MVP 已合入 main 并清理旧分支，现在正式进入阶段二：复盘调优与王瑞老师 4 篇代表作全量检索。
请完整阅读 `docs/LAB_STAGE2_PART_A_GPT.md`、`docs/MASTER_PLAN.md` 和 `src/citeprobe/contracts.py`，在 `feat/stage2-part-a-gpt` 分支仅修改 `src/citeprobe/part_a/` 和 `tests/part_a/`，落实四篇代表作互斥双锚点、双通道作者声望指标补齐、双版本 OpenAlex 施引合并、L2/L3 预印本二次检索与 GROBID 适配及离线单测。
```

### 阶段二 Part B 启动指令（已归档）

```text
你是 CiteProbe 项目的 Part B 核心工程师。阶段一 MVP 已合入 main 并清理旧分支，现在正式进入阶段二：复盘调优与 4 篇代表作全量核查报告。
请完整阅读 `docs/LAB_STAGE2_PART_B_DEEPSEEK.md`、`docs/MASTER_PLAN.md` 和 `src/citeprobe/contracts.py`，在 `feat/stage2-part-b-deepseek` 分支仅修改 `src/citeprobe/part_b/` 和 `tests/part_b/`，落实 `[Para idx]` 显式注入与无关引文句过滤、`T2_Context_Expansion` 阈值收敛、连字符姓名归一化与受控 `official_homepage` 核验、多代表作漏斗合计行及回归单测。
```

---

## 九、阶段一归档启动指令（已完成，仅留档参考）

### 阶段一 Part A 启动指令（已归档）

```text
你是 CiteProbe 项目的 Part A 核心工程师。请完整阅读 `docs/LAB_PART_A_GPT.md` 和 `src/citeprobe/contracts.py`，在 `feat/part-a-gpt` 分支仅修改 `src/citeprobe/part_a/` 和 `tests/part_a/`，完成第一阶段王瑞老师 ACL 2023 代表作 W1 及 8 篇分层抽样施引文献的确定性检索与正文切片管线。
```

### 阶段一 Part B 启动指令（已归档）

```text
你是 CiteProbe 项目的 Part B 核心工程师。请完整阅读 `docs/LAB_PART_B_DEEPSEEK.md` 和 `src/citeprobe/contracts.py`，在 `feat/part-b-deepseek` 分支仅修改 `src/citeprobe/part_b/` 和 `tests/part_b/`，基于黄金测试集 `tests/fixtures/mvp_mock/` 完成证据驱动核查状态机、高声望学者核验器、独立克制性审计器以及中英文排版合规的调研报告生成器。
```
