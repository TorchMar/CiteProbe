# Lab Part A 阶段三实验指导书：开源生态扩展采集、40 样本人工误差审计与三组定量消融实验

> **负责角色**：GPT-A，Part A 核心工程师  
> **所属阶段**：第三阶段 三大加分项落地与人工误差审计，计划时间 2026.12.12 – 2026.12.16  
> **开发分支**：`feat/stage3-part-a-gpt`  
> **独占工作领地**：仅允许修改 `src/citeprobe/part_a/` 与 `tests/part_a/`

---

## 0. 阶段三背景、冻结基线与总负责人前置底座

阶段二双轨调优与集成修复已全部合入 `main`，并在 `runs/final_raw/` 冻结产出王瑞老师 4 篇代表作全量基线：

- **冻结全量底座**：`W1`–`W4` 累计双库采集 1145 条施引记录、去重合并为 671 篇独立施引、分层精查 72 篇，其中 60 篇成功解析全文（总体全文率 83.3%：`L1_arxiv_html` 32 篇、`L2_acl_pdf` 16 篇、`L3_preprint_fallback` 12 篇），12 篇合规归档未知；`decision_trace.jsonl` 含 141 条轨迹并完整覆盖 `T1`–`T6` 全部 6 类触发器；85 项单测与零外网 `--replay-from-cache` 重放一致通过。
- **总负责人已在 `main` 就绪以下共享底座**：
  1. `src/citeprobe/contracts.py` 已增量冻结：`EcosystemTargetHint`（挂载于 `ScholarConfig.ecosystem_targets`）、`EcosystemArtifactRecord`、`EcosystemImpactResult`、`ErrorCauseCode`、`HumanAuditItem`、`HumanAuditDiffResult`、`AblationSystemMetrics`、`AblationBenchmarkResult`。
  2. `configs/wang_rui_full.yaml` 已增补 7 项经核实的 GitHub 与 HuggingFace 生态目标 `ECO-01` 至 `ECO-07`；`configs/wang_rui_mvp.yaml` 的 `ecosystem_targets` 保持为空列表，确保既有单篇测试零额外外网请求。
  3. `data/final_raw_audit_sample_40.json` 已从 `runs/final_raw/` 只读抽样冻结 40 条分层样本（`W1`–`W4` 每篇各 10 条），随每条样本打包了 `evidence_record`、`citing_candidate`、`initial_slices`、`context_paragraphs` 及 `linked_traces`，覆盖全部 6 类引用性质与典型边界用例。
  4. `src/citeprobe/cli.py` 已接好 `audit-ablation` 子命令入口，懒加载 `citeprobe.part_a.ablation_benchmark.run_audit_and_ablation`。

完成本阶段任务后，以下三条命令应全部零报错跑通，且严格保持 `--replay-from-cache` 零外网一致重放：

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m unittest discover -s tests -v
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe run --config configs/wang_rui_full.yaml --part a --run-id stage3_part_a
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe audit-ablation --out-dir runs/stage3_ablation_raw
```

---

## 1. 分支准备与领地红线

### 1.1 拉取最新主干并切出阶段三分支

```bash
git checkout main && git pull origin main
git checkout -b feat/stage3-part-a-gpt
```

先在仓库根目录验证共享底座与既有测试全绿（请始终使用 `python -B`，勿用 `py`）：

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe verify-fixtures
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m unittest discover -s tests -v
```

### 1.2 绝对不可触碰的领地与安全红线

1. **严禁修改** `src/citeprobe/contracts.py`、`src/citeprobe/infra/`、`src/citeprobe/cli.py`、`configs/`、`data/`、`src/citeprobe/part_b/` 与 `tests/fixtures/`。
2. **严禁修改、覆盖或删除** `runs/final_raw/`、`runs/mvp_stage1_raw/`、`.cache/citeprobe_cache.sqlite3` 与 `.env`；读取 `.env` 密钥或打印环境变量同样绝对禁止。
3. **严禁破坏阶段二既有缓存键兼容性**：`run_part_a` 中 `M1 -> M2 -> M3` 必须继续在其原有的 `with http_run(cache, config.api_budget.max_http_requests):` 上下文与原有预算命名空间下运行，不得让新增的开源生态请求消耗或改变 `M1`–`M3` 的 `budget_900` 计数与缓存键。
4. **严禁提交** `.env`、`runs/` 运行产物、`__pycache__` 或临时缓存文件至 Git；提交前如执行了联网运行且需更新共享缓存策略，需在汇报中向总负责人单独说明。

