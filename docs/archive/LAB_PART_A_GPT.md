# Lab Part A 实验指导书：确定性学术检索、多版本归一与四级正文切片

> **负责角色**：GPT（Part A 核心工程师）  
> **所属阶段**：第一阶段 48 小时 MVP 小 Demo（目标学者：上海交通大学王瑞老师，首版锁定 ACL 2023 代表作 `W1` + 8 篇分层抽样施引文献）  
> **独占工作领地**：仅允许修改 `src/citeprobe/part_a/` 与 `tests/part_a/`

---

## 0. 实验背景与交付目标

在 CiteProbe 系统中，你负责整个流水线的前半程——将一份轻量 YAML 学者配置转化为干净、去重、可溯源、支持动态扩读的**结构化全文语料包**。下游的 Part B 智能体完全依赖你落盘的四个标准文件完成推理核查与报告生成，因此你的首要工程目标是**数据真实准确、方向绝不搞反、版本严格去重、合规绝不越界、字段 100% 通过 Pydantic 契约校验**。

完成本实验后，执行如下命令应能端到端跑通并产出全部四个契约文件：

```powershell
$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_mvp.yaml --part a --run-id mvp_part_a_check
```

预期产物位于 `runs/mvp_part_a_check_raw/part_a/`：
1. `representative_works.json`：通过 `WorkSelectionResult` 校验。
2. `citing_candidates.json`：通过 `CandidatePoolResult` 校验。
3. `parsed_citations.json`：通过 `ParsedCorpusResult` 校验，且可无报错加载进 `CorpusStore`。
4. `part_a_traces.jsonl`：通过 `DecisionTraceEvent` 校验，至少包含 1 条 `T1_Disambiguation` 轨迹；若存在付费墙预印本回退，须记录对应 `T3_Preprint_Fallback` 轨迹。

---

## 1. 环境准备与领地红线

### 1.1 分支与环境自检

```bash
git checkout main && git pull origin main
git checkout -b feat/part-a-gpt
cp .env.example .env
```

在 `.env` 中填入上海交大致远一号 `LLM_API_KEY`（建议同步填入免费申请的 `S2_API_KEY` 与 `OPENALEX_API_KEY` 以避免高频限流），然后运行：

```powershell
$env:PYTHONPATH="src"; python -m citeprobe check-env
$env:PYTHONPATH="src"; python -m citeprobe verify-fixtures
```

### 1.2 绝对不可触碰的领地红线

1. **严禁修改** `src/citeprobe/contracts.py`、`src/citeprobe/infra/`、`src/citeprobe/cli.py`、`src/citeprobe/part_b/` 与 `tests/fixtures/`。若发现字段需求冲突，停止并上报总负责人协商，绝不私自改契约。
2. **严禁将 `.env` 或真实密钥写入代码与提交历史**，所有凭据仅通过环境变量读取。
3. **严禁绕过出版商付费墙、反爬校验或验证码**：仅使用合法开放接口与公开预印本通道；若四级公开通道均无正文，老实标记 `has_fulltext=False` 与 `source_tier="L4_none"` 交给 Part B 触发 `T6` 归档。

---

## 2. 本模块对应的评分红线硬约束

| 红线编号 | 本模块必须守住的硬标准 | 常见错误反例 |
| :--- | :--- | :--- |
| R1 | 严格锁定**正向施引**，仅抓取发表于代表作之后且引用了代表作的后续论文 | 误调用 `/references` 接口把王瑞老师论文文末的参考文献当作后续施引 |
| R2 | 在模块 M1 建档阶段就必须为每篇代表作显式拆分 `core_method_anchors` 与 `resource_anchors` 两份独立清单 | 只保留论文标题，导致下游无法分辨施引文是用了 `SumCoT` 方法还是只用了测试集 |
| R5 | 同一篇施引研究的 `arXiv` 预印本与顶会或期刊正式版必须合并为**单条** `CitingCandidate`，全部版本链接收拢至 `merged_versions` | 未做归一化去重，导致同一工作被当成两篇独立施引重复送入精查 |
| R6 | 同名跨机构消歧与付费墙回退预印本必须记录完整的 `DecisionTraceEvent`，尤其写明反事实字段 `conclusion_delta` | 只写一句“完成消歧”，没有交代若不消歧会混入哪些无关论文或丢掉哪些历史成果 |

