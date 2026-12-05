# Lab Part B 实验指导书：证据状态机智能体、克制性审计与调研报告引擎

> **负责角色**：DeepSeek（Part B 核心工程师）  
> **所属阶段**：第一阶段 48 小时 MVP 小 Demo（支持直接基于内置黄金模拟数据集零等待独立开发，完成后与 Part A 真实数据无缝对接）  
> **独占工作领地**：仅允许修改 `src/citeprobe/part_b/` 与 `tests/part_b/`

---

## 0. 实验背景与交付目标

在 CiteProbe 系统中，你负责整个项目的**核心智能体灵魂与学术质量防线**——读取 Part A 产出的结构化全文语料，通过显式 Python 状态机驱动大模型按需扩读正文、核验高声望引用者顺位与头衔、在方法采用与仅资源复用之间精准纠偏、用确定性代码汇总严格闭合的覆盖统计、通过独立克制性审计器拦截浮夸措辞与原文幻觉，最终渲染出可回查、可离线打开的中文调研报告。

你**不需要等待 GPT 完成 Part A**。仓库已内置一套围绕王瑞老师 ACL 2023 代表作 `W1` 构造的 6 篇全场景黄金模拟数据集 `tests/fixtures/mvp_mock/`。完成本实验后，执行以下命令即可离线或连致远一号端到端验收：

```powershell
$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_mvp.yaml --part b --from-dir tests/fixtures/mvp_mock --run-id mvp_part_b_mock
```

预期在不可变目录 `runs/mvp_part_b_mock_raw/` 下产出全套交付物：
1. `evidence_table.json` 与 `evidence_table.csv`：每条记录通过 `EvidenceRecord` 强校验。
2. `coverage_stats.json`：通过 `CoverageStats` 闭合恒等式校验。
3. `decision_trace.jsonl`：合并 Part A 轨迹与本阶段 `T2`/`T4`/`T5`/`T6` 轨迹。
4. `audit_report.json`：独立克制性审计器结果，`passed` 必须为 `true`。
5. `survey_report.md` 与单文件离线自包含 `survey_report.html`。

---

## 1. 环境准备与领地红线

### 1.1 分支与环境自检

```bash
git checkout main && git pull origin main
git checkout -b feat/part-b-deepseek
cp .env.example .env
```

在 `.env` 中填入上海交大致远一号 `LLM_API_KEY`，执行连通性与模拟数据集自检：

```powershell
$env:PYTHONPATH="src"; python -m citeprobe check-env
$env:PYTHONPATH="src"; python -m citeprobe verify-fixtures
```

### 1.2 绝对不可触碰的领地红线

1. **严禁修改** `src/citeprobe/contracts.py`、`src/citeprobe/infra/`、`src/citeprobe/cli.py`、`src/citeprobe/part_a/` 与 `tests/fixtures/`。
2. **严禁在 `part_b/` 中直接发起学术论文爬虫请求**，正文扩读一律调用 `CorpusStore` 提供的方法，确保与 Part A 完全解耦。
3. **严禁让大模型口算覆盖统计数字**，所有漏斗数字必须由纯 Python 确定性代码从 `CandidatePoolResult` 与 `EvidenceRecord` 列表聚合计算。

---

## 2. 本模块必须守住的评分红线与写作铁律