---

## 2. 分步实现指南

### Task 1：加分项 1 —— GitHub 与 HuggingFace 开源生态采集器（`_http.py`、`ecosystem_collector.py`、`pipeline.py`）

#### 1.1 扩展 `src/citeprobe/part_a/_http.py` 的来源白名单与限流

1. 在 `_LIMITERS` 新增两个保守限流器：
   - `"github": RateLimiter(0.4)`
   - `"huggingface": RateLimiter(0.3)`
2. 在 `_SERVICE_HOSTS` 新增受控官方域名白名单：
   - `"github": {"api.github.com"}`
   - `"huggingface": {"huggingface.co"}`
3. 在 `PublicHTTP._request` 中严格按 `source` 注入可选鉴权头与版本头：
   - 当 `source == "github"` 时添加 `Accept: application/vnd.github+json`；若环境变量 `GITHUB_TOKEN` 非空，添加 `Authorization: Bearer {token}`。
   - 当 `source == "huggingface"` 时，若环境变量 `HF_TOKEN` 非空，添加 `Authorization: Bearer {token}`。
   - 继续沿用 `_allowed_origin` 与跨主机重定向拦截逻辑，确保令牌绝不随重定向或未授权来源外泄；支持 GitHub/HuggingFace 列表响应的通用 JSON 解析。

#### 1.2 实现 `src/citeprobe/part_a/ecosystem_collector.py`

定义并导出 `run_part_a_ecosystem(config: ScholarConfig, cache: SQLiteCache) -> EcosystemImpactResult`：

1. **空配置零请求守卫**：当 `not config.ecosystem_targets` 时，**不发起任何 HTTP 请求**，直接返回 `EcosystemImpactResult(scholar_name_zh=config.scholar_name_zh, scholar_name_en=config.scholar_name_en, artifacts=[])`。
2. **GitHub 仓库指标采集**（`platform == "github"`）：
   - 请求 `GET https://api.github.com/repos/{target.repo_id}`；
   - 提取 `stargazers_count` 填入 `stars`、`forks_count` 填入 `forks`、`open_issues_count` 填入 `open_issues`、`subscribers_count` 或 `watchers_count` 填入 `watchers`、`language` 填入 `primary_language_or_task`、`(data.get("license") or {}).get("spdx_id")` 填入 `license_name`、`pushed_at` 或 `updated_at` 填入 `last_updated`、`description` 填入 `description`、`html_url` 作为安全公网 `url`。
3. **HuggingFace 数据集与模型生态采集**：
   - 若 `platform == "huggingface_dataset"`：请求 `GET https://huggingface.co/api/datasets/{target.repo_id}`，提取 `downloads` 填入 `downloads_30d`、`likes` 填入 `likes`、`lastModified` 填入 `last_updated`、由 `cardData` 或 `tags` 识别任务类别与许可证；**并额外请求** `GET https://huggingface.co/api/models?filter=dataset:{target.repo_id}&limit=100`，解析返回 JSON 数组统计衍生模型总数 `downstream_model_count`，按 `downloads` 降序取前 3 个模型名写入 `downstream_examples`。
   - 若 `platform == "huggingface_model"`：请求 `GET https://huggingface.co/api/models/{target.repo_id}`，提取 `downloads`、`likes`、`lastModified`、`pipeline_tag` 与许可证信息，`url` 设为 `https://huggingface.co/{target.repo_id}`。
