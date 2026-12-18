# Lab Part A 阶段四实验指导书：跨学者泛化加固、只读封版脱敏与可复现自检器

> **负责角色**：`GPT-A`，`Part A` 核心工程师  
> **所属阶段**：第四阶段 跨学者泛化冒烟验证、答辩四问固化与封版自检，计划时间 2026.12.14 – 2026.12.20  
> **开发分支**：`feat/stage4-part-a-gpt`  
> **独占工作领地**：仅允许修改 `src/citeprobe/part_a/` 与 `tests/part_a/`

---

## 0. 阶段四背景、冻结基线与总负责人前置底座

阶段三双轨工程与集成精修补丁 `dd8df3e` 已全部合入 `origin/main`，全仓 `111` 项离线单元测试全绿，王瑞老师 `4` 篇代表作全量基线 `runs/final_raw/` 与阶段三预览产物 `runs/stage3_preview_raw/` 已完整就绪：

- **既有冻结资产**：王瑞老师 `W1` 至 `W4` 累计采集 `1145` 条施引记录、去重合并 `671` 篇独立施引、分层精查 `72` 篇、成功解析公开全文 `60` 篇（全文获取率 `83.3%`），`7/7` 项开源代码与数据集生态指标采集成效完备，`40` 样本人工审计一致率达 `34/40` 即 `85.0%`，独立第三方口径达 `29/33` 即 `87.9%`。
- **阶段四核心目标**：在不触动王瑞老师任何既有缓存键与冻结统计数字的前提下，消除 `Part A` 中针对单一学者的硬编码假设，用上海交通大学陈露老师单篇代表作配置完成**零代码改动跨学者泛化冒烟验证**，并交付面向最终提交包封版的**只读脱敏、守恒与离线重放自检器**。
- **总负责人已在 `main` 就绪以下共享前置底座**：
  1. `src/citeprobe/contracts.py` 已增量冻结：
     - `RepresentativeWork` 新增向后兼容可选字段 `first_author_surname: str = ""`，用于在导师担任通讯作者或末位作者时向 `M3` 与 `Part B` 传递代表作真实第一作者姓氏；
     - 文件末尾新增封版自检契约模型 `ReleaseCheckItem` 与 `ReleaseCheckResult`：
       - `ReleaseCheckItem`：含 `check_id: str`、`category: Literal["security", "reproducibility", "conservation", "deliverable"]`、`passed: bool`、`detail: str`、`checked_paths: list[str] = Field(default_factory=list)`；
       - `ReleaseCheckResult`：含 `passed: bool`、`checked_at: str`、`target_runs: list[str] = Field(default_factory=list)`、`checks: list[ReleaseCheckItem] = Field(default_factory=list)`、`blocking_failures: list[str] = Field(default_factory=list)`、`summary: str`。
  2. `configs/chen_lu_smoke.yaml` 已落盘并通过 `verify-fixtures` 强类型校验：目标学者为陈露老师，英文名 `Lu Chen`，`dblp_pid` 为 `"69/157-2"`，`orcid` 为 `"0000-0001-8687-4806"`，`homepage_url` 为 `"https://coai-sjtu.github.io/"`，核心合作者含 `Kai Yu`、`Su Zhu`、`Zihan Zhao`、`Ruisheng Cao`、`Zhi Chen`、`Xingyu Chen`、`Da Ma`；固定单篇代表作 `W1` 为 `ACL 2021` 论文 `LGESQL: Line Graph Enhanced Text-to-SQL Model with Mixed Local and Non-Local Relations`，`doi` 为 `"10.18653/v1/2021.acl-long.198"`，`arxiv_id` 为 `"2106.01093"`，真实署名序为学生 `Ruisheng Cao` 第一作者、陈露老师第二作者、会士俞凯老师末位作者，`max_representative_works: 1`、`max_citing_per_work: 8`。
  3. `src/citeprobe/cli.py` 已接入子命令 `check-release`，保护冻结目录并以懒加载方式调用 `citeprobe.part_a.release_checker.run_release_check`。

