# Lab Part B 阶段二实验指导书：段落真值锚定、扩读收敛、会士核验升级与四篇全量报告

> **负责角色**：DeepSeek，Part B 核心工程师  
> **所属阶段**：第二阶段 Demo 复盘调优与四篇代表作全量冻结，计划时间 2026.12.08 – 2026.12.11  
> **开发分支**：`feat/stage2-part-b-deepseek`  
> **独占工作领地**：仅允许修改 `src/citeprobe/part_b/` 与 `tests/part_b/`

---

## 0. 阶段二背景、MVP 真实误判复盘与交付目标

第一阶段 Part B 已合入 `main`，在 `mvp_mock` 黄金测试集和真实运行 `runs/mvp_stage1_raw/` 上均通过了 `RestraintAuditor` 零违规校验。但在逐条审查 `runs/mvp_stage1_raw/evidence_table.json` 与 `decision_trace.jsonl` 后，发现了 **4 个高价值真实工程问题**，必须在切入 4 篇代表作全量配置（约 65–72 篇施引）前彻底修复：

1. **段落编号失真与错抓无关引文句（高优先级缺陷）**：
   - 在 `verification_agent.py` 中，`_slices_text` 与 `_paras_text` 传给大模型时未附带 `[Para {para_idx}]` 真实编号，导致模型只能凭片段列表顺序猜相对序号。例如 `W1-E06` 的真实引文在 `Para 39`，证据表却记成 `Para 1`；`W1-E07` 真实引文在 `Para 44`，却记成 `Para 0`。
   - 更严重的是 `W1-E03` 返回了错误编号 `Para 8` 与无关句子 `"Extrinsic Evaluation (Pu et al., 2023)..."`，`W1-E04` 混入了未引用王瑞老师的 `"Expert. The expert prompting (Xu et al., 2023b)..."`。由于 `CorpusStore.verify_substring` 只校验整篇文档是否包含该子串，未绑定具体段落与目标引文锚点，导致无关句子混入证据表。
2. **`T2_Context_Expansion` 过度触发，浪费推理模型配额**：
   - 在 `mvp_stage1_raw` 具备全文的 7 篇文献中，有 5 篇触发了 `T2_Context_Expansion`，且 5 次结果全部是 `Background_Mention` 扩读后仍为 `Background_Mention`。根因在于 `_detect_ambiguity` 只要切片全部落在 `Introduction` 或 `Related Work` 就无条件扩读。切到 4 篇代表作 72 篇施引后，这会额外消耗 40 次以上 `deepseek-reasoner` 调用并稀释高含金量的自主决策轨迹。
3. **长文档扩读稀释目标段落与基线对照分类偏保守**：
   - 在 `W1-C04`（共 89 段）中，原文 `3.2.3 Code summarization` 明确复现并实证评估了 `Wang et al. (2023)` 的 CoT 摘要步骤并指出其在新型推理模型上增益减弱，但因 `search_sections` 前部段落稀释了关键锚点上下文，模型最终误判为 `Background_Mention`。
4. **高声望学者姓名变体匹配与受控主页核验待补齐**：
   - 总负责人已在 `main` 分支将 `data/fellows_snapshot_seed.json` 扩充至 70 位经核验的 ACL、IEEE、ACM、AAAI、ISCA 会士与两院院士（包含在 `W1-C01` 中真实出现的 2025 年 ACL Fellow `Yue Zhang`）。
   - Semantic Scholar 返回的作者姓名常含中文名连字符或中间名缩写（如 `Xiao-Jun Wan`、`Cheng-Qing Zong`、`Shafiq R. Joty`），当前 `_match_scholar` 的精确字符串比对会漏掉此类变体；同时阶段二规划要求为未命中静态库的高指标学者补齐受控官方主页核验分支 `official_homepage`。

**零等待并行开发提示**：你无需等待 GPT 完成阶段二 Part A，即可直接同时基于 `tests/fixtures/mvp_mock` 与第一阶段冻结的真实语料 `runs/mvp_stage1_raw/part_a` 开展回归调试：

```powershell
$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_mvp.yaml --part b --from-dir tests/fixtures/mvp_mock --run-id stage2_part_b_mock
$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_mvp.yaml --part b --from-dir runs/mvp_stage1_raw/part_a --run-id stage2_part_b_stage1_recheck
```

---

## 1. 分支准备与领地红线

### 1.1 拉取最新主干并切出阶段二分支

```bash
git checkout main && git pull origin main
git checkout -b feat/stage2-part-b-deepseek
```

先确认环境和既有单测全绿：

```powershell
$env:PYTHONPATH="src"; python -m citeprobe verify-fixtures
$env:PYTHONPATH="src"; $env:PYTHONDONTWRITEBYTECODE="1"; python -B -m unittest discover -s tests -v
```

### 1.2 绝对不可触碰的领地红线

