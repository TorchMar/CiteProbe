# CiteProbe

CS4314 自然语言处理课程项目。系统从学者身份线索出发，选择代表作，检索施引论文，定位引用原文，核查引用类别与作者身份，最后输出带有逐条证据的报告。

## 从这里开始

- **直接查看原始结果**　[下载四组实验输出包](https://github.com/TorchMar/CiteProbe/releases/download/v1.0.1/CiteProbe-Results-v1.0.1.zip)，解压后打开 HTML 看板。[提交材料索引](docs/SUBMISSION.md) · [完整判断案例](docs/CASE_STUDY.md)
- **重新联网调查**　按[联网指南](docs/ONLINE.md)配置个人密钥，选择王瑞、陈露或输入新的学者。两个模型角色默认均为 `deepseek-chat`。无需下载论文缓存。
- **离线核对冻结结果**　按下文安装并下载授权快照，不需要模型服务。

## 三人协作与离线演示

先安装 Git、GitHub CLI、uv 和 Python 3.13。首次获取缓存需要对私有 Release 有读取权限。在新机器上联网执行一次：

```sh
gh auth login
gh repo clone TorchMar/CiteProbe
cd CiteProbe
uv sync --locked --python 3.13
uv run --frozen citeprobe data fetch --all
```

此后在仓库根目录执行一条命令即可断网复现，无需 API Key、VPN 或本地模型。

```sh
uv run --offline --frozen citeprobe reproduce --all
```

每次使用独立的 `runs/replay_*/` 目录。先看终端的六条 `[PASS]`，再打开 `wang_rui_auto_raw/survey_report.html` 或 `chen_lu_auto_raw/survey_report.html` 查看看板。任一校验失败都会以非零状态退出。

| 学者 | v3 自主选文 | v3 固定选文 | 历史实验 |
|---|---:|---:|---|
| 王瑞 | 3 / 36 | 7 / 36 | 四篇代表作、72 条记录 |
| 陈露 | 4 / 36 | 1 / 36 | 冒烟测试，止于全文切片 |

分子为采用或扩展方法的记录数。四组按不同规则定向抽样，存在重叠，不宜合并估算总体采用率。方法使用也不能直接归为某位作者个人的评价。

## 操作指南

- [复现与故障排查](docs/REPRODUCIBILITY.md) · [数据包与权限](docs/DATA.md) · [实验口径](docs/EXPERIMENTS.md)
- [系统架构](docs/ARCHITECTURE.md) · [协作、测试与联网开发](CONTRIBUTING.md) · [更新记录](CHANGELOG.md)
- [主动发现实验原始记录](docs/ACTIVE_DISCOVERY.md) · [历史文档](docs/archive/)

仓库仅限课程组内部使用。私有 Release 包含经授权共享的论文缓存，请勿转发或公开。