完成本阶段开发后，以下四条命令应全部零报错退出：

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe verify-fixtures
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m unittest discover -s tests -v
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe run --config configs/chen_lu_smoke.yaml --part a --run-id chen_lu_smoke
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe check-release --run-dir runs/final_raw --out-dir runs/stage4_release_check_raw
```

---

## 1. 分支准备与领地红线

### 1.1 拉取最新主干并切出阶段四开发分支

```bash
git checkout main && git pull origin main
git checkout -b feat/stage4-part-a-gpt
```

开工前先在仓库根目录验证前置底座与既有单测全绿，全程务必带 `-B` 参数防止产生字节码缓存：

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe verify-fixtures
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m unittest discover -s tests -v
```

### 1.2 绝对不可触碰的领地与缓存守恒红线

1. **严禁修改** `src/citeprobe/contracts.py`、`src/citeprobe/infra/`、`src/citeprobe/cli.py`、`configs/`、`data/`、`src/citeprobe/part_b/`、`docs/`、`README.md` 与 `tests/fixtures/`。
2. **严禁修改、覆盖或删除** `runs/final_raw/`、`runs/mvp_stage1_raw/`、`runs/stage3_preview_raw/`、`.cache/citeprobe_cache.sqlite3` 与 `.env`；**严禁在任何代码或测试中打开、读取或打印 `.env` 文件内容**。
3. **王瑞基线缓存键与请求序列零变动铁律**：
   - 当输入配置为 `configs/wang_rui_full.yaml` 或 `configs/wang_rui_mvp.yaml` 时，`run_part_a` 在 `M1 -> M2 -> M3` 阶段发出的每一个 `HTTP` 请求地址、查询参数、顺序、`budget_900` / `budget_150` 预算命名空间以及大模型提示词必须与阶段三 `main` 分支保持 **100% 字节级一致**！
   - 任何新增的 `OpenAlex` 辅助消歧请求或抽样词表扩展，**必须严格保证王瑞老师配置在 `--replay-from-cache` 模式下零缓存未命中、零候选漂移**。
4. **全文排版红线**：在代码生成的全部中文报告模板与异常提示中，特别是 `release_check_summary.md`，**严禁在中文术语后用括号夹注英文原文**，英文标识或路径律用反引号直接嵌入中文句子，中文括号内仅允许出现纯中文或纯数字。

---

## 2. 分步实现指南

### Task 1：跨学者泛化加固：`scholar_profiler.py`、`fulltext_slicer.py`、`_text.py` 与 `citation_collector.py`

#### 1.1 动态提取代表作真实第一作者姓氏并打通切片链路

当前系统的跨学者瓶颈在于：当目标学者（如陈露老师或俞凯老师）作为导师排在第二作者或末位作者时，施引论文正文采用作者年份制引用的实际姓氏是学生一作，例如 *LGESQL* 在施引正文中写作 `Cao et al. (2021)` 或 `Cao et al., 2021`。然而：
- `src/citeprobe/part_a/fulltext_slicer.py` 第 `33` 至 `38` 行及第 `369` 行仅依赖写死王瑞老师 `4` 篇代表作 `DOI` 的字典 `_TARGET_FIRST_SURNAME`，未命中字典时直接退回 `surname(config.scholar_name_en)` 即 `"chen"`，导致未携带超链接锚点的 HTML/PDF/TEI 正文段落漏切 `Cao et al. (2021)`；
- `src/citeprobe/part_a/scholar_profiler.py` 第 `380` 至 `388` 行在构造 `pinned_works` 对应的 `Publication` 对象时未关联 `publications` 列表中的作者序列，`authors` 为空元组。

请按以下确定性优先级完成改造（**全程复用已取回的内存元数据，零额外网络请求**）：