1. **严禁修改** `src/citeprobe/contracts.py`、`src/citeprobe/infra/`、`src/citeprobe/cli.py`、`configs/`、`data/`、`src/citeprobe/part_a/` 与 `tests/fixtures/`。
2. **严禁破坏 `mvp_mock` 6 篇黄金真值表**与既有 `TestVerificationStateMachine`、`TestRestraintAuditor`、`TestReportAndAuditPipeline` 全部断言。
3. **严禁破坏 `--replay-from-cache` 断网重放契约**：任何新增的可选外部官方主页核验都必须走 `SQLiteCache`，且在 `cache.replay_only=True` 时绝不发起真实网络请求。

---

## 2. 分步实现指南

### Task 1：修复 `para_idx` 错位与无关引文句混入（`src/citeprobe/part_b/verification_agent.py`）

1. **显式注入真实段落编号**：
   - 将 `_slices_text` 与 `_paras_text` 统一改写为带有真实文档段落号的格式：
     - `[Para {s.para_idx}] ({s.section_title}) [Anchor: {s.anchor_text}] {s.initial_text}`
     - `[Para {p.para_idx}] ({p.section_title}) {p.text}`
   - 在分类系统提示词中明确指令：`mentions` 中的 `para_idx` 必须严格填写原文方括号 `[Para N]` 内的整数，不得自行从 0 重编号。
2. **段落级子串归位与锚点相关性守卫**：
   - 升级 `_build_mentions`：
     - 先检查 `quote` 是否空白归一化后真实存在于 `doc_para_map[para_idx].text` 中；
     - 若不在该段，则遍历 `doc.paragraphs` 查找真正包含 `quote` 的段落，自动将 `para_idx`、`location_label` 与 `section_title` 归位至真实 `DocParagraph`；
     - **相关性过滤**：若某条模型返回的 `mention` 既不在 `initial_slices` 对应段落及其 `±2` 扩读邻域内，且所在句与段落中既不包含任何 `s.anchor_text`，也不包含目标学者姓氏或代表作的 `core_method_anchors` / `resource_anchors` 关键词，则判定为无关引文句（如 `Pu et al., 2023` 或 `Xu et al., 2023b`）并予以丢弃；若丢弃后 `mentions` 为空，自动回退抽取真实锚点切片句。
   - 升级 `_real_sentence_for` 的句子打分优先级：
     1. 优先命中 `anchor_text`（例如 `Wang et al., 2023b`、`[32]`、`[10-14]`）；
     2. 其次命中 `core_method_anchors` 中的具体方法名（如 `SumCoT`、`SG-Net`、`MAPS`、`instance weighting`）；
     3. 再次命中 `resource_anchors` 关键词；
     4. 最后回退段落首句。

### Task 2：收敛 `T2` 触发阈值、聚焦长文扩读与细化四篇代表作边界（`src/citeprobe/part_b/verification_agent.py`）

1. **精准收敛 `_detect_ambiguity`**：
   - 将 `_detect_ambiguity` 签名扩展为接受 `tentative_category` 与 `work`（保留默认参数兼容已有调用），仅在以下任一条件满足时触发 `T2_Context_Expansion`：
     1. 快速模型明确返回 `is_ambiguous == True`；
     2. 命中确定性指代模糊模式 `_detect_ambiguity_text(text)`（如 `following <surname> et al.`、`adapt their`、`extend their`、`their method/paradigm/approach/framework`）；
     3. 初始切片总字符数 `< 180` 且命中方法动词 `_method_verb_signal(text)`；
     4. 全部初始切片仅位于 `Introduction` 或 `Overview`（**不再对纯 `Related Work` 列表提及无条件触发**），**并且**初判非 `Background_Mention` 或文本命中方法动词、代表作核心方法锚点或资源锚点。
   - 验收效果：在 `mvp_mock` 上 `W1-C02` 依然精准触发 `T2`；在 `runs/mvp_stage1_raw/part_a` 上 `W1-C02`、`W1-C08` 等单句背景枚举不再浪费推理模型调用。
2. **长文档扩读聚焦**：
   - 在 `_expand_context` 中优先完整保留每个 `initial_slices` 周边 `window=2` 段落；随后通过 `corpus_store.search_sections` 补充章节段落时，优先挑选包含目标方法锚点、资源锚点或目标学者姓氏的段落，避免 80–100 段长论文的前部泛泛设置段落挤占上下文窗口（重点改善类似 `W1-C04` 的实证对比分类准确度）。
3. **细化四类边界提示词**：
   - 在 `_build_classify_messages` 与 `_llm_boundary_check` 中补充对 4 篇代表作通用的边界指引：
     - 复现并作为基线对比且主要报告目标方法在延迟、成本或新模型上增益下降的实证论文，应判为 `Negative_Or_Limitation` 而非 `Background_Mention`；
     - 跨任务迁移核心步骤（如将四要素思维链迁移到图像检索查询改写）且未仅用测试集的，判为 `Method_Extension`；
     - 仅复用数据集、测试集或评测协议的，严格触发 `T5_Resource_Downgrade` 锁定 `Resource_Reuse_Only`。

### Task 3：姓名变体鲁棒匹配与受控官方主页核验分支（`src/citeprobe/part_b/prestige_verifier.py`）

