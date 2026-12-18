# CiteProbe

> 2026 年 12 月 18 日更新。最新五组实验见[主动发现复核](docs/ACTIVE_DISCOVERY.md)，本机逐条记录为 `runs/v3_final/review.md`。旧自主结果仅供历史对照。40 条人工样本和消融指标仅适用于冻结基线，不能用于评价本轮分类。

面向 CS4314 自然语言处理课程大作业的**自主学术影响力调研智能体系统**。系统以指定学者的基础身份线索与调查范围为输入，自主完成同名学者消歧、代表作发现与遴选理由阐释、核心方法与配套资源贡献提取、后续施引文献多源检索、高声望学者四级身份核验、引用语境状态机核查以及证据驱动的报告生成。实验层面以本课程授课教师**王瑞老师**为主要研究对象（同时提供四篇固定代表作 `72` 条精查基线与零预设论文自主调研对照），以**陈露老师**为跨学者泛化验证对象；底层大模型主通道接入上海交通大学**致远一号**开放接口。

## 系统定位与设计主张

- **端到端自主学者调研与固定基线双模式对照**：支持仅输入学者姓名、所属机构及 ORCID 或主页等线索，自动检索锁定 DBLP 与 OpenAlex 档案、综合被引规模与署名角色及阶段覆盖度自主遴选代表作、自动读取摘要提取方法与资源双锚点；核心核查与看板渲染流程零学者姓名硬编码、零特定论文词典硬编码，仅通过显式开关 `legacy_frozen_replay` 隔离阶段二历史缓存复现。
- **证据核查**由程序和模型协作完成。程序负责检索、版本合并、统计和报告编号绑定。模型结合原文判断引用性质。系统回查引文所在段落，区分综述转述、基线比较和实际方法使用。身份核验结合 ACL 官方名录、静态快照、Wikidata 和学术主页。仅命中高引指标时不授予会士头衔。
- **可复现与离线演示保障**：所有外部接口与大模型响应默认落盘至本地 `SQLite` 缓存，支持 `--replay-from-cache` 断网重放，每次运行写入独立原始目录 `runs/<run_id>_raw/`。

## 架构数据流

```mermaid
flowchart LR
    CFG["citeprobe survey 或学者配置文件"] --> PA["Part A<br/>M1 消歧与选文 -> M2 施引去重与抽样 -> M3 全文获取与切片"]
    PA -->|"JSON 契约 + CorpusStore"| PB["Part B<br/>M4 状态机核查与身份核验 -> M5 闭合统计、克制性审计与交互看板渲染"]
    MOCK["tests/fixtures/mvp_mock/"] -.->|"零等待离线开发"| PB
    PB --> OUT["runs/<run_id>_raw/<br/>证据表 / 覆盖统计 / 决策日志 / 审计报告 / HTML 调研报告"]
```

## 快速开始

在含 `pyproject.toml` 的仓库根目录打开 PowerShell，使用 Python 3.11 或更高版本。新克隆可直接执行第 1 节，再按第 2 节联网生成自己的结果。已有 v3 缓存时可从第 1 节跳到第 3 节。Git 仓库不包含 `.env`、缓存、原始论文或实验输出。

### 1. 安装依赖与离线自检

```powershell
python -m pip install -r requirements.txt
$env:PYTHONPATH = "src"
python -B -X utf8 -m citeprobe verify-fixtures
python -B -X utf8 -m unittest discover -s tests
```

`verify-fixtures` 检查配置、数据契约和模拟样例。要生成真实调研报告，请运行下面的 `run` 或 `survey`。

### 2. 首次联网运行

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

在本地 `.env` 填写 `LLM_API_KEY`，连接校园网或 SJTU VPN。以下命令使用致远一号接口，两个模型变量均设为 `deepseek-chat`，与 v3 一致。`check-env` 会访问模型接口。联网调查会消耗模型额度，并将响应写入独立的本地缓存。

```powershell
$env:PYTHONPATH = "src"
$env:LLM_FAST_MODEL = "deepseek-chat"
$env:LLM_REASON_MODEL = "deepseek-chat"
python -B -X utf8 -m citeprobe check-env
if ($LASTEXITCODE -ne 0) { throw "请先检查模型配置与网络" }
$id = "wang_rui_auto_$(Get-Date -Format yyyyMMdd_HHmmss)"
python -B -X utf8 -m citeprobe run --config configs/wang_rui_auto.yaml --part all --cache-db .cache/discovery_local.sqlite3 --run-id $id
```

换用 `configs/chen_lu_auto.yaml` 时也请改用新的运行编号。两份自主配置均未预设论文。`max_citing_per_work` 是自主模式计算总预算的基数。选出 3 篇、基数为 12 时最多精查 36 对，系统根据可读论文中的方法使用线索分配名额。王瑞 v3 自主组实际分配为 11、7、18。