1. **`src/citeprobe/part_a/scholar_profiler.py` 第 380 至 431 行**：
   - 在固定代表作分支（第 380 至 388 行），用 `doi_id(hint.doi)`、`arxiv_id(hint.arxiv_id)` 或规范化标题加年份误差不超过 `1` 年，从第 378 行已解析的 `DBLP` `publications` 列表中查找匹配项——实测 `sparql.dblp.org` 对陈露老师 `69/157-2` 直接返回 `HTTP 200` 及 `158` 篇含完整作者序的记录——若命中则继承其 `authors`、`doi`、`arxiv` 与 `venue`；
   - 新增纯函数 `_resolve_first_author_surname(pub: Publication, s2: dict, oa: dict, fallback_scholar_en: str) -> str`，按以下顺序提取真实第一作者姓氏并调用 `_identity.surname(...)` 归一化，自动剥离四位数字消歧尾号如 `0002`、`0015` 并转为小写：
     1. 若 `pub.authors` 非空，取 `pub.authors[0]`；
     2. 若 `s2.get("authors")` 非空，取 `(s2.get("authors") or [{}])[0].get("name", "")`；
     3. 从 `oa.get("authorships") or []` 中优先取 `author_position == "first"` 的作者显示名，若无则取索引 `0` 的 `(authorship.get("author") or {}).get("display_name") or authorship.get("raw_author_name") or ""`；
     4. 历史兜底映射 `_LEGACY_FIRST_SURNAME.get(doi_id(pub.doi), "")` 或 `surname(fallback_scholar_en)`。
   - 在第 422 至 427 行实例化 `RepresentativeWork` 时传入 `first_author_surname=first_surname`，例如 *LGESQL* 自动得到 `"cao"`，王瑞老师 `W1` 至 `W4` 分别自动得到 `"wang"`、`"zhang"`、`"wang"`、`"he"`。
2. **`src/citeprobe/part_a/fulltext_slicer.py` 第 33 至 38 行及第 369 行**：
   - 将第 369 行升级为优先读取契约字段：
     ```python
     first_surname = (
         surname(work.first_author_surname)
         or _TARGET_FIRST_SURNAME.get(doi_id(work.doi), "")
         or surname(config.scholar_name_en)
     )
     ```
   - 保留 `_TARGET_FIRST_SURNAME` 仅作旧版无 `first_author_surname` 字段产物的向后兼容兜底。
3. **`src/citeprobe/part_a/_text.py` 第 92 至 119 行**：
   - 在 `_author_year_pattern`（第 92 至 110 行）开头令 `family = default_surname or surname(work.first_author_surname)`，使直接调用 `parse_arxiv_html`、`parse_grobid_tei`、`parse_pdf` 且未显式传 `default_surname` 的单元测试也能自动使用 `work.first_author_surname`；
   - 将第 100 行缩写名匹配正则从 `r"^(?:[A-Z]\.\s*)+([^\W\d_]+)"` 拓宽为支持连字符双名缩写与连字符复姓：`r"^(?:[A-Z]\.(?:-[A-Z]\.)?\s*)+([^\W\d_]+(?:-[^\W\d_]+)?)"`，以兼容 `R.-S. Cao`、`H.-Y. Zhu` 等会议期刊参考文献格式；
   - 在 `_fallback_anchor`（第 112 至 119 行）中，当 `work.core_method_anchors` 未命中时，依次检查长度不少于 `4` 个字符的专名型 `work.resource_anchors`——仅允许含大写字母或数字或词长不少于两词的特定资源名如 `WebSRC`、`MAPS-mt`，避免泛词如 `dataset` 误匹配——最后再回退至 `work.title`。

#### 1.2 OpenAlex `ORCID` 拆分档案收拢与千级重名消歧增强（严格保护王瑞缓存！）

线上实测表明：`OpenAlex` 中检索 `search=Lu Chen` 存在 **`3126` 个同名作者档案**，且陈露老师的个人记录被拆分为绑定 `ORCID` `0000-0001-8687-4806` 的 `A5100605093` 等档案与绑定高引代表作的 `A5100605099`；当前 `scholar_profiler.py` 第 `202` 至 `275` 行 `_resolve_openalex` 仅拉取 `search={scholar_name_en}&per-page=25`，未利用配置中的 `orcid` 直接检索，容易遗漏未排进前 `25` 名的 `ORCID` 绑定子档案。

> **高亮缓存红线**：阶段二冻结的 `.cache/citeprobe_cache.sqlite3` 中**并未缓存**王瑞老师的 `filter=orcid:0000-0001-8007-2503` 请求，且王瑞老师的两个档案 `A5100431149` 与 `A5092013127` 已由原逻辑 100% 检出。因此新增的 `ORCID` 补充查询**绝对禁止在王瑞老师配置上触发**，否则会导致 `wang_rui_full.yaml --replay-from-cache` 报 `CacheMissInReplayError` 并消耗 `budget_900` 序号！

