# 本地开发

## 环境

运行 `make sync` 安装锁定依赖，运行 `make compose-up` 启动本地 PostgreSQL/pgvector。

本地 API 和 Web 都只绑定 loopback。任何 production 模式在认证、数据库和 Secret 未配置时必须拒绝启动。

## 格式化

Python 用 Ruff，前端用 Prettier（版本锁定在 `apps/web/package.json`，风格见 `apps/web/.prettierrc`）。`make format` 同时格式化两者，`make format-check` 只检查不写入，并已并入根 `make check`。Prettier 的文件范围由 `apps/web/.prettierignore` 限定：`dist/` 与 `src/api/generated/` 不在范围内，生成类型必须通过 `make generate` 重新生成，禁止手改（见 [CONTRIBUTING.md](../CONTRIBUTING.md)）。

## TDD

每个可测试切片遵循：

1. 写失败测试并保存 RED 输出。
2. 写最小实现达到 GREEN。
3. 重构并运行相关回归。
4. 阶段结束运行根 `make check`。

纯配置、脚手架和文档使用对应解析器、构建或静态检查作为替代验证。

## 私有资料

内部课程资料只能从工作区之外的路径读取，输出写入 `.local/`。生成 fixture 必须是自制或开放许可内容。
