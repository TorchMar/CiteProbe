# Lab Part B 阶段三实验指导书：离线交互式溯源看板、自引边界标注与生态隔离渲染

> **负责角色**：GPT-B，Part B 核心工程师  
> **所属阶段**：第三阶段 三大加分项落地与人工误差审计，计划时间 2026.12.12 – 2026.12.16  
> **开发分支**：`feat/stage3-part-b-gpt`  
> **独占工作领地**：仅允许修改 `src/citeprobe/part_b/` 与 `tests/part_b/`

---

## 0. 阶段三背景、冻结基线与并行开发入口

自阶段三起，Part B 由 GPT-B 接手维护（阶段一、二由 DeepSeek 完成的基线实现已全部合入 `main` 并通过 85 项回归测试）。基于 `configs/wang_rui_full.yaml` 冻结的 `runs/final_raw/` 现已产出 4 篇代表作共 72 条 `EvidenceRecord` 与 141 条 `DecisionTraceEvent`，且已通过 `RestraintAuditor` 零违规审计。

总负责人已在 `main` 分支预先就绪阶段三契约与并行开发夹具：
- `src/citeprobe/contracts.py` 已新增 `EcosystemImpactResult`、`HumanAuditDiffResult` 与 `AblationBenchmarkResult`；
- `tests/fixtures/mvp_mock/ecosystem_impact.json` 已就位（含 `ECO-01` GitHub `Alsace08/SumCoT` 与 `ECO-02` HuggingFace 数据集 `zwhe99/DeepMath-103K`）。

**零等待并行开发命令**：你无需等待 GPT-A 完成阶段三代码，即可直接使用内置模拟数据集（或本地已有冻结目录 `runs/final_raw/part_a`）并行完成加分项 2 交互看板、自引边界标注与加分项 1 隔离章节：

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe run --config configs/wang_rui_mvp.yaml --part b --from-dir tests/fixtures/mvp_mock --run-id stage3_part_b_mock
```

---

## 1. 分支准备与领地红线

### 1.1 拉取最新主干并切出阶段三分支

```bash
git checkout main && git pull origin main
git checkout -b feat/stage3-part-b-gpt
```

先运行共享夹具与全量回归单测确认基线全绿（请始终使用 `python -B`，勿用 `py`）：

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe verify-fixtures
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m unittest discover -s tests -v
```

### 1.2 绝对不可触碰的领地与向后兼容红线

1. **严禁修改** `src/citeprobe/contracts.py`、`src/citeprobe/infra/`、`src/citeprobe/cli.py`、`configs/`、`data/`、`src/citeprobe/part_a/` 与 `tests/fixtures/`。
2. **严禁修改、覆盖或删除** `runs/final_raw/`、`runs/mvp_stage1_raw/`、`.cache/citeprobe_cache.sqlite3` 与 `.env`。
3. **严格保持既有函数签名与测试断言兼容**：
   - `run_part_b_m5`、`RestraintAuditor.audit` 与 `_render_html` 新增参数必须全部设为默认 `None` 的可选参数，保证既有 `tests/part_b/test_part_b_unit.py` 与 `test_stage2.py` 的调用方式 100% 兼容；
   - 保持 `"CiteProbe"`、`"本次核查范围内未发现可计入正向实质影响的证据。"` 等既有中文关键文案不丢失。
4. **单文件离线铁律**：`survey_report.html` 必须 100% 自包含离线打开，**严禁出现任何外链脚本、样式、字体或资源 URL**（例如 `cdn.`、`https://unpkg.com`、`https://cdn.jsdelivr.net`、`@import url` 等）。

---

## 2. 分步实现指南

### Task 1：加分项 2 —— 单文件离线交互式证据溯源看板（`src/citeprobe/part_b/auditor_and_reporter.py`）

将 `_render_html` 从静态单页升级为科研级、响应式的单文件离线交互式溯源看板，完整包含以下 4 大模块：

#### 1.1 安全内联状态序列化与降级可读性

