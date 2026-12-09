# Hop

[English](README.md) · [简体中文](README.zh-CN.md)

**Claude 额度用完了？`hop resume --to codex`，直接接着干，不用重新交代背景。**

Hop 在 **Claude Code、Codex CLI、Gemini CLI、OpenCode** 之间交接编码会话，靠的是一份**经过核实的状态包**：
git 此刻的真实状态、最近一次测试结果、已经试过且失败的做法、接下来该做什么。
任何内容写出之前都会先**脱敏**，全程在本地运行。

![Hop 演示：列出 Claude Code 会话、打包、在 Codex 里接力](docs/demo/hop-demo.gif)

<sub>演示使用合成仓库、`tests/fixtures/` 里的合成会话夹具和一个**假的** `codex` 脚本（没有真实 agent、没有真实会话、不联网）。
重新录制：[`docs/demo/record.sh`](docs/demo/record.sh)，说明见 [docs/demo/README.md](docs/demo/README.md)。</sub>

> **状态：v0.1（pre-alpha）。** 目前可用：四个会话适配器（Claude Code、Codex CLI、Gemini CLI、OpenCode）、
> git 采集、脱敏、Markdown/JSON 交接包（`hop pack`，仅仓库状态**和**从会话读取都可用）、`hop resume`（含 `--dry-run` 和 `--to auto`）、`hop watch`（额度用尽时接力，无人值守的连续切换仍在实验阶段）、
> `hop list`、`hop doctor`、MCP 服务（`hop mcp`）和 `hop install-integrations`。
> 基准测试已完成：结果见 [bench/README.md](bench/README.md)。

## 为什么需要 Hop

多数交接工具让大模型"总结一下对话"，而总结的可靠性取决于模型的记忆。Hop 的交接包是**先事实、后叙述**：

| 交接包章节 | 来源 | 状态 |
|---|---|---|
| 分支、HEAD、与上游的领先/落后、改动文件、相对 HEAD 的 `git diff`、最近提交 | 打包时直接从 **git** 读取 | 可用 |
| 密钥脱敏（`[REDACTED:<类型>]`） | 对所有自由文本字段做正则脱敏 | 可用（尽力而为） |
| *Next steps*（第一节）、目标、决策、失败的尝试、待解问题 | 从上一个 agent 的会话日志中启发式提取 | 可用 |
| 最近一次测试（命令、退出码、通过/失败数、输出尾部） | 来自会话中的工具调用；也可用 `--rerun-tests` 现在重跑 | 可用 |
| agent 读过/改过的文件 | 来自 agent 自己的工具调用日志 | 可用 |
| 为什么要交接（额度用尽事件） | 日志中的结构化限额记录 | 可用 |

不读会话（`hop pack --no-session`）时也能得到一份可用的"冷启动"交接包，只由 git 构建。

## 安装

需要 Python ≥ 3.10 和 `git`。Hop **没有任何运行时依赖**（只用标准库）。

```bash
# 尚未发布到 PyPI。直接从 GitHub 安装最新 main：
pipx install git+https://github.com/CY19981022/hop
# 之后升级到最新 main：
pipx install --force git+https://github.com/CY19981022/hop

# 或者从克隆安装：
git clone https://github.com/CY19981022/hop && cd hop

pipx install .            # 隔离安装，hop 命令进入 PATH
uv tool install .         # 同上，使用 uv
pip install -e ".[dev]"   # 开发模式（见 CONTRIBUTING.md）
```

验证：`hop --version`、`hop doctor`。

## 30 秒上手

> 目前建议先人工核对交接包，再启动接手者；无人值守的连续切换还在实验阶段。

```bash
cd your-repo
hop doctor                                      # 本机有哪些 agent CLI / 会话目录
hop pack --no-session --to codex                # 生成 .hop/pack-<时间>.md 和 .json（仓库状态，已脱敏）
hop resume --no-session --to codex --dry-run    # 只显示将要启动 codex 的完整命令
hop resume --no-session --to codex              # 真正在当前工作区启动 codex，并让它先读交接包
```