也可以直接输入学者信息。`survey` 会额外保存 `survey_input_config.yaml`，供后续用 `run --config` 重放。

```powershell
python -B -X utf8 -m citeprobe survey --name-zh "林洲汉" --name-en "Zhouhan Lin" --affiliation "Shanghai Jiao Tong University" --years 2017-2026 --works 3 --citing-per-work 6 --cache-db .cache/discovery_local.sqlite3
```

### 3. 离线重放与验收

以下命令只需要王瑞自主组配置和完整的 `.cache/discovery_v3.sqlite3`。若要重放第 2 节自己的联网结果，请改用 `.cache/discovery_local.sqlite3`，保持输入、模型和代码版本与生成缓存时一致。缓存未命中时先核对这些条件，缺少响应需另行联网采集。请勿用联网命令更新归档快照。

```powershell
$env:PYTHONPATH = "src"
$env:LLM_FAST_MODEL = "deepseek-chat"
$env:LLM_REASON_MODEL = "deepseek-chat"
$id = "wang_rui_replay_$(Get-Date -Format yyyyMMdd_HHmmss)"
if (-not (Test-Path .cache/discovery_v3.sqlite3)) { throw "缺少 v3 缓存，请参照第 2 节" }
python -B -X utf8 -m citeprobe run --config configs/wang_rui_auto.yaml --part all --cache-db .cache/discovery_v3.sqlite3 --replay-from-cache --run-id $id
if ($LASTEXITCODE -ne 0) { throw "离线重放失败" }
Get-FileHash "runs/${id}_raw/evidence_table.json"
```

打开 `runs/<运行编号>_raw/survey_report.html` 查看报告。按证据编号查 `evidence_table.json`，用 `linked_trace_ids` 关联 `decision_trace.jsonl`，按施引论文编号和段落号回查 `part_a/parsed_citations.json`。覆盖情况与审计结果分别见 `coverage_stats.json` 和 `audit_report.json`。

王瑞 v3 自主组应有 36 条记录、34 篇全文、66 条引句、1 条采用和 2 条扩展。若保留了原始目录，可将上述哈希与 `runs/v3_final/wang_rui_auto_v3_raw/evidence_table.json` 比较。重放会重现采集时的分页截断、连接失败和 404 提示。重新联网时检索结果可能变化。