1. 扩展 `_render_html` 签名（保留前 5 个位置参数顺序不变，追加可选参数 `selection: WorkSelectionResult | None = None`、`pool: CandidatePoolResult | None = None`、`corpus_store: CorpusStore | None = None`、`ecosystem: EcosystemImpactResult | None = None`、`human_audit: HumanAuditDiffResult | None = None`、`ablation: AblationBenchmarkResult | None = None`）。
2. 将看板所需的全部结构化视图数据打包为 JSON，写入 `<script id="citeprobe-state" type="application/json">`。**XSS 与解析安全要点**：序列化后必须转义 `</` 为 `<\/`（及 `<` 为 `\u003c`），防止论文标题或原文短引中包含 `</script>` 时提前截断标签。
3. 同时保留语义化静态 HTML 主体结构（漏斗表、调研正文、证据 `<details>` 折叠卡片与决策轨迹列表），确保即使在禁用脚本或纯文本检索场景下页面依然完整可读。

#### 1.2 四大核心交互视觉组件（全部内联 CSS + SVG + 原生 JS，零第三方库）

1. **顶部总览指标卡与代表作切换栏**：
   - 提供 `全部合计` 与各代表作 `W1`–`W4` 切换按钮；
   - 动态展示去重前总记录数、去重后独立施引数、正文精查数与全文获取率、正向实质影响总篇数（明确拆显**独立第三方团队**篇数与**含自引或核心合作者**篇数）、仅资源复用篇数、`T1`–`T6` 决策轨迹数及审计状态徽章。
2. **内联 SVG 覆盖漏斗图与 7 类引用性质分布图**：
   - 左侧以横向渐进漏斗 SVG 展示当前视角下的逐层收敛过程：`双库原始记录 -> 多版本去重 -> 抽样精查 -> 全文解析成功 -> 正向实质影响`；
   - 右侧以分类柱状 SVG 展示 7 类引用性质分布（`Method_Adoption`、`Method_Extension`、`Positive_Evaluation`、`Resource_Reuse_Only`、`Background_Mention`、`Negative_Or_Limitation`、`Unknown_No_FullText`），**支持点击柱条直接联动筛选下方证据溯源表**。
3. **内联 SVG 高声望学者团队引文关系图**：
   - 以目标代表作节点为中心，外围连线展示携带经核验 `notable_authors` 的施引论文及其学者团队节点，按核验来源分层着色（静态会士快照 `static_fellow_snapshot`、受控官方主页 `official_homepage`、高指标未入快照 `openalex_metric_only`）。
   - **严格遵守 R3 共同作者克制红线**：图谱节点提示与连线标签一律写作 `"{name} 所在团队"` 并标注作者顺位与头衔。鼠标悬停高亮相关边，点击图谱节点直接唤起对应 `evidence_id` 的右侧溯源抽屉；当无高声望学者命中有图节点（如预算耗尽场景）时优雅展示空状态提示图。
4. **正文 `[W1-E01]` 交互标签、多维筛选器与右侧原文溯源抽屉**：
   - 在 `_md_to_html` 中将正文中所有 `[W\d+-E\d+]` 标签转换为可点击按钮 `<button type="button" class="ev-chip tag" data-eid="W1-E01">[W1-E01]</button>`。
   - 在证据溯源区上方提供多维实时过滤控件：按代表作、引用性质、全文获取层级（`L1`–`L4`）、来源独立性（全部、仅独立第三方、含自引或核心合作者）及标题/作者/原文关键词过滤。
   - 点击任意正文 `[W1-E01]` 按钮、证据表行或关系图节点，平滑滑出**右侧证据与反事实决策抽屉**（支持关闭按钮与 `Esc` 键关闭），完整呈现：
     1. 施引文献元数据、引用性质与核查状态徽章、独立第三方或合著团队徽章、`version_read`（含解析通道与可点击原始版本链接）以及合并去重的 `merged_versions` 清单；
     2. **原文命中段落与扩读上下文**：当传入 `corpus_store` 且 `mention.para_idx is not None` 时，预先利用 `corpus_store.expand_context(r.citing_work_id, m.para_idx, window=1)` 注入前后邻接段落，并以 `<mark>` 高亮命中的 `verbatim_quote`，显式标出触发过 `T2` 扩读的条目（若为 `L4_none` 则诚实展示全文缺失停止说明）；
     3. **高声望学者顺位与核验凭证**：逐条列出 `author_role`、机构、`honor_title`、`verification_snippet` 与官方核验链接；
     4. **关联自主决策时间轴与反事实影响**：按 `r.linked_trace_ids` 与 `t.citing_work_id == r.citing_work_id` 关联展示对应 `T1`–`T6` 触发轨迹，重点高亮 `conclusion_delta`（直接支撑课程答辩第四问演示）。