4. **受控降级与断网重放纪律**：
   - 在联网模式下遇到 HTTP 403/404/429 或连接异常时，不得直接中断整轮任务，而应产出 `fetch_status="unavailable"` 的 `EcosystemArtifactRecord`（补全公开可访问默认 `url` 并在 `note` 写明状态码与原因）。
   - 若处于 `--replay-from-cache` 模式且缓存缺失，必须允许 `CacheMissInReplayError` 正常向上抛出，不得用假数据掩盖缓存缺失。

#### 1.3 接入 `src/citeprobe/part_a/pipeline.py`

1. 保持原有 `with http_run(cache, config.api_budget.max_http_requests):` 包裹的 `M1 -> M2 -> M3` 执行块及其输出键完全不变，确保阶段二 `part_a_http_*_budget_900` 重放链路零退化。
2. 在 `M3` 校验并落盘 4 个既有契约文件之后，判断 `if config.ecosystem_targets:`：
   - 使用独立 HTTP 预算上下文 `with http_run(cache, max(30, 4 * len(config.ecosystem_targets))):` 调用 `run_part_a_ecosystem(config=config, cache=cache)`；
   - 写入 `out_dir / "ecosystem_impact.json"`，并在返回值字典追加 `"ecosystem_impact": eco_path`。
   - 当 `config.ecosystem_targets` 为空时（如 `wang_rui_mvp.yaml`），不额外创建 `ecosystem_impact.json` 也不发起额外请求。

---

### Task 2：加分项 3 —— 40 样本人工误差审计与三组定量消融实验（`src/citeprobe/part_a/ablation_benchmark.py`）

新建模块 `src/citeprobe/part_a/ablation_benchmark.py`，实现与 `cli.py` 严格匹配的函数签名：

```python
def run_audit_and_ablation(
    config: ScholarConfig,
    sample_seed_path: Path,
    frozen_run_dir: Path,
    out_dir: Path,
    cache: SQLiteCache,
    llm: LLMClient,
) -> dict[str, Path]:
```

#### 2.1 40 样本逐条人工误差审计（产出 `out_dir / "human_audit_diff.json"`）

1. 读取 `sample_seed_path`（默认 `data/final_raw_audit_sample_40.json`），核实包含 `W1`–`W4` 共 40 条分层样本；若 `frozen_run_dir / "evidence_table.json"` 在本地存在，仅做只读交叉核对，**绝不写入或修改** `frozen_run_dir`。
2. 对全部 40 条样本逐条建立人工金标准注释映射表，完整覆盖原文复核、高声望学者核验准确性、自引与核心合作者边界以及错误原因归类 `ErrorCauseCode`：
   - **重点高光边界用例 `W4-E18`**：*Igniting Language Intelligence: The Hitchhiker’s Guide from Chain-of-Thought Reasoning to Language Agents*，作者清单包含目标学者 `Rui Wang` 第 9 作者及核心合作者 `Zhuosheng Zhang` 第一作者、`Hai Zhao` 末位作者。该文第 `4.3.3` 节实为综述性介绍 `MAPS` 三步流程，未在此综述论文提出新方法扩展；系统原始输出判为 `Method_Extension`，人工金标准应订正为 `Background_Mention`，错误原因记为 `Survey_Exposition_Overreach`，并在 `audit_notes` 与 `spotlight_cases` 重点剖析**综述复述过判与合著自引边界**双重叠压问题。
   - **其余重点真实误差与边界样本**（按 `context_paragraphs` 真实引文上下文逐条定标）：
     - `W4-E04`（*The Prompt Report*）与 `W4-E08`（*Multilingual Prompt Engineering in LLMs: A Survey*）：两篇均为大型提示工程综述，在分类目录小节客观梳理 `MAPS` 流程，系统误判为 `Method_Adoption`，人工金标准订正为 `Background_Mention`，归因 `Survey_Exposition_Overreach`。
     - `W4-E06`（*Encouraging Divergent Thinking in Large Language Models through Multi-Agent Debate*）：含目标学者 `Rui Wang` 合著，在实验 `Compared Methods` 小节将 `MAPS` 设为对比基线而非采纳为自身方法，系统误判为 `Method_Adoption`，人工金标准订正为 `Negative_Or_Limitation`（或按实验对比基线归因 `Baseline_Comparison_Overreach`，需在 `audit_notes` 清楚说明）。
     - `W3-E15`（*Key-Element-Informed sLLM Tuning for Document Summarization*）：在 `3.1` 节借鉴目标作四要素抽取框架并改为符号化要素微调，系统因触发 `T5` 过于保守而判为 `Resource_Reuse_Only`，人工金标准订正为 `Method_Extension`，归因 `Resource_Vs_Method_Boundary`。
     - `W3-E07`（*AlignSum*）：含目标学者 `Rui Wang` 合著，系统与人工均判为 `Resource_Reuse_Only`，分类一致，同时标记 `is_self_or_core_coauthor=True` 以提示独立第三方统计口径差异。
     - 其余 `W1`–`W4` 抽样条目逐条依据 `context_paragraphs` 原文核验真值，确认是否存在隐藏的跨任务方法改进或纯资源复用漏判，保证 `quote_verified_in_fulltext` 经由标准空白归一化子串在 `context_paragraphs` 中真实可回查。
