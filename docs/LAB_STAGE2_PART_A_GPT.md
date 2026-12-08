# Lab Part A 阶段二实验指导书：跨库作者补全、高召回全文解析与四篇全量检索

> **负责角色**：GPT，Part A 核心工程师  
> **所属阶段**：第二阶段 Demo 复盘调优与四篇代表作全量冻结，计划时间 2026.12.08 – 2026.12.11  
> **开发分支**：`feat/stage2-part-a-gpt`  
> **独占工作领地**：仅允许修改 `src/citeprobe/part_a/` 与 `tests/part_a/`

---

## 0. 阶段二背景、MVP 真实产物复盘与交付目标

第一阶段 MVP 已成功合入 `main`，并在王瑞老师 ACL 2023 代表作 `W1` 上产出真实运行目录 `runs/mvp_stage1_raw/part_a/`：双库拉取 155 条原始施引、去重合并为 142 篇独立施引、抽样精查 8 篇，其中 7 篇命中 `L1_arxiv_html`、1 篇 IEEE 会议论文合规止损于 `L4_none`。

但在对 `runs/mvp_stage1_raw/part_a/` 逐字段复盘后，暴露出以下 **4 个必须在全量跑数前解决的关键短板**：

1. **Semantic Scholar 来源候选缺少作者声望指标与机构信息**：`citing_candidates.json` 中 8 篇抽样文献均由 Semantic Scholar 渠道命中，导致全部作者的 `openalex_author_id`、`affiliation`、`h_index`、`cited_by_count` 为空。包括 `W1-C01` 末作 `Yue Zhang`（2025 年 ACL Fellow）在内的多位高指标学者未被补全指标，直接导致下游 `T4_Prestige_Verification` 在整轮真实运行中零触发。
2. **多版本代表作的 OpenAlex 施引分散**：部分代表作在 OpenAlex 中同时存在正式出版 DOI 条目与 `10.48550/arXiv.{id}` 预印本条目，仅按单个 `openalex_id` 查询会漏掉挂在预印本版本下的施引记录与开放副本。
3. **L3 预印本回退检索对标题微调过于敏感**：当前 `_arxiv_copies` 仅使用精确引号 `ti:"{title}"` 查询 arXiv Atom 接口。在全量配置 `configs/wang_rui_full.yaml` 的 `W1`（EMNLP 2017）与 `W2`（IEEE TPAMI 2020）上，许多 IEEE、Springer 或 ACM 期刊施引论文在正式发表时微调了副标题或标点，精确标题检索容易返回空列表，降低 `T3_Preprint_Fallback` 的真实触发召回率。
4. **四篇代表作的双锚点拆解与 PDF 解析稳健性待加强**：总负责人已在 `main` 分支修正了 `configs/wang_rui_full.yaml` 中的 DBLP 标识 `w/RuiWang15`、ORCID `0000-0001-8007-2503` 与 `W2` 的真实 IEEE TPAMI DOI `10.1109/TPAMI.2020.3046683` 及预印本 `2012.13915`，并将 `max_http_requests` 提高至 `900`。Part A 需适配全部 4 篇代表作的锚点拆解、TACL/IEEE PDF 获取及可选 GROBID 解析通道。

完成本阶段任务后，执行以下全量命令应能稳定跑通并产出通过全部契约校验的 4 篇代表作语料包：

```powershell
$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_full.yaml --part a --run-id stage2_part_a_full
```

预期产物位于 `runs/stage2_part_a_full_raw/part_a/`：
1. `representative_works.json`：包含 `W1`–`W4` 全部 4 篇代表作，且每篇具备互不重叠的 `core_method_anchors` 与 `resource_anchors`。
2. `citing_candidates.json`：4 篇代表作总计抽样约 65–72 篇施引，漏斗数学 100% 闭合，至少 80% 抽样文献的首作或末作具备非空 `h_index` 或 `cited_by_count`。
3. `parsed_citations.json`：公开全文获取率不低于 75%，顺利加载进 `CorpusStore`。
4. `part_a_traces.jsonl`：包含高质量 `T1_Disambiguation` 轨迹，并在 `W1`–`W4` 存在受阻付费墙文献时真实记录 `T3_Preprint_Fallback` 轨迹。