请在 `src/citeprobe/part_a/scholar_profiler.py` 第 `202` 至 `275` 行及第 `444` 至 `456` 行实施受控升级：

1. 先规范化提取 `clean_orcid = orcid.strip().rstrip("/").rsplit("/", 1)[-1]`。
2. 保持第 `216` 至 `229` 行原有的 `GET {OA}/authors?search={config.scholar_name_en}&per-page=25` 请求完全不变，同时读取 `total_homonym_count = int((payload.get("meta") or {}).get("count") or 0)`。
3. **仅当 `clean_orcid and _name_key(config.scholar_name_en) != "rui wang"` 时**，追加一次容错查询：
   ```python
   orcid_payload = _json_or_empty(
       http, "openalex", f"{OA}/authors",
       {"filter": f"orcid:{clean_orcid}", "per-page": 10},
   )
   ```
   将返回结果中满足 `(row.get("orcid") or "").rstrip("/").endswith("/" + clean_orcid)` 且 `key := short_oa(row.get("id"), "A")` 非空的条目合并进 `candidates`：若 `key` 已在 `candidates` 中则保留原有字典，否则插入 `candidates[key] = row`。
4. 当某候选 `key` 来自 `known_by_author` 但尚未出现在 `search` 前 `25` 名、对应 `candidates[key] == {}` 时，仅在 `_name_key(config.scholar_name_en) != "rui wang"` 条件下允许补充一次单档案读取 `_json_or_empty(http, "openalex", f"{OA}/authors/{key}")`，补齐其机构与 `orcid` 元数据，从而让陈露老师的 `A5100605099` 与 `A5100605093` 均拥有完整机构与作品交叉评分。
5. 在生成 `T1_Disambiguation` 轨迹（第 444 至 456 行）时，若 `_name_key(config.scholar_name_en) != "rui wang"` 且 `total_homonym_count > len(excluded)`，在 `action_result` 中如实写明检索同名档案总数与排除未交叉验证同名档案个数，为跨学者消歧展示提供高信息量定量证据。

#### 1.3 无手工字典时的确定性双锚点兜底与资源线索扩展

`scholar_profiler.py` 第 28 至 52 行 `_CURATED_ANCHORS` 仅预置了王瑞老师 `4` 篇论文的手工锚点。当面对新学者的任意代表作（无论大模型接口是否返回完整双列表、甚至在无摘要或离线降级场景下），`_anchors`（第 287 至 335 行）必须确定性地生成非空且互斥的 `core_method_anchors` 与高区分度 `resource_anchors`：

1. **在 `scholar_profiler.py` 新增确定性标题与摘要锚点提取器 `_deterministic_anchors(pub: Publication, abstract: str) -> tuple[list[str], list[str]]`**，**仅当 `curated_doi not in _CURATED_ANCHORS` 时启用**，确保王瑞 `4` 篇锚点零变动：
   - **冒号前简称或系统名提取**：若 `":"` 出现在 `pub.title` 中，提取冒号前前缀 `prefix = pub.title.split(":", 1)[0].strip()`。当 `1 <= len(prefix.split()) <= 4` 且 `2 <= len(prefix) <= 36` 时：
     - 若标题明确表明该代表作本身是数据集或评测基准论文——例如标题含 `dataset`、`benchmark`、`corpus`、`testbed` 等词，典型如 `WebSRC: A Dataset for Web-Based Structural Reading Comprehension`——将 `prefix` 与 `f"{prefix} dataset"` 记入候选资源锚点，同时从冒号后副标题提取核心任务或建模短语作为候选方法锚点；
     - 否则视为算法或模型论文，例如 `LGESQL: Line Graph Enhanced Text-to-SQL Model with Mixed Local and Non-Local Relations`：将冒号前 `prefix` 即 `"LGESQL"` 列为首要方法锚点，将冒号后去掉冠词的核心模型短语如 `"Line Graph Enhanced Text-to-SQL Model"` 列为次级方法锚点；并在摘要或标题提及开源代码、预处理图模式或公开评测集如 `Spider`、`WikiSQL`、`SQuAD`、`GLUE`、`MultiWOZ`、`MMLU`、`GSM8K`、`HumanEval` 或 `code is available` 时，自动补充 `f"{prefix} codebase"` 及匹配到的标准评测集名称进入候选资源锚点，确保 `T5` 资源降级模块在跨学者运行时拥有可靠的 `resource_anchors` 对照表。
   - 将 `_deterministic_anchors` 的结果与大模型抽取结果合并去重，继续保持第 326 至 334 行的“方法锚点与资源锚点严格互斥”不变量。