---

## 3. 已封装共享底座速查（禁止重复造轮子）

直接从 `citeprobe.infra` 与 `citeprobe.contracts` 导入以下组件：

- `SQLiteCache`：所有外部 HTTP 请求在发起前先查缓存，成功后再写缓存，彻底避免调试期反复触碰 1 RPS 限流，并天然支持 `--replay-from-cache`。
  ```python
  cache_key = SQLiteCache.make_key({"url": url, "params": params})
  cached = cache.get("http_s2", cache_key)
  if cached is None:
      limiter.wait()
      ...
      cache.set("http_s2", cache_key, payload)
  ```
- `RateLimiter`：为不同接口实例化独立限流器（建议 Semantic Scholar 设为 `1.1` 秒，DBLP 设为 `0.6` 秒，arXiv 设为 `3.0` 秒，OpenAlex 设为 `0.2` 秒）。
- `LLMClient`：仅在需要从代表作标题与摘要辅助提炼 `core_method_anchors` 和 `resource_anchors` 时调用 `llm.chat_json(messages, tier="fast")`，MVP 阶段 Part A 消耗大模型调用应控制在 5 次以内，把绝大部分预算留给 Part B。
- `CorpusStore`：在 `pipeline.py` 已自动对你的 `ParsedCorpusResult` 执行一次实例化校验；请确保每篇 `has_fulltext=True` 的文档都带有完整有序的 `paragraphs`（按阅读顺序从 `0` 递增编号），因为 Part B 触发 `T2` 扩读时直接调用 `CorpusStore.expand_context(citing_work_id, para_idx, window=2)`。

---

## 4. 分步实现指南

### Task 1：学者跨机构消歧与代表作建档（`src/citeprobe/part_a/scholar_profiler.py`）

需要实现函数：

```python
def run_part_a_m1(
    config: ScholarConfig,
    cache: SQLiteCache,
    llm: LLMClient,
) -> tuple[WorkSelectionResult, list[DecisionTraceEvent]]:
```

#### 具体实现步骤

1. **拉取 DBLP 真值发表清单**：
   - 依据 `config.disambiguation_ids.dblp_pid`（王瑞老师为 `162/0530-15`），请求 `https://dblp.org/pid/162/0530-15.xml`。
   - 使用标准库 `xml.etree.ElementTree` 解析每条 `<r>` 记录的标题、年份、发表会议或期刊、合著者列表与 `<ee>` 链接（从中提取 `DOI` 或 `arXiv` 编号）。
   - 若 DBLP 临时超时，先查本地缓存；若确无网络且未命中缓存，抛出清晰异常。
2. **跨机构身份对齐与同名冲突清洗（产出 `T1_Disambiguation` 轨迹）**：
   - 使用 OpenAlex 作者检索接口 `https://api.openalex.org/authors?search=Rui+Wang`（若配置 `OPENALEX_API_KEY` 则附带 `api_key` 参数）查询同名候选列表。
   - 编写透明的消歧打分规则：比对候选作者的机构历史是否命中 `config.affiliation_history`（`Shanghai Jiao Tong University`、`NICT`、`CNRS`），以及代表性作品或合作者是否与 DBLP 真值及 `config.core_coauthors`（`Masao Utiyama`、`Eiichiro Sumita`、`Hai Zhao`、`Zhuosheng Zhang`）交集显著。
   - 将确认属于目标学者的跨机构 ID 写入 `resolved_author_ids`；将高混淆同名异人（例如无线通信、医学影像或材料领域同名学者）写入 `excluded_homonyms`。
   - 构造至少 1 条 `DecisionTraceEvent`，`trigger_code=TriggerCode.T1_Disambiguation`，明确写出：若仅用当前机构上海交通大学过滤会遗漏 NICT 时期成果、若不核对合作者网络则会误混同名异人论文（写入 `conclusion_delta`）。
3. **锁定代表作并映射双库论文 ID**：
   - 当 `config.pinned_works` 非空时（MVP 配置锁定 1 篇 `W1`），优先按 `pinned_works` 截取至多 `config.max_representative_works` 篇；对每篇代表作依次通过 DOI 或标题向 Semantic Scholar（`https://api.semanticscholar.org/graph/v1/paper/DOI:{doi}?fields=paperId,title,year,venue,citationCount,abstract,externalIds`）与 OpenAlex（`https://api.openalex.org/works/https://doi.org/{doi}`）补全 `s2_paper_id`、`openalex_id`、`citation_count_estimate` 与摘要文本。
   - 当 `config.pinned_works` 为空时，从 DBLP 清单按 `year_range` 过滤并结合被引数、代表性会议层级与阶段覆盖度排序选取 `max_representative_works` 篇，并把公开透明的筛选公式写入 `selection_policy_summary`。