若要带上上一个 agent 的会话（目标、下一步、测试、额度事件）：

```bash
hop list --agent claude                         # 本目录的会话，最新的在前（--all 列出所有目录）
hop resume --from claude --to codex             # 读取最新的 Claude Code 会话，打包，启动 codex
```

## 支持矩阵

| agent | 适配器读取的会话位置 | `pack` 仅仓库（`--no-session`） | `pack --from <agent>`（读取其会话） | `resume --to <agent>`（启动它） | `watch --agent <agent>` |
|---|---|:---:|:---:|:---:|:---:|
| Claude Code | `~/.claude/projects/<slug>/<id>.jsonl`（`CLAUDE_CONFIG_DIR`） | 可用 | 可用 | 可用（`claude "<prompt>"`） | 可用 |
| Codex CLI | `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`（`CODEX_HOME`） | 可用 | 可用 | 可用（`codex "<prompt>"`） | 可用 |
| Gemini CLI | `~/.gemini/tmp/<project>/chats/session-*`（`GEMINI_CLI_HOME`） | 可用 | 可用 | 可用（`gemini -i "<prompt>"`） | 可用 |
| OpenCode | `~/.local/share/opencode/opencode.db` 或旧版 `storage/**.json`（`XDG_DATA_HOME`、`OPENCODE_DB`） | 可用 | 可用 | 可用（`opencode --prompt "<prompt>"`） | 可用 |

"可用"＝已实现且本仓库有测试覆盖；启动参数已对照各 CLI 的 `--help` 核实（见 [docs/formats.md](docs/formats.md)），
但**尚未**用已登录的真实 agent 做端到端验证。Hop 总是在目标 agent 里开一个**新**会话，让它先读交接包；
它不会写入任何 agent 自己的会话存储。

## 命令一览

| 命令 | 作用 | 状态 |
|---|---|---|
| `hop pack` | 由仓库状态（+ 会话）生成交接包；总是同时写出 `.md` **和** `.json` | 可用 |
| `hop resume --to B\|auto` | 打包（或用 `--pack` 复用），然后在同一工作区启动 agent B；`auto` 选择下一个已安装、未受限的 agent | 可用（`--dry-run` 预览） |
| `hop watch [--agent A \| -- CMD]` | 监视某个 agent（会话日志，或包裹该命令），额度用尽时接力到另一个 agent | 可用 |
| `hop list [--all]` | 按 agent 列出会话（默认只看本目录） | 可用 |
| `hop doctor` | 检查 python/git、PATH 上的 agent CLI、会话目录 | 可用 |
| `hop mcp [serve\|tools\|config]` | 通过 stdio 提供 MCP 服务，让 agent 自己调用 pack/resume | 可用 |
| `hop install-integrations --agent X` | 为某个 agent 安装 Hop 的 skill / 斜杠命令文件（默认 dry-run，`--apply` 才写入） | 可用 |

参数与退出码的完整说明：**[docs/usage.zh-CN.md](docs/usage.zh-CN.md)**。

## 交接包长什么样

节选自 [docs/examples/handoff-pack.example.md](docs/examples/handoff-pack.example.md)。这个示例交接包由
`scripts/gen_pack_example.py` 根据合成的 Claude Code 夹具生成。出现 `…` 的地方按整行删去了内容：完整 diff、
测试运行输出和会话尾部。**第一节是 `## Next steps`。**

````markdown
# Hop handoff pack  ·  claude → codex

- created: 2026-12-08T09:30:00+00:00  ·  hop 0.1.0.dev0  ·  schema 0.1
- working dir: `/home/dev/acme-todo`  ·  session: `3f2a9c1e-7b64-4d0a-9a51-0c1d2e3f4a5b`

> Start with **Next steps**. Verified state first, narrative second: *Repo state* was read from git at pack time; session facts were extracted heuristically from the previous agent's log. Re-check with `git status`.

## Next steps
1. (in progress) Normalise parsed datetimes to UTC in parse_due_date
2. Add a regression test for naive input
3. Run the full test suite
4. Make the failing tests pass: `pytest -x -q` (1 failed, 14 passed in 0.41s)
5. Review the uncommitted changes (`git diff HEAD`), then commit or continue.