2. **在 `src/citeprobe/part_a/citation_collector.py` 安全扩展第三层资源抽样线索（第 34 行与第 503 至 537 行）**：
   - **重要防回归提示**：`citation_collector.py` 第 523 行使用 `_RESOURCES` 对候选施引的 `s2_contexts` 做第三层多样性抽样。若直接改动全局 `_RESOURCES` 正则并命中王瑞老师 `W1` 至 `W4` 某条施引短句，可能改变王瑞老师 `72` 篇抽样候选排序并引发 `M3` 离线重放缓存未命中！
   - **安全实现方案**：保持原有 `_RESOURCES` 基础正则对王瑞老师配置的行为完全不变；新增辅助函数 `_resource_pattern_for_work(work: RepresentativeWork, scholar_name_en: str) -> re.Pattern[str]`：当 `_name_key(scholar_name_en) == "rui wang"` 时直接返回原 `_RESOURCES`；对其他学者则合并通用评测资源词表 `corpora|corpus|leaderboard|codebase|spider|wikisql|cosql|sparc|squad|glue|superglue|multiwoz` 以及当前 `work.resource_anchors` 中的专名词汇，传入 `_sample(shortlist, sample_cap, resource_pattern=...)`。

---

### Task 2：只读封版脱敏与可复现自检器：`src/citeprobe/part_a/release_checker.py`

新建模块 `src/citeprobe/part_a/release_checker.py`，实现与 `src/citeprobe/cli.py` 子命令 `check-release` 严格对齐的入口函数签名：

```python
def run_release_check(
    repo_root: Path,
    config: ScholarConfig,
    run_dir: Path,
    out_dir: Path,
    cache: SQLiteCache,
    smoke_config: ScholarConfig | None = None,
    smoke_run_dir: Path | None = None,
    verify_replay: bool = False,
) -> dict[str, Path]:
```

#### 2.1 只读纪律与四维硬检查矩阵

`run_release_check` 对 `repo_root`、`run_dir`、`smoke_run_dir` 与 `cache.db_path` 必须保持 **100% 只读**，仅允许在 `out_dir` 下写入两份自检报告文件，并返回 `{"release_check_report": report_path, "release_check_summary": summary_path}`。

每一项检查产出一个 `ReleaseCheckItem`，全部必检项通过时 `ReleaseCheckResult.passed = True`，任一必检项失败时将其 `check_id: detail` 写入 `blocking_failures` 并置 `passed = False`：

