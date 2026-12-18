# Lab Part B 阶段四实验指导书：跨学者泛化加固、二十列证据表、出版级打印样式与答辩四问对账

> **负责角色**：`GPT-B`，`Part B` 核心工程师  
> **所属阶段**：第四阶段 跨学者泛化冒烟验证、答辩四问固化、设计报告对账与封版提交，计划时间 `2026.12.14 – 2026.12.20`  
> **开发分支**：`feat/stage4-part-b-gpt`  
> **独占工作领地**：仅允许修改 `src/citeprobe/part_b/` 与 `tests/part_b/`

---

## 0. 阶段四背景、冻结基线与零等待并行开发入口

阶段三双轨特性分支与集成精修补丁 `dd8df3e` 已全部合入 `main`，全仓 `111` 项回归测试全绿：
- 王瑞老师 `4` 篇代表作全量冻结基线 `runs/final_raw/` 保持只读无损，涵盖 `72` 条 `EvidenceRecord` 与 `141` 条 `DecisionTraceEvent`；
- 阶段三已完成 `7` 项 `GitHub` 与 `HuggingFace` 开源生态指标独立采集、`40` 样本人工金标准复核与四系统消融评测，其中完整系统七类分类一致率达 `85.0%`、独立第三方子集一致率达 `87.9%`，并已建成学术出版级单文件离线交互看板。

总负责人已在 `main` 分支预先就绪阶段四共享契约与跨学者冒烟底座：
1. `src/citeprobe/contracts.py` 已在 `RepresentativeWork` 模型追加向后兼容可选字段 `first_author_surname: str = ""`，并新增封版自检契约 `ReleaseCheckItem` 与 `ReleaseCheckResult`；
2. `configs/chen_lu_smoke.yaml` 已就位，选定本课程授课教师陈露老师执行单篇跨学者泛化冒烟验证，配置 `dblp_pid: "69/157-2"`、`orcid: "0000-0001-8687-4806"` 及 `ACL 2021` 代表作 `LGESQL`，该代表作第一作者为学生 `Ruisheng Cao`、末位合著者为会士俞凯老师 `Kai Yu`；
3. `src/citeprobe/cli.py` 已新增 `check-release` 封版自检子命令入口并扩展 `verify-fixtures` 校验。

**零等待并行开发命令**：你无需等待 `GPT-A` 跑完陈露老师 `Part A` 线上采集，直接使用内置模拟夹具 `tests/fixtures/mvp_mock` 与本地只读冻结语料 `runs/final_raw/part_a` 即可零等待并行完成阶段四全部编码与验证：

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe run --config configs/wang_rui_mvp.yaml --part b --from-dir tests/fixtures/mvp_mock --run-id stage4_part_b_mock
```

---

## 1. 分支准备与领地红线

### 1.1 拉取最新主干并切出阶段四分支

```bash
git checkout main && git pull origin main
git checkout -b feat/stage4-part-b-gpt
```

开工前先验证共享夹具与全仓既有 `111` 项单测全绿，全程统一使用 `python -B`：

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe verify-fixtures
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m unittest discover -s tests -v
```

### 1.2 绝对不可触碰的领地与向后兼容红线

1. **严禁修改** `src/citeprobe/contracts.py`、`src/citeprobe/infra/`、`src/citeprobe/cli.py`、`configs/`、`data/`、`docs/`、`src/citeprobe/part_a/` 与 `tests/fixtures/`。
2. **严禁修改、覆盖或删除** `runs/final_raw/`、`runs/mvp_stage1_raw/`、`.cache/citeprobe_cache.sqlite3` 与 `.env`。
3. **严格保持既有函数签名与回归断言兼容**：
   - `run_part_b_m5`、`RestraintAuditor.audit`、`_render_html` 与 `write_evidence_csv` 新增参数必须全部设为默认 `None` 的可选参数，确保既有 `test_part_b_unit.py`、`test_stage2.py` 与 `test_stage3_part_b.py` 全部测试零修改直通；
   - 完整保留 `"CiteProbe"`、`"本次核查范围内未发现可计入正向实质影响的证据。"`、`<td>合计</td><td>32</td><td>24</td><td>8</td>` 等既有测试断言锚点。
