# 开发与验证

从当前维护分支创建短期分支。修改数据契约前须取得负责人批准，确认下游兼容范围。变更选文、缓存键、切片或分类规则时，在合并请求中注明影响的实验，并附上前后统计和[重放结果](../docs/REPRODUCIBILITY.md)。

## 本地检查

在仓库根目录运行。普通检查使用离线样例，无需真实凭证。

```sh
uv sync --locked --python 3.13
uv run --frozen ruff check src tests
uv run --frozen ruff format --check src tests
uv run --frozen mypy
uv run --frozen python -B -m citeprobe verify-fixtures
uv run --frozen python -B -m unittest discover -s tests
```

Ruff 覆盖源码和测试，mypy 严格检查复现模块。[持续集成](workflows/verify.yml) 在 Windows、macOS 和 Linux 上运行。私有仓库的 `main` 分支还可以手动触发完整重放。

## 提交边界

- 源码库保存配置、固定选文、样例和摘要。运行结果写入 `runs/`，缓存写入 `.cache/`。检查暂存文件，排除个人环境、凭证、数据库、论文正文和生成的报告。
- [联网调查](../docs/ONLINE.md) 使用单独的可写缓存。新增快照需复核解码后的响应和带签名的链接，使用新版本并验证所有受影响的实验。
- 版本更新时同步核对项目元数据、包版本和锁文件。数据版本由实验清单单独指定。