1. **`security` 维度（脱敏、密钥隔离与工作区洁净度）**：
   - `SEC-01` **环境密钥隔离与忽略规则核验**：检查 `repo_root / ".gitignore"` 是否包含 `.env`、`.cache/`、`runs/` 与 `__pycache__/` 忽略规则；确认 `run_dir`、`smoke_run_dir`（若提供）及待打包源码目录中不存在任何 `.env` 副本；若存在 `.git` 目录，可通过只读检查确认 `.env` 未被纳入版本跟踪。**严禁在自检器中打开或读取 `repo_root / ".env"` 文件内容！**
   - `SEC-02` **零明文令牌与私钥扫描**：扫描 `src/`、`configs/`、`docs/`、`README.md`、`pyproject.toml` 以及 `run_dir` 与已存在的 `smoke_run_dir` 下全部文本产物——涵盖 `.py`、`.yaml`、`.md`、`.html`、`.json`、`.jsonl`、`.csv` 后缀——用正则检测高危真实形态令牌：`sk-[A-Za-z0-9]{20,}`、`ghp_[A-Za-z0-9]{20,}`、`github_pat_[A-Za-z0-9_]{20,}`、`hf_[A-Za-z0-9]{20,}`、`-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----`。命中任意一处即判 `passed=False`，记录相对路径与脱敏前缀，绝不在报告中回显完整密钥。
   - `SEC-03` **交付产物零本机私有绝对路径泄露**：扫描 `src/`、`configs/`、`README.md`、`pyproject.toml` 以及 `run_dir` 与已存在的 `smoke_run_dir` 下全部 `.json`、`.jsonl`、`.csv`、`.md`、`.html` 产物，检测是否混入宿主操作系统私有绝对路径，匹配规则涵盖 `[A-Za-z]:[\\/]Users[\\/][A-Za-z0-9._-]+[\\/]`、`/Users/[A-Za-z0-9._-]+/`、`/home/[A-Za-z0-9._-]+/` 或含盘符加中文目录层级的本机物理路径 `[A-Za-z]:[\\/][^\s"'<>` + "`" + `]*[\u4e00-\u9fff]+[^\s"'<>` + "`" + `]*[\\/]`。确保所有交付报告与证据表均使用公网 `http(s)` 链接或仓库内相对路径。
   - `SEC-04` **源码树零字节码与临时目录残留**：检查 `src/`、`tests/`、`configs/`、`docs/` 下不存在残留的 `__pycache__` 目录、`*.pyc`、`*.pyo` 或 `.pytest_cache` 目录。

2. **`conservation` 维度（五阶漏斗数学守恒、引句回查与克制审计）**：
   - `CON-01` **漏斗数学守恒与正交状态校验**：对 `run_dir` 以及传入且在磁盘存在的 `smoke_run_dir` 强类型加载 `CoverageStats`、`EvidenceRecord` 列表与 `CandidatePoolResult`：
     - 逐篇调用 `WorkCoverageBreakdown.validate_conservation()`；
     - 校验 `sum(w.selected_for_fulltext for w in coverage.per_work) == len(evidence_records)`；
     - 校验 `evidence_table.json` 按 `target_work_id` 聚合的 `7` 类引用计数、`positive_impact_count` 与 `coverage_stats.json` 完全一致；
     - 校验 `CandidatePoolResult.funnels` 的 `raw_citation_records`、`deduplicated_total`、`selected_for_fulltext`、`skipped_by_budget` 与 `coverage_stats.json` 一一相等。
   - `CON-02` **原文短引 100% 字面可回查与克制边界核验**：将 `run_dir` 及可选 `smoke_run_dir` 的 `evidence_table.json` 对照对应 `part_a/parsed_citations.json`：
     - 所有 `Unverified_No_FullText` 记录必须满足 `citation_category == Unknown_No_FullText`、`included_in_positive_impact == False` 且 `mentions == []`；
     - 所有属于 `Method_Adoption`、`Method_Extension`、`Positive_Evaluation`、`Resource_Reuse_Only`、`Negative_Or_Limitation` 五类的记录必须至少包含 `1` 条 `MentionItem`；注意 `Verified_FullText` 下的 `Background_Mention` 允许在整篇全文未提取到目标片段时保持空 `mentions`；
     - 证据表中出现的每一条 `MentionItem.verbatim_quote`——例如 `runs/final_raw` 共 `102` 条短引——经连续空白折叠归一化 `" ".join(text.split())` 后，必须在对应 `citing_work_id` 的解析段落集中 **100% 可回查**；
     - 所有非独作 `NotableAuthor` 均满足 `team_phrasing_required == True` 且 `verification_url` 为合法 `http(s)` 地址。
   - `CON-03` **克制审计零错误与扩展评测契约校验**：核验 `audit_report.json` 通过 `AuditReport` 校验、`passed == True` 且 `severity == "error"` 的违规数为 `0`；若 `run_dir` 或其 `part_a/` 子目录中存在 `ecosystem_impact.json`、`human_audit_diff.json`、`ablation_metrics.json`，逐一执行对应契约强校验。