4. **单文件离线与中文克制排版铁律**：
   - `survey_report.html` 必须 `100%` 自包含离线可用，严禁引入任何外部脚本、样式表、字体、`@import` 或远程图片链接；
   - 所有中文报告正文、扩展章节与前端界面可见中文文案中，严禁在中文词后紧跟括号英文夹注，中文括号内仅允许出现纯中文或纯数字。

---

## 2. 分步实现指南

### Task 1：跨学者泛化一作姓氏绑定与合著会士 `AUD-INDEPENDENCE` 克制审计

涉及文件：`src/citeprobe/part_b/verification_agent.py`、`src/citeprobe/part_b/auditor_and_reporter.py`。

#### 1.1 动态一作姓氏五级解析与基准型论文边界指引

当目标学者担任通讯作者或末位作者时，如陈露老师与俞凯老师指导学生 `Ruisheng Cao` 发表 `LGESQL`，施引文献正文常写作 `Following Cao et al. [14], we construct a line graph...`。现有 `verification_agent.py` 的 `_LEAD_SURNAMES` 仅收录王瑞老师 `4` 篇代表作 `DOI`，且 `scholar_name.split()[-1:]` 未过滤四位纯数字消歧尾号，会导致 `_build_mentions` 将包含真实一作姓氏 `Cao et al.` 的编号引用句误判为无关他人引文而丢弃。

1. **升级 `_target_surnames(work, slices, scholar_name)`**，位于 `src/citeprobe/part_b/verification_agent.py` 第 `353` 行附近，按以下五级来源依次提取候选姓氏并去重、过滤空字符串：
   - 第一优先级：读取 `getattr(work, "first_author_surname", "")` 非空值；
   - 第二优先级：回退读取 `_LEAD_SURNAMES.get((work.doi or "").lower(), "")`；
   - 第三优先级：遍历 `slices` 中非空的 `s.bib_entry_matched` 解析参考文献首作者姓氏——若首个逗号前仅含单个字母词如 `Cao, Ruisheng, ...` 则取该首词；若首个逗号或 `and` 前含多个词如 `Ruisheng Cao, Lu Chen, ...` 则取其中最后一个非年份纯字母词 `Cao`；
   - 第四优先级：从 `scholar_name` 提取 `[tok for tok in (scholar_name or "").split() if not tok.isdecimal()][-1:]`，自动剥离 `Lu Chen 0002` 或 `Kai Yu 0004` 中的四位数字尾号；
   - 第五优先级：从 `s.anchor_text` 提取 `([\w-]+)\s+et\s+al\b` 单姓氏与 `([\w-]+)\s+(?:and|&)\s+([\w-]+)` 双作者姓氏。
   - **兼容校验**：必须保证当 `work=None` 且 `scholar_name=""` 时，`_target_surnames(None, [slice_], "")` 仍精确返回 `["Zhang"]`，确保 `test_stage2.py` 断言不变。
2. **泛化 `_BOUNDARY_GUIDANCE`**，位于 `src/citeprobe/part_b/verification_agent.py` 第 `179` 行附近：
   - 保留原有算法类与公开基准实验示例，在末尾增补数据集与基准型代表作通用判据：`当目标代表作本身发布了数据集、语料库或评测基准时，若施引论文仅在该数据集或基准上训练或评测自身模型，而未采用或扩展目标代表作提出的模型架构或算法流程，必须归为 Resource_Reuse_Only。`

#### 1.2 合著高声望学者内外分流与 `AUD-INDEPENDENCE` 审计红线

在 `data/fellows_snapshot_seed.json` 中已收录会士 `Kai Yu` 与 `Eiichiro Sumita`。当陈露老师或王瑞老师与核心合作者合著后续延续性论文且该论文进入正向影响列表时，现有 `_actor_phrase` 与 `_llm_report_section` 会将核心合作者直接表述为 `Kai Yu 所在团队直接采用了该工作的核心方法`，误将自身合作团队的延续性工作包装成独立外部高声望团队背书。

