# 数据库测试协作

Codex 根据历史指标制定测试计划，内网 AI 主动领取任务，在本地执行并回传脱敏统计。两端都通过 HTTPS 访问同一个 GitHub 仓库。无需开入站端口、部署网站或添加 Webhook。

[任务看板](https://github.com/Sakura0001/db-test-relay/issues) · [SQLite 演示记录](https://github.com/Sakura0001/db-test-relay/issues/1) · [首轮正式计划](https://github.com/Sakura0001/db-test-relay/issues/2)

**默认仓库是公开的。** 任何人都能看到计划、执行账号、时间、异常分类和统计值。只发布可公开的合成测试信息。程序按仓库 ID 和名称识别本仓库，其他仓库仍须为私有。只处理所有者创建的任务和配置的执行账号提供的结果，忽略旁观者的 Issue 与评论。

## 用 Codex 技能操作

项目自带 [db-test-relay 技能](skills/db-test-relay/SKILL.md)。在可信的本地项目根目录运行一次安装命令，保留项目目录供技能调用。

```sh
mkdir -p "${CODEX_HOME:-$HOME/.codex}/skills"
ln -s "$PWD/skills/db-test-relay" "${CODEX_HOME:-$HOME/.codex}/skills/db-test-relay"
```

新对话中输入 `$db-test-relay 查看 pilot 进度` 或 `$db-test-relay 为 pilot 推进一轮规划`。只读查询也可直接运行 `python3 relay.py status --run pilot`，不会领取任务或发布评论。

## 启动

支持 macOS、Linux，使用 Python 3.9+ 标准库、GitHub CLI。规划端另需已登录的 Codex CLI，需支持 `codex exec --output-schema --ignore-user-config`。内网端无需安装 Codex。使用前确认允许把下述测试分类和统计值发布到公开 GitHub 并发送给规划模型。

两端在各自的项目目录运行。仓库已初始化，`pilot` 第 1 轮已发布。默认规划和执行共用仓库所有者的 GitHub 用户名。建议内网用仅授权本仓库的 fine-grained token，授予 Issues 读写，通过安全的环境注入方式提供 `GH_TOKEN`。不需要把本机 GitHub 登录文件复制到内网。可通过批准的方式离线拷贝本项目到内网，公开仓库可匿名克隆，更新 Issue 仍需鉴权。

**外网 Mac** 在本项目目录运行以下命令。没有新结果时只查 GitHub，不调用 Codex。

```sh
python3 relay.py plan --run pilot --watch
```

**内网执行端** 先给本地 AI 配好隔离测试库、受限数据库账号、工作目录及网络权限。将下面的路径替换为自己的内网 AI 命令或包装脚本。所有本地命令参数必须放在 `--agent` 后面。

```sh
python3 relay.py work --run pilot --watch --agent /path/to/internal-ai
```

两侧默认每 60 秒检查一次，最多 3 轮，最多调度 8 小时。可在两侧匹配设置 `--rounds 5 --interval 90 --hours 6`，这些参数放在 `--agent` 前。去掉 `--watch` 只处理一次。每组实验只运行一个规划端和一个执行端。本地文件锁只覆盖同一目录，不支持多机抢单。

- 使用其他内网 GitHub 账号时，给该账号必要的仓库权限，并在两端加相同的 `--worker 用户名`。规划端要求个人仓库所有者登录。
- 新实验用新的非敏感标识，如 `--run trial02`。不要使用客户、主机、库表或项目真名。
- 默认不会领取“事务回滚”和“并发更新”场景，任务保持待执行。确认目标是可丢弃测试库后，执行端可在 `--agent` 前加 `--allow-write`。其余场景也应通过数据库权限限制访问。
- 其他个人私有仓库先执行 `python3 relay.py init --repo OWNER/REPO`，后续两端都加同一 `--repo OWNER/REPO`。请使用专用仓库，勿与生产源码混放。

## 内网 AI 命令接口

命令从标准输入读取一条 UTF-8 任务，含[执行提示词](prompts/worker.md)、输出格式和已校验的计划。进程应在前台执行，完成后退出。标准输出只能写一个 JSON 对象，示例如下。

```json
{"signal":"正常","operations":10,"errors":0,"p95_ms":1}
```

- 具体场景与异常类别见 [protocol.py](protocol.py)。`operations` 含失败操作。每秒总操作数上限为 `qps`，不是每个线程单独计算。一个计划最多 4 并发、10 次/秒、120 秒。
- [规划提示词](prompts/planner.md)和执行提示词均要求脱敏。计划与结果都采用精确字段白名单、固定枚举和有界整数，禁止自由文本、重复键、嵌套数据和附加字段。模型不能通过 Issue 下发命令或地址。程序仅把校验后重建的对象发往另一端。
- 原始输出解析失败、超时或命令失败时，只上传固定的“执行失败”和零值，丢弃原文。原始 SQL、日志及错误详情由内网工具单独保留在受控目录。代码不会把标准错误转发到 GitHub。请勿在 Issue 手工粘贴诊断材料，每轮只允许指定执行账号发布一条机器结果评论。
- 中转程序限制任务参数并在计划时长加 60 秒后终止本地命令进程组。具体速率、目标、语句超时、事务清理与合成数据范围必须由本地执行器强制落实。程序会移除子进程环境中的 `GH_*`、`GITHUB_*`，无法隔离同用户的文件、钥匙串或网络。请使用独立受限账号或容器，阻止 AI 直连外网或读取中转凭据。不要给模型配置可访问业务数据的权限。白名单不能识别故意藏在合法数字中的数据。

## 验证

```sh
python3 -m unittest -v
```

离线测试应全部通过。如需在本仓库做端到端验证，使用一个全新的实验编号，下面三步会调用一次 Codex 并在 GitHub 留下一条真实演示记录。

```sh
python3 relay.py plan --run demo02 --rounds 1
python3 relay.py work --run demo02 --rounds 1 --agent python3 demo_agent.py
python3 relay.py plan --run demo02 --rounds 1
```

演示程序仅支持只读基线，使用内存 SQLite 和合成数据，执行最多 10 次读取。预期 Issue 最终标为 `reviewed`，只有一条脱敏评论。不要在正式实验中使用演示程序。

## 暂停、失败与回滚

正常状态按 `pending → running → completed → reviewed` 变化。出现一致性异常、实例异常或执行失败会停止推进。网络读取失败重试一次，写请求不自动重放。到达轮数上限后可在双方同步提高上限，或换新编号。

- 在 GitHub 给任一轮加 `paused` 或关闭 Issue，可暂停后续调度。移除暂停标签或重新打开后按需重启。远程暂停不会立即中断在跑的测试。
- 紧急停止在执行机按 Ctrl+C，或在项目目录执行 `mkdir -p .relay && touch .relay/STOP`。两端分别停止。确认无残留进程、连接和临时对象后，可移除本机 STOP 文件再启动。独立后台任务需由本地执行器负责回收。
- 进程意外退出时若为 `running`，先核对本地日志。确认已有一条有效结果评论时可手动修正为 `completed` 或 `failed`。没有结果时建议暂停旧实验，确认清理后另启新编号。标签切换中断会保留两个状态，核实后只保留正确状态。不自动重放测试。
- 停用项目时停止两端、撤销专用令牌并关闭相关 Issue，保留审计记录。项目不会安装后台服务或修改数据库配置。
