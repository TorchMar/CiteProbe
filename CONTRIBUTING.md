# 三人协作与开发

从最新 main 新建短期分支，每个提交只处理一类修改。涉及契约、样本或分类规则时，请在 PR 说明影响哪些实验，附上前后统计与验证命令。合并前检查 CI。不要把本机环境、论文缓存、API 响应和私人运行目录加入 Git。

## 本地检查

```sh
uv sync --locked --python 3.13
uv run --frozen ruff check src tests
uv run --frozen ruff format --check src tests
uv run --frozen mypy
uv run --frozen citeprobe verify-fixtures
uv run --frozen python -m unittest discover -s tests
```

Ruff 检查源码和测试。mypy 严格模式当前覆盖复现模块。变更选文、切片、缓存键或核验规则后，还需运行 [离线回归](docs/REPRODUCIBILITY.md)。普通 CI 无需真实数据。在私有仓库 main 手动启动 verification 可执行三平台全量复现。

## 联网开发

请按[联网运行指南](docs/ONLINE.md)配置凭证、试跑小样本和执行完整调查。检查模型选择时同时核对环境变量与现有 .env。不要改写冻结缓存或将个人密钥提交到仓库。