1. **向后兼容透传 `config` 与 `pool`**：
   - 在 `auditor_and_reporter.py` 中，为 `_deterministic_section`、`_llm_report_section`、`_generate_report_body` 与 `RestraintAuditor.audit` 末尾追加默认 `None` 的可选参数 `config: ScholarConfig | None = None, pool: CandidatePoolResult | None = None`，并在 `run_part_b_m5` 中显式传入 `config` 与 `pool`。
2. **区分内部合作成员与外部独立高声望团队**：
   - 复用 `dashboard.py` 的 `_name_keys` 与 `detect_coauthor_overlap(config, pool)` 构建目标学者及 `core_coauthors` 的归一化键集合 `internal_keys`；
   - 升级 `_actor_phrase`：当某条正向记录命中 `overlap` 时，绝不单独以命中 `internal_keys` 的内部合著者作为施引主语；若同篇不存在外部独立高声望学者，统一写作 `目标学者所在合作团队在延续性工作`，拼接后如 `- 目标学者所在合作团队在延续性工作《...》中直接采用了该工作的核心方法 [W1-E01]。`；若同篇同时存在不属 `internal_keys` 的外部高声望学者 `ext`，写作 `目标学者与 {ext.name} 联合团队在延续性工作`；
   - 在 `_llm_report_section` 的 `evidence_cards` 中新增 `"source_independence"`、`"overlapping_coauthors"` 以及每个 `notable_authors` 元素的 `"is_target_or_core_coauthor"` 布尔字段，并在 `_REPORT_AUDIT_RULES` 追加硬约束：`凡来源独立性标记为含目标学者或合作团队的正向证据，在正文中必须明确写明系目标学者参与合著或合作团队的延续性工作，严禁将目标学者本人或核心合作者表述为独立外部团队背书。`
3. **新增 `RestraintAuditor._audit_independence` 校验规则**：
   - 当 `RestraintAuditor.audit` 收到非空 `config` 与 `pool` 时启用；
   - 对每条 `r.included_in_positive_impact == True` 且 `overlap.get(r.citing_work_id)` 非空的记录，在 `#### 正向实质学术影响核查结论` 小节内检索包含 `[{r.evidence_id}]` 的句子；
   - 若引用该标签的句子均未包含延续或合著披露词（词表：`延续`、`合著`、`合作团队`、`共同署名`、`参与署名`、`联合团队`、`课题组延续`），立即产出 `AuditViolation(rule_id="AUD-INDEPENDENCE", severity="error", location=r.evidence_id, message=...)`，驱动自动修订或回退至确定性模板。

---

### Task 2：`write_evidence_csv` 向后兼容二十列增强

涉及文件：`src/citeprobe/part_b/pipeline.py`。

1. **向后兼容签名扩展**：
   - 将 `write_evidence_csv` 签名扩展为：
     ```python
     def write_evidence_csv(
         path: Path,
         records: list[EvidenceRecord],
         config: ScholarConfig | None = None,
         pool: CandidatePoolResult | None = None,
     ) -> Path:
     ```
   - 在 `run_part_b` 调用 `write_evidence_csv` 时显式传入 `config=config, pool=pool`；同时保证旧式双参数调用 `write_evidence_csv(path, records)` 不报错且将独立性列平稳填为 `"待核验"`。
2. **列结构与格式对齐**：
   - 保持前 `16` 列字段名与顺序完全不变；
   - 将第 `13` 列 `notable_authors` 统一升级为遵守 `R3` 红线的中文顺位格式：`"; ".join(f"{a.name}{' 所在团队' if a.team_phrasing_required else ''}，{ROLE_LABELS.get(a.author_role.value, a.author_role.value)}，{a.honor_title}" for a in rec.notable_authors)`；
   - 在第 `16` 列 `linked_trace_ids` 之后依次追加 `4` 列：
     1. `version_read_tier`：写入 `rec.version_read.source_tier`；
     2. `source_independence`：与 `survey_report.md` 及 HTML 看板严格一致，输出 `"独立第三方"`、`"含目标学者或合作团队"` 或 `"待核验"`；
     3. `overlapping_coauthors`：以 `"; "` 拼接重叠作者英文原名，无重叠时为空字符串 `""`；
     4. `notable_author_verifications`：以 `" || "` 拼接每名高声望学者的五元组凭证 `"{团队表述名} | {中文顺位} | {头衔} | {中文核验来源} | {安全核验链接}"`。
   - 第 `14` 列 `verbatim_quotes` 保持原始字面子串，不做截断或改写，确保从 CSV 直接回查 `parsed_citations.json` 字面一致。