| 红线或规范 | 硬性约束 | 违规判定方式 |
| :--- | :--- | :--- |
| R2 方法与资源边界 | 仅复用数据集、测试集、评测协议或开源代码的施引必须归为 `Resource_Reuse_Only`，`included_in_positive_impact=False`，在报告中单列独立小节 | `EvidenceRecord` 校验器与审计器 `AUD-RESOURCE` 拦截 |
| R3 共同作者克制边界 | 任何非独作论文中出现会士或院士时，严禁写作“某某学者盛赞”，必须写作“某某学者所在团队在文中……” | `NotableAuthor` 强制 `team_phrasing_required=True`，审计器 `AUD-COAUTHOR` 拦截 |
| R4 核查状态与性质正交 | 缺全文统一标为 `Unverified_No_FullText` + `Unknown_No_FullText`，绝不把“未发现”写成“不存在” | `EvidenceRecord` 校验器强制拦截 |
| R5 同篇多处提及合并 | 同一篇施引论文内出现多处引用时，必须归并到**单条** `EvidenceRecord` 的 `mentions` 数组中，不重复计票 | 按 `citing_work_id` 一对一生成 `EvidenceRecord` |
| R6 真实动态决策记录 | 每次触发 `T2`、`T4`、`T5`、`T6` 均须写入 `DecisionTraceEvent`，且 `conclusion_delta` 明确回答“若缺少此步骤结论会如何降级” | 单元测试断言关键触发码与反事实字段非空 |
| 中文术语排版规范 | 报告中文正文中**禁止**在中文术语后补括号写英文原文，不使用浮夸拔高词汇 | 审计器 `AUD-HYPE` 与中文格式检查器拦截 |

---

## 3. 已封装共享底座与黄金模拟数据集真值表

### 3.1 直接复用的基础设施

- `CorpusStore`（位于 `citeprobe.infra.corpus_store`）：
  - `get_doc(citing_work_id) -> ParsedCitationDoc`
  - `get_initial_slices(citing_work_id) -> list[CitationAnchorSlice]`
  - `expand_context(citing_work_id, para_idx, window=2) -> list[DocParagraph]`：触发 `T2` 时向前后扩展 2 段上下文。
  - `search_sections(citing_work_id, ["method", "experiment", "adaptation", "results", "evaluation"]) -> list[DocParagraph]`：跨章节定位方法与实验细节。
  - `verify_substring(citing_work_id, quote) -> bool`：空白符归一化后校验模型抽取的 `verbatim_quote` 是否真实存在于原文正文中。
- `LLMClient`（位于 `citeprobe.infra.llm`）：
  - `llm.chat_json(messages, tier="fast")`：常规初判走快速模型，自动缓存结果。
  - `llm.chat_json(messages, tier="reason")`：`T2` 扩读复判与 `T5` 复杂边界裁决走推理模型，客户端已自动剥离 `<think>...</think>` 思考过程与 Markdown 代码块。
  - 捕获 `BudgetExceededError`：一旦大模型调用预算耗尽，平滑触发 `T6_Stop_Unknown_Or_Budget` 停止，不让整个程序崩溃。

### 3.2 内置黄金测试集 `tests/fixtures/mvp_mock/` 预期真值表

你在开发过程中，以以下 6 篇模拟施引文献的精准命中作为第一验收标尺：

| 施引编号 | 预设正文特征 | 预期最终分类 `citation_category` | 必须触发的决策码 | 关键验收要点 |
| :--- | :--- | :--- | :--- | :--- |
| `W1-C01` | 末位合著者为 `Mirella Lapata`（爱丁堡大学，`h_index=95`），正文直接采用 `SumCoT` 四要素流程并正面肯定其简洁有效 | `Method_Adoption` 且 `secondary_positive_evaluation=True` | `T4_Prestige_Verification` | 命中种子库 `ACL Fellow`，强制 `team_phrasing_required=True`，两处引用合并入单条 `mentions` |
| `W1-C02` | 初始切片仅含模糊句 `"Following Wang et al. (2023), we adapt their structured prompting paradigm..."`，后文 3.2 与 4.2 节详述跨语言对话摘要扩展并提升 2.4 ROUGE-L | `Method_Extension` | `T2_Context_Expansion` | 必须检测到初始句含糊并调用 `expand_context` / `search_sections`，在 `conclusion_delta` 说明扩读前后判断变化 |
| `W1-C03` | 初始切片提及 `SumCoT expert-annotated CNN/DM test split`，4.2 节明言仅用作评测基准未实现 `SumCoT` 方法 | `Resource_Reuse_Only` | `T5_Resource_Downgrade` | 必须识别出仅命中 `resource_anchors` 而未采用核心算法，`included_in_positive_impact=False` |
| `W1-C04` | 将 `SumCoT` 作为多步基线对比，指出流式场景下延迟与 Token 开销过高 | `Negative_Or_Limitation` | 无须额外触发 | 正确按规则过滤，`included_in_positive_impact=False` |
| `W1-C05` | 仅在 `2. Related Work` 一笔带过提及摘要思维链 | `Background_Mention` | 无须额外触发 | 正确按规则过滤，`included_in_positive_impact=False` |
| `W1-C06` | `has_fulltext=False`，出版商付费墙无预印本 | `Unknown_No_FullText` | `T6_Stop_Unknown_Or_Budget` | 状态必须为 `Unverified_No_FullText`，绝不臆测用途 |

