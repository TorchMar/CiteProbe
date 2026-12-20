# 离线复现

按 [README](../README.md) 安装依赖。代码和报告使用 v1.0.1，数据包仍固定在 [v1.0.0](https://github.com/TorchMar/CiteProbe/releases/tag/v1.0.0)。[实验清单](../experiments/manifest.json) 记录输入配置、固定选文、模型、数据库和预期输出的摘要。首次下载需要私有仓库的读取权限。重放无需 API 密钥、VPN 或本地模型。

## 准备数据

在仓库根目录执行以下命令。GitHub CLI 已登录时可以跳过登录。

```sh
gh auth login
uv run --frozen python -B -m citeprobe data fetch --all
uv run --offline --frozen python -B -m citeprobe data verify
```

下载器会跳过已验证的文件。在临时目录校验压缩包、解压数据库并验证文件大小和 SHA-256 后，才会替换 `.cache/v1.0.0/` 中的对应文件。

| 快照 | 缓存行数 | 实验 | 验证范围 |
| --- | ---: | --- | --- |
| `wang_rui_v3` | 551 | 王瑞自主、固定 | 选文至报告 |
| `chen_lu_v3` | 479 | 陈露自主、固定 | 选文至报告 |
| `wang_rui_old` | 408 | 王瑞四篇历史基线 | 选文至报告，含开源生态 |
| `chen_lu_old` | 44 | 陈露单篇历史样例 | 选文至正文切片 |

## 断网重放

```sh
uv run --offline --frozen python -B -m citeprobe reproduce --all
```

终端会打印 `runs/replay_*/` 下本次输出的路径。预期看到六条 `[PASS]`，并以状态码 0 退出。查看王瑞自主组时，打开该目录下的 `wang_rui_auto_raw/survey_report.html`。陈露历史样例只生成 `part_a/` 目录。

只需要一位学者时，将下载和重放命令中的 `--all` 换成 `--scholar wang_rui` 或 `--scholar chen_lu`。可用 `uv run --offline --frozen python -B -m citeprobe doctor --scholar wang_rui` 检查已安装的快照。

## 校验范围

每组在独立 Python 进程中运行，使用只读缓存，隔离本地环境文件并阻止网络解析与连接。代表作、候选、正文和证据表按清单逐项校验，比较前按键排序。生态指标略去生成时间。完整报告组还核对方法采用和扩展的总数以及审计结果。HTML 可能包含日期和路径，因此不逐字节比较整份页面。

快照按实验实际读取的缓存键提取，含论文正文、网页、元数据和模型响应。仅限获授权的课程成员使用。新增快照需要单独版本和权限复核，切勿向冻结库追加联网请求或公开分发原始数据。

## 常见问题

| 现象 | 处理方式 |
| --- | --- |
| 下载提示 404 或权限不足 | 执行 `gh auth status`，确认当前账号能查看私有发布页。浏览器和命令行的登录状态相互独立。 |
| 缺包或摘要不符 | 联网重跑上面的下载命令，保留清单和冻结库原样。 |
| uv 离线找不到依赖 | 在同一目录联网重跑 `uv sync --locked --python 3.13`。 |
| 日志出现 404、429 或超时 | 历史请求失败也会被重放。查看具体案例的校验结果和进程退出码。 |
| `Regression` 或 `CacheMiss` | 核对源码版本、输入文件和快照摘要，保留报错的案例名、文件名或命名空间。 |
| Windows 控制台乱码 | 在 PowerShell 中设置 `$env:PYTHONUTF8="1"` 后重试。 |