---

### Task 3：出版级离线 PDF 打印排版、答辩四问标杆走查卡与七章对账摘要包

涉及文件：`src/citeprobe/part_b/dashboard.py`、`dashboard.html`、`dashboard.css`、`dashboard.js`、`auditor_and_reporter.py`。

#### 3.1 出版级离线 PDF 打印样式与折叠表双保险展开

升级 `dashboard.css` 末尾的 `@media print` 与 `dashboard.js` 打印生命周期钩子，使浏览器打印或无头 `Edge` / `Chromium` `--headless=new --print-to-pdf` 一键导出的 `survey_report.pdf` 达到学术报告附录出版级质量：

1. **纸张与原色保真**：
   - 声明 `@page { size: A4 portrait; margin: 12mm 11mm 14mm; }`；
   - 在 `@media print` 下设置 `* { -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }`，保留语义色板、漏斗梯形填充、三源会士图例与 `<mark>` 原文高亮底色，去除卡片阴影 `box-shadow: none !important`。
2. **保留核心图表与隐藏纯交互控件**：
   - 仅隐藏纯交互浮层与筛选器：`.masthead`、`.work-tabs`、`#active-work-banner button`、`#clear-category-btn`、`.scope-switch`、`#defense-case .spotlight-actions`、`.evidence-sidebar`、`.drawer-scrim`、`.ev-drawer`；
   - **严禁隐藏** `.chart-grid`、`.relation-panel` 与 `#defense-case`：在打印态完整保留学者抬头与审计徽章 `.hero-top`、三列两行 `.kpi-grid`、独立性披露与覆盖漏斗明细表 `.coverage-table-panel`、五阶收敛漏斗与七类柱状分布 `.chart-grid`、自适应全宽缩放的学者团队关系图 `.relation-panel`、答辩四问走查卡 `#defense-case`、全宽核查正文 `.report-copy`、底部生态与消融隔离区 `.isolation-zone` 以及底部全量结构化证据目录 `.static-index`。
3. **折叠表自动展开与防截断防撕裂双保险**：
   - **纯 CSS 层**：对 `details.coverage-table-panel` 与 `details.static-index` 在 `@media print` 下强制展开内容区 `::details-content` 与非 `summary` 子节点，确保无头浏览器零脚本等待下两张核心表亦 `100%` 完整打印；将 `.relation-scroll` 与 `.table-scroll` 设为 `max-height: none !important; overflow: visible !important;`，`.relation-canvas` 设为 `min-width: 0 !important; width: 100% !important;`，`#relation-chart` 设为 `width: 100% !important; height: auto !important;`，打印态表格字号收敛至 `10px` 并启用 `overflow-wrap: anywhere` 与 `thead { display: table-header-group; }`，对 `tr, .kpi, .chart-panel, .defense-spotlight, .defense-q-card, .audit-stat` 设置 `break-inside: avoid; page-break-inside: avoid;`，对 `h2, h3, h4` 设置 `break-after: avoid;`；
   - **JS 事件层**：在 `dashboard.js` 监听 `beforeprint` 与 `afterprint`，打印前暂存并自动置 `details.open = true`，若关系图处于全展开态则临时切回 `focus` 重点脉络重绘紧凑 SVG，打印结束后无损恢复用户原折叠与筛选状态。

#### 3.2 跨学者零硬编码“答辩四问”标杆走查模块

在 `#relations` 面板下方、`.report-layout` 上方挂载 `id="defense-case"` 的端到端标杆案例走查区，并在顶部 `.section-nav` 增加 `<a href="#defense-case">答辩四问案例</a>` 导航项：