---

## 4. 分步实现指南

### Task 1：高声望学者顺位核验器（`src/citeprobe/part_b/prestige_verifier.py`）

需要实现函数：

```python
def verify_notable_authors(
    candidate: CitingCandidate,
    fellows_snapshot_path: Path,
    cache: SQLiteCache,
) -> tuple[list[NotableAuthor], list[DecisionTraceEvent]]:
```

#### 具体实现步骤

1. 读取 `fellows_snapshot_path`（默认 `data/fellows_snapshot_seed.json`），对 `candidate.authors` 中的全部作者（重点覆盖一作、通讯与末位作者）逐一进行姓名归一化与别名匹配。
2. **防重名机构核对**：姓名命中后，若作者带 `affiliation` 信息，优先核对其机构是否匹配快照条目中的 `affiliation_keywords`；若机构字段为空但作者 `h_index >= 35`，也允许采纳并注明机构待复核。
3. **高指标未命中静态库的处理（触发 `T4_Prestige_Verification`）**：
   - 当某作者 `h_index >= 35` 或 `cited_by_count >= 5000` 但未命中静态种子库时，MVP 阶段不凭大模型记忆编造头衔，而是客观记录其 OpenAlex 公开学术档案链接（`verification_source_type="openalex_metric_only"`，`verification_url=author.openalex_author_id`，`honor_title="高指标活跃学者（未命中本地会士快照）"`，`verification_snippet=f"OpenAlex h_index={author.h_index}, cited_by_count={author.cited_by_count}"`）。
   - 无论静态库命中还是高指标标注，均生成 1 条 `T4_Prestige_Verification` 决策轨迹，写明学者顺位、核验来源 URL 以及共同作者表述约束。
4. **顺位与克制标记强制锁定**：
   - 计算 `author_role`：若施引论文仅 1 位作者设为 `AuthorRole.sole`，否则按 `author.role_hint` 与 `author_position` 判定 `first`、`last`、`corresponding` 或 `coauthor`。
   - 只要 `author_role != AuthorRole.sole`，`team_phrasing_required` 一律设为 `True`，确保 100% 满足红线 R3。

---

### Task 2：显式证据驱动核查状态机（`src/citeprobe/part_b/verification_agent.py`）

需要实现函数：

```python
def run_part_b_m4(
    config: ScholarConfig,
    selection: WorkSelectionResult,
    pool: CandidatePoolResult,
    corpus_store: CorpusStore,
    prior_traces: list[DecisionTraceEvent],
    fellows_snapshot_path: Path,
    cache: SQLiteCache,
    llm: LLMClient,
) -> tuple[list[EvidenceRecord], list[DecisionTraceEvent]]:
```

#### 状态机逐篇流转步骤

初始化 `all_traces = list(prior_traces)` 与 `records = []`，按代表作分组并为每篇候选施引分配连续证据编号（如 `W1-E01`、`W1-E02`）：