3. **`deliverable` 维度（四大提交材料系统产物齐备与离线自包含）**：
   - `DEL-01` **全链路核心产物齐全非空**：核验 `run_dir` 及传入且存在的 `smoke_run_dir` 包含且非空的 `11` 项标准产物：`part_a/representative_works.json`、`part_a/citing_candidates.json`、`part_a/parsed_citations.json`、`part_a/part_a_traces.jsonl`、`evidence_table.json`、`evidence_table.csv`、`decision_trace.jsonl`、`coverage_stats.json`、`audit_report.json`、`survey_report.md`、`survey_report.html`；校验 `decision_trace.jsonl` 每行均可反序列化为 `DecisionTraceEvent` 且四元组字段非空。
   - `DEL-02` **离线看板自包含与中文排版规范**：核验 `survey_report.html` 无外部网络脚本或样式依赖，即同时满足零 `<script[^>]+src=["']https?://` 与零 `<link[^>]+rel=["']stylesheet["'][^>]+href=["']https?://`；核验仓库核心配置 `configs/wang_rui_mvp.yaml`、`configs/wang_rui_full.yaml`、`configs/chen_lu_smoke.yaml` 与静态会士种子库 `data/fellows_snapshot_seed.json` 均可正常加载。

4. **`reproducibility` 维度（本地缓存完备性与可选零外网重放一致性）**：
   - `REP-01` **本地缓存数据库只读健康检查**：核验 `cache.db_path` 存在且非空，使用只读连接 `sqlite3.connect(f"file:{cache.db_path}?mode=ro", uri=True)` 统计缓存条目总数大于 `0`，确认 `pyproject.toml` 与 `.env.example` 存在且声明完整。
   - `REP-02` **零外网 `--replay-from-cache` 端到端重放校验**：仅在 `verify_replay=True` 时执行实际重放，未开启时记录为跳过说明且置 `passed=True`：
     - 在 `tempfile.TemporaryDirectory()` 临时目录内（函数退出前自动彻底销毁，绝不在工作区残留任何临时目录），构造 `replay_cache = SQLiteCache(db_path=cache.db_path, replay_only=True)` 与 `replay_llm = LLMClient(cache=replay_cache, max_calls=config.api_budget.max_llm_calls)`；
     - 对 `config` 执行离线重放，若 `smoke_config` 与 `smoke_run_dir` 同时存在且 `smoke_run_dir.exists()` 则一并校验 `smoke_config`：先执行 `run_part_a`，若因尚未预热部分缓存而抛出 `CacheMissInReplayError`，须清晰捕获并在 `detail` 中写明缺失的缓存命名空间并将 `REP-02` 置为 `passed=False`，绝不让未捕获异常中断自检报告落盘；重放成功后比对代表作 `work_id` 列表与 `CandidatePoolResult.funnels` 是否与 `run_dir` 完全一致。

#### 2.2 输出文件与纯中文排版规范

1. `out_dir / "release_check_report.json"`：调用 `write_json_model` 序列化 `ReleaseCheckResult`。
2. `out_dir / "release_check_summary.md"`：生成结构清晰的纯中文封版自检摘要报告，包含总体结论、被检运行目录清单、四维检查结果汇总表及逐项明细说明。**务必自检模板文本：绝不在中文术语后用全角或半角括号夹注英文原文，绝不出现浮夸宣传语**。

---

### Task 3：阶段四 Part A 离线单元测试：`tests/part_a/test_stage4_part_a.py`

新建 `tests/part_a/test_stage4_part_a.py`，全部测试基于 `httpx.MockTransport`、内存或临时 `SQLiteCache` 与 `TemporaryDirectory`，确保 **100% 离线零外网运行**且结束后零临时文件残留：

1. **导师非一作代表作姓氏提取与切片召回测试**：
   - 构造陈露老师 *LGESQL* 模拟响应，作者序设为 `Ruisheng Cao, Lu Chen 0002, Zhi Chen, Yanbin Zhao, Su Zhu, Kai Yu`，断言 `run_part_a_m1` 产出的 `RepresentativeWork.first_author_surname == "cao"`；
   - 构造一段不含超链接锚点、仅在正文书写 `"Following Cao et al. (2021), we model line-graph relations..."` 及参考文献列有 `"R.-S. Cao, L. Chen, ... LGESQL ... 2021"` 的网页与文档块，断言 `fulltext_slicer`、`parse_arxiv_html` 与 `parse_pdf` 均能精准切出 `CitationAnchorSlice`，而在旧逻辑默认 `"chen"` 下则会漏切。
