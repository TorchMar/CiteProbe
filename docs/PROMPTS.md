# 复现提示词与模型输入

## 让编程助手复现六组实验

在源码根目录打开编程助手，复制下面这段提示词。首次安装和下载数据需要网络，已备好依赖和快照时可直接从离线检查开始。

```text
请复现当前 CiteProbe 源码对应的六组冻结实验。先读 README.md、
docs/REPRODUCIBILITY.md 和 experiments/manifest.json。记录代码版本、
Python 和 uv 版本，不改源码、锁文件、清单或快照，不读取或打印密钥。

1. 若依赖尚未准备好，执行 uv sync --locked --python 3.13。
2. 执行 uv run --offline --frozen python -B -m citeprobe verify-fixtures，
   再执行 uv run --offline --frozen python -B -m citeprobe data verify。
   若缺少授权快照，说明缺失项和下载办法，停止重放。不要改用联网调查。
3. 四份快照通过后，执行 uv run --offline --frozen python -B -m citeprobe reproduce --all。
   不调用在线模型，不运行 survey 或 audit-ablation。
4. 记录退出码和本次 Output 路径，逐组列出 PASS 或首个报错。
   对照 manifest 的 methods 核对五组方法采用与扩展之和，
   核对各组 audit_report.json 的 passed。陈露历史组仅检查 Part A。
5. 给出王瑞自主组 HTML 和证据表路径，说明 W1-E07 的判断和证据来源。
   只总结证据，不复制论文全文或数据库。未运行的检查标为未验证。
```

五组预期总数分别为王瑞自主 3、固定 7、历史 9，陈露自主 4、固定 1。第六组 `chen_lu_old` 预期显示 `historical retrieval only`。详见[实验口径和覆盖限制](EXPERIMENTS.md)。

## 查看实际分类提示词

下列命令使用仓库自带的模拟论文对 `W1-C01`，无需密钥或快照。

```sh
uv run --offline --frozen python -B -m citeprobe verify-fixtures --show-prompt
```

最后一行是可复制的 JSON 消息数组。第一条 `system` 定义分类边界和引句要求，第二条 `user` 的 `content` 包含目标作品、方法与资源锚点、施引论文、带段落编号的切片和输出字段。示例采用现行初判模板，输入来自 [mvp_mock](../tests/fixtures/mvp_mock/)，不代表某条真实实验记录。命令只构造消息，不发送请求。

## 各阶段如何生成提示词

| 阶段 | 输入与输出 | 提示词所在函数 | 模型角色 / 温度 |
| --- | --- | --- | --- |
| 提取贡献 | 标题与摘要 → 方法、资源锚点和中文贡献摘要 | [`_extract_contribution_and_anchors`](../src/citeprobe/discovery/scholar_profiler.py) | fast / 0 |
| 引用初判与扩读 | 初始切片或扩读段落 → 类别、歧义标记、原文引句和段落号 | [`_build_classify_messages`](../src/citeprobe/verification/verification_agent.py) | 初判 fast，扩读 reason / 0.1 |
| 方法与资源复核 | 初判和相关段落 → 是否采用方法、是否仅复用资源、证据 | [`_llm_boundary_check`](../src/citeprobe/verification/verification_agent.py) | reason / 0.1 |
| 历史报告生成与修订 | 证据卡与统计 → Markdown 小节，报告与违规清单 → 修订稿 | [`_llm_report_section`、`_revise_report`](../src/citeprobe/reporting/auditor_and_reporter.py) | reason / 0.1 |
| 单独消融对照 | 题名、年份、会议和 DOI → 模型直接列出的施引论文 | [`_direct_answers`](../src/citeprobe/evaluation/ablation_benchmark.py) | fast / 0 |

v3 两个角色均用 `deepseek-chat`，历史组的 reason 角色指定 `deepseek-reasoner`。上述调用的实际 `max_tokens` 为 fast 2048、reason 8192。扩读和边界复核按条件触发。四组 v3 报告使用确定性模板，固定选文通过 `--selection-from` 传入。旧版配置的 `pinned_works` 和 `legacy_frozen_replay` 会影响报告路径及提示词格式。六组重放不含消融实验。

[模型客户端](../src/citeprobe/infra/llm.py) 按服务地址、模型 ID、完整消息、温度与实际 token 上限计算缓存键。消息中的空格、字段顺序或段落编号变化都可能造成缓存未命中。复核原始结果请使用[冻结重放](REPRODUCIBILITY.md)。在[联网调查](ONLINE.md)中单独试验新提示词时，使用新的缓存路径并记录版本。