1. **状态 1：缺全文即停（触发 `T6_Stop_Unknown_Or_Budget`）**：
   - 通过 `corpus_store.get_doc(candidate.citing_work_id)` 获取文档。
   - 若 `not doc.has_fulltext`：不调用大模型臆测，直接写入 1 条 `T6_Stop_Unknown_Or_Budget` 轨迹，构造 `VerificationStatus.Unverified_No_FullText` + `CitationCategory.Unknown_No_FullText` + `included_in_positive_impact=False` 的 `EvidenceRecord` 并继续下一篇。
2. **状态 2：初步锚点切片研判**：
   - 取出 `doc.initial_slices`（若为空则退回到 `corpus_store.search_sections(doc_id, ["method", "experiment", "related", "evaluation"])`）。
   - 构造结构化 Prompt，把代表作标题、`core_method_anchors`、`resource_anchors` 与全部初始切片文本输入 `llm.chat_json(..., tier="fast")`，要求模型严格输出如下 JSON 字段：
     - `tentative_category`（上述 6 类有效正文性质之一）
     - `secondary_positive_evaluation`（布尔值）
     - `is_ambiguous`（布尔值：当初始切片截断、含未指明的代词如 `their paradigm` / `their method`、或无法确认具体采用模块还是仅用测试集时必须设为 `true`）
     - `ambiguity_reason`（字符串）
     - `matched_method_anchors`（字符串数组）
     - `matched_resource_anchors`（字符串数组）
     - `mentions`（数组，每项含 `para_idx`、`section_title`、`verbatim_quote`）
     - `decision_rationale`（一句话中文客观理由）
3. **状态 3：语境扩读决策分支（触发 `T2_Context_Expansion`）**：
   - 触发条件满足任一即可：
     - 模型返回 `is_ambiguous == True`；
     - 初始切片总字符数 `< 180` 且含模糊指代词（如 `following`、`adapt their`、`similar to`、`based on`）；
     - 初始切片仅覆盖 `Introduction` / `Overview` 而未覆盖 `Method` / `Experiment`。
   - 执行动作：对每个初始切片调用 `corpus_store.expand_context(doc_id, slice.para_idx, window=2)`，并补充 `corpus_store.search_sections(doc_id, ["method", "adaptation", "experiment", "setup", "result", "evaluation"])`，去重后按 `para_idx` 排序拼成扩展语境。
   - 调用 `llm.chat_json(..., tier="reason")` 结合扩展后的完整段落二次定性，并将“扩读前初判模糊点 -> 扩读新增关键事实 -> 最终分类定性变化”写入 `T2_Context_Expansion` 轨迹。
4. **状态 4：方法向资源复用纠偏分支（触发 `T5_Resource_Downgrade`）**：
   - 当当前分类为 `Method_Adoption` 或 `Method_Extension`，或者上下文同时出现数据集、测试集、评测基准关键词（如 `test split`、`benchmark`、`dataset`、`evaluation protocol`、`solely as our evaluation`）时，执行一次确定性规则加推理复核：
     - 比对扩展文本中究竟是否真正实现了 `target_work.core_method_anchors`，还是仅使用了 `target_work.resource_anchors`；
     - 若模型复核确认或正文明确声明未采用原方法（例如仅用评测切分评估自家模型），强制将分类修正为 `CitationCategory.Resource_Reuse_Only`，`included_in_positive_impact=False`，并写入 1 条 `T5_Resource_Downgrade` 轨迹。
5. **状态 5：高声望作者核验与原文短引子串保真**：
   - 调用 Task 1 的 `verify_notable_authors` 获取 `notable_authors` 与 `T4` 轨迹。
   - **子串保真强校验**：对每条 `MentionItem.verbatim_quote` 调用 `corpus_store.verify_substring(doc_id, quote)`。若返回 `False`（说明大模型轻微改写了原文词句），自动回退截取对应 `para_idx` 段落中真正包含引用锚点或目标关键词的原始完整英语句子，保证 100% 真实可回查！
   - 若执行过程中触发 `BudgetExceededError`，捕获后为剩余未处理文献写入 `T6_Stop_Unknown_Or_Budget` 并平滑退出循环。

