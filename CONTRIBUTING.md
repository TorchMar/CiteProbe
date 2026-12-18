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

复制 .env.example 为 .env，按模板配置个人密钥和模型。下列命令会访问外部服务并消耗模型额度，请单独使用开发数据库。

```sh
uv run citeprobe check-env
uv run citeprobe run --config configs/wang_rui_auto.yaml --part all --cache-db .cache/local.sqlite3
```

通过 `uv run citeprobe survey --help` 查看新学者输入。配置与锁文件一同提交，禁止在旧版冻结缓存中追加新请求。