3. 使用确定性姓名匹配逻辑对照 `[config.scholar_name_en, *config.core_coauthors]` 计算每条样本的 `is_self_or_core_coauthor` 与 `overlapping_authors`，聚合统计 `exact_category_matches`、`exact_accuracy`、`self_or_coauthor_count`、`error_breakdown`，输出通过 `HumanAuditDiffResult` 强校验的 `human_audit_diff.json`。

#### 2.2 三组定量消融对照实验（产出 `out_dir / "ablation_metrics.json"` 与 `ablation_summary.md"`）

围绕以上 40 条人工金标准，实现以下对照评测口径并统一输出 `AblationBenchmarkResult`：

1. **`direct_llm_qa`（纯大模型直接问答基线）**：
   - 仅针对 `W1`–`W4` 各发起 1 次 `llm.chat_json(..., tier="fast", temperature=0.0)` 调用（共 4 次可缓存调用，完全兼容 `--replay-from-cache`），**不提供任何候选施引清单、摘要或正文切片**，要求模型直接列举每篇代表作的最多 10 篇正向或重要施引论文标题、年份、高声望学者、引文原句与引用类别。
   - 将模型输出与 40 条真实样本及真实元数据比对（标题词重叠或规范化相似度阈值 `>= 0.82`）：定量计算真实未命中或编造论文比例 `hallucinated_or_unverified_rate`、原文短引在真实全文中的可回查率 `verbatim_quote_grounding_rate`、高声望学者核验准确率 `prestige_verification_accuracy`（基于记忆常虚构或错配头衔）以及在 40 条样本上的 7 类 `accuracy_7class`、`macro_f1_7class` 与正向影响 `positive_f1`。
2. **`s2_snippet_only`（仅 Semantic Scholar 短句与意图基线）**：
   - 纯确定性评测脚本：仅读取每条样本 `citing_candidate` 中的 `s2_intents`、`s2_contexts` 与 `s2_is_influential`（不使用公开全文瀑布流、不做 `T2` 扩段、不做 `T5` 双锚点切分、不做 `T4` 会士核验）：
     - 若 `s2_contexts` 与 `s2_intents` 均为空（如 `W4` 许多新论文），无法判断而归为 `Unknown_No_FullText`；
     - 若 `s2_intents` 含 `"methodology"`，直接归为 `Method_Adoption`（典型暴露该基线会把 `W3-E13` 资源复用与 `W3-E12`/`W3-E14` 基线对比统统误判为方法采用）；
     - 若仅含 `"result"` 且 `s2_is_influential=True`，归为 `Positive_Evaluation`；否则归为 `Background_Mention`。
   - 校验短句回查率与高声望核验准确率（无 `T4` 核验能力），量化该基线在 `resource_separation_f1`、`positive_precision` 与 `macro_f1_7class` 上的显著落差。