---

### Task 2：自引与核心合作者边界透明披露（`auditor_and_reporter.py`）

针对阶段三交接中重点指出的 `W4-E18` 与 `W4-E06` 目标学者合著边界，在不改动 `CoverageStats` 或 `EvidenceRecord` 冻结契约字段的前提下，提升独立学术影响力的透明度和克制性：

1. **确定性合作者重叠检测 `_detect_coauthor_overlap`**：
   - 在 `auditor_and_reporter.py` 新增辅助函数 `_detect_coauthor_overlap(config: ScholarConfig, pool: CandidatePoolResult | None) -> dict[str, list[str]]`；
   - 复用 `citeprobe.part_b.prestige_verifier` 的 `_name_key`（以及必要时的 `_name_pattern`），将每篇候选施引 `CitingCandidate.authors` 与 `[config.scholar_name_en, *config.core_coauthors]` 做连字符与中间名不敏感匹配，返回 `citing_work_id -> 重叠作者姓名列表`。
2. **在 Markdown 与 HTML 报告中双端披露**：
   - 在 `survey_report.md` 的 `## 覆盖漏斗统计` 表下方追加一行纯 Python 确定性计算的独立性口径说明（例如：`- 独立性口径说明：计入正向实质影响的 X 篇施引中，独立第三方团队施引 Y 篇，含目标学者或核心合作者合著的延续性工作 Z 篇（具体条目见下表标记）。` — **注意此处括号内仅能使用中文，严禁夹注英文**）。
   - 在 `survey_report.md` 的 `## 证据表` 新增 `来源独立性` 列，以及在 `survey_report.html` 的证据卡片与状态数据中，明确标示 `含目标学者或合作团队` 与 `独立第三方`。

---

### Task 3：加分项 1（与可选加分项 3）隔离章节渲染与 `AUD-ECOSYSTEM` 审计（`pipeline.py`、`__init__.py`、`auditor_and_reporter.py`）

1. **更新模块注释与流水线入参加载**：
   - 更新 `src/citeprobe/part_b/__init__.py` 与 `pipeline.py` 头部说明为 GPT 负责阶段三维护；
   - 在 `run_part_b`（`src/citeprobe/part_b/pipeline.py`）中检测 `part_a_dir / "ecosystem_impact.json"` 是否存在：若存在则通过 `read_json_model(..., EcosystemImpactResult)` 读取并传入 `run_part_b_m5(..., ecosystem=ecosystem)`；否则传 `None`。
   - 若 `out_dir` 或 `part_a_dir` 下恰好存在已生成的 `human_audit_diff.json` 或 `ablation_metrics.json`，一并容错加载并以只读展示模块传入 `run_part_b_m5`（若不存在则忽略，不阻塞常规 `--part b` 流程）。
2. **新增 `RestraintAuditor` 生态隔离红线**：
   - 将 `RestraintAuditor.audit` 签名向后兼容扩展为 `audit(self, report_text: str, evidence_records: list[EvidenceRecord], ecosystem: EcosystemImpactResult | None = None) -> list[AuditViolation]`。
   - 新增 `_audit_ecosystem(self, report_text: str, ecosystem: EcosystemImpactResult | None = None)`：若任何代表作的 `#### 正向实质学术影响核查结论` 小节内混入 `GitHub Star`、`HuggingFace`、`下载量` 或 `ECO-` 编号等开源生态指标表述，立即产出 `rule_id="AUD-ECOSYSTEM"` 的 `error` 级违规，严防开源生态与论文正文引用混算。
   - 同时对最终拼接的延伸章节文本执行 `_audit_hype` 与 `_audit_cn_paren` 校验，确保新增章节同样零浮夸词、零中文后括号夹注英文。
