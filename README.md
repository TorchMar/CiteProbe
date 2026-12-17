# CiteProbe

面向 CS4314 自然语言处理课程大作业的**自主学术影响力调研智能体系统**。系统以指定学者的基础身份线索与调查范围为输入，自主完成同名学者消歧、代表作发现与遴选理由阐释、核心方法与配套资源贡献提取、后续施引文献多源检索、高声望学者四级身份核验、引用语境状态机核查以及证据驱动的报告生成。实验层面以本课程授课教师**王瑞老师**为主要研究对象（同时提供四篇固定代表作 `72` 条精查基线与零预设论文自主调研对照），以**陈露老师**为跨学者泛化验证对象；底层大模型主通道接入上海交通大学**致远一号**开放接口。

## 系统定位与设计主张

- **端到端自主学者调研与固定基线双模式对照**：支持仅输入学者姓名、所属机构及 ORCID 或主页等线索，自动检索锁定 DBLP 与 OpenAlex 档案、综合被引规模与署名角色及阶段覆盖度自主遴选代表作、自动读取摘要提取方法与资源双锚点；核心核查与看板渲染流程零学者姓名硬编码、零特定论文词典硬编码，仅通过显式开关 `legacy_frozen_replay` 隔离阶段二历史缓存复现。
- **证据核查**由程序和模型协作完成。程序负责检索、版本合并、统计和报告编号绑定。模型结合原文判断引用性质。系统回查引文所在段落，区分综述转述、基线比较和实际方法使用。身份核验结合 ACL 官方名录、静态快照、Wikidata 和学术主页。仅命中高引指标时不授予会士头衔。
- **可复现与离线演示保障**：所有外部接口与大模型响应默认落盘至本地 `SQLite` 缓存，支持 `--replay-from-cache` 断网重放，每次运行写入独立原始目录 `runs/<run_id>_raw/`。

## 架构数据流

```mermaid
flowchart LR
    CFG["citeprobe survey 或学者配置文件"] --> PA["Part A<br/>M1 消歧与选文 -> M2 施引去重与抽样 -> M3 全文获取与切片"]
    PA -->|"JSON 契约 + CorpusStore"| PB["Part B（GPT 负责）<br/>M4 状态机核查与身份核验 -> M5 闭合统计、克制性审计与交互看板渲染"]
    MOCK["tests/fixtures/mvp_mock/"] -.->|"零等待离线开发"| PB
    PB --> OUT["runs/<run_id>_raw/<br/>证据表 / 覆盖统计 / 决策日志 / 审计报告 / HTML 调研报告"]
```

## 快速开始

### 1. 配置环境与致远一号密钥

本仓库推荐使用 Python 3.11 及以上版本，依赖已在 `pyproject.toml` 与 `requirements.txt` 中声明：

```bash
pip install -r requirements.txt
cp .env.example .env
```

编辑 `.env` 并填入上海交大致远一号 `LLM_API_KEY`（校内网或 SJTU VPN 环境下访问 `https://models.sjtu.edu.cn/api/v1`），随后执行连通性自检：

```bash
# PowerShell
$env:PYTHONPATH="src"; python -m citeprobe check-env

# Bash / macOS / Linux
PYTHONPATH=src python -m citeprobe check-env
```

### 2. 验证契约与黄金模拟数据集

```bash
$env:PYTHONPATH="src"; python -m citeprobe verify-fixtures
$env:PYTHONPATH="src"; python -m unittest discover -s tests -v
```

### 3. 统一自主调研入口与双模式运行命令

提供学者姓名、机构和可靠的身份线索后，可通过 `citeprobe survey` 发起调研。系统从 DBLP 或 OpenAlex 获取发表记录。若同名消歧证据不足，可能需要补充 ORCID、主页或档案标识。自主模式在全候选池内检索方法采用线索，再核验作者指标与原文。详见[主动发现对照实验](docs/ACTIVE_DISCOVERY.md)和[此前的扩样基线](docs/AUTONOMOUS_REVIEW.md)。