---

## 1. 分支准备与领地红线

### 1.1 拉取最新主干并切出阶段二分支

```bash
git checkout main && git pull origin main
git checkout -b feat/stage2-part-a-gpt
```

请确认 `.env` 中已填入上海交大致远一号 `LLM_API_KEY`，并**强烈建议配齐免费的 `S2_API_KEY` 与 `OPENALEX_API_KEY`**，然后执行环境自检：

```powershell
$env:PYTHONPATH="src"; python -m citeprobe check-env
$env:PYTHONPATH="src"; python -m citeprobe verify-fixtures
```

### 1.2 绝对不可触碰的领地红线

1. **严禁修改** `src/citeprobe/contracts.py`、`src/citeprobe/infra/`、`src/citeprobe/cli.py`、`configs/`、`data/`、`src/citeprobe/part_b/` 与 `tests/fixtures/`。
2. **严禁在 `part_a/` 中新增绕过付费墙或反爬验证码的逻辑**：所有请求须通过 `PublicHTTP` 走 `SQLiteCache` 与 `RateLimiter`，严格遵守 `--replay-from-cache` 零外网契约。
3. **严禁提交 `.env`、`runs/` 产物或临时缓存目录**至 Git。

---

## 2. 分步实现指南

### Task 1：四篇代表作双锚点增强与跨机构消歧加固（`src/citeprobe/part_a/scholar_profiler.py`）

1. **原生适配最新配置标识**：
   - 保持对旧配置 `162/0530-15` 的向后兼容映射，同时当配置已直接给出 `w/RuiWang15` 与 `orcid: 0000-0001-8007-2503` 时无需输出多余纠偏说明，使 `T1_Disambiguation` 日志更简洁专业。
   - 若请求 OpenAlex `/authors?search=...` 返回 HTTP 401 或 403，在日志中明确提示需配置 `OPENALEX_API_KEY` 以便拉取完整同名候选；配置有效密钥后，确保 `excluded_homonyms` 能真实记录跨领域同名异人排除依据。
2. **四篇代表作确定性双锚点底座加模型精炼**：
   - 在 `_anchors` 中为 `wang_rui_full.yaml` 的 4 篇旗舰代表作补充经过核验的基准方法锚点与资源锚点映射，并与快速模型基于摘要抽取的结果去重合并，保证即使在摘要缺失或离线重放时也绝不退化为裸标题：
     - `W1` *Instance Weighting for Neural Machine Translation Domain Adaptation*，`10.18653/v1/D17-1155`：核心方法涵盖 `instance weighting`、`sentence weighting`、`domain weighting`、`dynamic weight learning for NMT domain adaptation`；配套资源涵盖 `IWSLT domain adaptation benchmark`。
     - `W2` *SG-Net: Syntax Guided Transformer for Language Representation*，`10.1109/TPAMI.2020.3046683` 与 `2012.13915`：核心方法涵盖 `SG-Net`、`Syntax-Guided Transformer`、`Syntactic Dependency of Interest`、`SDOI self-attention`；配套资源涵盖 `SQuAD 2.0`、`RACE`、`GLUE`。
     - `W3` *Element-aware Summarization with Large Language Models*，`10.18653/v1/2023.acl-long.482` 与 `2305.13412`：沿用并精炼 `SumCoT` 核心方法与专家对齐评测集清单。
     - `W4` *Exploring Human-Like Translation Strategy with Large Language Models*，`10.1162/tacl_a_00642` 与 `2305.04118`：核心方法涵盖 `MAPS`、`Multi-Aspect Prompting and Selection`、`human-like translation strategy`、`knowledge mining and candidate selection`；配套资源涵盖 `WMT22 translation test set`。
   - 严格保持 `core_method_anchors` 与 `resource_anchors` 互斥去重。

