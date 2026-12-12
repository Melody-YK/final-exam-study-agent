# Mac 与 RTX 4060 的 Codex 交接

更新于 2026-12-12（北京时间） · 共享分支 `codex/dual-machine-handoff`

**当前任务停在环境评估。** Mac 上的批量导入已暂停。下一步由 4060 端确认硬件和运行环境，拿到实际数据后再选部署方案。恢复真实队列需要用户明确同意。

## 给 4060 端 Codex 的第一条消息

> 请先读 `docs/dual-machine-handoff.md` 和 `docs/parsing.md`。这台是 RTX 4060 笔记本。本轮只读检查操作系统、CPU 架构、内存、可用磁盘、GPU 型号与显存、驱动、Python、uv 和适用的 Linux 环境。核对项目的解析兼容性，给出最小联调方案、阻塞项及需要 Mac 端配合的步骤。安装依赖、下载模型、启动服务和领取真实队列留到后续。报告里省略用户名、设备标识、地址和凭据。

### 首次获取与以后同步

新目录里执行以下命令。默认分支与这次交接的代码版本不同。

```sh
git clone --branch codex/dual-machine-handoff https://github.com/Melody-YK/final-exam-study-agent.git
cd final-exam-study-agent
git status --short --branch
git log -1 --oneline
```

已有仓库时先看 `git status --short --branch`。工作区干净时执行以下步骤。若已有本地修改或分支分叉，先保留本地工作、核对差异，再协调合并。

```sh
git fetch origin
git switch codex/dual-machine-handoff
git pull --ff-only origin codex/dual-machine-handoff
git log -1 --oneline
```

GitHub 同步已推送的代码与文档。两台 Codex 各自保留聊天记录和本机状态。每次换机前，将脱敏结论写到文末，和对应代码一起提交到共享分支，推送后让接手方拉取并核对提交号。两端同时开发时各建分支，先合并再交接，避免覆盖对方工作。

## 上一次停在哪里

- Mac 有 16 GiB 内存。批处理时先后出现两次严重内存压力和持续发热，曾同时运行一个常规 Worker 与两个辅助解析进程。一次抽样中单个 OCR 子进程的驻留内存约 3.7 GiB。此值仅为瞬时观测，未确认两次内存耗尽的唯一原因。
- 五门课共 89 份已导入，含 71 份 PDF、15 份 Markdown 和 3 张照片。3267 页 PDF 中有 130 页提取到的原生文字少于 4 个字符，含空白页和图示，需逐页判断是否需要 OCR。
- 12 月 11 日 23:24 的停机前快照记录了 22 份完整解析，其中优先科目软件工程 16/21。快照中审核通过和活动索引均为 0。停止前可能还有任务完成，恢复时以 Mac 现有库和任务检查点为准。
- 本批次的 Web、API、解析、索引和专用数据库已经停止。Mac 上的 `.local/five-course-import/` 保存本地清单、校验结果和进度快照。现有课程库、原文件与解析产物留在 Mac。另一台电脑克隆后无需重建五门课或重新上传 89 份资料。
- 学习账号调用审核接口返回 403。后续需取得合法管理员会话完成审核，之后才可验证活动索引、带课件引用的问答和出题。计算机切换与账号权限分开处理。
- 上一条开发主线见 [Plan 023 第 9 节](../plans/023-knowledge-graph-ontology-dictionary.md)。上轮六组词条的模型原稿通过 5/6，依据原文修订后的发布定义通过 6/6。此次五门课的问答和练习仍待实测。

## 拟议分工与代码限制

| 位置 | 拟承担的工作 | 先验证什么 |
| --- | --- | --- |
| Mac | Web、API、原件、PostgreSQL、任务调度与审核、索引写入 | 现有课程库和文件可配对读取，轻载运行时的内存基线 |
| 4060 | 单个拉取式 Worker，先验证普通 PDF，再验证照片与扫描页 | 系统兼容性、GPU 实际利用、内存与显存峰值、耗时、页码和文字质量 |
| 可选第二步 | 将 BGE-M3 向量计算移到 4060 | 索引与查询使用一致的模型、维度与预处理，验证笔记本离线时的检索行为 |