4. **预拆解核心方法锚点与配套资源锚点**：
   - 结合论文标题与摘要，调用一次 `llm.chat_json(..., tier="fast")` 提取两个互不重叠的字符串列表：
     - `core_method_anchors`：核心算法、提示策略、模型结构名词（对 `W1` 应覆盖 `SumCoT`、四要素抽取、要素感知思维链等）。
     - `resource_anchors`：配套公开数据集、专家标注测试集、评测协议或代码库名称（对 `W1` 应覆盖专家对齐评测集、CNN/DM 与 XSum 人工标注切分等）。
   - 若摘要缺失或模型响应异常，提供基于标题关键词与已知元数据的安全兜底，确保 `core_method_anchors` 非空。

---

### Task 2：双库正向施引采集、多版本归一与分层抽样（`src/citeprobe/part_a/citation_collector.py`）

需要实现函数：

```python
def run_part_a_m2(
    config: ScholarConfig,
    selection: WorkSelectionResult,
    cache: SQLiteCache,
) -> CandidatePoolResult:
```

#### 具体实现步骤

1. **双源拉取正向施引列表**：
   - **主源 Semantic Scholar**：请求 `https://api.semanticscholar.org/graph/v1/paper/{s2_paper_id}/citations`，指定字段：
     `fields=contexts,intents,isInfluential,citingPaper.paperId,citingPaper.title,citingPaper.year,citingPaper.venue,citingPaper.externalIds,citingPaper.openAccessPdf,citingPaper.authors`
     每页 `limit=100`，携带 `x-api-key` 请求头（若 `.env` 已配 `S2_API_KEY`），严格遵守 `RateLimiter(1.1)` 并遇到 HTTP 429 执行指数退避重试（最多 3 次）。
   - **辅源 OpenAlex**：利用代表作 `openalex_id`（取短 ID 如 `W4377865432`）请求 `https://api.openalex.org/works?filter=cites:{short_id}&per-page=100`（附带 `api_key` 若存在），补齐 Semantic Scholar 可能遗漏的开放全文副本链接与 `DOI`。
   - 记录合并去重前的原始拉取总条数 `raw_citation_records`。
2. **严格正向方向过滤与多版本归一合并**：
   - 过滤缺少标题或年份早于 `target_work.year - 1` 的异常记录，严格守住红线 R1。
   - 编写确定性归一化键函数 `normalize_work_key(title, first_author_last_name, year)`：
     - 标题转小写、去除所有标点与多余空白；
     - 若存在相同 `DOI` 或相同 `arXiv` 编号直接合并；
     - 否则当归一化标题完全一致，或标题高度一致且第一作者姓氏相同、年份相差不超过 1 年时，判定为同一篇研究的不同版本（如 `arXiv` 预印本与顶会正式版）。
   - 合并规则：保留正式发表版的 `venue`、`doi` 与较晚年份作为主展示字段，同时保留预印本的 `arxiv_id` 与开放 PDF 链接，并把所有来源链接全部追加到 `merged_versions: list[VersionRef]` 中。
   - 统计合并后的独立施引篇数 `deduplicated_total`（必满足 `raw_citation_records >= deduplicated_total`）。
3. **作者声望指标轻量补全**：
   - 为进入初筛排序前 25–30 篇高潜候选施引的**第一作者与末位作者**批量查询 OpenAlex 作者接口（支持单次用 `filter=openalex_id:A1|A2|...` 批量查最多 50 位作者，极大节省请求配额），补全 `h_index`、`cited_by_count` 与 `affiliation`，并标注 `author_position` 与 `role_hint`（单作者设为 `sole`，首作 `first`，末位 `last`，其余 `coauthor`）。