### Task 2：双通道作者声望补全与多版本施引并集（`src/citeprobe/part_a/_http.py` 与 `citation_collector.py`）

1. **在 `_http.py` 新增带缓存的 `PublicHTTP.post_json` 方法**：
   - 用于调用 Semantic Scholar 批量作者端点 `POST https://api.semanticscholar.org/graph/v1/author/batch`，查询参数为 `fields=name,affiliations,hIndex,citationCount`。
   - 缓存键由 `url`、`params` 与规范化排序后的请求体共同哈希生成，写入独立命名空间 `part_a_http_s2_post`；遵守 `s2` 限流器、HTTP 429 指数退避重试、HTTP 预算扣减以及 `cache.replay_only` 断网重放规则。
2. **彻底修复 Semantic Scholar 来源候选缺少作者指标的问题**：
   - 升级 `citation_collector.py` 的 `_enrich` 流程为**两级补全**：
     - **通道 A：OpenAlex 单实体免费补全加批量作者指标**。对进入排序前 35–40 篇且缺失 `openalex_author_id` 的候选施引，按其 `doi` 或 `10.48550/arXiv.{arxiv_id}` 请求 OpenAlex 单作品接口 `/works/https://doi.org/...`，回填作者的 `openalex_author_id`、机构 `affiliation` 以及可能补充的开放获取预印本 `VersionRef`；随后对具备 `openalex_author_id` 的首作、末作与独作执行 `/authors?filter=openalex_id:...` 批量指标拉取。
     - **通道 B：Semantic Scholar 批量作者指标兜底**。对经通道 A 后仍缺少 `h_index` 或 `cited_by_count` 且携带 `s2_author_id` 的作者（覆盖排序前 40 篇的首作与末作，以及最终抽样入池的 `max_citing_per_work` 篇论文中的**全部合著者**，单篇代表作仅需 1 次 `POST /author/batch`），批量回填 `h_index`、`cited_by_count` 与 `affiliation`。
   - 此改动可保证像 `Yue Zhang`、`Shafiq R. Joty`、`Aixin Sun` 这类高声望作者稳定携带指标进入第一层抽样并交由 Part B 触发 `T4_Prestige_Verification`。
3. **目标代表作双版本 OpenAlex 施引并集**：
   - 当代表作同时存在正式版 `doi` 与 `arxiv_id` 时（如 `W2`、`W3`、`W4`），除查询主 `openalex_id` 外，若 `https://doi.org/10.48550/arXiv.{arxiv_id}` 在 OpenAlex 映射到另一独立作品 ID，则对其执行 `cites:` 并集拉取并走现有并查集去重，防止漏抓挂在预印本记录下的施引论文。
4. **控制单篇预算分配**：
   - 4 篇代表作共享 `max_http_requests: 900`。请对单篇代表作的施引翻页设置合理上限（例如每源至多翻 5 页共 500 条）并在日志记录是否触发翻页截断，避免早期高被引代表作耗尽后续代表作的 HTTP 预算。

### Task 3：L2/L3 高召回全文瀑布流、PDF 匹配增强与可选 GROBID 适配（`fulltext_slicer.py` 与 `_text.py`）

1. **L2 开放正式版 PDF 扩展**：
   - 除 `aclanthology.org` 外，在 L2 中优先尝试已回填的 `openalex_location_pdf`（如 TACL/MIT Press、OpenReview、PMLR、ACL Findings 开放 PDF）并校验 `Content-Type` 与 `%PDF-` 文件头。
2. **L3 预印本回退二次检索（提升 `T3_Preprint_Fallback` 召回）**：
   - 当 `_arxiv_copies` 的精确引号标题查询 `ti:"{title}"` 未命中时，追加一次温和宽泛检索：取第一作者姓氏加标题前 4 个非停用词构成 `au:{surname} AND all:{kw1} AND all:{kw2}...`（`max_results=5`）。
   - **安全红线不变**：所有返回条目必须严格通过 `_candidate_matches`（第一作者姓氏一致且标题词汇重叠度不低于 `0.85`）才允许采纳并记录 `T3_Preprint_Fallback`，绝不误抓同名异文。