## Goal
> The test test_parse_due_date in tests/test_parser.py fails when the date has a timezone offset like 2026-12-07T09:00:00+08:00. Fix the parser in todo/parser.py without breaking the other tests.

## Repo state (verified)
- branch: `fix/due-date-tz`  ·  HEAD: `feb6ea559229`
- working tree: DIRTY

### Changed files
- `modified` todo/parser.py
- `untracked` .env  _(sensitive file; content withheld)_
- `untracked` scratch.txt  _(path only; content not included)_

### Diff stat
```
todo/parser.py | 4 ++--
 1 file changed, 2 insertions(+), 2 deletions(-)
```

…

### Withheld from this pack
Content of these files is not included (sensitive file, or cut to fit the size budget):
- .env

### Recent commits
- `feb6ea55` parser: parse naive ISO timestamps

### Stashes
- `stash@{0}` 2026-12-07T09:14:20+08:00 - On fix/due-date-tz: experiment: strptime with %z
```
todo/parser.py | 2 +-
 1 file changed, 1 insertion(+), 1 deletion(-)
```

## Last test run
- command: `pytest -x -q`  ·  exit code: None  ·  source: session
- result: 1 failed, 14 passed in 0.41s
…

## Files touched in the session
- `edit` todo/parser.py

## User messages
**Turn 1**
> The test test_parse_due_date in tests/test_parser.py fails when the date has a timezone offset like 2026-12-07T09:00:00+08:00. Fix the parser in todo/parser.py without breaking the other tests.

**Turn 2**
> Also keep naive timestamps working, and leave tests/test_parser.py alone.

## Decisions
- I'll switch to datetime.fromisoformat and normalise to UTC.
- Decision: normalise with .astimezone(timezone.utc).

## Failed attempts (do not repeat)
- Bash: python -m mypy todo/ - todo/parser.py:5: error: Incompatible return value type
- Tried patching strptime with a custom format but that didn't work - %z cannot parse the +08:00 colon on Python 3.10.

## Why the handoff happened
> You've hit your session limit · resets 5:20pm (Asia/Shanghai)

## Conversation tail
…

---
redactions: 2 (aws-access-key×1, secret-assignment×1)
size: ~1524 tokens (estimate)
````

JSON 版本遵循公开的 [JSON Schema](schemas/handoff-pack.schema.json)（`schema_version: "0.1"`）。
契约细节见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 与同类工具的区别

（以下信息取自各项目公开仓库/文档，核对日期 2026-12-08，请以其最新说明为准。）