4. **可解释分层抽样与漏斗闭合**：
   - 从去重池中按以下透明分层策略挑选至多 `config.max_citing_per_work` 篇（MVP 为 **8 篇**），每条写入可读的 `sampling_reason`：
     - 第一层（高声望团队优先，约占 3 篇）：包含 `h_index >= 35` 或总被引 `>= 5000` 作者的施引论文；
     - 第二层（实质方法与影响力优先，约占 3 篇）：`s2_is_influential == True` 或 `s2_intents` 含 `methodology` / `result` 的施引论文；
     - 第三层（多样性对照样本，约占 2 篇）：兼顾 `s2_contexts` 含数据集评测线索、泛泛背景提及或无开放 PDF 的样本，确保下游能全面展示过滤、资源复用区分与缺料止损能力。
   - 赋予定长有序编号 `citing_work_id`（如 `W1-C01` 至 `W1-C08`）。
   - 构造 `WorkFunnelInit`，强制保证 `deduplicated_total == selected_for_fulltext + skipped_by_budget`。

---

### Task 3：四级合法公开全文瀑布流与引文锚点切片器（`src/citeprobe/part_a/fulltext_slicer.py`）

需要实现函数：

```python
def run_part_a_m3(
    config: ScholarConfig,
    selection: WorkSelectionResult,
    pool: CandidatePoolResult,
    cache: SQLiteCache,
) -> tuple[ParsedCorpusResult, list[DecisionTraceEvent]]:
```

#### 具体实现步骤

针对 `pool.candidates` 中的每一篇施引文献，按 **L1 -> L2 -> L3 -> L4** 四级顺序获取并解析正文：

1. **第一级 `L1_arxiv_html`（首选，精度最高）**：
   - 若候选文献具备 `arxiv_id`（先清洗去掉版本号或保留），依次尝试 `https://arxiv.org/html/{arxiv_id}` 与 `https://ar5iv.labs.arxiv.org/html/{arxiv_id}`（遵守 arXiv 礼仪限流并写入 `SQLiteCache`）。
   - 返回 HTTP 200 且正文包含有效章节结构时，用 `BeautifulSoup` 遍历章节标题 `<section>` / `<h1>–<h4>` 与段落 `<p>`，构建有序的 `paragraphs: list[DocParagraph]`。
   - 定位目标代表作引用锚点：
     - 在 `<li class="ltx_bibitem">` 或参考文献列表中按王瑞老师目标论文标题关键词（至少匹配 3 个以上核心实词）和年份定位对应的 `bib_id`（例如 `bib.bib24`）；
     - 扫描所有 `<a href="#{bib_id}">` 或 `<cite>` 节点所在段落，直接生成 `CitationAnchorSlice`；若 DOM 绑定缺失，则降级按 `(Wang et al., 2023)` / `Wang et al. (2023)` / `SumCoT` 等特征正则扫描正文段落。
2. **第二级 `L2_acl_pdf`（开放 PDF 直取 + `PyMuPDF` 切片）**：
   - 当 L1 不可用时，检查 `open_access_pdf_url` 或由 ACL DOI 构造 `https://aclanthology.org/{acl_id}.pdf` 或 `https://arxiv.org/pdf/{arxiv_id}.pdf`。
   - 验证响应 `Content-Type` 为 `application/pdf` 后，使用 `fitz`（即 `PyMuPDF`）逐页按文本块提取阅读顺序，清洗页眉页脚和断词连字符（`-\n`），按章节标题正则（如 `^\d+(\.\d+)*\s+[A-Z]` 或 `References`）切分出 `DocParagraph` 列表。
   - 在 `References` 区域定位目标代表作条目，自动识别该文采用的是**数字角标制**（如 `[24]`）还是**作者年份制**（如 `Wang et al., 2023`）：
     - 数字角标制须支持区间展开匹配，例如 `[22-26]` 或 `[22, 24, 27]` 均应命中标号 `24`；
     - 收集正文非参考文献区所有命中的段落，生成 `CitationAnchorSlice` 列表。