1. **任务传输。** [API 任务服务](../services/api/src/study_agent/modules/jobs/service.py)生成租约和输入地址。[Worker 客户端](../services/worker/src/study_worker/poller/client.py)通过接口下载输入并上传产物。保留哈希检查、心跳、逐页检查点及租约过期保护，计算端无需数据库连接或共享整个课程目录。
2. **网络。** [Worker 配置](../services/worker/src/study_worker/config.py)限制 local 模式仅访问回环地址，production 要求 HTTPS 和有效令牌。两机联调可先评估受控的本地端口转发，让 Worker 连接本机回环端点，由通道连接 Mac 的回环 API。先确认双方能建立受信连接。历史临时 API 端口为 8006，实际值以恢复时配置为准。只向计算端单独提供所需的 Worker 配置。
3. **操作系统。** [沙箱](../services/worker/src/study_worker/sandbox.py)依赖 Unix 的 `resource`，且 macOS 跳过地址空间限制。若为 Windows，先检查现有 WSL 2 发行版及其 GPU 可见性。原生 Windows、WSL 2 和这台显卡上的实际运行情况都待验证。
4. **OCR。** [Paddle 探测](../services/worker/profiles/paddle/src/study_worker_paddle/cli.py)目前要求 ARM64 和 Python 3.12，[独立依赖](../services/worker/profiles/paddle/pyproject.toml)锁定了 `paddlepaddle`。x86-64 NVIDIA 环境需适配依赖、平台能力检测和真实推理验证。既有图片和部分缺页任务属于 `ocr-v1`。[MinerU](parsing.md) 使用独立的 `mineru-v1`，只接受 PDF，启用后仍需解决已有 OCR 队列的兼容性。

## 分阶段验收

**第一轮只读。** Windows 可在 PowerShell 中执行以下查询。Linux 可使用 `uname -sm`、`free -h`、`df -h .` 与相同的 GPU 查询。若已安装 WSL，在目标发行版里也核对 GPU 和工具版本。缺失的工具记为待准备。

```powershell
Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, OSArchitecture
Get-CimInstance Win32_ComputerSystem | Select-Object SystemType, TotalPhysicalMemory
Get-PSDrive -PSProvider FileSystem | Select-Object Name, Used, Free
nvidia-smi --query-gpu=name,memory.total,memory.free,driver_version --format=csv
wsl --list --verbose
python --version
uv --version
```

**后续获准联调时**，按以下顺序缩小故障范围。

1. 在隔离测试环境按 [贡献指南](../CONTRIBUTING.md) 准备 Python 3.12 与锁定依赖。先执行下方 Worker 测试，再检查 `study-agent-worker config-check` 和相应的 `ocr-capabilities` 或 `mineru-capabilities`。完整集成测试会清空测试库的表，`TEST_DATABASE_URL` 必须指向专用测试库。

   ```sh
   uv run pytest -q services/worker/tests/test_config.py services/worker/tests/test_worker_client.py services/worker/tests/test_poller.py
   ```

2. 用独立测试队列和自制样本，依次跑普通文字 PDF、含表格或图示的 PDF、照片。每次只跑一个重任务。记录两机内存、GPU 显存、每页耗时和失败页。检查产物页码、文字与图片定位，验证断连重试不会重复发布。能力探测通过后仍需用实际推理确认 GPU 被使用。
3. 若内存压力持续上升、系统明显卡顿或租约反复过期，停止加任务，保存脱敏数据，排查后再继续。确认新 Worker 能处理指定类型时，再按用户决定恢复 Mac 端服务。连接真实队列的 Worker 会自动领任务。
4. 先核对 Mac 现有资料的状态与重试次数，按考序优先补齐软件工程。管理员审核后，确认活动版本并做一道课件问答和一道练习。答案和题目依据都应能回到对应课程、资料版本和原页。记录通过结果，再决定其余批量任务。

## 交接记录

公开仓库仅记录汇总结果。课程原件、私人复习计划、凭据、数据库、模型、逐页文本、运行日志和包含账号的旧交接文档留在本机。详见 [数据与凭据边界](../README.md#数据与凭据边界)。

| 日期与机器 | 已验证 | 待办与接手方 |
| --- | --- | --- |
| 2026-12-12 · Mac | 已核对批次快照和代码限制，真实任务暂停 | 4060 端先回报硬件与环境，Mac 端等待联调决定 |
| 2026-12-12 · Mac | 从 GitHub 回拉 `24a8a7b` 核对文件。Python 测试 1002 项通过，真实模型契约测试跳过 1 项。随后修复词典标题抢焦点的问题，前端 304 项测试、类型检查和构建通过 | 4060 端拉取该分支最新提交，按第一轮只读步骤检查环境。GPU 与双机联调仍待实测 |

后续每轮追加一行，注明所用代码版本、执行过的检查、结果或失败原因、下一步及负责机器。用 `git log -1 --oneline` 核对最新交接提交。
