# Hop 使用文档

[English](usage.md) · [简体中文](usage.zh-CN.md) · 返回 [README](../README.zh-CN.md)

本文以本仓库当前代码（v0.1，pre-alpha）为准。尚未实现的部分标注为**计划中**，其行为仍可能调整。

## 目录

- [安装](#安装) · [基本概念](#基本概念) · [命令](#命令) · [典型流程](#典型流程)
- [环境变量](#环境变量) · [配置文件](#配置文件)
- [退出码](#退出码) · [交接包格式](#交接包格式) · [排错](#排错)

## 安装

要求：Python ≥ 3.10、`git`，无运行时依赖。Hop **尚未发布到 PyPI**（TODO：发布后更新），请从克隆的仓库安装：

```bash
git clone https://github.com/CY19981022/hop && cd hop       # TODO：确认公开仓库地址

# pipx（隔离环境，hop 进入 PATH）
pipx install .                    # 之后 git pull 更新：pipx install --force .

# uv tool（同理）
uv tool install .                 # 之后 git pull 更新：uv tool install --force .

# 开发安装（pytest、ruff、jsonschema），见 CONTRIBUTING.md
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
```

验证：`hop --version`，然后 `hop doctor`。

## 基本概念

- **源 agent**（`--from`）：你要读取其会话的 agent（Claude Code、Codex CLI、Gemini CLI、OpenCode）。
- **目标 agent**（`--to`）：接手工作的 agent。
- **交接包**：`<repo>/.hop/pack-<精确到微秒的 UTC 时间戳>.md`（给下一个 agent 读）和 `.json`（给工具用，
  schema 见 [`schemas/handoff-pack.schema.json`](../schemas/handoff-pack.schema.json)）。
  `.hop/` 内含内容为 `*` 的 `.gitignore`，不会被误提交。
- **仅仓库交接包**（`--no-session`）：只由 git 构建，**现在即可用**。
- **会话交接包**（`--from <agent>`）：额外读取 agent 自己的会话日志（目标、下一步、决策、失败的尝试、测试、文件、额度事件）。
  四个 agent 都可用。
- Hop 不会写入 agent 的会话存储，也不会伪造可恢复的会话；目标 agent 得到的是一个**新**会话，首条提示让它先读交接包。

所有 `--from` / `--to` / `--agent` 参数接受的 agent 名：`claude`、`codex`、`gemini`、`opencode`。

## 命令

全局：`hop --version`、`hop --help`、`hop <command> --help`。不带子命令运行 `hop` 会打印帮助。

### `hop pack`

生成交接包。

```
hop pack [--cwd DIR] [--from AGENT [--session ID] [--force] | --no-session] [--to AGENT]
         [--out DIR] [--format md|json|both] [--stdout] [--no-redact]
         [--rerun-tests [CMD]] [--rerun-timeout SEC] [--max-tokens N]
```

| 参数 | 含义 |
|---|---|
| `--cwd DIR` | 要打包的仓库/工作区（默认当前目录） |
| `--from AGENT` | 读取该 agent 在 `--cwd` 下最新的会话 |
| `--session ID` | 指定会话 id，而非最新的（需配合 `--from`；适配器也接受唯一前缀） |
| `--force` | 即使会话属于与 `--cwd` 不同的项目，也照样使用。不加时，`hop pack` 和 `hop resume` 会拒绝这类会话，以退出码 1 结束，且不写交接包（项目指目录所在 git 仓库的顶层）。加了 `--force` 时，`hop pack` 和 `hop resume` 仍会使用这个会话，并在 stderr 打印警告。`hop resume --pack` 对交接包里记录的 `cwd` 做同样的检查，检查不通过时不启动接手者；`hop watch` 有自己的 `--force`。只要是 `--force` 让不匹配的会话或交接包通过了检查，Hop 都会打印警告 |
| `--no-session` | 只打包仓库状态：`git status`、相对 HEAD 的 `git diff`、最近提交；不读任何 agent 文件 |
| `--to AGENT` | 预期的目标 agent，写入交接包头部 |
| `--out DIR` | 输出目录（默认 `<cwd>/.hop`） |
| `--format` | `md`、`json` 或 `both`（默认）。**只影响 `--stdout`**：`json` 输出 JSON，`md` / `both` 输出 Markdown。写文件时 Hop **总是同时写出** `.md`（给 agent 读）和 `.json`（给 `resume`、MCP 和其他工具用）。之后 Hop 会打印两个 `wrote ...` 路径。 |
| `--stdout` | 打印到标准输出，不写文件 |
| `--no-redact` | **关闭**脱敏（不安全，仅限本地调试；Hop 会向 stderr 打印警告） |
| `--rerun-tests [CMD]` | **现在**重跑测试套件，并把新结果写进交接包。不带 `CMD` 时自动识别测试命令；`CMD` 可覆盖，例如 `--rerun-tests 'pytest -q tests/unit'`。**这会执行项目代码。** |
| `--rerun-timeout SEC` | `--rerun-tests` 的超时秒数（默认 300） |
| `--max-tokens N` | Markdown 交接包的大致大小预算（token 数）；`0` 表示不限（默认 12000）。交接包内容会被裁剪以符合预算，`.md` 和 `.json` 都会受影响 |

必须提供 `--from` 或 `--no-session` 之一，否则退出码为 1。

```bash
hop pack --no-session --to codex          # 写出 .hop/pack-<ts>.md 和 .json 并打印路径
hop pack --no-session --stdout            # 打印 Markdown，不写文件
hop pack --no-session --stdout --format json | jq .git.branch
hop pack --from claude --to codex         # 本目录最新的 Claude Code 会话 + 仓库状态
hop pack --from codex --session <id>      # 指定某个会话
```

两个文件总是都会写出，两个路径也都会打印（`wrote .../pack-<ts>.md` 和 `wrote .../pack-<ts>.json`）。
之后 Hop 总会打印一行脱敏统计，例如 `redacted 1 secret(s) {'aws-access-key': 1} (best-effort regex+entropy; review before sharing)`。
未跟踪文件会列在交接包里，但其内容**不会**被包含。

### `hop resume`

打包，然后在同一工作区启动目标 agent。

```
hop resume --to AGENT|auto [--cwd DIR] [--from AGENT [--session ID] [--force] | --no-session] [--prefer LIST]
           [--mode interactive|exec] [--pack FILE] [--dry-run]
           [--rerun-tests [CMD]] [--rerun-timeout SEC] [--max-tokens N] [-- AGENT_ARGS...]
```

来源参数与 `pack` 相同（`--cwd`、`--from`、`--session`、`--force`、`--no-session`）。它会把脱敏后的交接包写入 `<cwd>/.hop/`
（或复用 `--pack`），打印 `pack: <路径>`、`target: <agent>` 和 `launch: <命令>`，然后以 `cwd` 为工作目录执行该命令。
这里**没有** `--out`、`--format`、`--stdout`、`--no-redact`。

`hop resume` 只打印 `.md` 路径（`pack: .../pack-<ts>.md`，给人和目标 agent 看）；对应的 `.json` 照样写在 `.hop/` 里。

| 参数 | 含义 |
|---|---|
| `--to AGENT` | **必填**；接手的 agent：`claude`、`codex`、`gemini`、`opencode`，或 `auto` |
| `--to auto` | 按偏好顺序选第一个满足以下条件的 agent：不是源 agent、已安装（在 `PATH` 上）、未在 `<cwd>/.hop/limits.json` 中被标记为受限。都不满足时退出码为 1 |
| `--prefer LIST` | `auto` 的偏好顺序，逗号分隔（默认：`$HOP_PREFER`，否则 `claude,codex,gemini,opencode`）。未知名称会被忽略 |
| `--mode interactive\|exec` | `interactive`（默认）启动 agent 的交互界面；`exec` 以非交互的一次性方式运行 |
| `--pack FILE` | 复用已有交接包（`hop pack` 写出的 `.md` 或 `.json`），不再重新构建。与 `--pack` 同用时 `--rerun-tests` 会被忽略。如果交接包里的 `cwd` 属于与 `--cwd` 不同的项目，`hop resume` 以退出码 1 结束，不启动接手者；加 `--force` 则打印警告并继续 |
| `--dry-run` | 写出交接包并打印命令，不启动 |
| `--rerun-tests [CMD]` | **现在**重跑测试套件，把新结果写进交接包（**会执行项目代码**）；`CMD` 可覆盖自动识别的命令 |
| `--rerun-timeout SEC` | `--rerun-tests` 的超时秒数（默认 300） |
| `--max-tokens N` | 交接包的大致大小预算（token 数）；`0` 表示不限（默认 12000） |
| `-- AGENT_ARGS...` | 传给目标 CLI 的额外参数，放在引导提示之前，例如 `hop resume --to codex -- --model X` |

显式指定的 `--to AGENT` 总会被采用，即使它就是源 agent 或已被标记为受限；Hop 只在 stderr 打印警告。
启动命令（`interactive` / `exec`）：

| `--to` | interactive（默认） | `--mode exec` |
|---|---|---|
| `claude` | `claude "<引导提示>"` | `claude -p "<引导提示>"` |
| `codex` | `codex "<引导提示>"` | `codex exec "<引导提示>"` |
| `gemini` | `gemini -i "<引导提示>"` | `gemini -p "<引导提示>"` |
| `opencode` | `opencode --prompt "<引导提示>"` | `opencode run "<引导提示>"` |

引导提示很短，只指向交接包文件（不会把整个包塞进命令行）：它让 agent 先读交接包，用 `git status` / `git diff` 核对，
再按"下一步"继续。目标 CLI 不在 `PATH` 上时，Hop 会报错（见 `hop doctor`）并以退出码 1 结束；目标 CLI 的退出码会原样透传。
Hop 不会添加登录参数，也不碰凭据：它像你自己那样启动 CLI，所以只有你已经登录过的 agent 才能真正干活。

```bash
hop resume --no-session --to gemini --dry-run     # 预览
hop resume --no-session --to codex                # 真正在这里启动 codex
hop resume --from claude --to codex               # 读取最新的 Claude Code 会话，打包，启动 codex
hop resume --from codex --session <id> --to gemini
hop resume --from claude --to auto --dry-run      # 让 Hop 选择下一个已安装、未受限的 agent
hop resume --pack .hop/pack-20261208T160000Z.json --to gemini
hop resume --from claude --to codex --mode exec   # 非交互的一次性运行
```

### `hop watch`

检测某个 agent 是否用完了额度，然后接力给另一个 agent——自动进行，或先询问你。

```
hop watch [--agent AGENT] [--to AGENT|auto] [--prefer LIST] [--mode interactive|exec]
          [--target-arg ARG] [--on-limit prompt|switch|pack] [--once] [--log FILE] [--force]
          [--interval SEC] [--max-hops N] [--cooldown SEC] [--kill-grace SEC] [--cwd DIR]
          [--rerun-tests [CMD]] [--rerun-timeout SEC] [--max-tokens N] [-- CMD...]
```

#### 两种模式

| 模式 | 启动方式 | 如何检测限额 |
|---|---|---|
| **日志模式** | `hop watch --agent claude`（可加 `--log FILE`） | 通过适配器轮询 `--cwd` 下该 agent 最新的会话（优先用结构化限额事件，文本模式兜底）。加 `--log FILE` 则改为跟踪这个原始会话文件（结构化 JSON 行检测，正则兜底），没有适配器也能用。持续监视时，开始监视前文件里已有的记录算历史，会被忽略。 |
| **包裹模式** | `hop watch -- claude ...`（`--` 之后全部是 agent 命令） | 把 agent 作为子进程运行，把它的输出镜像到你的终端，同时扫描其中的限额措辞。除非给了 `--agent`，否则从命令名推断 agent（会去掉 `.exe`/`.cmd` 后缀和路径）。 |

包裹模式在 POSIX 上、且 stdin 和 stdout 都是终端时使用**伪终端（pty）**，因此 TUI 能正常工作，按键也会转发过去。
其他情况（不是终端，或在 **Windows** 上）使用普通管道：输出照样镜像和扫描，但子进程拿不到终端，交互式 TUI
可能表现异常，你的按键也不会转发给它。

#### 检测到限额时（`--on-limit`）

Hop 会把受限的 agent 记入 `<cwd>/.hop/limits.json`（带上它的重置时间，或从现在起算的 `--cooldown`），
生成交接包（能用适配器的会话就用，否则根据捕获的输出重建——交接包的 warnings 里会注明），选定目标，
并在 stderr 打印 `hop: pack: ...` 和 `hop: next: <命令>`。

| `--on-limit` | 行为 |
|---|---|
| `prompt`（默认） | stdin 是终端时询问 `Switch to <target> now? [Y/n]`；不是终端时不切换——只打印交接包和下一条命令，由你自己运行 |
| `switch` | 自动启动目标 agent |
| `pack` | 只写交接包并打印下一条命令，绝不启动 |

在**包裹模式**下，目标 agent 本身也会被包裹运行，因此 claude → codex → gemini 这样的链条会一直继续，直到达到
`--max-hops`。在**日志模式**下，启动目标后 `hop watch` 会以目标的退出码结束。

#### 选项

| 参数 | 含义 |
|---|---|
| `--agent AGENT` | 被监视的 agent（日志模式必填，除非用了 `-- CMD`） |
| `--to AGENT\|auto` | 兜底 agent；默认 `auto` = 按 `--prefer` 顺序，下一个已安装、未受限、且不是被监视 agent 的 agent |
| `--prefer LIST` | `auto` 的偏好顺序，逗号分隔（默认：`$HOP_PREFER`，否则 `claude,codex,gemini,opencode`） |
| `--mode interactive\|exec` | 如何启动兜底 agent（同 `hop resume`） |
| `--target-arg ARG` | 传给兜底 CLI 的额外参数（可重复），例如 `--target-arg=--model ...` |
| `--interval SEC` | 日志模式的轮询间隔（默认 5） |
| `--max-hops N` | 每次 watch 运行最多自动接力的次数（默认 3）。达到后 Hop 会打印下一条命令，但不切换 |
| `--cooldown SEC` | 不知道重置时间时，agent 保持"受限"状态的秒数（默认 3600） |
| `--kill-grace SEC` | 包裹模式：停止受限子进程时，SIGTERM 与 SIGKILL 之间的秒数（默认 3） |
| `--once` | 只检查一次并退出——退出码见下表 |
| `--cwd DIR` | 仓库/工作区（默认当前目录） |
| `--force` | 允许使用与 `--cwd` 不同项目的会话或 agent 工作目录（见下面的"项目检查"） |
| `--rerun-tests`、`--rerun-timeout`、`--max-tokens` | 同 `hop pack` / `hop resume` |

#### 项目检查

检测到限额后，`hop watch` 会用 Git 工作树的顶层目录核对会话与 `--cwd` 是否属于同一个项目。
如果指定了 `--log FILE`，Hop 会优先使用适配器中与该文件对应的会话。找不到对应会话时，交接包使用
被监视的日志内容和日志里记录的目录。包裹模式也会检查适配器返回的会话。如果没有可用会话，Hop 会用
子进程输出生成交接包，并保留由 Hop 启动时传入的上一份包路径。
在这项项目检查之前，包裹模式会先丢弃过期的存储会话（最后一条记录早于被包裹子进程的启动时间），
以及无关的存储会话（Hop 用启动提示启动了被包裹的 agent，而该会话里没有这条提示）。
这类会话会改用被包裹子进程的输出重建交接包，即使它属于别的项目也一样。
启动时间保留亚秒精度，并统一换算成 UTC 后与会话时间比较；没有小数秒的会话时间戳，
只有在它所在的整秒结束时仍早于子进程启动时，才算过期。

启动 agent 前，Hop 也会检查已支持的工作目录参数，包括 Codex 的 `-C` / `--cd` 和 OpenCode 的 `--dir`。
目录信息可以来自参数、适配器或日志。项目不一致时，Hop 以退出码 1 结束并阻止接力。显式加
`--force` 时，Hop 会打印警告后继续。`--on-limit pack` 模式只检查来源项目并写包，不启动接手者。

#### 防止循环

每个检测到的限额都会连同"不可用截止时间"存入 `<cwd>/.hop/limits.json`：agent 报告了重置时间就用它，
不知道就用 现在 + `--cooldown`。在那之前，受限的 agent 不会被选为 `auto` 目标（显式 `--to AGENT` 仍会被采用，
但会警告），并且每次运行最多接力 `--max-hops` 次。

#### 退出码

| 情况 | 退出码 |
|---|---|
| 日志模式，`--once`，没有检测到限额（打印 `hop: no usage limit detected`） | 0 |
| 日志模式，`--once`，检测到限额但没有启动任何东西（`--on-limit pack`、拒绝了询问、达到 `--max-hops`、没有可用的兜底 agent） | 1 |
| 日志模式，`--once`，检测到限额并启动了目标 | 目标的退出码 |
| 包裹模式：被包裹的 agent 退出且没有限额 | 该 agent 的退出码 |
| 包裹模式：检测到限额但没有接力 | 0；给了 `--once` 时为 **1** |
| 包裹模式：已接力，最后一个被包裹的 agent 退出 | 该 agent 的退出码 |
| 输入有误（既没有 `--agent` 也没有命令；`--max-hops`/`--cooldown` 为负数；`--once` 且 `--log` 文件不存在） | 1 |
| 日志模式且适配器未实现 | 2（目前四个适配器都已实现） |
| Ctrl-C | 130 |

`hop watch --help` 对 `--once` 的说明与上表一致："log mode: check once and exit (0 = no limit; 1 = limit found but
no relay; target launched = target's exit code). wrapper mode: never exits early, only makes 'limit found but no
relay' exit 1 instead of 0"。

#### 限制

* Windows：没有 pty（见"两种模式"）；Hop 用 `terminate()` 停止子进程，而不是进程组信号。
* 检测依赖对已知限额消息的文本/结构化匹配，属于尽力而为；新的措辞可能漏掉。
* 根据终端输出重建的交接包，比根据 agent 会话日志构建的要单薄。
* Hop 只启动你已经登录过的 CLI，不读取也不写入凭据。
* **无人值守的连续切换还在实验阶段。** 使用 `--on-limit switch` 时（尤其是包裹模式下，目标 agent 也会被包裹），
  Hop 会不经询问就切换 agent。依赖接手者之前，请先人工核对它写出的交接包；默认的 `--on-limit prompt`
  在 stdin 是终端时会先询问你。

```bash
hop watch -- claude                                   # 包裹：在监视下运行 claude，遇到限额时询问
hop watch --on-limit switch --to codex -- claude      # 包裹：自动切换到 codex
hop watch --agent claude --once                       # 日志：检查一次最新的 Claude 会话
hop watch --agent codex --log ~/.codex/sessions/.../rollout-....jsonl --on-limit pack
```

### `hop list`

```
hop list [--agent AGENT] [--cwd DIR | --all] [--limit N]
```

按 agent 列出会话，最新的在前。

| 参数 | 含义 |
|---|---|
| `--agent AGENT` | 只看这个 agent |
| `--cwd DIR` | 只列出在该目录启动的会话（**默认：当前目录**） |
| `--all` | 列出**所有**目录的会话；与 `--cwd` 互斥（同时给出是 argparse 错误，退出码 2） |
| `--limit N` | 每个 agent 最多显示的行数（默认 10） |

每行依次是 `会话 id`、`更新时间`、`目录`、`标题`。某 agent 没有匹配的会话时显示 `(no sessions)`。

### `hop doctor`

```
hop doctor
```

打印 Hop 和 Python 版本、是否找到 `git`，以及每个 agent 的：CLI 路径（或 "not on PATH"）、
会话目录是否存在（`found` / `missing`）、适配器是 `ready` 还是 `stub`。

### `hop mcp`

通过 stdio 提供 MCP 服务，让 agent（Claude Code、Codex、Gemini CLI、OpenCode）自己生成和读取交接包。

```
hop mcp [serve|tools|config|install-integrations] ...
```

| 子命令 | 作用 |
|---|---|
| `serve` | 在 stdin/stdout 上提供 MCP 服务——agent 启动的就是它。**不写子命令时的默认行为**（`hop mcp` 等同 `hop mcp serve`） |
| `tools` | 列出 MCP 工具：`hop_pack`、`hop_list_sessions`、`hop_read_pack`、`hop_status`（名称 + 说明） |
| `config [--agent AGENT]` | 打印如何把该服务注册到某个 agent，例如 `claude mcp add --scope user hop -- hop mcp`、`codex mcp add hop -- hop mcp`，以及通用的 stdio 配置 `{"command": "hop", "args": ["mcp"]}` |
| `install-integrations` | 等同于 `hop install-integrations`（见下） |

Hop 不会自己修改 agent 的设置文件；`config` 只打印要使用的命令/片段。
支持的协议版本：2025-06-18、2025-03-26、2024-11-05。

`hop_pack` 会检查所选会话是否属于 `cwd`。确实需要合并不同项目时，在 MCP 参数中传入
`force: true`。工具会在结果里给出警告。

#### `hop_status` 工具

`hop_status` 回答"这个 agent 是否已经用完额度，或快用完了？"。它读取 `agent` 在 `cwd` 下最新的会话
（或 `session_id` 指定的会话），返回一段文字摘要和结构化数据。

| 参数 | 含义 |
|---|---|
| `agent` | **必填**；要检查的 agent（通常是调用方自己） |
| `cwd` | 仓库/工作区目录（默认：服务进程的工作目录） |
| `session_id` | 指定会话（默认：最新的） |
| `recent_text` | 最近的终端/错误输出，用于匹配限额措辞 |
| `warn_percent` | 达到多少用量百分比时报 `near_limit`（默认 80，范围 0-100）。在 MCP 工具调用里**按次传入**这个参数来设置；没有配置文件或环境变量可以设置它 |

结果中的 `state`，按优先级：

| `state` | 含义 |
|---|---|
| `limit_reached` | 有一个仍在生效的额度用尽事件 |
| `near_limit` | 没有生效中的限额，且最新的用量读数（0-100）落在 `[warn_percent, 100)` 区间 |
| `ok` | 没有生效中的限额信号（可能记录过限额，但之后已恢复） |
| `unknown` | Hop 读不到会话（如没找到），且 `recent_text` 也没有命中 |

恢复与读数：

* 记录的限额之后出现了正常的 assistant 消息，或者出现了**更晚**且**低于 100%** 的用量读数，就算**已恢复**。
* **早于最新**限额事件的用量读数会被忽略（它不能解除限额，也不会触发 `near_limit`）。
* `recent_text` 命中的限额没有时间戳，无法证明已恢复，因此**始终**算 `limit_reached`。
* 日志里没有用量读数时，永远不会报 `near_limit`，结果里会有一条说明。

结果的结构化字段：`agent`、`state`、`limit_event`（生效中限额的消息、窗口、重置时间、时间戳，或 `null`）、
`used_percent`（最新用量读数，0-100）、`usage_window`（读数对应的限额窗口）、`usage_at`（读数的时间）、
`warn_percent`、`notes`，读到会话时还有 `session_id`。

### `hop install-integrations`

把 Hop 的 skill / 斜杠命令文件安装到某个 agent 的**用户级**配置目录。

```
hop install-integrations --agent {claude|codex|gemini|opencode|all} [--apply] [--dry-run] [--home HOME]
```

| 参数 | 含义 |
|---|---|
| `--agent` | **必填**；`all` 表示四个支持的 agent |
| `--apply` | 真正写入文件 |
| `--dry-run` | 只显示计划——**这是默认行为**，保留该参数只是为了显式表达 |
| `--home HOME` | 把该目录当作 `$HOME`（同时忽略 `CLAUDE_CONFIG_DIR` / `CODEX_HOME` / `XDG_*`），便于测试 |

各 agent 会写入的文件：

| agent | 文件 |
|---|---|
| claude | `~/.claude/skills/hop/SKILL.md`、`~/.claude/commands/handoff.md` |
| codex | `~/.codex/skills/hop/SKILL.md`、`~/.codex/prompts/handoff.md`，以及 `~/.codex/AGENTS.md` 中的一个带标记的区块 |
| gemini | `~/.gemini/extensions/hop/{gemini-extension.json, GEMINI.md, commands/handoff.toml}` |
| opencode | `~/.config/opencode/skill/hop/SKILL.md`、`~/.config/opencode/command/handoff.md`，以及 `~/.config/opencode/AGENTS.md` 中的一个带标记的区块 |

规则：已存在且内容不同的文件会**先备份**（`<名称>.hop-bak-<时间戳>`）；与你共享的文件（`AGENTS.md`、`GEMINI.md`）
不会被整体替换——Hop 只在其中维护一个带标记的区块（`<!-- hop:begin -->` … `<!-- hop:end -->`）；目标是符号链接时拒绝写入；
agent 的设置文件（`settings.json`、`config.toml`、`opencode.json`）从不修改。每个 agent 的输出末尾还有一行
`MCP:`，告诉你如何注册 MCP 服务。退出码：0 成功，1 错误（`--apply` 与 `--dry-run` 同时给出、符号链接、标记区块损坏、目标不可写）。

## 典型流程

### A. 冷启动：只带着仓库状态换一个 agent 继续

Claude Code 修到一半额度用完，改动还没提交：

```bash
cd ~/work/acme-todo
hop doctor                                      # codex 在 PATH 上吗？
hop pack --no-session --to codex                # 想看的话可以先打开 .hop/pack-*.md
hop resume --no-session --to codex              # codex 启动、读交接包、接着干
```

Codex 不知道你们*想做什么*，它看到的是经核实的仓库状态和 diff。必要时在新 agent 的输入框里补一句意图。

### B. 完整会话接力

```bash
hop list --agent claude                         # 本目录有哪些 Claude Code 会话？
hop pack --from claude --to codex               # 写出 .hop/pack-*.md 和 .json，想先看可以打开
hop resume --from claude --to codex             # 读取此目录下最新的 Claude 会话，打包，启动 codex
hop resume --from claude --session <id> --to gemini
```

这时交接包还会带上 *Next steps*（第一节）、目标、决策、失败的尝试、最近一次测试、改动文件和额度事件。

### C. 自动接力

```bash
hop watch --on-limit switch -- claude           # 包裹：运行 claude；遇到限额时切换到下一个 agent
hop watch --agent claude --to codex             # 日志：轮询最新的 Claude 会话，接力给 codex
```

两种模式、`--on-limit` 和退出码见 [`hop watch`](#hop-watch)。

### D. 把交接包交给其他工具

```bash
hop pack --no-session --stdout --format json > pack.json     # schema：schemas/handoff-pack.schema.json
```

也可以让 agent 自己来做：注册 `hop mcp`（见 `hop mcp config`），agent 就能调用 `hop_pack` / `hop_read_pack`。

### E. 先检查再信任

交接包可能漏掉某个密钥。打开 `.hop/pack-*.md`，看 `[REDACTED:...]` 标记和 diff，
不再需要的 `.hop/pack-*` 文件请删除。

## 环境变量

Hop 读取这些变量用于*定位 agent 的会话目录*（只读）和选择兜底 agent，都不是必需的。

| 变量 | 用途 |
|---|---|
| `HOME` | `~/.claude`、`~/.codex`、`~/.gemini`、`~/.local/share/opencode` 的基准 |
| `CLAUDE_CONFIG_DIR` | 移动 Claude Code 的根目录（会话在 `projects/` 下） |
| `CODEX_HOME` | 移动 Codex CLI 的根目录（会话在 `sessions/` 下） |
| `XDG_DATA_HOME` | 移动 OpenCode 的数据目录（`$XDG_DATA_HOME/opencode`） |
| `OPENCODE_DB` | OpenCode：使用这个 SQLite 文件，而不是 `opencode.db` |
| `GEMINI_CLI_HOME` | Gemini CLI：替换 home 目录（会话在 `<它>/.gemini/tmp` 下） |
| `PATH` | 查找 agent CLI（`claude`、`codex`、`gemini`、`opencode`）和 `git` |
| `HOP_PREFER` | `hop resume` / `hop watch` 中 `--to auto` 的默认偏好顺序，逗号分隔（默认 `claude,codex,gemini,opencode`）；`--prefer` 可覆盖 |
| `HOP_E2E=1` | **仅开发者**：启用需要真实 agent CLI 的端到端测试 |
| `SOURCE_DATE_EPOCH` | 把 `created_at`（以及 Hop 为测试运行记录的时间戳）固定为这个时间，值为 Unix 纪元以来的整数秒（可复现构建的约定）；值无效时忽略，仍用真实时钟 |

各 agent 的会话位置（已对照适配器代码核实；另见 [formats.md](formats.md)）：

| agent | 位置 |
|---|---|
| Claude Code | `~/.claude/projects/<slug>/<sessionId>.jsonl`（子 agent 日志在更深一层，不会作为会话列出） |
| Codex CLI | `~/.codex/sessions/YYYY/MM/DD/rollout-<ts>-<uuid>.jsonl`（`load` 还会查找 `archived_sessions/`） |
| Gemini CLI | `~/.gemini/tmp/<project>/chats/session-<ts>-<id8>.json`（旧版）或 `.jsonl`（新版） |
| OpenCode | `~/.local/share/opencode/opencode.db`（SQLite），否则用旧版 `storage/{session,message,part}/**.json` |

## 配置文件

**v0.1 没有配置文件。** 所有行为都来自命令行参数和上面的环境变量。


## 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 成功 |
| 1 | 错误/输入有误（如既没有 `--from` 也没有 `--no-session`；找不到会话；目标 CLI 不在 PATH 上） |
| 2 | 尚未实现（仅当某适配器是桩时）；argparse 对非法参数也会用退出码 2（如 `hop list --cwd X --all`） |
| 130 | 被中断（Ctrl-C） |

（`argparse` 对非法参数值本身也使用退出码 2。）

## 交接包格式

Markdown 章节顺序是契约的一部分。**第一节是 `Next steps`**，其后依次为：
`Next steps` → `Goal` → `Repo state (verified)`（改动文件、diff 统计、完整 diff、被省略的文件、最近提交、
`Stashes`）→ `Last test run` → `Files touched in the session` → `User messages` → `Decisions` →
`Failed attempts (do not repeat)` → `Open questions` → `Why the handoff happened` → `Conversation tail`；
末尾汇报脱敏数量和估算大小。有些节只在有内容时才出现（如 `User messages`、`Stashes`、`Open questions`、
`Why the handoff happened`）。

- **`User messages`** 按顺序列出会话中用户的每一轮发言（`**Turn N**` 加引用的原文）。每轮最多 2,000 字符；
  所有轮次合计最多 12,000 字符，且不超过 `--max-tokens` 的 25%。放不下时保留最早的一轮（原始任务）和最新的
  几轮，并报告中间省略了多少轮。与 `Decisions` 不同，它不依赖 *must*、*never* 之类的触发词。
- **`Stashes`**（位于 `Repo state (verified)` 内，在 `Recent commits` 之后）列出 `git stash` 条目，最新的在前：
  引用名、日期和说明，最新的 5 条还附 diff 统计。不包含 stash 的 diff 本身。
- **`Conversation tail`** 按字符预算（6,000 字符）截取，不再是固定的消息条数。用户发言优先获得预算，每条最多
  保留 1,500 字符；assistant、tool、system 消息压缩到 300 字符。
- **最新指令。** Hop 查找最近一轮改变方向的用户发言：*暂停*（pause、stop working、don't edit any files、read-only；
  暂停、先别改、不要修改文件）、*改方向*（instead、never mind、change of plan；改做、换个思路、算了），
  或解除先前暂停的*继续/恢复*（go ahead、resume、you can edit again；继续实现、恢复）。如果最近一轮这类发言是继续/恢复，
  就不显示任何指令。否则这一轮存为 `latest_instruction`，并在 `## Next steps` 最前面加粗显示：
  `**最新指令 / Latest instruction** (user turn N) - this overrides every earlier plan, ...`。
  与它冲突的旧的下一步会加上前缀 `[superseded by the latest instruction] `，并移到列表末尾：暂停时，是涉及编辑、实现或提交的步骤；
  改方向时，是所有旧步骤。第一轮用户发言（任务本身）不会被当作指令，由 Hop 交接启动的会话除外。
  识别是启发式的：可能漏掉某条指令，也可能把不是指令的发言误判为指令。
- **多跳交接。** 如果会话是由 `hop resume` / `hop watch` 启动的，它的第一条用户消息是 Hop 自己的启动提示
  （"First read the Hop handoff pack at ..."）。Hop 能识别这条提示，不会把它当作目标、决策、用户发言、尾部消息或最新指令。
  Hop 使用启动提示里指名的上一份包。读到该包时，JSON 的 `parent_pack` 会记录它的路径。
  goal：只要读到了上一份包，goal 一律用上一份包的。会话 title 和后来的真人消息都不会替换它；这些真人消息照常进入
  `User messages`，如果其中有改方向的（`改做 X`、`instead do X`），会作为最新指令排到 `## Next steps` 最前面，但不改 goal。
  上一份包缺失、损坏，或者它的 goal 为空时，退回用本会话提取的 goal，提取时排除启动提示本身，以及由启动提示生成的会话 title。
  另外还从上一份包继承：
  - `decisions` 和 `failed_attempts`：与本会话的合并、去重，各最多 12 条（超出时丢弃上一份包里最早的条目）；
  - `last_test_run`：仅当本会话没有测试结果时；
  - `next_steps`：仅当本会话没有下一步时。如果当前包最终没有最新指令，随这些步骤继承来的
    `[superseded by the latest instruction] ` 前缀会被去掉，原先被降级的步骤回到列表前面（两组各自保持在上一份包 JSON 里的顺序）；
    如果仍有最新指令生效，每个这样的步骤只保留一个前缀，不会叠加；
  - `latest_instruction`：保留到本会话出现新的方向指令或明确要求恢复。普通追问会保留上一次的指令。
  上一份包缺失或损坏时只加一条 warning。
- **文件名。** 交接包写成 `pack-<UTC 日期>T<时间>-<微秒>Z.md` / `.json`，例如 `pack-20261208T093000-123456Z.md`。
  这一对文件以排他方式创建，名称冲突时加 `-2`、`-3`……后缀，因此不会覆盖已有的交接包。
- `created_at` 使用 UTC 时钟，或 `SOURCE_DATE_EPOCH` 指定的时间（见[环境变量](#环境变量)）。

每次写出的交接包是两个文件：`.md` 给 agent 读，`.json` 给工具用。
JSON 版本的键：`schema_version`、`hop_version`、`created_at`、`source_agent`、`target_agent`、`session_id`、
`cwd`、`parent_pack`、`facts`、`git`、`files_touched`、`last_test_run`、`recent_messages`、`user_messages`、`latest_instruction`、`limit_event`、
`redactions`、`warnings`；使用方必须忽略未知键。完整契约见 [ARCHITECTURE.md](ARCHITECTURE.md)。

## 排错

| 现象 | 原因 / 处理 |
|---|---|
| `choose --from <agent> ..., or pass --no-session` | 没指定来源；仅仓库模式请加 `--no-session` |
| `no Claude Code sessions found for <dir>` | 该目录下没有这个 agent 的会话：试试 `hop list --agent claude --all`，或用 `--no-session` |
| `'codex' not found on PATH` | 先安装该 CLI，再用 `hop doctor` 复查 |
| 交接包显示 `not a git repository` | 在 git 仓库内运行，或用 `--cwd` 指定 |
| `pipx install` 后 `hop: command not found` | 运行 `pipx ensurepath` 并重启 shell |
| 交接包里漏了某个密钥 | 脱敏是尽力而为；删除该交接包、轮换密钥，并提交问题（见 [SECURITY.md](../SECURITY.md)） |