3. **第三级 `L3_preprint_fallback`（受阻回退公开预印本并记录 `T3_Preprint_Fallback`）**：
   - 当正式出版链接（如 IEEE、Springer、Elsevier DOI）返回 HTTP 403、404 或返回非 PDF 的付费拦截 HTML 页，且前两级均未拿到正文时触发。
   - 通过 OpenAlex `locations` 中的开放副本与 arXiv API（`https://export.arxiv.org/api/query?search_query=ti:"{clean_title}"&max_results=3`）查找同名公开预印本。
   - **一致性防误抓校验**：仅当候选题目的归一化词汇重叠度 `>= 0.85` 且第一作者姓氏一致时才采纳该预印本，随后走 L1 HTML 或 PDF 解析正文。
   - 成功后在 `version_read` 标注 `source_tier="L3_preprint_fallback"` 与实际所读预印本版本，并写入 1 条 `T3_Preprint_Fallback` 决策轨迹，说明原失败链接、命中预印本链接及反事实影响 `conclusion_delta`。
4. **第四级 `L4_none`（合规止损，绝不绕过访问控制）**：
   - 四级公开通道均未获得正文时，立即停止重试，构造 `ParsedCitationDoc(has_fulltext=False, version_read=VersionReadInfo(source_tier="L4_none", parser_engine="none", read_url=..., version_label="无合法公开全文"), paragraphs=[], initial_slices=[], fallback_notes="已依次尝试公开通道未获全文")` 交由 Part B 触发 `T6` 归档。

---

### Task 4：端到端串联与单元测试（`pipeline.py` 与 `tests/part_a/`）

1. 检查 `src/citeprobe/part_a/pipeline.py`（总负责人已写好主干，如有需要可在不破坏函数签名与输出文件名的前提下补充清晰的进度日志）。
2. 在 `tests/part_a/test_part_a_unit.py` 中编写离线单元测试（使用 `unittest` + 模拟 HTTP 响应，确保离线也能跑通）：
   - 测试 `normalize_work_key` 正确合并 `arXiv` 预印本与顶会正式版，同时不误合并不同论文；
   - 测试数字角标区间匹配（如 `[10-14]` 命中 `12`、`[10, 12]` 命中 `12`、`[1, 21]` 不误命中 `12`）；
   - 测试 `arXiv HTML` 样本片段的 `<cite>` -> `<bibref>` 精确提取与 `DocParagraph` 连续编号；
   - 测试遇到 HTTP 403 付费拦截页时触发 `L3_preprint_fallback` 并产出合法的 `T3_Preprint_Fallback` 事件，以及彻底无公开源时正确输出 `L4_none`。

---

## 5. 常见踩坑与排错清单

1. **OpenAlex 2026 接口新规**：旧版 `mailto=` 礼貌池已正式废弃，匿名调用日配额极低且限制翻页。务必优先从环境变量读取 `OPENALEX_API_KEY` 拼入查询参数 `api_key=...`。
2. **Semantic Scholar `/paper/batch` 陷阱**：批量论文端点不返回施引 `contexts`，获取施引列表必须使用 `/graph/v1/paper/{id}/citations`。
3. **PDF 双栏断词导致引用匹配失败**：使用 `PyMuPDF` 的 `page.get_text("blocks", sort=True)` 并把行尾 `-\n` 合并为连续单词，可大幅提升 `Wang et al., 2023` 与 `SumCoT` 匹配召回率。
4. **避免触发 arXiv 封禁**：请求 `arxiv.org` 与 `export.arxiv.org` 时务必设置清晰 `User-Agent` 并保持至少 3 秒间隔，同时第一时间存入 `SQLiteCache`。

---

## 6. 实验验收检查单（提交 PR / 推送分支前必核）

- [ ] 仅修改了 `src/citeprobe/part_a/` 与 `tests/part_a/`，执行 `git diff --name-only main` 零越界文件。
- [ ] `$env:PYTHONPATH="src"; python -m unittest discover -s tests -v` 全部通过（含原有契约测试与新增 `tests/part_a/` 测试）。
- [ ] 使用真实网络与致远一号 Key 运行 `$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_mvp.yaml --part a --run-id mvp_part_a_check` 成功退出码为 0。
- [ ] 检查生成的 4 个文件：`representative_works.json` 正确区分了 `core_method_anchors` 与 `resource_anchors`；`citing_candidates.json` 满足正向年份与漏斗闭合；`parsed_citations.json` 中 8 篇施引至少 6 篇成功拿到正文与切片；`part_a_traces.jsonl` 至少包含 1 条高质量 `T1_Disambiguation` 轨迹。
- [ ] 推送前清理临时 `__pycache__`，确保 `runs/` 下的本地测试产物未被提交至 Git，推送至 `origin feat/part-a-gpt` 并向总负责人汇报验收摘要。