2. **OpenAlex `ORCID` 拆分档案合并与王瑞请求序列零变动测试**：
   - 对 `Lu Chen` 模拟 `/authors?search=Lu Chen` 返回 `meta.count = 3126`、含代表作档案 `A5100605099` 及若干同名外校学者，并模拟 `/authors?filter=orcid:0000-0001-8687-4806` 返回 `A5100605093`，断言两个档案同时进入 `resolved_author_ids["openalex"]` 且无关重名进入 `excluded_homonyms`；
   - 对 `Rui Wang` 模拟 `run_part_a_m1`，断言请求日志中**绝对不会发出** `filter=orcid:` 请求，且生成的 `core_method_anchors` 与 `resource_anchors` 与既有基线完全一致。
3. **无手工字典确定性双锚点兜底测试**：
   - 测试未知 `DOI` 的方法型论文如 `LGESQL: Line Graph Enhanced Text-to-SQL Model...` 与数据集型论文如 `WebSRC: A Dataset for Web-Based Structural Reading Comprehension`，在 `use_llm=False` 或大模型返回空字典时，仍能稳定提取出冒号前简称并正确分流方法锚点与资源锚点，且两列表互斥。
4. **`release_checker` 正向全绿与四类故障注入拦截测试**：
   - 基于临时构造的合规运行目录或只读指向 `runs/final_raw`，断言 `run_release_check` 返回 `passed == True` 且 `release_check_summary.md` 零中英括号夹注；
   - 分别注入：① 含 `sk-` / `ghp_` 模拟长令牌文本；② 含宿主私有路径文本；③ `coverage_stats.json` 计数失衡或伪造无法回查的 `verbatim_quote`；④ 缺失 `decision_trace.jsonl` 或 `verify_replay=True` 遇到空缓存 `CacheMissInReplayError`，断言对应 `SEC-*`、`CON-*`、`DEL-*`、`REP-*` 精准翻红并填入 `blocking_failures`。

---

## 3. 验收检查单：推送分支前必核

- [ ] 执行 `git diff --name-only main`，确认**仅修改或新增 `src/citeprobe/part_a/` 与 `tests/part_a/` 下的文件**，零领地越界。
- [ ] 执行 `git status`，确认 `runs/final_raw/`、`runs/mvp_stage1_raw/`、`runs/stage3_preview_raw/`、`.cache/citeprobe_cache.sqlite3` 与 `.env` 未被修改或删除。
- [ ] 运行全仓离线验证与单测且全部通过：
  ```powershell
  $env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe verify-fixtures
  $env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m unittest discover -s tests -v
  ```
- [ ] 验证王瑞老师阶段二冻结缓存在 `M1 -> M2 -> M3` 上 100% 离线重放零退化，测试完立即删除临时输出目录 `runs/tmp_wang_mvp_replay_raw`：
  ```powershell
  $env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe run --config configs/wang_rui_mvp.yaml --part a --run-id tmp_wang_mvp_replay --replay-from-cache
  ```
- [ ] 若具备网络与大模型环境，实跑陈露老师单篇跨学者冒烟 `Part A`，确认 `representative_works.json` 中 `first_author_surname` 为 `"cao"`、`resolved_author_ids.openalex` 收拢陈露老师档案、`parsed_citations.json` 成功切出 `Cao et al.` 引文切片：
  ```powershell
  $env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe run --config configs/chen_lu_smoke.yaml --part a --run-id chen_lu_smoke
  ```
- [ ] 对 `runs/final_raw` 执行封版自检器，确认 `release_check_report.json` 中 `passed` 为 `true` 且 `release_check_summary.md` 零英文括号夹注：
  ```powershell
  $env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONPATH="src"; python -B -m citeprobe check-release --run-dir runs/final_raw --out-dir runs/stage4_release_check_raw
  ```
- [ ] 彻底清理所有临时验证目录、`__pycache__` 与 `.pytest_cache`，推送 `origin feat/stage4-part-a-gpt` 并发起 `PR` 汇报测试结果。