1. **跨学者确定性选例函数 `select_defense_cases`**，实现于 `src/citeprobe/part_b/dashboard.py`：
   - 严禁硬编码特定 `evidence_id`，统一按纯确定性规则为任意学者遴选最多 `3` 个示范槽位写入 `state["defense_cases"]`，并在 Jinja2 模板静态直出首条默认案例：
     - **正向标杆槽位**：按 `included_in_positive_impact` 加 `100` 分、`independence == "独立第三方"` 加 `35` 分、含 `T2_Context_Expansion` 加 `30` 分、含 `T3_Preprint_Fallback` 加 `25` 分、含 `notable_authors` 加 `20` 分（命中静态快照或官方主页再加 `15` 分）、多处或扩读短引加 `15` 分排序，取前 `2` 条——王瑞全量自动命中 `W3-E18` 与 `W3-E11`，`mvp_mock` 自动命中 `W1-E01`；
     - **克制边界对照槽位**：优先选取触发 `T5_Resource_Downgrade` 的 `Resource_Reuse_Only` 记录作为同源边界对照——王瑞命中 `W3-E13`，`mvp_mock` 命中 `W1-E03`；
     - **极端空状态回退**：当全集无正向记录且无资源降级记录时，如预算耗尽全量归档 `T6` 场景，自动回退选取首条 `T6_Stop_Unknown_Or_Budget` 记录展示合规止损链路，确保零空指针异常。
2. **五步串联链路条与 `2×2` 四象限问答网格**：
   - 顶部展示案例切换胶囊按钮、一键唤起抽屉按钮 `<button type="button" class="ghost-btn" data-eid="...">在右侧抽屉打开完整原文与轨迹</button>`，以及五步串联面包屑：`学者消歧 -> 代表作锚点 -> 高声望施引发现 -> 原文精准定位 -> 证据触发决策`；
   - 下方以 `2×2` 双列网格精确呈现四项核心问题：
     1. **判断依据所在**：施引文献标题、年份、发表载体、`version_read` 所读层级与安全链接、来源独立性徽章、高声望学者团队中文顺位与核验凭证；
     2. **原文支撑理由**：命中章节与 `Para` 段落定位、`<mark>` 衬线体逐字英文短引 `verbatim_quote` 以及分类核定理由 `decision_rationale`；
     3. **下一步动作的决策依据**：按 `T2 > T3 > T5 > T4 > T1 > T6` 优先级提取代表性 `DecisionTraceEvent`，分项展示触发类型与编号、观测缺口 `observed_gap`、执行动作与结果 `action_taken` + `action_result`；
     4. **缺少该材料时结论如何调整**：以品牌浅绿重点底色框高亮清洗后的反事实影响 `conclusion_delta` 及对应守护红线说明。

#### 3.3 七章课程设计报告确定性对账摘要包落盘

在 `dashboard.py` 新增 `build_report_reconciliation_pack(...)` 并在 `run_part_b_m5` 中同步写出 `out_dir / "defense_and_report_pack.json"`，同时在 `report_paths` 返回字典中新增键 `"defense_and_report_pack"` 并保持原有 `"survey_report_md"` 与 `"survey_report_html"` 键不变，一次性导出供 `6–8` 页课程设计报告与课堂汇报幻灯片直接引用的同源权威账本：
- `scholar_and_scope`：目标学者中英文名、消歧锚点数、排除同名学者数、配额与预算参数；
- `conservation_checks`：`all_funnels_conserved`、`all_quotes_grounded_in_corpus`、`audit_passed_zero_errors` 三项布尔校验；
- `funnel_and_categories`：逐代表作及总计五阶漏斗数值、`L1`–`L4` 全文层级篇数、正向实质影响中独立第三方与合著延续拆分篇数、七类引用性质计数、`T1`–`T6` 各触发器轨迹计数；
- `defense_cases`：与 HTML 看板 `#defense-case` 完全同源的四问结构化案例数组；
- `optional_extensions`：当存在 `ecosystem`、`human_audit` 或 `ablation` 时，同步汇总生态获取统计、`40` 样本一致率与误差归因分布及四系统消融关键指标。

---

### Task 4：阶段四 Part B 离线单元测试

