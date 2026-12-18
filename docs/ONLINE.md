# 从空缓存开始一次联网调查

适用于新学者调查和重新采集。要复核已提交的数字，请使用[冻结实验](REPRODUCIBILITY.md)。新调查会访问外部服务，发送学者信息与论文片段给所配模型，并消耗账户额度。下列命令在仓库根目录执行，无需下载 Release 数据。

## 1. 安装与凭证

准备 Git、uv 和 Python 3.13。已下载源码的用户直接从安装依赖开始。仓库为私有时须先获得访问权限。

```sh
git clone https://github.com/TorchMar/CiteProbe.git
cd CiteProbe
uv sync --locked --python 3.13
uv run --frozen citeprobe verify-fixtures
```

PowerShell 用户执行 `if (!(Test-Path .env)) { Copy-Item .env.example .env }`，macOS 或 Linux 用户执行 `test -f .env || cp .env.example .env`。使用文本编辑器填写根目录的 `.env`。现有环境变量优先于文件，升级时请核对旧文件里的两个模型名。

| 变量 | 设置方法 |
|---|---|
| LLM_API_KEY | 联网调用模型必填。使用自己的[致远一号](https://models.sjtu.edu.cn/)账户申请密钥，连接校园网或 SJTU VPN。没有该服务权限时，可使用自己获准使用的 OpenAI 兼容服务 |
| LLM_BASE_URL | 默认 `https://models.sjtu.edu.cn/api/v1`。更换服务时使用对应的 API 根地址、该服务自己的密钥和模型 ID。不要把学校密钥发给其他服务 |
| LLM_FAST_MODEL、LLM_REASON_MODEL | v3 均为 `deepseek-chat`。服务不提供此模型时选用支持聊天与结构化回答的可用模型，并记录变更 |
| OPENALEX_API_KEY | 建议从 [OpenAlex](https://openalex.org/) 账户获取并填写，降低请求受限、候选缺失风险 |
| S2_API_KEY | 可选，可通过 [Semantic Scholar](https://www.semanticscholar.org/product/api) 申请。匿名检索可能限流 |
| GITHUB_TOKEN、HF_TOKEN | 两份自主配置均未启用开源生态调查，留空即可 |

切勿提交或截图展示密钥。运行 `uv run --frozen citeprobe check-env`，检查依赖、缓存写入和服务的模型列表。如果出现模型 ID 警告，先核对账号权限和配置。该检查不验证实际生成权限或各检索源的可用性。

## 2. 选择输入并运行

建议先用小样本验证链路。下面以陈露为例，限定一篇代表作和两条施引候选。换学者时同步修改姓名、机构、ORCID 和年份。

```sh
uv run --frozen citeprobe survey --name-en "Lu Chen" --name-zh "陈露" --affiliation "Shanghai Jiao Tong University" --orcid 0000-0001-8687-4806 --years 2018-2026 --works 1 --citing-per-work 2 --cache-db .cache/pilot.sqlite3
```

完整自主调查可分别运行下面两行。每份配置选择三篇代表作，目标精查共 36 条，实际数量取决于可用资料。每组配置上限为 180 次模型调用和 620 次 HTTP 请求，请确认额度。

```sh
uv run --frozen citeprobe run --config configs/wang_rui_auto.yaml --part all --cache-db .cache/wang_online.sqlite3 --out-root runs/wang_online
uv run --frozen citeprobe run --config configs/chen_lu_auto.yaml --part all --cache-db .cache/chen_online.sqlite3 --out-root runs/chen_online
```

固定选文对照在对应命令末尾追加 `--selection-from experiments/wang_rui/selection.json` 或 `--selection-from experiments/chen_lu/selection.json`。配置中的身份要与选文一致。第一次使用不存在的数据库路径即从空缓存开始。再次运行会复用已有响应，若要独立采集请换新路径，勿写入 `.cache/v1.0.0/`。

## 3. 检查结果

找到终端打印的 Part B 输出目录。打开 `survey_report.html`，用证据编号对照 `evidence_table.json` 和 `decision_trace.jsonl`。核对 `audit_report.json` 中的 passed、`coverage_stats.json` 中的实际覆盖量，以及 `part_a/representative_works.json` 的身份与选文。完成运行不代表检索覆盖完整。

- 401 或 403 时先定位报错服务，检查对应密钥、访问权限与校园网连接。429 时遵守服务配额，等待后复用原开发缓存。
- 结果缺失时检查检索记录和全文可用性。数据库更新、限流、模型差异都可能改变结果。
- 复跑自己的快照时保留相同模型、代码、配置、选文及数据库路径，在原命令后追加 `--replay-from-cache`。缺失响应时先核对输入，勿修改冻结包。