3. **隔离章节渲染（Markdown + HTML）**：
   - 当 `ecosystem` 非空且 `ecosystem.artifacts` 非空时，在 `survey_report.md` 最末尾追加独立一级二级章节 `## 延伸维度：开源项目与数据集生态概况`，完整渲染 `ecosystem.isolation_statement` 隔离声明、GitHub 仓库与 HuggingFace 数据集或模型统计表，以及一段客观对比“学术论文方法采纳 vs. 开源工具与数据集社区复用”的交叉总结；并在 `survey_report.html` 底部渲染独立视觉卡片区（若同时传入 `ablation` / `human_audit`，也在末尾单列隔离展示定量消融对比表）。
   - 当 `ecosystem` 为 `None` 或为空列表时（如 `wang_rui_mvp.yaml`），不渲染多余空章节，保持既有单篇报告整洁。

---

### Task 4：阶段三 Part B 离线单元测试（`tests/part_b/test_stage3_part_b.py`）

新建测试文件 `tests/part_b/test_stage3_part_b.py`，全面覆盖以下断言：

1. **离线交互看板与防注入安全测试**：运行 `run_part_b` 基于 `tests/fixtures/mvp_mock` 产出 `survey_report.html`，断言包含 `<script id="citeprobe-state"`, `<svg`, `ev-chip`, `id="ev-drawer"`, `<mark>` 原文高亮段落、关联决策轨迹的 `conclusion_delta`，以及**零外链 CDN**（禁止 `cdn.`、`<script src="http`、`<link href="http`）；额外构造含 `</script>` 字符串的标题与引文，确认 HTML 序列化安全不被截断。
2. **自引与合作者边界标注测试**：构造包含目标学者名、连字符核心合作者名（如 `Zhuo-Sheng Zhang`）与独立第三方作者的 `CandidatePoolResult`，断言 `_detect_coauthor_overlap` 准确识别并在 `survey_report.md` 输出 `独立性口径说明` 及 `含目标学者或合作团队` 标注。
3. **延伸生态隔离渲染与 `AUD-ECOSYSTEM` 审计测试**：验证加载 `tests/fixtures/mvp_mock/ecosystem_impact.json` 后报告末尾正确渲染 `## 延伸维度：开源项目与数据集生态概况`；验证缺少该文件时不崩溃且不渲染空表；验证当正文 `#### 正向实质学术影响核查结论` 混入 `GitHub Star` 或 `ECO-01` 时，`RestraintAuditor` 精确报出 `AUD-ECOSYSTEM` 违规。
4. **中文无括号英文规范测试**：对最终产出的完整 `survey_report.md`（含生态隔离章节）执行 `_audit_cn_paren`，断言零违规。

---

## 3. 验收检查单（推送 `feat/stage3-part-b-gpt` 前必核）

- [ ] 执行 `git diff --name-only main`，确认仅修改或新增 `src/citeprobe/part_b/` 与 `tests/part_b/`，零领地越界。
- [ ] 执行 `git status`，确认 `runs/final_raw/`、`runs/mvp_stage1_raw/`、`.cache/citeprobe_cache.sqlite3` 与 `.env` 未被修改或删除。
- [ ] `$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m unittest discover -s tests -v` 全部通过（含阶段一、阶段二、阶段三全套单测）。
- [ ] 运行 `$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe run --config configs/wang_rui_mvp.yaml --part b --from-dir tests/fixtures/mvp_mock --run-id stage3_part_b_mock`，检查 `audit_report.json` 中 `passed` 为 `true`（`0` 违规），并用浏览器本地打开产出的 `survey_report.html` 验证离线交互筛选、图谱高亮、抽屉溯源与生态独立区均正常。
- [ ] 如使用本地 `runs/final_raw/part_a` 做 4 篇代表作看板预览验证，请输出至独立临时运行目录（如 `--run-id stage3_part_b_preview`）并在验收后清理，**绝不覆盖 `runs/final_raw/`**。
- [ ] 清理全部 `__pycache__` 与临时运行目录，推送分支 `origin feat/stage3-part-b-gpt` 并发起 PR 汇报验收摘要。