新建测试文件 `tests/part_b/test_stage4_part_b.py`，注意使用 `from part_b.test_part_b_unit import ...` 兼容标准 `unittest discover -s tests`，完整覆盖以下 `5` 组离线断言：

1. **非一作代表作姓氏解析与编号引文句保留测试**：构造目标学者为末位作者如 `Lu Chen 0002`、代表作 `first_author_surname="Cao"` 或 `bib_entry_matched="Ruisheng Cao, Lu Chen, and Kai Yu. 2021. LGESQL..."`、切片 `anchor_text="[14]"` 且正文引句为 `"Following Cao et al. [14], we adopt the line graph encoder."` 的用例，断言 `_target_surnames` 准确提取 `"Cao"` 与 `"Chen"` 且剥离 `"0002"`，`_build_mentions` 完整保留该核心引文句而不误删。
2. **合著会士延续表述与 `AUD-INDEPENDENCE` 审计拦截测试**：构造施引作者包含核心合作者会士 `Kai Yu` 的正向影响记录，验证 `_deterministic_section` 生成包含合著延续披露的克制句式并通过审计；同时构造未披露合著关系的伪造正文 `"- Kai Yu 所在团队在《...》中直接采用了该工作的核心方法 [W1-E01]。"`，断言 `RestraintAuditor.audit(..., config=config, pool=pool)` 精准报出 `rule_id="AUD-INDEPENDENCE"` 错误违规。
3. **二十列 `write_evidence_csv` 增强与双参数向后兼容测试**：分别验证 `write_evidence_csv(path, records)` 双参数调用与传入 `config, pool` 四参数调用，断言前 `16` 列顺序不变、第 `13` 列遵守 `R3` `"所在团队"` 中文顺位格式、新增第 `17`–`20` 列值与 `detect_coauthor_overlap` 完全一致。
4. **答辩四问标杆走查卡、极端全 `T6` 回退与对账包测试**：基于 `mvp_mock` 运行 `run_part_b`，断言 `survey_report.html` 含 `id="defense-case"` 及四问标准标题（`判断依据所在`、`原文支撑理由`、`下一步动作的决策依据`、`缺少该材料时结论如何调整`），断言落盘 `defense_and_report_pack.json` 且守恒布尔值全为 `True`；再使用 `BudgetExhaustedLLM` 运行，断言全 `T6` 场景下 `#defense-case` 平滑回退展示 `T6` 止损案例且零异常。
5. **出版级打印 CSS 规则与全量无英文括号夹注测试**：解析 `dashboard.css` 的 `@media print` 块，断言包含 `print-color-adjust: exact` 与 `<details>` 展开规则，且未将 `.chart-grid`、`.relation-panel` 或 `#defense-case` 设为 `display: none`；对产出的 `survey_report.md` 与 `survey_report.html` 可见中文界面文案执行 `_audit_cn_paren` 与 `_audit_hype`，断言 `0` 违规。

---

## 3. 验收检查单

推送 `feat/stage4-part-b-gpt` 分支前请逐项打钩确认：

- [ ] 执行 `git diff --name-only main`，确认仅修改或新增 `src/citeprobe/part_b/` 与 `tests/part_b/`，零领地越界。
- [ ] 执行 `git status`，确认 `runs/final_raw/`、`runs/mvp_stage1_raw/`、`.cache/citeprobe_cache.sqlite3` 与 `.env` 未被修改或删除。
- [ ] 运行 `$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe verify-fixtures` 与 `python -B -m unittest discover -s tests -v`，全仓单测 `100%` 通过。
- [ ] 运行 `$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe run --config configs/wang_rui_mvp.yaml --part b --from-dir tests/fixtures/mvp_mock --run-id _stage4_part_b_mock`，核实 `audit_report.json` 为 `0` 违规、`evidence_table.csv` 为 `20` 列、`defense_and_report_pack.json` 已生成，且浏览器打开 `survey_report.html` 检查 `#defense-case` 四问切换与打印预览 `Ctrl+P` 图表表格均完整无截断。
- [ ] 彻底清理全部 `__pycache__` 与 `runs/_stage4_*` 临时运行目录，推送 `origin feat/stage4-part-b-gpt` 并发起合并请求汇报验收摘要。