| | Hop | [CC Switch](https://github.com/farion1231/cc-switch) | [Continuous-Claude-v3](https://github.com/parcadei/Continuous-Claude-v3) |
|---|---|---|---|
| 是什么 | 在各 agent CLI 之间搬运*工作状态*的命令行工具 | 桌面应用：切换 API 供应商，并统一管理多种 agent 工具的 MCP / Skills / Prompts | 面向 Claude Code 的工作流框架：hooks、skills、连续性账本 / YAML 交接文档 |
| 主要解决 | "agent A 额度用完了，在 agent B 里接着干" | "一键让 Claude Code / Codex / Gemini CLI 等改用另一个供应商或端点" | "在 `/clear`、压缩、新会话之间保住 Claude Code 的上下文" |
| 是否跨 agent | 是（Claude Code、Codex、Gemini CLI、OpenCode） | 并列管理多个工具的配置 | 围绕 Claude Code |
| 状态来自哪里 | 打包时的 git + 上一个 agent 的会话日志 | 不适用（配置管理） | agent 通过 skills/hooks 写出的交接文档 |
| 是否改动你的供应商密钥/配置 | 否 | 是（这就是它的用途） | 否 |

它们解决的是相邻的问题，可以搭配使用（例如用 CC Switch 换供应商，用 Hop 把任务交给另一个 agent）。
Hop 并不取代它们。

## 隐私与脱敏

* 纯本地：Hop 只读本地文件并调用 `git`，**不联网**，**无遥测**。
* 写出交接包前，对每个自由文本字段脱敏：云/API 密钥（AWS、GitHub、Anthropic、OpenAI、Google、Slack、Stripe、npm）、
  JWT、Bearer 令牌、私钥块、URL 中的凭据，以及名字看起来像机密的 `NAME=value` 赋值（`*_TOKEN`、`*PASSWORD*` 等），
  另外还会用熵检测发现长的、看起来随机的令牌。每处命中都会留下 `[REDACTED:<类型>]` 标记，并计入交接包末尾的统计。
* 敏感文件（`.env`、`*.pem`、SSH 私钥等）可能按路径列出，但其内容不会进入 diff，会被替换为
  `[content omitted: sensitive file]`。
* 这是**尽力而为的处理，不是保证**——分享前请自行检查。`--no-redact` 存在但不安全。
* 交接包写入 `<repo>/.hop/`，其中有内容为 `*` 的 `.gitignore`，不会被误提交；但仍可能含有私有 diff，请当作源码对待。
* 未跟踪（untracked）文件只列出文件名，内容不会进入 diff。

安全问题反馈见 [SECURITY.md](SECURITY.md)。

## 常见问题

**Hop 会调用大模型或联网吗？** 不会。v0.1 的设计里没有 LLM 调用，也没有任何网络访问。

**能在另一个 agent 里延续*同一个*会话吗？** 不能。Hop 在目标 agent 里开启*新*会话并让它先读交接包；
不会伪造或修改其他 agent 的会话文件。

**必须有会话吗？** 不必须：`--no-session` 只打包仓库状态。加上 `--from <agent>` 后，交接包还会带上目标、下一步、
决策、失败的尝试、测试结果和额度事件。

**默认的目标 agent 是哪个？** 没有默认值，`hop resume` 必须带 `--to`。

**配置文件在哪？** v0.1 没有配置文件，行为由命令行参数和环境变量决定，
见 [docs/usage.zh-CN.md](docs/usage.zh-CN.md#环境变量)。

**支持 Windows / macOS 吗？** 纯标准库 Python；目前 CI 只跑 Linux（TODO：验证 macOS/Windows）。

**交接包能直接贴进聊天吗？** 请先自己检查——脱敏可能有遗漏。

## 基准测试

基准测试（[bench/README.md](bench/README.md)）比较四种条件：不交接（`none`）、由 LLM 撰写的上一段会话摘要
（`summary`）、会话日志的原始尾部（`log-tail`）、Hop 交接包（`hop`）。任务分两组：14 个**标准任务**（共 112 次运行）和 5 个**困难任务**（第一轮共 40 次运行，
第二轮又只用新 pack 复跑了 `hop` 条件，共 10 次运行）。所有运行都使用 OpenCode 匿名托管模型。

**标准任务**（t01-t14）：

- **会话关键任务**（8 个；关键要求只出现在会话里）：每种有交接的条件都大幅优于不交接——`none` 3/16
  （19%，95% CI 7-43%），而 `summary` 15/16（94%）、`log-tail` 16/16、`hop` 16/16（100%）。
- **在标准任务上**，**`hop`、`log-tail` 和 `summary` 之间区分不出高下**。在"无法生成摘要"的场景下，原始会话日志尾部
  和交接包效果一样好，而且 token 略少（总计约 63k vs 约 71k）。交接包在这里的优势只在于不需要 LLM 调用，
  也不需要用户额外借助其他工具。
- **git 状态任务**（t12-t14）：所有条件都完成了 6/6，包括 `none`——属于天花板效应，这些任务区分不出各条件的高下。

**困难任务第一轮**（t15-t19，旧 pack；[详见](bench/README.md#困难任务--hard-tasks-benchresultsopencode-hard)）：
为了在更长、更杂乱的会话上拉开各条件的差距而设计。

- **第一轮中，`summary` 在困难任务上明显更好**：`summary` 10/10，`hop` 6/10，`none` 4/10，`log-tail` 4/10。
- 埋在会话中段、且没有 must/never 之类触发词的要求（t15、t16），只有 LLM 摘要带了过去。旧版 Hop 交接包只保留
  带这类触发词的用户句子，或位于固定 6 条消息尾部里的句子，所以漏掉了它们。这是 Hop 启发式提取的真实局限，
  不是运气不好。
- 在"无法生成摘要"的场景下（`none`、`log-tail`、`hop`），`hop` 比日志尾部好（6/10 对 4/10，差别来自 t17），
  而且 token 不到一半。但每格只有 2 次运行，且置信区间重叠，这一比较只能作参考。
- 困难的隐藏状态任务（t18、t19）再次出现天花板效应：所有条件都是 4/4，包括 `none`。

**困难任务第二轮：用新 pack 复跑 `hop`**
（[详见](bench/README.md#困难任务第二轮新-pack-的-hop-复跑--hard-tasks-round-2-benchresultsopencode-hard-pack2)）：
新 pack 新增了包含每一轮用户发言的 `## User messages` 节、按字符预算截取且优先保留用户发言的会话尾部，
以及 *Repo state* 中的 `### Stashes` 子节。只在同样的 5 个困难任务上复跑了 `hop` 条件（每题 2 次，共 10 次运行）。

- `hop` 从 6/10（95% CI 31-83%）提升到 **10/10**（72-100%）；嘈杂会话类任务（t15、t16）从 0/4（0-49%）到
  4/4（51-100%）。
- 平均每次运行的 total token 从 299k 降到 156k，平均步数从 13.5 降到 9.0。10 次新运行都没有联网。
- `summary` 10/10、`none` 4/10、`log-tail` 4/10 **没有重测**，沿用第一轮的数字。在新 pack 下，`hop` 在这 5 个
  任务上与 `summary` **追平**（10/10 对 10/10）。
- 第二轮的局限：
  - 样本小（每格 2 次运行），置信区间很宽。汇总数 6/10（31-83%）和 10/10（72-100%）的区间重叠；
    嘈杂会话类 0/4（0-49%）和 4/4（51-100%）的区间不重叠，但每格只有 2 次运行，仍然只作参考。
  - 只复跑了 `hop`。其他条件的数字来自几小时前的第一轮，跨条件比较可能受托管模型漂移的影响。
  - 这些任务是围绕旧 pack 的已知局限编写的，新 pack 又是针对这些发现改进的，所以结果偏向新设计。
  - 交接包仍然不包含 stash 的*内容*（只有 stash 名称和 diff 统计），也不包含未跟踪文件的内容。

总体局限：样本小（每格 2 次重复）、只有一个模型、任务很小且由基准作者编写、运行期间网络是开放的。
不要把任何结果引用为"Hop 优于 LLM 摘要"。

## 路线图（v0.1）

- [x] 契约（`model.py`、JSON Schema）、CLI 骨架、git 采集、脱敏、Markdown/JSON 渲染
- [x] `hop pack`（仅仓库）、`hop resume`（含 `--dry-run` 和 `--to auto`）、`hop watch`（额度用尽时接力，无人值守的连续切换仍在实验阶段）、`hop doctor`、四个 agent 的启动命令
- [x] 会话适配器：Claude Code、Codex CLI、Gemini CLI、OpenCode
- [x] 从会话提取事实（目标 / 决策 / 失败的尝试 / 下一步）与最近一次测试
- [x] `hop mcp` 服务与 agent skill / 斜杠命令文件（`skills/`、`hop install-integrations`）
- [x] 基准测试：无交接 vs LLM 摘要 vs 原始日志尾部 vs Hop 交接包（[bench/README.md](bench/README.md)）
- [ ] 发布到 PyPI（包名 `hop-agent`）

## 参与贡献

约 9 位贡献者在各自的 git worktree 中并行开发，文件归属互不重叠，请阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 与
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)，并遵守[行为准则](CODE_OF_CONDUCT.md)。变更记录：[CHANGELOG.md](CHANGELOG.md)。

## 许可证

MIT © 2026 CY19981022，见 [LICENSE](LICENSE)。