---

### Task 3：确定性统计、克制性审计器与调研报告渲染（`src/citeprobe/part_b/auditor_and_reporter.py`）

需要实现函数：

```python
def run_part_b_m5(
    config: ScholarConfig,
    selection: WorkSelectionResult,
    pool: CandidatePoolResult,
    corpus_store: CorpusStore,
    evidence_records: list[EvidenceRecord],
    all_traces: list[DecisionTraceEvent],
    out_dir: Path,
    llm: LLMClient,
) -> tuple[CoverageStats, AuditReport, dict[str, Path]]:
```

#### 具体实现步骤

1. **纯 Python 确定性汇总 `CoverageStats`**：
   - 遍历 `selection.representative_works`，结合 `pool.funnels` 与对应代表作的 `evidence_records`，按精确枚举值计数：
     - `method_adoption_count`、`method_extension_count`、`positive_eval_only_count`（三者之和为 `positive_impact_count`）；
     - `resource_reuse_only_count`、`background_filtered_count`、`negative_filtered_count`、`unknown_no_fulltext_count`。
   - 构造 `WorkCoverageBreakdown` 并调用 `validate_conservation()` 硬断言账目 100% 闭合，输出 `CoverageStats`。
2. **证据卡隔离受控生成中文调研报告正文**：
   - 按 PaperQA2 证据卡隔离原则，只把当前代表作的 `RepresentativeWork`、`WorkCoverageBreakdown` 与脱敏整理后的 `EvidenceRecord` 卡片列表（严禁把外部自由检索记忆混入）提供给大模型，生成每篇代表作的中文调研小节，固定包含四块结构：
     1. 代表作遴选依据与核心贡献拆解（清晰分列核心方法与配套资源）；
     2. 正向实质学术影响核查结论（按方法采用、方法扩展与正面评价展开，每项事实末尾紧跟 `[W1-E01]` 标签；涉及多作者高声望学者一律写作“某某学者所在团队”）；
     3. 配套资源复用独立说明（单列 `Resource_Reuse_Only` 记录，明确声明未计入原方法采用）；
     4. 过滤项、未知项与覆盖边界声明（引用确定性漏斗数字，结尾固定声明“本次结论严格限定于实际核查材料”）。
   - Prompt 中明确要求：**不得在中文术语后补括号写英文原文，不得使用浮夸赞美词**。
3. **独立克制性审计器（`RestraintAuditor` + 至多 2 轮自动打回修订）**：
   - 编写纯 Python 规则审计函数，对报告草稿逐条执行 5 项硬规则扫描：
     - `AUD-TAG`：用正则提取报告中所有 `[W\d+-E\d+]` 标签，检查每个标签都真实存在于 `evidence_records` 中，且每条正向实质影响证据至少被正文引用 1 次。
     - `AUD-QUOTE`：复查全部 `EvidenceRecord.mentions` 的 `verbatim_quote` 通过 `corpus_store.verify_substring`（无幻觉改写）。
     - `AUD-HYPE`：扫描禁用夸大词黑名单（如 `盛赞`、`广泛赞誉`、`开创性突破`、`颠覆性`、`无可替代`、`不存在负面`、`学界公认唯一`），命中即报 `error`。
     - `AUD-COAUTHOR`：对每条 `team_phrasing_required=True` 的高声望学者姓名，扫描其在报告正文中的每次出现，若邻近 25 字内未包含 `团队`、`课题组`、`合著` 或 `共同作者`，且出现 `盛赞`/`高度评价`/`亲自采用` 等个人化表述，报 `error`。
     - `AUD-RESOURCE`：检查所有 `Resource_Reuse_Only` 对应的证据标签 `[W1-E03]` 不得出现在“正向实质学术影响核查结论”小节中，且不得与“采用了原方法”同句混写。
   - 若存在 `severity="error"` 违规项，将违规列表打包成精准修改意见发回大模型定向重写该段，最多执行 2 轮修订，并将最终结果写入 `AuditReport`。