1. **升级 `_match_scholar` 姓名归一化逻辑**：
   - 同时保留原始归一化键与“去连字符、去变音符、去单字母中间名缩写”的规范化键，例如让 `Xiao-Jun Wan` 匹配 `Xiaojun Wan`、`Cheng-Qing Zong` 匹配 `Chengqing Zong`、`Hinrich Schutze` 匹配 `Hinrich Schütze`、`Christopher D. Manning` 匹配 `Christopher Manning`。
   - **防重名红线不变**：命中姓名或别名后，仍必须通过 `affiliation_keywords` 机构校验（当机构为空时仅在 `h_index >= 35` 下采纳并标注待复核），绝不误把同名异人标成会士。
2. **支持 `official_homepage` 受控核验分支**：
   - 若快照条目包含 `"verification_source_type": "official_homepage"`，按快照声明填充类型；
   - 对未命中静态库但定量指标突出（`h_index >= 45` 或 `cited_by_count >= 8000`）且带有明确学术档案 ID 或已知机构域名的作者，允许通过新增的受控辅助函数（如 `_verify_official_homepage`）查询已缓存或受控学术主页链接（严格限定官方 `.edu`、`.ac.*`、`.org` 主页并抽取含 `ACL Fellow`、`IEEE Fellow`、`ACM Fellow`、`AAAI Fellow`、`ISCA Fellow` 或两院院士字样的原文短句）；
   - **安全约束**：严禁抓取通用搜索引擎或绕过反爬；所有 HTTP 响应按 URL 哈希写入 `SQLiteCache`；在 `cache.replay_only=True` 且缓存未命中或页面未找到明确头衔原文时，平滑退回 `verification_source_type="openalex_metric_only"`，绝不编造头衔。

### Task 4：四篇代表作汇总漏斗行、合著者审计加固与回归单测（`auditor_and_reporter.py` 与 `tests/part_b/test_part_b_unit.py`）

1. **四篇代表作漏斗总计行**：
   - 当 `len(stats.per_work) > 1` 时，在 `survey_report.md` 与 `survey_report.html` 的覆盖漏斗表末尾自动追加一行纯 Python 确定性计算的 **合计** 行，呈现四篇代表作的总体去重前、去重后、精查、未抽样及各类别总篇数，确保横纵向账目 100% 闭合。
2. **合著者变体审计加固**：
   - 在 `RestraintAuditor._audit_coauthor` 中，除检查 `NotableAuthor.name` 原文外，同步检查去连字符变体（如 `Cheng-Qing Zong` 与 `Chengqing Zong`），防止正文换写法绕过 `AUD-COAUTHOR` 检查。
   - 检查单篇报告生成在 4 篇代表作循环中的预算容错：当某篇代表作预算耗尽回退确定性模板时，不影响其余已完成篇章的审计与整体报告落盘。
3. **补全阶段二离线单元测试（`tests/part_b/test_part_b_unit.py`）**：
   - 新增测试覆盖：
     1. `[Para idx]` 显式注入与错误 `para_idx` 自动归位至真实段落，且剔除同文档无关引文句（如 `Pu et al., 2023` 回归用例）；
     2. 纯 `Related Work` 单句背景提及不再误触发 `T2_Context_Expansion`，同时 `mvp_mock` 中 `W1-C02` 继续正确触发 `T2`；
     3. 姓名连字符与中间名归一化匹配（验证 `Cheng-Qing Zong`、`Yue Zhang`、`Hinrich Schutze` 命中扩充后的 `fellows_snapshot_seed.json` 并锁定 `team_phrasing_required=True`），以及受控 `official_homepage` 命中与离线安全退回 `openalex_metric_only`；
     4. 多篇代表作（`W1`–`W4`）渲染 `survey_report.md` 与 `survey_report.html` 包含准确闭合的 **合计** 行且通过 `RestraintAuditor` 零违规校验。

---

## 3. 验收检查单（推送 `feat/stage2-part-b-deepseek` 前必核）

- [ ] 执行 `git diff --name-only main`，确认仅修改了 `src/citeprobe/part_b/` 与 `tests/part_b/`，零越界文件。
- [ ] `$env:PYTHONPATH="src"; $env:PYTHONDONTWRITEBYTECODE="1"; python -B -m unittest discover -s tests -v` 全部通过。
- [ ] 运行 `$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_mvp.yaml --part b --from-dir tests/fixtures/mvp_mock --run-id stage2_part_b_mock`，6 篇黄金真值表 100% 命中且 `audit_report.json` 零违规。
- [ ] 运行 `$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_mvp.yaml --part b --from-dir runs/mvp_stage1_raw/part_a --run-id stage2_part_b_stage1_recheck`，人工确认：
  - `W1-E03` 不再出现 `Pu et al., 2023` 无关短引；
  - `W1-E06`、`W1-E07` 的 `para_idx` 与 `parsed_citations.json` 真实段落号 100% 一致；
  - `T2_Context_Expansion` 触发次数明显收敛，不再对单句背景枚举空转推理模型；
  - `audit_report.json` 中 `passed` 为 `true` 且正文零中英括号夹注。
- [ ] 清理 `__pycache__`，确认未提交 `runs/` 或 `.env`，推送分支 `origin feat/stage2-part-b-deepseek` 并发起 PR 汇报验收摘要。
