# CiteProbe

CiteProbe 从学者的身份线索出发，选择代表作，检索引用这些工作的论文，再回到原文判断作者是否使用、扩展或仅提及了相关方法。每条判断都可以沿证据编号回查原文、出处和复核记录。

## 选择使用方式

| 目标 | 入口 | 需要准备 |
| --- | --- | --- |
| 直接查看实验报告 | [下载 v1.0.1 结果包](https://github.com/TorchMar/CiteProbe/releases/download/v1.0.1/CiteProbe-Results-v1.0.1.zip) · [实验结果与证据索引](docs/EXPERIMENTS.md) | 仓库读取权限和浏览器 |
| 重放已冻结的实验 | [离线复现指南](docs/REPRODUCIBILITY.md) | 首次需下载四份授权快照，重放时无需模型密钥 |
| 调查新学者 | [联网调查指南](docs/ONLINE.md) | 获准使用的模型服务和检索接口 |
| 理解系统如何判断引用 | [系统架构](docs/ARCHITECTURE.md) · [SparseX 引用 MAD 的案例](docs/CASE_STUDY.md) | 无需安装 |

第一次查看报告时，解压结果包并打开 `wang_rui_auto/survey_report.html`。搜索 `W1-E07`，可以看到系统为何在两次扩读之后确认 SparseX 实际使用了 MAD 框架。

## 安装与本地检查

使用 Git、uv 和 Python 3.13。以下命令检出当前整理分支并验证配置和样例。已有源码时，在仓库根目录从安装依赖开始。

```sh
git clone --branch revise_1 https://github.com/TorchMar/CiteProbe.git
cd CiteProbe
uv sync --locked --python 3.13
uv run --frozen python -B -m citeprobe verify-fixtures
```

样例检查不需要联网调用模型，也不会下载论文。通过后可按上表选择实验。离线重放与联网采集请使用不同的缓存目录。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| [src/citeprobe](src/citeprobe/) | 命令行、数据契约、各处理模块和报告资源 |
| [configs](configs/) | 学者身份、选文范围与请求预算 |
| [data](data/) | 作者荣誉核验种子和历史审计样本 |
| [experiments](experiments/) | 快照清单、预期摘要和两份固定选文输入 |
| [tests](tests/) | 离线回归测试与小型样例 |
| [docs](docs/) | 运行指南、实验说明、架构和更新记录 |

本项目用于 CS4314 自然语言处理课程。受许可限制，含论文正文的快照仅供获授权的课程成员使用。不要将个人密钥、数据库或运行结果提交到源码库。

[开发与验证](.github/CONTRIBUTING.md) · [更新记录](docs/CHANGELOG.md)