```bash
# 一键自主调研：仅提供学者线索与调查范围，自动消歧、自主选文、自动提取贡献并生成报告
$env:PYTHONPATH="src"; python -B -m citeprobe survey --name-zh "陈露" --name-en "Lu Chen" --affiliation "Shanghai Jiao Tong University" --orcid "0000-0001-8687-4806" --homepage "https://coai-sjtu.github.io/" --years 2018-2026 --works 3 --citing-per-work 12

# 基于零预设论文配置的王瑞老师与陈露老师端到端自主调研
$env:PYTHONPATH="src"
$env:LLM_REASON_MODEL="deepseek-chat"
python -B -m citeprobe run --config configs/wang_rui_auto.yaml --cache-db .cache/discovery.sqlite3 --part all --run-id wang_rui_discovery_final
python -B -m citeprobe run --config configs/chen_lu_auto.yaml --cache-db .cache/discovery.sqlite3 --part all --run-id chen_lu_discovery_final

# 双学者自主调研联合封版脱敏、数学守恒、交付物齐备与离线重放自检
python -B -m citeprobe check-release --config configs/wang_rui_auto.yaml --run-dir runs/wang_rui_discovery_final_raw --smoke-config configs/chen_lu_auto.yaml --smoke-run-dir runs/chen_lu_discovery_final_raw --cache-db .cache/discovery.sqlite3 --out-dir runs/discovery_final_release_check_raw --verify-replay --final
```

以上命令使用 PowerShell。再次运行请换用新的运行编号和自检目录，以免覆盖已归档的结果。已具备完整本地缓存时，在两条 `run` 命令末尾加入 `--replay-from-cache` 可断网重放。缓存和运行目录均未入库。自检中的 `--verify-replay` 仅核对选文、检索、抽样和正文切片。分类与报告需单独重放核对。

固定代表作实验使用原模型配置。请在新的 PowerShell 会话中执行以下命令。

```bash
# 仅运行 Part A（学术检索与正文切片）
$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_mvp.yaml --part a

# 仅运行 Part B（基于黄金模拟数据集离线/连 API 独立调试）
$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_mvp.yaml --part b --from-dir tests/fixtures/mvp_mock

# 全链路端到端运行（阶段一单篇 MVP）
$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_mvp.yaml --part all

# 阶段三四篇代表作全链路演示
$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_full.yaml --part all --run-id stage3_full_demo

# 零外网离线缓存完整重放验证（无需 API 或外网）
$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_full.yaml --part all --run-id final_replay --replay-from-cache

# 阶段三 40 样本人工误差审计与三组定量消融对照评测
$env:PYTHONPATH="src"; python -m citeprobe audit-ablation --out-dir runs/stage3_ablation_raw

# 只读复用演示的 Part A 产物，在新报告中展示复核和消融结果
$env:PYTHONPATH="src"; python -m citeprobe run --config configs/wang_rui_full.yaml --part b --from-dir runs/stage3_full_demo_raw/part_a --ablation-dir runs/stage3_ablation_raw --run-id stage3_report

# 阶段四跨学者泛化单篇冒烟运行，验证陈露老师非一作代表作检索与核查
$env:PYTHONPATH="src"; python -m citeprobe run --config configs/chen_lu_smoke.yaml --part all --run-id chen_lu_smoke

# 阶段四只读封版脱敏、数学守恒、交付物齐套与离线重放自检
$env:PYTHONPATH="src"; python -B -m citeprobe check-release --run-dir runs/final_raw --cache-db runs/stage4_verify_889iqs4l/snapshot.sqlite3 --smoke-run-dir runs/chen_lu_smoke_raw --smoke-cache-db .cache/citeprobe_cache.sqlite3 --out-dir runs/stage4_release_check_raw --verify-replay
```

`runs/final_raw/` 和 `runs/mvp_stage1_raw/` 是已冻结基线，CLI 禁止覆盖。可用 `--from-dir runs/final_raw/part_a` 只读复用原始输入。

`--ablation-dir` 适用于 `--part b` 和 `--part all`。CLI 校验两份可用的复核与消融 JSON 的结构和学者英文名，只复制输出目录中尚不存在的文件。旧产物若缺少 `scholar_name_en`，请重新运行 `audit-ablation`。消融指标始终对应冻结的 40 条样本。

## 仓库目录与协作文档导航

| 路径 | 职责说明 |
| :--- | :--- |
| [docs/MASTER_PLAN.md](docs/MASTER_PLAN.md) | 全局开发规划、四阶段推进表、双轨文件领地矩阵与当前阶段直接可复制的启动指令 |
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