3. **`citeprobe_full`（CiteProbe 完整系统）** 与 **`citeprobe_full_third_party`（CiteProbe 剔除自引与核心合作者独立第三方口径）**：
   - 计算完整系统在 40 条样本上的 `accuracy_7class`、`macro_f1_7class`、`positive_precision`、`positive_recall`、`positive_f1`、`resource_separation_f1`、`verbatim_quote_grounding_rate`、`hallucinated_or_unverified_rate`、`prestige_verification_accuracy` 与 `restraint_compliance_rate`；
   - 并单独输出剔除 `is_self_or_core_coauthor=True` 样本后的 `citeprobe_full_third_party` 指标行，定量证明分离自引与合作者对独立学术影响准确率的提升。
4. 输出 `out_dir / "ablation_metrics.json"`，并渲染一份纯中文 Markdown 汇总报告 `out_dir / "ablation_summary.md"`（内含三组系统核心指标对照表、40 样本误差原因分类统计与 `W4-E18` / `W4-E06` / `W3-E15` 等典型案例剖析；**严格遵守中文名词后不加英文括号注释的排版红线**）。

---

### Task 3：阶段三 Part A 离线单元测试（`tests/part_a/test_stage3_part_a.py`）

新增单元测试文件 `tests/part_a/test_stage3_part_a.py`，继续使用 `httpx.MockTransport` 与临时目录确保零外网依赖：

1. **GitHub 与 HuggingFace 采集与下游衍生统计测试**：模拟返回 GitHub 仓库 JSON、HuggingFace 数据集 JSON 与 `filter=dataset:...` 下游模型数组，断言星标、30 日下载量、`downstream_model_count` 与前 3 示例字段准确入契约，且支持 `--replay-from-cache` 零网络重放。
2. **授权隔离与受阻降级测试**：验证 `GITHUB_TOKEN` 与 `HF_TOKEN` 仅发送给对应官方域名、不跨主机泄露；模拟 HTTP 404/429 返回时产出 `fetch_status="unavailable"` 记录而不崩溃；验证 `ecosystem_targets` 为空时零 HTTP 请求且不改变原有 4 份产出键。
3. **40 样本人工审计与三组消融评测测试**：基于 `data/final_raw_audit_sample_40.json` 与模拟 `FakeLLM` 驱动 `run_audit_and_ablation`，断言生成合法的 `human_audit_diff.json`（含 `W4-E18` 自引+综述边界标注）、`ablation_metrics.json` 与 `ablation_summary.md`，验证完整系统在 `verbatim_quote_grounding_rate`、`resource_separation_f1` 与 `restraint_compliance_rate` 上显著高于两类对照基线。

---

## 3. 验收检查单（推送 `feat/stage3-part-a-gpt` 前必核）

- [ ] 执行 `git diff --name-only main`，确认仅修改或新增 `src/citeprobe/part_a/` 与 `tests/part_a/`，零领地越界。
- [ ] 执行 `git status`，确认 `runs/final_raw/`、`runs/mvp_stage1_raw/`、`.cache/citeprobe_cache.sqlite3` 与 `.env` 未被修改或删除。
- [ ] `$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m unittest discover -s tests -v` 全部通过。
- [ ] 运行 `$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe run --config configs/wang_rui_full.yaml --part a --run-id stage3_part_a` 退出码为 0，检查生成的 `ecosystem_impact.json` 包含 7 项生态记录且未破坏原 `M1`–`M3` 逻辑。
- [ ] 运行 `$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe audit-ablation --out-dir runs/stage3_ablation_raw` 退出码为 0，并复核 `human_audit_diff.json`、`ablation_metrics.json` 与 `ablation_summary.md`；再用 `--replay-from-cache` 重跑确认离线一致。
- [ ] 清理所有 `__pycache__` 与临时测试目录（仅按需保留本地只读复核产物，绝不提交 `runs/`），推送 `origin feat/stage3-part-a-gpt` 并发起 PR 汇报指标摘要。
