# CiteProbe

面向 CS4314 自然语言处理课程大作业的学者正向学术影响力核查智能体系统，主目标学者锁定上海交通大学计算机科学与工程系**王瑞老师**，底层大模型主通道接入上海交通大学**致远一号**开放接口。

## 系统定位与设计主张

- **确定性数据层与智能体决策层分离**：学术检索、版本合并、限流重试、本地缓存与数学统计完全由确定性 Python 代码负责；智能体聚焦同名消歧、正文扩读、受阻回退、会士身份核验、方法与资源纠偏及缺料止损六类动态决策。
- **双轨并行与零冲突协作**：核心数据契约 `src/citeprobe/contracts.py` 与基础设施 `src/citeprobe/infra/` 已提前冻结；系统切分为 **Part A** 与 **Part B** 两个独立代码领地，依靠 `CorpusStore` 与黄金模拟数据集实现零等待并行开发。
- **可复现与离线演示保障**：所有外部接口与大模型响应默认落盘至本地 `SQLite` 缓存，支持 `--replay-from-cache` 断网重放，每次运行冻结写入不可变原始目录 `runs/<run_id>_raw/`。

## 架构数据流

```mermaid
flowchart LR
    CFG["configs/wang_rui_mvp.yaml"] --> PA["Part A（GPT 负责）<br/>M1 消歧建档 -> M2 正向施引归一 -> M3 四级全文切片"]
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

### 3. 分段与端到端运行命令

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
$env:PYTHONPATH="src"; python -m citeprobe check-release --run-dir runs/final_raw --smoke-run-dir runs/chen_lu_smoke_raw --out-dir runs/stage4_release_check_raw --verify-replay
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