3. **可选 `GROBID` 解析通道自动降级**：
   - 在 `_text.py` 与 `fulltext_slicer.py` 中读取可选环境变量 `GROBID_URL`（如 `http://localhost:8070`）。若已配置且 `/api/isalive` 可达，优先将 PDF 发送至 `{GROBID_URL}/api/processFulltextDocument` 解析标准 TEI-XML，直接通过 `<ref type="bibr" target="#bX">` 绑定 `<biblStruct xml:id="bX">`，设置 `VersionReadInfo.parser_engine="grobid"`；若未配置或服务不可达，自动静默降级至 `PyMuPDF` 并设置 `parser_engine="pymupdf"`。
   - 同步增强 `PyMuPDF` 的多引文括号匹配（如 `(Gao et al., 2023; Wang et al., 2023; Sun et al., 2024)`、逗号加破折号混合数字角标 `[3, 15–17, 48]`）与双栏跨行合并精度。

### Task 4：阶段二离线单元测试与全量冒烟验证（`tests/part_a/test_part_a_unit.py`）

新增覆盖以下 4 类场景的离线单元测试（继续使用 `httpx.MockTransport`，零外网依赖）：
1. **S2 批量作者补全测试**：构造仅来自 Semantic Scholar 的候选，断言 `_enrich` 通过 OpenAlex 单作品 DOI 查询或 `POST /graph/v1/author/batch` 成功回填 `h_index`、`cited_by_count` 与 `affiliation`，且严格受 `--replay-from-cache` 保护。
2. **L3 标题微调预印本回退测试**：构造期刊正式版返回 HTTP 403 且精确标题查无结果、二次关键词加姓氏查询命中 arXiv 预印本的场景，断言产出合法的 `L3_preprint_fallback` 文档与 `T3_Preprint_Fallback` 轨迹。
3. **可选 GROBID TEI-XML 解析与降级测试**：模拟 `GROBID_URL` 启用返回 TEI-XML 时产出 `parser_engine="grobid"` 与准确锚点切片，以及服务不可达时自动无缝降级至 `PyMuPDF`。
4. **四篇代表作锚点拆解测试**：校验 `W1`–`W4` 均能产出非空且互斥的 `core_method_anchors` 与 `resource_anchors`。

---

## 3. 验收检查单（推送 `feat/stage2-part-a-gpt` 前必核）

- [ ] 执行 `git diff --name-only main`，确认仅修改了 `src/citeprobe/part_a/` 与 `tests/part_a/`，零越界文件。
- [ ] `$env:PYTHONPATH="src"; $env:PYTHONDONTWRITEBYTECODE="1"; python -B -m unittest discover -s tests -v` 全部通过。
- [ ] 运行 `$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_full.yaml --part a --run-id stage2_part_a_full` 退出码为 0。
- [ ] 检查 `runs/stage2_part_a_full_raw/part_a/`：
  - `representative_works.json` 完整覆盖 `W1`–`W4` 且四篇双锚点清晰无重叠；
  - `citing_candidates.json` 中至少 80% 抽样文献具备非空作者声望指标，四篇漏斗 100% 闭合；
  - `parsed_citations.json` 中公开全文获取率不低于 75%，且能无报错载入 `CorpusStore`；
  - `part_a_traces.jsonl` 包含 `T1_Disambiguation` 与真实 `T3_Preprint_Fallback` 轨迹；
  - 附加 `--replay-from-cache` 重跑 `--part a` 确认零外部网络请求且结果一致。
- [ ] 清理 `__pycache__`，确认未提交 `runs/` 或 `.env`，推送分支 `origin feat/stage2-part-a-gpt` 并发起 PR 汇报指标摘要。
