# CiteProbe

CiteProbe 从学者的身份线索出发，选择代表作，检索引用这些工作的论文，再回到原文判断作者是否使用、扩展或仅提及了相关方法。每条判断都可以沿证据编号回查原文、出处和复核记录。

## 选择使用方式

| 目标 | 入口 | 需要准备 |
| --- | --- | --- |
| 直接查看实验报告 | [下载 v1.0.1 结果包](https://github.com/TorchMar/CiteProbe/releases/download/v1.0.1/CiteProbe-Results-v1.0.1.zip) · [实验结果与证据索引](docs/EXPERIMENTS.md) | 仓库读取权限和浏览器 |
| 重放已冻结的实验 | [离线复现指南](docs/REPRODUCIBILITY.md) | 首次需下载四份授权快照，重放时无需模型密钥 |
| 查看模型输入或让助手复现实验 | [提示词、模型参数与验收要求](docs/PROMPTS.md) | 预览分类提示词只需源码和依赖 |
| 调查新学者 | [联网调查指南](docs/ONLINE.md) | 获准使用的模型服务和检索接口 |
| 理解系统如何判断引用 | [系统架构](docs/ARCHITECTURE.md) · [SparseX 引用 MAD 的案例](docs/CASE_STUDY.md) | 无需安装 |

第一次查看报告时，解压结果包并打开 `wang_rui_auto/survey_report.html`。搜索 `W1-E07`，可以看到系统为何在两次扩读之后确认 SparseX 实际使用了 MAD 框架。

## 安装与本地检查

需要仓库读取权限。推荐使用 Python 3.13 和 [uv](https://docs.astral.sh/uv/)。已有 Python 和 pip 时可用 `python -m pip install uv` 安装 uv。用 Git 克隆，或在 GitHub 选择 `revise_1 → Code → Download ZIP`，解压后进入含 `pyproject.toml` 的目录，从 `uv sync` 开始。

```sh
git clone --branch revise_1 https://github.com/TorchMar/CiteProbe.git
cd CiteProbe
uv sync --locked --python 3.13
uv run --frozen python -B -m citeprobe verify-fixtures
```

看到五项配置、`Golden mvp_mock verified` 和 `Frozen audit seed verified` 即通过。样例检查不调用模型，也不下载论文。加上 `--show-prompt` 可查看模拟引文的分类请求。

### 常用命令

| 目的 | 在仓库根目录执行 |
| --- | --- |
| 查看所有命令和参数 | `uv run --frozen python -B -m citeprobe --help` |
| 首次获取四份授权快照 | 登录 [GitHub CLI](https://cli.github.com/) 后执行 `uv run --frozen python -B -m citeprobe data fetch --all`，也可[用浏览器下载](docs/REPRODUCIBILITY.md) |
| 断网重放六组并校验 | `uv run --offline --frozen python -B -m citeprobe reproduce --all` |
| 联网调查前检查模型服务 | 按[联网指南](docs/ONLINE.md) 配置 `.env` 后执行 `uv run --frozen python -B -m citeprobe check-env` |

项目声明支持 Python 3.11 及以上，持续集成使用 3.13。运行依赖在 [pyproject.toml](pyproject.toml)，精确版本在 [uv.lock](uv.lock)。需要用 pip 时，在已激活的虚拟环境执行 `python -m pip install -r requirements.txt`，随后移除各命令中 `python -B` 之前的 uv 前缀。pip 路径不读取 uv 锁文件。两种方式均使用可编辑安装，请保留源码目录，配置、样例和快照清单从仓库读取。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| [src/citeprobe](src/citeprobe/) | 命令行、数据契约、各处理模块和报告资源 |
| [configs](configs/) | 学者身份、选文范围与请求预算 |
| [data](data/) | 作者荣誉核验种子和历史审计样本 |
| [experiments](experiments/) | 快照清单、预期摘要和两份固定选文输入 |
| [tests](tests/) | 离线回归测试与小型样例 |
| [docs](docs/) | 运行指南、实验说明、架构和更新记录 |

本项目用于 CS4314 自然语言处理课程。受许可限制，含论文正文的快照仅供获授权者使用。

[开发与验证](.github/CONTRIBUTING.md) · [更新记录](docs/CHANGELOG.md)