4. **渲染 `survey_report.md` 与单文件离线自包含 `survey_report.html`**：
   - 使用 `jinja2` 将封面元数据、覆盖漏斗统计总表、审核通过的中文报告正文、完整证据溯源表（含原文短引、所读版本链接、会士核验链接）与动态决策轨迹时间线（含 `T1`–`T6` 触发条件与反事实影响说明）渲染成：
     - `out_dir / "survey_report.md"`
     - `out_dir / "survey_report.html"`（所有 CSS 与轻量交互脚本内联在单一 HTML 文件中，**零外部 CDN 依赖**，断网双击即可清晰美观展示）。
   - 返回 `(stats, audit_report, {"survey_report_md": md_path, "survey_report_html": html_path})`。

---

### Task 4：端到端串联与单元测试（`pipeline.py` 与 `tests/part_b/`）

1. 检查 `src/citeprobe/part_b/pipeline.py`（总负责人已写好主干并包含 `write_evidence_csv`，保证与 `cli.py` 衔接无误）。
2. 在 `tests/part_b/test_part_b_unit.py` 中编写高覆盖单元测试：
   - **离线确定性测试**（使用 Fake `LLMClient` 模拟返回值，确保零外网也能秒级通过）：
     - 验证 `verify_notable_authors` 对 `W1-C01`（`Mirella Lapata`）正确产出 `ACL Fellow`、`team_phrasing_required=True` 及 `T4` 轨迹；
     - 验证状态机在 `mvp_mock` 6 篇样本上 100% 命中预期分类表，并触发 `T2`、`T4`、`T5`、`T6`；
     - 验证当模拟 LLM 返回轻微改写的引文时，子串校验能自动回退为原文真实句子；
     - 验证 `RestraintAuditor` 能够准确抓出故意构造的 5 类违规文本（假标签、夸大词“盛赞”、未加“团队”的会士表述、把 `Resource_Reuse_Only` 塞进方法采用段、虚假引用），并在修订后返回 `passed=True`。

---

## 5. 实验验收检查单（提交 PR / 推送分支前必核）

- [ ] 仅修改了 `src/citeprobe/part_b/` 与 `tests/part_b/`，执行 `git diff --name-only main` 零越界文件。
- [ ] `$env:PYTHONPATH="src"; python -m unittest discover -s tests -v` 全部通过（含原有契约测试与新增 `tests/part_b/` 测试）。
- [ ] 连接致远一号真实运行 `$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_mvp.yaml --part b --from-dir tests/fixtures/mvp_mock --run-id mvp_part_b_mock` 退出码为 0。
- [ ] 人工检查 `runs/mvp_part_b_mock_raw/` 全部产物：
  - `evidence_table.json` 中 6 篇文献与第 3.2 节真值表逐条一致；
  - `coverage_stats.json` 覆盖漏斗账目 100% 闭合（`120 = 6 + 114`，`6 = 2 + 1 + 1 + 1 + 1`）；
  - `decision_trace.jsonl` 完整涵盖 `T1`、`T2`、`T3`、`T4`、`T5`、`T6` 全部六类自主决策轨迹；
  - `audit_report.json` 中 `passed` 为 `true` 且无 `error` 违规；
  - 双击打开 `survey_report.html` 排版清晰、无乱码、无外部资源加载失败，正文无中文括号英文译注。
- [ ] 推送前清理临时 `__pycache__`，确保 `runs/` 下的本地测试产物未被提交至 Git，推送至 `origin feat/part-b-deepseek` 并向总负责人汇报验收结果。