[五组复跑与封版检查](docs/ACTIVE_DISCOVERY.md#五组复跑命令)列出固定三篇对照、两组自主调研及林洲汉组的输入和 `check-release` 命令。证据编号仅在各组内有效。固定三篇组使用 `--selection-from` 锁定选文，仍重新执行施引检索和核查。

### 4. 历史四篇基线与分阶段调试

以下命令独立于 v3。请在新的 PowerShell 会话中执行，按需选择命令，每次使用新的运行编号和检查目录。

```powershell
# 仅运行 Part A（学术检索与正文切片）
$env:PYTHONPATH="src"; python -B -X utf8 -m citeprobe run --config configs/wang_rui_mvp.yaml --part a

# 仅运行 Part B（基于黄金模拟数据集离线/连 API 独立调试）
$env:PYTHONPATH="src"; python -B -X utf8 -m citeprobe run --config configs/wang_rui_mvp.yaml --part b --from-dir tests/fixtures/mvp_mock

# 全链路端到端运行（阶段一单篇 MVP）
$env:PYTHONPATH="src"; python -B -X utf8 -m citeprobe run --config configs/wang_rui_mvp.yaml --part all

# 阶段三四篇代表作全链路演示
$env:PYTHONPATH="src"; python -B -X utf8 -m citeprobe run --config configs/wang_rui_full.yaml --part all --run-id stage3_full_demo

# 王瑞历史冻结快照。默认缓存中的 W1-C09 已换版。
$env:LLM_REASON_MODEL="deepseek-reasoner"
$snapshot="runs/stage4_verify_889iqs4l/snapshot.sqlite3"
python -B -m citeprobe run --config configs/wang_rui_full.yaml --part all --run-id final_replay --cache-db $snapshot --replay-from-cache

# 使用归档的 40 条复核与消融指标离线生成报告
python -B -m citeprobe run --config configs/wang_rui_full.yaml --part b --from-dir runs/final_raw/part_a --ablation-dir runs/stage3_preview_raw --cache-db $snapshot --replay-from-cache --run-id stage3_report

# 以下两项重新计算需要联网并调用模型。请使用独立缓存和新输出路径。
# python -B -m citeprobe audit-ablation --cache-db .cache/ablation_local.sqlite3 --out-dir runs/stage3_ablation_local_raw
# python -B -m citeprobe run --config configs/chen_lu_smoke.yaml --part all --cache-db .cache/chen_local.sqlite3 --run-id chen_smoke_local

# 阶段四只读封版脱敏、数学守恒、交付物齐套与离线重放自检
$env:PYTHONPATH="src"; python -B -m citeprobe check-release --run-dir runs/final_raw --cache-db runs/stage4_verify_889iqs4l/snapshot.sqlite3 --smoke-run-dir runs/chen_lu_smoke_raw --smoke-cache-db .cache/citeprobe_cache.sqlite3 --out-dir runs/stage4_release_check_raw --verify-replay
```

`runs/final_raw/` 和 `runs/mvp_stage1_raw/` 是已冻结基线，CLI 禁止覆盖。可用 `--from-dir runs/final_raw/part_a` 只读复用原始输入。历史陈露冒烟组缺少现行分类提示词的响应，消融实验缺少直接问答响应。离线查看请使用 `runs/chen_lu_smoke_raw/` 和 `runs/stage3_preview_raw/ablation_summary.md`。复用归档指标不等于重算消融。

`--ablation-dir` 适用于 `--part b` 和 `--part all`。CLI 校验两份可用的复核与消融 JSON 的结构和学者英文名，只复制输出目录中尚不存在的文件。旧产物若缺少 `scholar_name_en`，请重新运行 `audit-ablation`。消融指标始终对应冻结的 40 条样本。

## 仓库目录与协作文档导航

| 路径 | 职责说明 |
| :--- | :--- |
| [docs/MASTER_PLAN.md](docs/MASTER_PLAN.md) | 历史开发规划与分阶段验收要求 |
| [docs/LAB_STAGE4_PART_A_GPT.md](docs/LAB_STAGE4_PART_A_GPT.md) | 阶段四交给 GPT-A 的 Part A 实验指导书，涵盖跨学者一作姓氏泛化、同名学者消歧增强与只读封版自检器 |
| [docs/LAB_STAGE4_PART_B_GPT.md](docs/LAB_STAGE4_PART_B_GPT.md) | 阶段四交给 GPT-B 的 Part B 实验指导书，涵盖跨学者引句归属、合著会士独立性审计、出版级打印样式与答辩四问走查卡 |
| [docs/STAGE4_REPORT_AND_DEFENSE_GUIDE.md](docs/STAGE4_REPORT_AND_DEFENSE_GUIDE.md) | 阶段四课程设计报告七章真值对账账本、课堂汇报答辩四问标准脚本与封版四件套清单 |
| [docs/LAB_STAGE3_PART_A_GPT.md](docs/LAB_STAGE3_PART_A_GPT.md) | 阶段三 Part A 实验指导书，已完成归档 |
| [docs/LAB_STAGE3_PART_B_GPT.md](docs/LAB_STAGE3_PART_B_GPT.md) | 阶段三 Part B 实验指导书，已完成归档 |
| [docs/LAB_STAGE2_PART_A_GPT.md](docs/LAB_STAGE2_PART_A_GPT.md) | 阶段二 Part A 调优与四篇全量指导书，已完成归档 |
| [docs/LAB_STAGE2_PART_B_DEEPSEEK.md](docs/LAB_STAGE2_PART_B_DEEPSEEK.md) | 阶段二 Part B 调优与四篇全量指导书，已完成归档 |
| [docs/LAB_PART_A_GPT.md](docs/LAB_PART_A_GPT.md) | 阶段一 Part A 实验指导书（已完成归档） |
| [docs/LAB_PART_B_DEEPSEEK.md](docs/LAB_PART_B_DEEPSEEK.md) | 阶段一 Part B 实验指导书（已完成归档） |
| `src/citeprobe/contracts.py` | 已冻结的 Pydantic v2 全链路数据契约与硬约束校验器 |
| `src/citeprobe/infra/` | 共享底座：`SQLiteCache`、`LLMClient` 与 `CorpusStore` |
| `src/citeprobe/part_a/` | Part A 独占实现目录，由 GPT-A 维护 |
| `src/citeprobe/part_b/` | Part B 独占实现目录，阶段三起由 GPT-B 维护 |
| `tests/fixtures/mvp_mock/` | 围绕王瑞老师 ACL 2023 代表作构造的 6 篇全场景黄金模拟测试集与生态模拟夹具 |
| `data/fellows_snapshot_seed.json` | 可审计高声望学者种子快照库 |
| `data/final_raw_audit_sample_40.json` | 从 `runs/final_raw/` 只读抽样冻结的 40 条分层人工审计与消融评测基准种子 |
