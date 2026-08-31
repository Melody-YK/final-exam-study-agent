# 贡献指南

本仓库是期末复习智能体（本地课程上传、解析、索引、检索、问答、笔记）的 monorepo。包含 Python 服务（`services/`、`packages/contracts`）与前端工作区（`apps/web`，npm workspace）。

## 环境要求

- Python 3.12（由 `uv` 管理，见 `pyproject.toml` 与 `uv.lock`）
- Node.js 24+（由根 `package.json` 的 `engines` 声明，依赖见 `package-lock.json`）
- [uv](https://docs.astral.sh/uv/)（Python 依赖与虚拟环境）
- Docker Desktop / Docker Compose（本地 PostgreSQL + pgvector，见 `infra/compose/compose.yml`）
- Poppler `pdftotext`（建议安装，用于低内存修复部分 PDF 的损坏中文文字层）

## 首次安装

```bash
make sync
```

`make sync` 等价于 `uv sync --all-packages` 加 `npm install`，安装全部锁定依赖。前端依赖锁定在根 `package-lock.json`，安装必须使用锁文件以保证可复现。

## 本地运行

```bash
make compose-up   # 启动本地 PostgreSQL/pgvector
make api          # 启动本地 API（默认 http://127.0.0.1:8000）
make web          # 启动本地 Web（默认 http://127.0.0.1:5173）
```

本地 API 与 Web 只绑定 loopback；任何 production 模式在认证、数据库与 Secret 未配置时必须拒绝启动。

## 验证

提交前至少运行根 `make check`，它依次执行工作区检查（`scripts/check_workspace.sh`）、`format-check`、`lint`、`typecheck`、`test` 与 `build`。

也可按需运行单项检查：

```bash
make format-check   # ruff format --check + 前端 Prettier 检查
make lint           # ruff check + 前端 ESLint
make typecheck      # mypy + 前端 tsc
make test           # pytest（覆盖率不低于 80%）+ 前端 vitest
make build          # 前端构建
make security       # 安全扫描（scripts/security_check.sh）
make check-all      # 生成实现清单/证据（CHECK_ALL_QUICK=1 可快速运行）
```

测试遵循 TDD：先写失败测试并保存 RED 输出，再做最小实现到 GREEN，阶段结束运行根 `make check`（详见 `docs/development.md`）。

## 代码风格

- Python：Ruff（`ruff format` / `ruff check`），配置见 `pyproject.toml`。
- 前端：Prettier，版本固定在 `apps/web/package.json`（`devDependencies.prettier`），风格由 `apps/web/.prettierrc`（单引号、无分号、printWidth 120）决定，通过 `npm run format-check --workspace @study-agent/web` 检查。Prettier 的文件范围由 `apps/web/.prettierignore` 显式限定，`dist/` 构建产物与 `src/api/generated/` 生成类型不在格式化范围内。
- 提交前运行 `git diff --check`，确保没有空白错误。

## Generated 文件策略

OpenAPI schema（`packages/contracts/openapi/openapi.json`）与前端生成的类型（`apps/web/src/api/generated/schema.ts`）都是 generated 产物：必须通过 `make generate`（等价于 `npm run generate:api`）重新生成，禁止手改，也禁止用 Prettier 之类工具就地改写。改接口契约请先改 Python 侧定义再重新生成。

## 本地数据与凭据边界

- 内部课程资料不得复制进仓库、CI 或公开 Demo；私有资料只能从工作区之外的路径读取，输出写入 `.local/`（已 gitignore）。
- `.env.example` 只包含非敏感契约；真实 Key 只通过运行时环境/Secret 注入，不得写入仓库。
- 运行时不提供假模型；Provider 未配置时，问答和新笔记生成明确不可用。
- 已经在聊天或日志中暴露的凭据必须先撤销轮换，禁止继续使用。
- `scripts/check_private_data.py` 会校验私有路径、常见凭据形态、公开 fixture 哈希、许可、重复内容、悬空 Evidence ID 与答案污染，`make check` 会自动运行。
